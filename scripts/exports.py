"""Local conversion of SUFE portal tables. Do not evaluate formulas or copy identity columns."""

import csv
import io
import json
import re
import unicodedata
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

if __package__:
    from .audit import number, read_grade
    from .plans import split_code
else:
    from audit import number, read_grade
    from plans import split_code

_COLUMNS = {
    "grades": ["课程代码", "课程名称", "学分", "成绩", "绩点", "计绩"],
    "offerings": [
        "班号",
        "课程代码",
        "课程名称",
        "学分",
        "时间",
        "教师",
        "首字母",
        "人数",
        "容量",
        "性质",
        "教学班",
    ],
    "enrolled": ["班号"],
}
_ALIASES = {
    "班号": "课程序号 选课序号 选课课序号 课序号 教学班号 教学班编号 班次号 serial section sectionid",
    "课程编号": "coursenumber",
    "课程代码": "课程号 课程编码 课程代码(课程号) 课程代码(课程编号) code coursecode",
    "课程名称": "课程名 课程中文名 中文名称 课程中文名称 name coursename title",
    "学分": "课程学分 学分数 credits credit",
    "成绩": "总评成绩 总评 最终成绩 最终总评成绩 总成绩 分数 课程成绩 score grade",
    "绩点": "课程绩点 课程成绩绩点 成绩绩点 gpa",
    "计绩": "是否计绩 是否计入绩点 计入绩点 是否计入平均绩点",
    "时间": "上课时间 时间地点 上课时间地点 上课时间及地点 上课时间(地点) 时间/地点 上课时间/地点 上课时间、地点 排课信息 time",
    "星期": "星期几 上课星期 周几 weekday",
    "节次": "节数 小节 上课节次 课节 节次范围 periods",
    "周次": "上课周次 上课周 周次范围 教学周 教学周次 weeks",
    "地点": "教室 上课教室 上课地点 上课地点(教室) classroom",
    "教师": "老师 任课教师 任课老师 主讲教师 授课教师 授课老师 上课教师 教师姓名 任课教师姓名 teacher teachers",
    "首字母": "教师首字母 教师缩写 缩写 拼音首字母 教师拼音首字母 initials",
    "人数": "已选 已选人数 选课人数 已选课人数 实选人数 上课人数 选中人数 当前人数 人数/容量 已选/容量 已选人数/人数上限 enrolled",
    "容量": "人数上限 选课人数上限 选课上限 计划人数 限选人数 上限 课容量 课程容量 教学班容量 capacity",
    "性质": "课程性质 课程类别 课程类型 课程属性 课程分类",
    "教学班": "教学班名称 教学班级 面向班级 上课班级 适用班级 授课班级 行政班 班级",
    "状态": "选课状态 选课结果 是否选中 是否已选",
    "学年": "学年度",
    "学期": "学年学期 开课学期",
    "学号": "学生学号 学生编号 学生号 studentid",
    "姓名": "学生姓名 姓名(学生) studentname",
}
_LOOKUP = {a: k for k, values in _ALIASES.items() for a in (k, *values.split())}
_MAX = 16 * 1024 * 1024
_MAX_COLS = 256
_FORMULA = "\x00formula"


def _clean(text):
    return unicodedata.normalize("NFKC", text).strip()


def _header(text):
    key = re.sub(r"[\s:*]+", "", _clean(text)).casefold()
    return _LOOKUP.get(key)


def _decode(raw):
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("gb18030")


