"""Read a public teacher directory without sending query terms or personal records."""

import csv
import json
import os
import re
import tempfile
import time
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser

SITE = "https://sufe.myrating.cn"
LIST = SITE + "/home/list.php"
AGENT = "SufeAcademicPlanner/1.0"
DETAIL = re.compile(r"/Detail/tsearch\.php\?tid=[0-9a-fA-F]{1,64}")
CHINA = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parents[1]
MAX_SIZE = 4_000_000
CACHE_TTL = timedelta(minutes=15)


def _key(value):
    return "".join(unicodedata.normalize("NFKC", value).casefold().split())


def _score(raw, count):
    if not raw and count in ("", "0"):
        return None, 0
    if not re.fullmatch(r"[0-5](?:\.\d+)?", raw) or not 1 <= float(raw) <= 5:
        raise ValueError("教师总评须为 1 至 5 分，无评分时留空")
    if not re.fullmatch(r"[1-9][0-9]{0,8}", count):
        raise ValueError("总评须有对应的正整数评分人数")
    return raw, int(count)


class _Directory(HTMLParser):
    """Recognize only the teacher table, requiring a matching header and closing tag."""

    def __init__(self):
        super().__init__()
        self.rows = {}
        self.cells = []
        self.cell = None
        self.teacher_table = False
        self.closed_table = False
        self.link = ""

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.cells = []
            self.link = ""
        elif tag in ("td", "th"):
            self.cell = []
        elif tag == "a" and self.cell is not None and not self.cells:
            self.link = dict(attrs).get("href") or ""

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.cells.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr":
            if self.cells == ["姓名", "学院", "评分", "评分人数"]:
                self.teacher_table = True
            elif self.teacher_table and self.cells:
                if len(self.cells) != 4 or not DETAIL.fullmatch(self.link):
                    raise ValueError("教师列表格式变化")
                name, dept, raw, count = self.cells
                if not name:
                    return
                score, votes = _score(raw, count)
                row = (name, dept, score, votes, SITE + self.link)
                if self.rows.setdefault(self.link, row) != row:
                    raise ValueError("同一教师页存在冲突数据")
        elif tag == "table" and self.teacher_table:
            self.closed_table = True
            self.teacher_table = False


def _parse(text):
    parser = _Directory()
    parser.feed(text)
    parser.close()
    if not parser.closed_table or not parser.rows or parser.teacher_table:
        raise ValueError("未取得完整的教师列表，可能需要登录或网站已改版")
    return list(parser.rows.values())


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read(url, limit):
    req = Request(url, headers={"User-Agent": AGENT})
    with build_opener(_NoRedirect()).open(req, timeout=9) as response:
        if response.status != 200 or response.geturl() != url:
            raise ValueError("站点要求跳转或拒绝访问")
        raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("响应超过大小上限")
        return raw.decode("utf-8-sig")


def _fetch():
    # No detail pages, query strings, redirects, cookies or retry loops.
    rules = _read(SITE + "/robots.txt", 256_000)
    if not re.search(r"(?im)^\s*user-agent\s*:", rules) or rules.lstrip().startswith(
        "<"
    ):
        raise ValueError("无法核验站点访问规则")
    policy = RobotFileParser()
    policy.parse(rules.splitlines())
    if not policy.can_fetch(AGENT, LIST):
        raise ValueError("站点规则不允许自动读取列表")
    # RobotFileParser only supports prefix rules. Honor wildcard restrictions as well.
    for rule in re.findall(r"(?im)^\s*disallow\s*:\s*([^#\r\n]+)", rules):
        rule = rule.strip()
        if "*" in rule or rule.endswith("$"):
            pattern = re.escape(rule.rstrip("$")).replace(r"\*", ".*")
            if re.match(
                pattern + ("$" if rule.endswith("$") else ""), "/home/list.php"
            ):
                raise ValueError("站点规则限制列表访问")
    rate = policy.request_rate(AGENT)
    delay = max(
        2,
        policy.crawl_delay(AGENT) or 0,
        rate.seconds / rate.requests if rate and rate.requests else 0,
    )
    if delay > 45:
        raise ValueError("站点要求更长的请求间隔，停止更新")
    time.sleep(delay)
    return _parse(_read(LIST, MAX_SIZE))


