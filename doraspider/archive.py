"""Verified, opt-in access to the pinned SUFE research dataset; never ship its contents."""

import csv
import hashlib
import io
import tempfile
from contextlib import contextmanager
from http.client import HTTPException
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .core import Problem, clean, integer, timestamp
from .items import Post
from .library import info, ingest

REVISION = "8387f2fd954d8ce118552b3803d00501ffa89382"
REPO = "Franctoryer/dora-sufe-report"
FILE = "datasets/sufe_data.csv"
URL = f"https://raw.githubusercontent.com/{REPO}/{REVISION}/{FILE}"
SOURCE = f"https://github.com/{REPO}/blob/{REVISION}/{FILE}"
SIZE = 22498874
DIGEST = "2016a6f1de59d882a5ce91ac31b871134f883feaa59174eceb014c12f5b72e33"
ROWS = 124343


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


@contextmanager
def verified_csv(path=None):
    """Bound raw input, verify it before parsing, and discard author columns and raw bytes."""
    with tempfile.TemporaryFile(mode="w+b") as tmp:
        try:
            if path:
                source = path.expanduser().open("rb")
            else:
                req = Request(
                    URL,
                    headers={
                        "User-Agent": "SufeAcademicPlanner/2.0",
                        "Accept": "text/csv, text/plain",
                    },
                )
                source = build_opener(NoRedirect()).open(req, timeout=45)
            with source as stream:
                if not path and (stream.status != 200 or stream.geturl() != URL):
                    raise Problem("未得到已指定版本的上财历史数据")
                h = hashlib.sha256()
                while chunk := stream.read(262144):
                    if tmp.tell() + len(chunk) > SIZE:
                        raise Problem("历史库文件长度不符，请使用指定版本的原始 CSV")
                    h.update(chunk)
                    tmp.write(chunk)
        except (OSError, HTTPException) as exc:
            raise Problem(
                "历史 CSV 读取失败。可在能访问 GitHub 的设备下载原文件，使用 --history-file 指定本机文件。"
            ) from exc
        if tmp.tell() != SIZE or h.hexdigest() != DIGEST:
            raise Problem(
                "历史库文件校验未通过，未导入。请使用未经表格软件改写的原始 CSV。"
            )
        tmp.seek(0)
        with io.TextIOWrapper(tmp, encoding="utf-8-sig", newline="") as text:
            yield text


def rows(text):
    reader = csv.reader(text, strict=True)
    keys = next(reader, [])
    if not {"pid", "school_id", "create_time", "content", "risky"} <= set(keys):
        raise Problem("历史文件列名不符")
    pi, si, ti, bi, ri = (
        keys.index(k) for k in ("pid", "school_id", "create_time", "content", "risky")
    )
    for row in reader:
        if len(row) != len(keys) or row[si] != "16":
            raise Problem("历史库的学校或列数校验失败")
        pid = integer(row[pi])
        ts = timestamp(row[ti])
        body = clean(row[bi])
        if not body or not pid or not ts or row[ri] != "0":
            yield None
            continue
        yield Post(str(pid), body, ts)


def install(db, path=None):
    already = info(db)
    if already["学校编号"] != 16:
        raise Problem("公开历史库只适用于上财")
    if already["主帖"]:
        return {"状态": "复用本机历史库", "来源链接": SOURCE, **already}
    with verified_csv(path) as text:
        result = ingest(db, rows(text), 16, expected=ROWS)
    return {"状态": "已校验并建立历史库", "来源链接": SOURCE, **result}