class _Tables(HTMLParser):
    """Flatten ordinary table cells, including row spans and line breaks."""

    def __init__(self):
        super().__init__()
        self.tables = []
        self.stack = []
        self.skip = 0
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        if self.skip:
            return
        if tag == "table":
            self.cell = None
            self.stack.append(([], {}))
        elif self.stack and tag == "tr":
            self.cell = None
            self.stack[-1][0].append([])
        elif self.stack and tag in ("th", "td") and self.stack[-1][0]:
            rows, carry = self.stack[-1]
            row = rows[-1]
            index = len(rows) - 1
            while len(row) in carry and carry[len(row)][0] >= index:
                row.append(carry[len(row)][1])
            attr = dict(attrs)
            width = int(attr.get("colspan") or 1)
            height = int(attr.get("rowspan") or 1)
            if width < 1 or height < 1 or len(row) + width > _MAX_COLS:
                raise ValueError("表格合并单元格超出范围")
            self.cell = []
            for _ in range(width):
                if height > 1:
                    carry[len(row)] = (index + height - 1, self.cell)
                row.append(self.cell)
        elif tag == "br":
            self.handle_data("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in ("tr", "td", "th"):
            self.cell = None
            if tag == "tr" and self.stack:
                rows, carry = self.stack[-1]
                if rows:
                    row = rows[-1]
                    while len(row) in carry and carry[len(row)][0] >= len(rows) - 1:
                        row.append(carry[len(row)][1])
        elif tag == "table" and self.stack and not self.skip:
            self.cell = None
            rows, _ = self.stack.pop()
            self.tables.append([["".join(c).strip() for c in row] for row in rows])

    def handle_data(self, data):
        if not self.skip and self.cell is not None:
            self.cell.append(data)


def _xml(archive, name):
    raw = archive.read(name)
    if b"\x00" in raw or re.search(rb"<!\s*(?:DOCTYPE|ENTITY)", raw, re.IGNORECASE):
        raise ValueError("请另存为普通无宏 XLSX")
    return ET.fromstring(raw)


def _strings(element):
    return "".join(t.text or "" for t in element.iterfind(".//{*}t"))


def _xlsx(raw):
    """Read only stored values in ordinary XLSX worksheets, never extract files."""
    with ZipFile(io.BytesIO(raw)) as book:
        if sum(i.file_size for i in book.infolist()) > _MAX * 3 or any(
            i.flag_bits & 1 for i in book.infolist()
        ):
            raise ValueError("工作簿过大或加密，请导出所需表格为 CSV")
        names = book.namelist()
        shared = []
        if "xl/sharedStrings.xml" in names:
            shared = [
                _strings(e) for e in _xml(book, "xl/sharedStrings.xml").findall("{*}si")
            ]
        sheets = []
        for path in names:
            if not re.fullmatch(r"xl/worksheets/[^/]+\.xml", path):
                continue
            root = _xml(book, path)
            rows = []
            for tr in root.iterfind(".//{*}sheetData/{*}row"):
                row = []
                for cell in tr.findall("{*}c"):
                    ref = cell.get("r")
                    if ref:
                        m = re.fullmatch(r"([A-Z]{1,3})[0-9]+", ref)
                        if not m:
                            raise ValueError("XLSX 单元格地址无效")
                        col = 0
                        for ch in m[1]:
                            col = 26 * col + ord(ch) - 64
                        if col <= len(row) or col > _MAX_COLS:
                            raise ValueError("请导出不超过 256 列的规则表格")
                        row.extend([""] * (col - len(row) - 1))
                    value = cell.findtext("{*}v") or ""
                    if cell.find("{*}f") is not None or cell.get("t") == "e":
                        value = _FORMULA
                    elif cell.get("t") == "inlineStr":
                        value = _strings(cell)
                    elif cell.get("t") == "s":
                        if not value.isdecimal() or int(value) >= len(shared):
                            raise ValueError("XLSX 字符索引无效")
                        value = shared[int(value)]
                    row.append(value.strip())
                rows.append(row)
            sheets.append(rows)
        return sheets


def _tables(path):
    if path.stat().st_size > _MAX:
        raise ValueError("单个导出文件不能超过 16 MiB")
    raw = path.read_bytes()
    if raw.startswith(b"PK\x03\x04"):
        return "xlsx", _xlsx(raw)
    if raw.startswith(b"\xd0\xcf\x11\xe0"):
        raise ValueError("二进制 XLS 请另存为 XLSX 或 CSV")
    text = _decode(raw)
    if text.lstrip().startswith("<") and re.search("<table\\b", text, re.IGNORECASE):
        parser = _Tables()
        parser.feed(text)
        parser.close()
        return "html", parser.tables
    # Use the header, not a later cell which may include quoted tabs.
    sep = ","
    for line in text.splitlines()[:30]:
        if any(_header(x.strip('"')) for x in re.split("[,\\t]", line)):
            sep = "\t" if "\t" in line else ","
            break
    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=sep, strict=True))
    return ("tsv" if sep == "\t" else "csv"), [rows]


