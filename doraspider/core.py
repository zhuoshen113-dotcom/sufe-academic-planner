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


# Keep short course codes searchable. Remove common contact forms before storage.
_LINK = re.compile(
    r"https?://[^\s，。！？、]+|[a-z0-9._%+-]{1,80}@[a-z0-9.-]{1,128}\.[a-z]{2,18}",
    re.I,
)
_CONTACT = re.compile(
    r"(?:微信号?|vx|v信|加微|qq号?|联系方式|联系我|加群|群号|wechat|wx)"
    r"\s*[:：=号]?\s*[A-Za-z0-9_-]{5,}",
    re.I,
)
_PHONE = re.compile(
    r"(?<!\d)(?:\+?86[ -]?)?1[3-9]\d(?:[ -]?\d){8}(?!\d)|(?<!\d)\d{7,}[xX]?(?!\d)"
)
_HANDLE = re.compile(r"(?<![A-Za-z0-9])@[\w.-]{2,32}")
_CONTROLS = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]"
)
_OPAQUE = re.compile(r"(?:[a-zA-Z0-9+/_-]{32,}={0,2})")
_DANGEROUS = (
    "isfee",
    "is_fee",
    "isFee",
    "private",
    "is_private",
    "isPrivate",
    "deleted",
    "isDeleted",
    "is_deleted",
    "isHidden",
    "hidden",
    "is_hidden",
    "paywall",
    "isPaid",
    "needLogin",
    "isEncrypted",
    "encrypted",
    "risky",
    "受限",
    "已删除",
    "已隐藏",
    "付费",
    "私密",
    "仅本人可见",
    "是否删除",
    "是否私密",
    "是否付费",
    "need_login",
    "needVerify",
    "needCaptcha",
    "requireLogin",
    "require_login",
    "isPay",
    "is_pay",
    "is_delete",
    "isDelete",
)


def clean(value):
    if not isinstance(value, str):
        return ""
    # Normalize full-width contact digits, without changing course titles or punctuation.
    value = _CONTROLS.sub("", value).strip()
    if not value or _OPAQUE.fullmatch(value):
        return ""
    value = value.translate(_WIDTH)
    if "@" in value or "://" in value:
        value = _LINK.sub("[链接或邮箱]", value)
    value = _CONTACT.sub("[联系方式]", value)
    value = _PHONE.sub("[号码]", value)
    value = _HANDLE.sub("[提及]", value)
    return _OPAQUE.sub("[长标识]", value).strip()


_WIDTH = str.maketrans("０１２３４５６７８９＠", "0123456789@")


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


def failed_response(doc):
    """A failed envelope can still include a previously cached list."""
    message = " ".join(
        str(doc.get(k, "")) for k in ("msg", "message", "error", "errmsg")
    )
    return (
        any(
            str(doc.get(key, "")).strip().casefold()
            in {"0", "false", "no", "failed", "error"}
            for key in ("success", "ok")
        )
        or any(
            re.fullmatch(
                r"(?:-\d+|[345]\d\d|[45]\d{3,})", str(doc.get(key, "")).strip()
            )
            for key in ("code", "status", "statusCode", "status_code")
        )
        or str(doc.get("errcode", "")).strip() not in ("", "0")
        or bool(
            re.search(
                r"登录|验证码|无权限|限制访问|频繁|限流|未授权|captcha|unauthorized|forbidden|too many requests|sign in|log[ -]?in required|access denied",
                message,
                re.IGNORECASE,
            )
        )
    )


def decode(body):
    try:
        doc = json.loads(body.decode("utf-8-sig"))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise Problem("响应不是可用的 JSON，可能是登录页、验证页或格式变化。") from exc
    if not isinstance(doc, dict):
        raise Problem("返回内容不是 JSON 对象。")
    if failed_response(doc):
        raise Problem("平台要求登录、验证、限流或返回错误，已停止。")
    if not in_scope(doc):
        raise Problem("响应标记非上财或受限，已停止。")
    if not isinstance(doc.get("data"), dict):
        raise Problem("返回内容没有可直接读取的 data 对象，已停止。")
    if failed_response(doc["data"]):
        raise Problem("数据中出现验证提示或错误状态，已停止。")
    return doc["data"]


def public_row(row):
    """Reject restricted records including unknown nonzero visibility flags."""
    if not isinstance(row, dict):
        return False
    if any(
        str(row.get(k, "")).strip().lower()
        not in {"0", "0.0", "false", "no", "none", "", "否"}
        for k in _DANGEROUS
    ):
        return False
    return str(row.get("visibility", "")).strip().lower() in {
        "",
        "public",
        "公开",
        "all",
    }


def in_scope(row, school=16):
    if not public_row(row):
        return False
    # A source already scoped by its list URL may omit the school on individual rows.
    for key in ("school", "学校", "学校编号"):
        if key not in row or row[key] in (None, ""):
            continue
        marker = str(row[key]).strip().casefold()
        if school == 16 and marker in {"sufe", "上财", "上海财经大学", "上财校圈"}:
            continue
        if integer(marker) != school:
            return False
    return all(
        integer(row[k]) == school
        for k in ("school_id", "schoolId", "scId", "sc_id")
        if k in row and row[k] is not None
    )


def reply_texts(*objects, school=16, pid=None):
    texts = []
    for obj in objects:
        for key in ("comments", "commentList", "comment_list", "replies", "replyList"):
            rows = obj.get(key)
            if isinstance(rows, dict):
                rows = rows.get("list")
            if not isinstance(rows, list):
                continue
            for r in rows:
                if not isinstance(r, dict) or not in_scope(r, school):
                    continue
                if pid is not None and any(
                    integer(r[k]) != integer(pid)
                    for k in ("post_id", "postId", "pId")
                    if k in r
                ):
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
    content = clean(row.get("content") or row.get("name"))
    if not pid or not ts or not content or not in_scope(row):
        return None
    return Post(
        str(pid),
        content,
        ts,
        comment_sum=integer(row.get("commentsum", row.get("comment_sum"))),
        zan_sum=integer(row.get("zansum", row.get("zan_sum"))),
        replies=reply_texts(row, data or {}, pid=pid),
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
        site_keyword="",
    ):
        self.previous = previous
        if (
            not isinstance(site_keyword, str)
            or len(site_keyword) > 64
            or any(ord(c) < 32 for c in site_keyword)
        ):
            raise Problem("站内关键词应为 64 字以内的单行文本。")
        self.site_keyword = site_keyword.strip()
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
                    "keyword": self.site_keyword,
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
        if not in_scope(data):
            raise Problem("输入标记非上财或受限，已停止。")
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
            if not in_scope(data):
                raise Problem("响应标记非上财或受限，已停止。")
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
                        if not in_scope(detail):
                            self.skipped += 1
                            continue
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
