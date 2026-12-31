"""Read explicitly selected, authorized public exports. No user/profile fields are retained."""

import csv
import hashlib
import io
import json
import time
import unicodedata

from . import archive
from .core import (
    Problem,
    clean,
    failed_response,
    integer,
    public_row,
    reply_texts,
    timestamp,
)
from .items import Post

MAX_INPUT = 64 * 1024 * 1024
MAX_JSON = 24 * 1024 * 1024
MAX_RECORDS = 300000
SUFE = {"上财", "上海财经大学", "sufe", "上财校圈"}
FIELDS = {
    "pid": ("pid", "id", "post_id", "postId", "主帖编号", "帖子编号"),
    "text": ("content", "body", "主帖正文", "主帖摘要", "帖子内容", "正文", "主帖"),
    "date": (
        "create_time",
        "createtime",
        "createTime",
        "date",
        "日期",
        "主帖时间",
        "发布时间",
        "发布时间（北京时间）",
        "主帖发布时间（北京时间）",
        "主帖时间（北京时间）",
    ),
    "reply": ("回复摘要", "回复片段", "回复正文", "回复", "reply", "comment"),
    "school": ("school_id", "schoolId", "scId", "sc_id", "学校编号", "学校", "school"),
}


def school_number(value):
    text = unicodedata.normalize("NFKC", str(value)).strip().casefold()
    if text in SUFE:
        return 16
    num = integer(text)
    if not num or num > 9999999:
        raise ValueError("学校请填上财、上海财经大学、SUFE 或已核实的学校数字编号")
    return num


def school_of(row):
    found = set()
    for key in FIELDS["school"]:
        if key in row and row[key] not in (None, ""):
            try:
                found.add(school_number(row[key]))
            except ValueError:
                return -1
    return next(iter(found)) if len(found) == 1 else -1 if found else None


def _value(row, key):
    for name in FIELDS[key]:
        if row.get(name) not in (None, ""):
            return row[name]
    return ""


def _post(row, school, assume, parent=None, api=False):
    if not public_row(row):
        return None
    if row.get("source") == "demo" or row.get("demo") is True:
        raise Problem("请用 --demo 隔离演示数据，不能导入真实资料库")
    check = school_of(row)
    if check is None and not assume:
        raise Problem(
            "记录没有学校信息。核对整份材料仅来自所选学校后再加 --confirm-school。"
        )
    if check not in (None, school):
        return None
    raw = _value(row, "text")
    if not raw and api:
        raw = row.get("name")
    text = clean(raw)
    if not text or len(text) > 65536:
        return None
    rawdate = _value(row, "date")
    created = timestamp(rawdate) if rawdate != "" else 0
    if rawdate != "" and (not created or not 946684800 <= created <= time.time()):
        return None
    key = _value(row, "pid")
    if key != "":
        pid = integer(key)
        if not pid:
            return None
        pid = str(pid)
    else:
        pid = (
            "note-"
            + hashlib.sha256(f"{school}/{created}/{text}".encode()).hexdigest()[:18]
        )
    replies = reply_texts(row, parent or {}, school=school, pid=pid)
    # A confirmed local export can also use strings instead of reply objects.
    raw_replies = row.get("replies", [])
    if isinstance(raw_replies, list):
        replies.extend(clean(v) for v in raw_replies if isinstance(v, str))
    answer = clean(_value(row, "reply"))
    if answer:
        replies.append(answer)
    return Post(
        pid,
        text,
        created,
        school,
        replies=list(dict.fromkeys(x for x in replies if 0 < len(x) <= 65536)),
    )