def _select(tables, kind):
    needed = {
        "grades": {"课程代码", "学分"},
        "offerings": {"班号", "课程代码", "课程名称", "学分"},
        "enrolled": {"班号"},
    }[kind]
    fields = set(_COLUMNS[kind]) | {"课程编号"}
    if kind == "offerings":
        fields.update(["星期", "节次", "周次", "地点"])
    if kind == "enrolled":
        fields.update(["状态", "课程代码"])
    if kind != "grades":
        fields.update(["学年", "学期"])
    if kind != "offerings":
        fields.update(["学号", "姓名"])
    matches = []
    for rows in tables:
        for i, row in enumerate(rows[:30]):
            keys = [_header(t) for t in row]
            available = set(keys)
            if "课程编号" in keys:
                available.add("课程代码")
            if not needed.issubset(available):
                continue
            if kind == "grades" and not {"成绩", "绩点"}.intersection(keys):
                continue
            if kind == "offerings" and not (
                "时间" in keys or {"星期", "节次"}.issubset(keys)
            ):
                continue
            if any(keys.count(k) > 1 for k in fields):
                raise ValueError("同一含义的表头重复，请只保留一列")
            matches.append((rows, i, {k: j for j, k in enumerate(keys) if k in fields}))
            break
    if len(matches) > 1:
        raise ValueError("多张表符合条件，请仅导出所需表格")
    if not matches:
        required = {
            "grades": "课程代码、学分和成绩或课程绩点（不能用学分绩点）",
            "offerings": "班号、课程代码、课程名称、学分和时间或星期与节次",
            "enrolled": "班号或课程序号",
        }[kind]
        raise ValueError("未找到唯一表头，需要" + required)
    return matches[0]


def _course_code(row, required):
    """Preserve both identifiers, even when an external plan is not loaded yet."""
    text = row.get("课程代码", "")
    number_text = _clean(row.pop("课程编号", ""))
    if not text and not number_text and not required:
        return ""
    code, embedded = split_code(text or number_text)
    if text and number_text:
        if not re.fullmatch("[0-9]+", number_text):
            raise ValueError("单独列出的课程编号须为数字")
        if embedded and embedded != number_text:
            raise ValueError("课程代码内的编号与课程编号列不一致")
        embedded = number_text
    return f"{code}（{embedded}）" if embedded else code


def _serial(value):
    m = re.fullmatch(r"'?([0-9]{1,4})(?:\.0+)?", _clean(value))
    if not m:
        raise ValueError("班号必须是 1 至 4 位数字")
    return m[1].zfill(4)


def _names(value):
    # Do not tokenize Latin names on spaces, e.g. "DEMO NAME".
    value = re.sub(
        r"(?<=[一-鿿]) +(?=[一-鿿a-zA-Z])|(?<=[a-zA-Z]) +(?=[一-鿿])", "、", value
    )
    return "、".join(
        s.strip() for s in re.split("[、,，;/；|\r\n\t]+", value) if s.strip()
    )


def _day(value):
    day = re.sub("^(?:周|星期|礼拜)", "", _clean(value)).replace("天", "日")
    return "一二三四五六日"[int(day) - 1] if re.fullmatch("[1-7]", day) else day


def _weeks(raw):
    """Turn week ranges, including alternating weeks, into the planner grammar."""
    raw = re.sub(r"[第周()\s]", "", raw.replace("奇", "单").replace("偶", "双"))
    if not raw:
        return ""
    if re.fullmatch(r"(?:[单双]?\[\d{1,2}(?:-\d{1,2})?\])+", raw):
        return re.sub(r"\](?=[单双]?\[)", "] ", raw)
    parity = set(re.findall("[单双]", raw))
    if len(parity) > 1:
        return ""
    parts = re.split("[、,]", re.sub(r"[单双\[\]]", "", raw))
    if not all(re.fullmatch(r"\d{1,2}(?:-\d{1,2})?", item) for item in parts):
        return ""
    return " ".join(next(iter(parity), "") + "[" + part + "]" for part in parts)


