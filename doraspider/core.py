"""SUFE latest list and optional visible details. See README for upstream sources."""

import json
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from .items import Post
from .search import match_words

HOST = "https://cdn.dolacc.com"
LIST = HOST + "/index.php/api/Wxpostv2/getPostsCdnpw"
DETAIL = HOST + "/index.php/api/wxPostv2/visitPostCdnPw"
CN = timezone(timedelta(hours=8))
DEFAULT_TERMS = "选课,求评,求锐评,给分,重修,老师,教授,考核,作业"


class Problem(Exception):
    """A failure safe to print without exposing response bodies."""


def terms(text):
    return tuple(
        dict.fromkeys(s.strip() for s in re.split(r"[,，\n]", text) if s.strip())
    )


def hits(post, words):
    return list(
        dict.fromkeys(
            term
            for text in [post.content, *post.replies]
            for term in match_words(text, words)
        )
    )


def clean(value):
    if not isinstance(value, str):
        return ""
    value = re.sub(
        r"https?://[^\s]+|[\w.+-]+@[\w.-]+\.[\w-]+",
        "[链接或邮箱]",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(
        r"(?i)(?:微信号?|vx|v信|加微|qq号?)\s*[:：=]?\s*[A-Za-z0-9_-]{5,}",
        "[联系方式]",
        value,
    )
    value = re.sub(
        r"(?<!\d)1[3-9]\d(?:[ -]?\d){8}(?!\d)|(?<!\d)\d{7,}(?!\d)", "[号码]", value
    )
    return value.replace("\x00", "").strip()


def integer(v):
    if isinstance(v, bool) or not isinstance(v, (str, int, float)):
        return None
    s = str(v).strip()
    if re.fullmatch(r"\d{1,19}(?:\.0+)?", s):
        return int(s.split(".")[0])
    return None


def timestamp(v):
    n = integer(v)
    if n is not None:
        return n // 1000 if n > 10**11 else n
    if isinstance(v, str):
        try:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))  # noqa: FURB162 (Python 3.10)
            return int((dt if dt.tzinfo else dt.replace(tzinfo=CN)).timestamp())
        except (ValueError, OverflowError, OSError):
            pass
    return None


def display(ts):
    return datetime.fromtimestamp(ts, CN).strftime("%Y-%m-%d %H:%M:%S") if ts else ""


def decode(body):
    try:
        doc = json.loads(body.decode("utf-8-sig"))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise Problem("响应不是可用的 JSON，可能是登录页、验证页或格式变化。") from exc
    if not isinstance(doc, dict):
        raise Problem("返回内容不是 JSON 对象。")
    message = " ".join(
        str(doc.get(k, "")) for k in ("msg", "message", "error", "errmsg")
    )
    if (
        doc.get("success") is False
        or str(doc.get("code", "")) in {"401", "403", "429", "-1"}
        or re.search(
            r"登录|验证码|无权限|限制访问|频繁|captcha|unauthorized|forbidden|too many requests|sign in",
            message,
            re.IGNORECASE,
        )
    ):
        raise Problem("平台要求登录、验证、限流或返回错误，已停止。")
    if not isinstance(doc.get("data"), dict):
        raise Problem("返回内容没有可直接读取的 data 对象，已停止。")
    return doc["data"]


def in_scope(row):
    school = row.get("school_id", row.get("schoolId", row.get("scId")))
    # The SUFE list is explicitly scoped by scId. Some versions omit school_id.
    return (school is None or integer(school) == 16) and not any(
        str(row.get(k, 0)).lower() in {"true", "1"}
        for k in ("isfee", "is_private", "deleted", "isDeleted", "isHidden")
    )


def reply_texts(*objects):
    texts = []
    for obj in objects:
        for key in ("comments", "commentList", "comment_list", "replies", "replyList"):
            rows = obj.get(key)
            if isinstance(rows, dict):
                rows = rows.get("list")
            if not isinstance(rows, list):
                continue
            for r in rows:
                if not isinstance(r, dict) or not in_scope(r):
                    continue
                # Never interpret a display name or an author object as review text.
                text = clean(r.get("content") or r.get("text") or r.get("comment"))
                if text:
                    texts.append(text)
    return list(dict.fromkeys(texts))


def parse_post(row, data=None):
    """Keep the original id/name/createtime/commentsum mapping, omit user fields."""
    pid = integer(row.get("id"))
    ts = timestamp(row.get("createtime", row.get("create_time")))
    content = clean(row.get("name") or row.get("content"))
    if not pid or not ts or not content or not in_scope(row):
        return None
    return Post(
        str(pid),
        content,
        ts,
        comment_sum=integer(row.get("commentsum", row.get("comment_sum"))),
        zan_sum=integer(row.get("zansum", row.get("zan_sum"))),
        replies=reply_texts(row, data or {}),
    )