def _json_rows(doc, school, confirmed):
    if isinstance(doc, list):
        for r in doc:
            yield _post(r, school, confirmed)
        return
    if not isinstance(doc, dict) or not public_row(doc):
        yield None
        return
    if doc.get("source") == "demo" or doc.get("demo") is True:
        raise Problem("请用 --demo 隔离演示数据，不能导入真实资料库")
    if failed_response(doc):
        raise Problem("输入为受限或失败的响应，未导入")
    if school_of(doc) not in (None, school):
        yield None
        return
    if "records" in doc:
        if (
            doc.get("schema") != 1
            or doc.get("source") not in ("online", "import")
            or not isinstance(doc["records"], dict)
        ):
            raise Problem("无法确认 state.json 的来源或版本")
        for r in doc["records"].values():
            yield _post(r, school, confirmed)
        return
    data = doc.get("data", doc)
    if isinstance(data, list):
        if school_of(doc) not in (None, school):
            yield None
            return
        for r in data:
            yield _post(r, school, confirmed or school_of(doc) == school)
        return
    if not isinstance(data, dict):
        raise Problem("校圈 JSON 应包含 data.posts、data.postDtl 或主帖列表")
    if failed_response(data):
        raise Problem("输入为受限或失败的响应，未导入")
    if not public_row(data) or any(
        school_of(obj) not in (None, school) for obj in (doc, data)
    ):
        yield None
        return
    checked = confirmed or school_of(doc) == school or school_of(data) == school
    if isinstance(data.get("postDtl"), dict):
        yield _post(data["postDtl"], school, checked, data, api=True)
    elif isinstance(data.get("posts"), list):
        for r in data["posts"]:
            yield _post(r, school, checked, api=True)
    elif _value(data, "text"):
        yield _post(data, school, checked)
    else:
        raise Problem("未识别校圈 JSON，请使用 data.posts、data.postDtl 或正文列表")


def _decode(raw):
    options = (
        ("utf-16",)
        if raw.startswith((b"\xff\xfe", b"\xfe\xff"))
        else ("utf-8-sig", "gb18030")
    )
    for encoding in options:
        try:
            return raw.decode(encoding)
        except UnicodeError:
            pass
    raise Problem("校圈文件编码异常，请另存为 UTF-8 CSV 或 JSON")


def _table(text, school, confirmed):
    header = text.split("\n", 1)[0]
    reader = csv.DictReader(
        io.StringIO(text, newline=""),
        delimiter="\t" if "\t" in header else ",",
        strict=True,
    )
    names = [x.strip() for x in reader.fieldnames or []]
    if len(set(names)) != len(names) or not set(names).intersection(FIELDS["text"]):
        raise Problem("导入表须有唯一表头和主帖正文列，请使用校圈模板")
    reader.fieldnames = names
    for line, row in enumerate(reader, 2):
        if None in row or None in row.values():
            raise Problem(f"校圈表第 {line} 行列数不一致")
        yield _post(row, school, confirmed)


def _items(path, raw, school, confirmed):
    text = _decode(raw)
    if path.suffix.lower() in (".csv", ".tsv"):
        yield from _table(text, school, confirmed)
    elif path.suffix.lower() in (".jsonl", ".ndjson"):
        for line in text.splitlines():
            if line.strip():
                yield from _json_rows(json.loads(line), school, confirmed)
    else:
        yield from _json_rows(json.loads(text), school, confirmed)


def read_posts(paths, school=16, confirmed=False):
    """Each argument is a named export or a folder created by the existing sync command."""
    left = MAX_INPUT
    total = 0
    for path in paths:
        path = path.expanduser()
        if path.is_dir():
            path = path / "state.json"
        if (
            path.is_symlink()
            or not path.is_file()
            or path.suffix.lower() not in {".csv", ".tsv", ".json", ".jsonl", ".ndjson"}
        ):
            raise Problem("请指定 CSV、TSV、JSON、JSONL 文件或含 state.json 的同步目录")
        if path.stat().st_size > left or (
            path.suffix.lower() == ".json" and path.stat().st_size > MAX_JSON
        ):
            raise Problem(
                "输入总量不得超过 64 MiB，单个 JSON 不超过 24 MiB，请分批导入"
            )
        with path.open("rb") as f:
            raw = f.read(left + 1)
        left -= len(raw)
        if left < 0:
            raise Problem("文件过大，请分批导入")
        if (
            len(raw) == archive.SIZE
            and hashlib.sha256(raw).hexdigest() == archive.DIGEST
        ):
            raise Problem(
                "这是已知的上财历史库，请改用 --history-file 导入，以免误标为近期记录"
            )
        try:
            for post in _items(path, raw, school, confirmed):
                total += 1
                if total > MAX_RECORDS:
                    raise Problem("单批记录过多，请拆分输入")
                yield post
        except (csv.Error, ValueError, RecursionError, OverflowError) as exc:
            raise Problem(
                "无法完整解析校圈文件。请核对表头、分隔符或 JSON 结构，未更新本批数据。"
            ) from exc