def _slot(line, weekday, weeks):
    line = re.sub("[—–~至]", "-", _clean(line).replace("【", "[").replace("】", "]"))
    m = re.match(
        r"(?:(?:周|星期|礼拜)([一二三四五六日天1-7]))?\s*第?\s*(\d{1,2})\s*(?:-\s*(\d{1,2}))?\s*节?\s*",
        line,
    )
    if not m:
        return ""
    day = _day(m[1] or weekday)
    if not re.fullmatch("[一二三四五六日]", day) or (weekday and day != _day(weekday)):
        return ""
    start, end = int(m[2]), int(m[3] or m[2])
    if not 1 <= start <= end <= 30:
        return ""
    tail = line[m.end() :].strip()
    tail = re.sub(r"^\(([^()]*周[^()]*)\)", r"\1", tail)
    wk = re.match(
        r"(?:(?:[单双奇偶](?:周)?\s*)?\[[^\]]+\](?:\([单双](?:周)?\))?\s*)+", tail
    )
    if not wk:
        wk = re.match(
            r"(?:[单双奇偶]周?)?第?[0-9、, -]+周(?:\s*\([单双奇偶]周?\))?", tail
        )
    ranges = _weeks(wk[0]) if wk else _weeks(_clean(weeks))
    if wk and weeks and ranges != _weeks(_clean(weeks)):
        return ""
    if not ranges:
        return ""
    for parity, a, b in re.findall(r"([单双]?)\[(\d+)(?:-(\d+))?\]", ranges):
        if not 1 <= int(a) <= int(b or a) <= 53:
            return ""
        if parity and int(a) == int(b or a) and int(a) % 2 != int(parity == "单"):
            return ""
    rest = tail[wk.end() :].strip() if wk else tail
    if re.search(r"\[|\]|[周节]|^[,、:.-]", rest):
        return ""
    return f"周{day} {start}-{end} {ranges} {rest}".strip()


def _offer(row, unknown):
    time = row.get("时间") or row.get("节次", "")
    slots = []
    for part in re.split(
        r"[;；|\r\n]+|(?<=\])\s*(?=(?:星期|周)[一二三四五六日天])", time.strip()
    ):
        val = _slot(part, row.get("星期", ""), row.get("周次", ""))
        if not val:
            unknown.add(row["班号"])
            slots.append("待核")
        else:
            slots.append((val + " " + row.get("地点", "")).strip())
    row["时间"] = "|".join(slots)
    row["教师"] = _names(row.get("教师", ""))
    row["首字母"] = _names(
        re.sub(r"(?<=[a-zA-Z]) +(?=[a-zA-Z])", "、", row.get("首字母", ""))
    )
    if row["首字母"] and (
        not row["教师"] or row["教师"].count("、") != row["首字母"].count("、")
    ):
        raise ValueError("教师和缩写数量不一致")
    count = _clean(row.get("人数", ""))
    if "/" in count:
        if row.get("容量") or count.count("/") != 1:
            raise ValueError("人数与容量字段重复或错位")
        row["人数"], row["容量"] = count.split("/")
    for field in ("人数", "容量"):
        val = _clean(row.get(field, ""))
        if val in ("", "-", "--", "?", "待定", "不限"):
            row[field] = ""
        elif re.fullmatch(r"[0-9]{1,7}(?:\.0+)?人?", val):
            row[field] = val.removesuffix("人").split(".")[0]
        else:
            raise ValueError("人数和容量应为非负整数或留空")


def _write(output, kind, records):
    if kind == "enrolled":
        output.write_text(
            json.dumps(list(records), ensure_ascii=False) + "\n", encoding="utf-8"
        )
    else:
        with output.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(
                stream, fieldnames=_COLUMNS[kind], extrasaction="ignore"
            )
            writer.writeheader()
            writer.writerows(records.values())