def _read_cache(path):
    if path.is_symlink() or path.stat().st_size > MAX_SIZE:
        raise ValueError("缓存路径或大小异常")
    doc = json.loads(path.read_text(encoding="utf8"))
    stamp = datetime.fromisoformat(doc["checked_at"])
    if stamp.tzinfo is None or stamp > datetime.now(CHINA) or not doc["rows"]:
        raise ValueError("缓存时间或内容异常")
    for name, dept, score, count, url in doc["rows"]:
        if not (
            name
            and isinstance(name, str)
            and isinstance(dept, str)
            and type(count) is int
            and (isinstance(score, str) or score is None)
            and url.startswith(SITE)
            and DETAIL.fullmatch(url[len(SITE) :])
        ):
            raise ValueError("缓存格式异常")
        _score(score or "", str(count))
    return doc["rows"], stamp


def _save_cache(path, rows, stamp):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        output = Path(tmp) / path.name
        with output.open("w", encoding="utf8") as f:
            json.dump(
                {"checked_at": stamp.isoformat(), "rows": rows}, f, ensure_ascii=False
            )
        output.chmod(0o600)
        os.replace(output, path)


def _directory(refresh, cache, meta):
    rows, stamp = [], None
    path = None
    if cache is not None:
        directory = cache.expanduser().resolve()
        if directory == ROOT or ROOT in directory.parents:
            raise ValueError("锐评缓存请放在 Skill 仓库外")
        path = directory / "sufe-teacher-ratings.json"
        if path.exists():
            try:
                rows, stamp = _read_cache(path)
            except (OSError, ValueError, TypeError, AttributeError, KeyError):
                meta["提示"].append("缓存无效，未使用。")
    if rows:
        meta["来源"] = "本地缓存"
    if refresh and stamp and datetime.now(CHINA) - stamp < CACHE_TTL:
        meta["更新状态"] = "15 分钟内已读取，复用缓存"
    elif refresh:
        try:
            updated = _fetch()
        except HTTPError as e:
            e.close()
            reason = f"HTTP {e.code}"
        except (OSError, HTTPException, UnicodeError):
            reason = "网络、证书或响应异常"
        except ValueError as e:
            reason = str(e)
        else:
            reason = None
            rows, stamp = updated, datetime.now(CHINA).replace(microsecond=0)
            meta.update(来源="上财锐评公开列表", 更新状态="联网成功")
            if path:
                try:
                    _save_cache(path, rows, stamp)
                except OSError:
                    meta["提示"].append("缓存写入失败，仅本次使用。")
        if reason:
            meta["更新状态"] = "联网失败"
            meta["提示"].append(f"{reason}。保留已有资料，勿作为实时结果。")
    if stamp:
        meta["列表查询时间"] = stamp.isoformat()
    meta["列表条目数"] = len(rows)
    found = defaultdict(list)
    for name, dept, score, votes, source in rows:
        found[_key(name)].append(
            {"department": dept, "score": score, "votes": votes, "source": source}
        )
    return found


def _local(path):
    result = defaultdict(list)
    if not path:
        return result
    with path.open(encoding="utf-8-sig", newline="") as f:
        sep = "\t" if "\t" in f.readline() else ","
        f.seek(0)
        reader = csv.DictReader(f, delimiter=sep, strict=True)
        columns = reader.fieldnames or []
        if "教师" not in columns or len(set(columns)) != len(columns):
            raise ValueError("请检查评价表的教师列及重复表头")
        for line, row in enumerate(reader, 2):
            if None in row or None in row.values():
                raise ValueError(f"评价表第 {line} 行列数异常")
            row = {k: v.strip() for k, v in row.items()}
            name = _key(row["教师"])
            code = _key(row.get("课程代码", ""))
            note = row.get("同课反馈", "")
            source = row.get("来源链接", "")
            stamp = row.get("查询日期", "")
            score, votes = _score(row.get("教师总评", ""), row.get("评分人数", ""))
            if source and not (
                source.startswith(SITE) and DETAIL.fullmatch(source[len(SITE) :])
            ):
                raise ValueError(f"评价表第 {line} 行请使用上财锐评教师详情链接或留空")
            if stamp:
                date.fromisoformat(stamp)
            if not name or (not note and not score) or (note and not code):
                raise ValueError(
                    f"评价表第 {line} 行需要教师和评分或反馈，反馈必须注明课程代码"
                )
            item = {
                "department": row.get("学院", ""),
                "score": score,
                "votes": votes,
                "source": source or None,
                "feedback": note,
                "date": stamp or None,
            }
            if item not in result[name, code]:
                result[name, code].append(item)
    if not result:
        raise ValueError("本地评价表缺少有效记录")
    return result