class Scan:
    """One bounded scan, beginning at latest on every run. No ID enumeration."""

    def __init__(
        self,
        previous,
        pages=5,
        days=30,
        details=0,
        keywords=DEFAULT_TERMS,
        now=None,
        full=False,
    ):
        self.previous = previous
        self.pages, self.days, self.details = int(pages), int(days), int(details)
        if not (
            1 <= self.pages <= 30 and 1 <= self.days <= 365 and 0 <= self.details <= 20
        ):
            raise Problem("页数范围 1–30，天数范围 1–365，详情数量范围 0–20。")
        self.now = int(now if now is not None else time.time())
        self.cutoff = self.now - 86400 * self.days
        self.words = terms(keywords)
        self.full = full
        self.items = {}
        self.page_count = self.skipped = self.detail_count = self.latest = 0
        self.reason = "达到页数上限，可能还有更早的帖子"
        self.has_rows = False

    def page_url(self, cursor):
        return (
            LIST
            + "?"
            + urlencode(
                {
                    "toId": 0,
                    "scId": 16,
                    "pageSize": 10,
                    "lastindex": cursor,
                    "keyword": "",
                    "freshKey": 0,
                }
            )
        )

    def accept(self, post):
        if post is None or not 946684800 <= post.create_time <= self.now + 600:
            self.skipped += 1
            return False
        self.latest = max(self.latest, post.create_time)
        if post.create_time >= self.cutoff:
            self.items[post.pid] = post
        return True

    def import_data(self, data):
        if "postDtl" in data and isinstance(data["postDtl"], dict):
            rows = [data["postDtl"]]
        elif isinstance(data.get("posts"), list):
            rows = data["posts"]
        else:
            raise Problem("本地文件缺少 data.posts 或 data.postDtl。")
        self.page_count += 1
        for row in rows:
            self.has_rows = True
            if not isinstance(row, dict) or not in_scope(row):
                self.skipped += 1
                continue
            self.accept(parse_post(row, data if "postDtl" in data else None))

    def walk(self):
        cursor, cursors = -1, set()
        for _ in range(self.pages):
            cursors.add(cursor)
            data = yield self.page_url(cursor)
            rows = data.get("posts")
            self.page_count += 1
            if not isinstance(rows, list):
                raise Problem("没有找到 data.posts 列表，无法确认接口兼容性。")
            if not rows:
                self.reason = "服务器返回空列表"
                break
            self.has_rows = True
            ordinary = []
            for row in rows:
                if not isinstance(row, dict) or not in_scope(row):
                    self.skipped += 1
                    continue
                pid = integer(row.get("id"))
                if not pid or str(pid) in self.items:
                    self.skipped += 1
                    continue
                post = parse_post(row)
                need = post is None or (
                    post.create_time >= self.cutoff
                    and hits(post, self.words)
                    and post.comment_sum != 0
                )
                if need and self.detail_count < self.details:
                    self.detail_count += 1
                    detail = yield DETAIL + "?" + urlencode({"pId": pid, "nocache": -1})
                    if detail is not None:  # 404/410 on an individual item
                        item = detail.get("postDtl")
                        if not isinstance(item, dict) or integer(item.get("id")) != pid:
                            raise Problem("详情返回的帖子与列表不一致，已停止。")
                        if not in_scope(item):
                            self.skipped += 1
                            continue
                        post = parse_post({**row, **item}, detail)
                if self.accept(post) and str(row.get("top", 0)).lower() not in {
                    "true",
                    "1",
                }:
                    ordinary.append(post)
            if ordinary and all(p.create_time < self.cutoff for p in ordinary):
                self.reason = "整页非置顶帖已超出时间范围"
                break
            if (
                not self.full
                and ordinary
                and all(p.pid in self.previous for p in ordinary)
            ):
                self.reason = "整页非置顶帖已收录"
                break
            cursor = integer(rows[-1].get("id")) if isinstance(rows[-1], dict) else None
            if not cursor or cursor in cursors:
                self.reason = "翻页游标缺失或重复，提前停止"
                break
        self.validate()

    def validate(self):
        if self.has_rows and not self.latest:
            raise Problem(
                "列表非空但没有可识别的上财主帖，请核对数据结构或用 --details 3 测试详情。"
            )