def normalize(path: Path, kind: str, output: Path) -> dict:
    """Convert one table. Validate all rows before writing a staging file."""
    if kind not in _COLUMNS:
        raise ValueError("未知导入类型")
    if path.resolve() == output.resolve() or (
        output.exists() and path.samefile(output)
    ):
        raise ValueError("不能覆盖源文件")
    try:
        fmt, tables = _tables(path)
    except (
        ValueError,
        csv.Error,
        BadZipFile,
        ET.ParseError,
        KeyError,
        NotImplementedError,
    ) as exc:
        raise ValueError("无法读取导出文件，请另存为标准 CSV 或 XLSX") from exc
    rows, head, positions = _select(tables, kind)
    records = {}
    unknown = set()
    consistent = {}
    warnings = []
    source_rows = skipped = pending = 0
    for index, raw in enumerate(rows[head + 1 :], head + 2):
        if not any(x.strip() for x in raw):
            continue
        if fmt != "xlsx" and len(raw) != len(rows[head]):
            raise ValueError(f"第 {index} 行与表头列数不一致")
        row = {k: raw[j].strip() if j < len(raw) else "" for k, j in positions.items()}
        if all(_header(v) == k for k, v in row.items()):
            continue
        source_rows += 1
        try:
            for key in ("学号", "姓名", "学年", "学期"):
                val = row.pop(key, "")
                if val == _FORMULA or (
                    key in ("学年", "学期")
                    and (len(val) > 64 or _clean(val).startswith(("@", "=", "+", "-")))
                ):
                    raise ValueError("身份或学期信息包含公式，暂无法核验")
                if val and consistent.setdefault(key, val) != val:
                    raise ValueError("表中含多人或多个开课学期，请拆分导出")
            for value in row.values():
                if (
                    value == _FORMULA
                    or _clean(value).startswith(("=", "+", "@"))
                    or re.match(r"^-[^-]", _clean(value))
                ):
                    raise ValueError("含公式、错误单元格或异常值，请转换成普通值")
            if kind == "enrolled" and "状态" in row:
                status = row.pop("状态")
                if status in (
                    "未选",
                    "未选中",
                    "未选上",
                    "已退",
                    "已退课",
                    "落选",
                    "否",
                    "0",
                ):
                    skipped += 1
                    continue
                if status not in (
                    "已选",
                    "已选中",
                    "已选上",
                    "选课成功",
                    "选中",
                    "成功",
                    "正常",
                    "是",
                    "1",
                ):
                    raise ValueError("选课状态待核，需导出确认已选的班次")
            row["课程代码"] = _course_code(row, required=kind != "enrolled")
            if "学分" in row:
                row["学分"] = _clean(row["学分"]).removesuffix("学分").strip()
            if kind == "grades":
                if row.get("绩点") in ("-", "--", "—"):
                    row["绩点"] = ""
                if read_grade(row, index)[3] is None:
                    pending += 1
                records[index] = row
                continue
            serial = row["班号"] = _serial(row["班号"])
            if kind == "offerings":
                if not row["课程名称"]:
                    raise ValueError("课程名称为空")
                number(row["学分"], "学分", 30)
                _offer(row, unknown)
            if serial in records:
                first = records[serial]
                if kind == "enrolled" and (
                    not first["课程代码"] or not row["课程代码"]
                ):
                    first["课程代码"] = first["课程代码"] or row["课程代码"]
                    continue
                for key in _COLUMNS[kind] + ["课程代码"]:
                    if key == "时间":
                        first[key] = "|".join(
                            dict.fromkeys((first[key] + "|" + row[key]).split("|"))
                        )
                    elif first.get(key) != row.get(key):
                        raise ValueError(
                            "同一班号的课程或教师等信息不一致，请核对后合并"
                        )
            else:
                records[serial] = row
        except ValueError as exc:
            raise ValueError(f"第 {index} 行，{exc}") from exc
    if not records:
        raise ValueError("没有可用记录，请核对表头、数据行或选课状态")
    if pending:
        warnings.append(f"{pending} 条成绩未出或无法识别，已留待核对")
    if unknown:
        warnings.append(f"{len(unknown)} 个班次时间待核，不能据此断定无冲突")
    if skipped:
        warnings.append(f"已排除 {skipped} 条未选中或退课记录")
    if source_rows - skipped > len(records):
        warnings.append("已按班号合并重复行，请核对总班次")
    _write(output, kind, records)
    report = {
        "kind": kind,
        "format": fmt,
        "rows": len(records),
        "source_rows": source_rows,
        "warnings": warnings,
    }
    if kind == "enrolled":
        report["section_codes"] = {
            serial: record["课程代码"]
            for serial, record in records.items()
            if record["课程代码"]
        }
    if kind != "grades":
        report.update(term=consistent.get("学期"), year=consistent.get("学年"))
    return report