def enrich(
    results: dict,
    *,
    ratings: Path | None = None,
    refresh: bool = False,
    cache: Path | None = None,
) -> dict:
    """Annotate in-place. Network failures never discard an existing local result."""
    meta = {"更新状态": "未联网", "来源": "无外部列表", "列表地址": LIST, "提示": []}
    local = _local(ratings)
    meta["本地条目数"] = sum(map(len, local.values()))
    groups = [g for matched in results.values() for g in matched]
    if not groups:
        meta["提示"].append("未匹配班次，跳过教师列表读取。")
        return meta
    directory = _directory(refresh, cache, meta)
    meta["匹配姓名数"] = len(
        {
            _key(t["name"])
            for g in groups
            for t in g["teachers"]
            if _key(t["name"]) in directory
        }
    )
    for g in groups:
        for t in g["teachers"]:
            name = _key(t["name"])
            code = _key(g["code"])
            if not code:
                notes = [
                    dict(row, course_code=key.upper())
                    for (person, key), rows in local.items()
                    if name == person and key
                    for row in rows
                ]
                if notes:
                    t["local_course_records"] = notes
            records = local.get((name, code)) or local.get((name, ""), [])
            pages = directory.get(name, [])
            if not pages and not records:
                continue
            if pages:
                t["rating_pages"] = pages
            if len(records) > 1 or (len(pages) > 1 and not records):
                t.update(
                    score=None,
                    votes=None,
                    source=None,
                    status="同名或多条记录待核",
                    feedback="",
                )
                if records:
                    t["local_records"] = records
                continue
            record = records[0] if records else None
            if record:
                t["local_record"] = record
            if (
                pages
                and record
                and (len(pages) > 1 or record["source"] or record["department"])
            ):
                pages = [
                    page
                    for page in pages
                    if (
                        (record["source"] and record["source"] == page["source"])
                        or (
                            not record["source"]
                            and record["department"]
                            and record["department"] == page["department"]
                        )
                    )
                ]
            if len(t.get("rating_pages", [])) > 1 and len(pages) != 1:
                t.update(
                    score=None, votes=None, source=None, status="同名待核", feedback=""
                )
                continue
            if len(pages) == 1:
                # Never attach older text from a different teacher page.
                if (
                    t.get("feedback")
                    and t.get("source")
                    and t["source"] != pages[0]["source"]
                ):
                    t["feedback"] = ""
                t.update(
                    pages[0],
                    rating_origin=meta["来源"],
                    rating_date=meta["列表查询时间"],
                )
                if not t.get("feedback"):
                    t["status"] = (
                        "姓名及本地记录匹配"
                        if record and (record["department"] or record["source"])
                        else "仅姓名匹配"
                    )
            elif record:
                if t.get("source") and t["source"] != record["source"]:
                    t["feedback"] = ""
                t.update(
                    score=record["score"],
                    votes=record["votes"],
                    source=record["source"],
                    department=record["department"],
                    rating_origin="本地评价表",
                    rating_date=record["date"],
                )
                if not t.get("feedback"):
                    t["status"] = "本地记录"
            if record and record["feedback"]:
                t.update(feedback=record["feedback"], status="同课反馈（本地）")
            if t.get("votes") and t["votes"] <= 6:
                t["sample_warning"] = "教师总评样本不超过 6 人"
    return meta
