"""Parse one cohort/major at a time. Course numbers are text, never floats."""

import csv
import json
import re
import unicodedata
from math import isfinite
from pathlib import Path


def table(path):
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        sep = "\t" if "\t" in f.readline() else ","
        f.seek(0)
        reader = csv.DictReader(f, delimiter=sep, strict=True)
        titles = [h.strip() for h in reader.fieldnames or []]
        if not titles or len(set(titles)) != len(titles):
            raise ValueError("缺少表头或列名重复")
        for idx, row in enumerate(reader, 2):
            if None in row or None in row.values():
                raise ValueError(f"第 {idx} 行列数与表头不一致")
            yield idx, {k.strip(): v.strip() for k, v in row.items()}


def number(value, field, limit=300):
    try:
        n = float(value)
        if isinstance(value, bool) or not isfinite(n) or not 0 <= n <= limit:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError(f"{field} 应为 0 至 {limit} 的数值") from None
    return n


def _text(value, field, optional=False):
    if optional and value in (None, ""):
        return ""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 需填写文本")
    return value.strip()


def year(value):
    raw = unicodedata.normalize("NFKC", str(value)).strip()
    match = re.fullmatch(r"(?:20)?([0-9]{2})\s*级?", raw)
    if not match:
        raise ValueError("请填写两位或四位的入学年份")
    return "20" + match[1]


def split_code(value):
    raw = unicodedata.normalize("NFKC", _text(value, "课程代码")).upper()
    match = re.fullmatch(r"([A-Z0-9_-]+)(?:\s*\(([0-9]+)\))?", raw)
    if not match:
        raise ValueError("课程代码无效")
    return match.groups()


def _required(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        if value.lower() in ("是", "必修", "必修课", "true", "1"):
            return True
        if value.lower() in ("否", "选修", "选修课", "false", "0"):
            return False
    raise ValueError("必修列请填是或否，JSON 使用 true 或 false")


def _from_table(path):
    """Normalize flat input to the same schema as JSON. Blank courses mean quota-only."""
    data = {"targets": {}, "courses": []}
    for i, row in table(path):
        if not {"年级", "专业", "模块", "模块学分"} <= row.keys():
            raise ValueError("培养计划表头至少需要年级、专业、模块、模块学分")
        cohort = year(row["年级"])
        major = _text(row["专业"], "专业")
        if cohort != data.setdefault("cohort", cohort) or major != data.setdefault(
            "major", major
        ):
            raise ValueError(f"第 {i} 行年级或专业不一致，每份文件只放一套计划")
        group = row.get("班级关键词")
        if group and group != data.setdefault("class_filter", group):
            raise ValueError(f"第 {i} 行班级关键词不一致")
        tag = _text(row["模块"], "模块")
        if row["模块学分"]:
            value = number(row["模块学分"], "模块学分")
            if value != data["targets"].setdefault(tag, value):
                raise ValueError(f"第 {i} 行同一模块的目标学分不一致")
        elif tag not in data["targets"]:
            raise ValueError(f"第 {i} 行模块首次出现时需填写模块学分")
        fields = {
            "code": row.get("课程代码") or row.get("课程号"),
            "name": row.get("课程名称"),
            "number": row.get("课程编号"),
            "credits": row.get("学分") or row.get("课程学分"),
            "required": row.get("必修") or row.get("性质"),
            "direction": row.get("方向"),
        }
        if any(fields.values()):
            data["courses"].append({"module": tag, **fields})
    return data


def _unique(items):
    out = {}
    for key, value in items:
        if key in out:
            raise ValueError("计划 JSON 存在重复键，请检查模块和课程字段")
        out[key] = value
    return out


def read_plan(path):
    """Validate all fields before handing a replacement plan to the audit module."""
    path = Path(path)
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text("utf-8-sig"), object_pairs_hook=_unique)
    elif path.suffix.lower() in (".csv", ".tsv"):
        data = _from_table(path)
    else:
        raise ValueError("培养计划应为 UTF-8 的 CSV、TSV 或 JSON 文件")
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("targets"), dict)
        or not data["targets"]
    ):
        raise ValueError("培养计划缺少模块目标 targets")
    meta = {
        "cohort": year(data.get("cohort")),
        "major": _text(data.get("major"), "专业"),
        "class_filter": _text(data.get("class_filter"), "班级关键词", True) or None,
        "builtin": False,
    }
    targets = {}
    for key, value in data["targets"].items():
        tag = _text(key, "模块")
        if tag in targets:
            raise ValueError("培养计划中模块名称重复")
        targets[tag] = (tag, number(value, "模块学分"))
    rows = data.get("courses", [])
    if not isinstance(rows, list):
        raise TypeError("计划 courses 需为列表")
    courses = {}
    directions = {}
    required = set()
    aliases = {}
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise TypeError(f"第 {i} 门课程格式有误")
        code, embedded = split_code(row.get("code"))
        name = _text(row.get("name"), "课程名称")
        tag = _text(row.get("module"), "模块")
        if tag not in targets:
            raise ValueError(f"{code} 的模块未列入目标学分")
        serial = _text(row.get("number"), "课程编号", True) or embedded
        if serial:
            serial = unicodedata.normalize("NFKC", serial)
            if not re.fullmatch("[0-9]{6}", serial) or (
                embedded and serial != embedded
            ):
                raise ValueError(f"{code} 的六位课程编号无效或与代码括号内编号不一致")
        if (
            code in courses
            or code in aliases
            or (serial and (serial in aliases or serial in courses))
        ):
            raise ValueError(f"{code} 课程代码或课程编号重复，请核实课程归属")
        courses[code] = [name, number(row.get("credits"), "课程学分", 30), tag, serial]
        if serial:
            aliases[serial] = code
        direction = _text(row.get("direction"), "方向", True)
        if direction:
            directions[code] = direction
        if _required(row.get("required")):
            required.add(code)
    return meta, targets, courses, directions, required
