"""Bounded, parameterized substring lookup for Chinese posts and replies."""

import heapq
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import lru_cache

from .core import CN, Problem, display
from .library import SOURCES, fold
from .search import classify

# Broad fragments easily match other course families and non-course conversations.
BROAD = {"统计", "概率", "微观", "宏观", "定价", "高数", "高等数学", "数分", "计算模拟"}
KINDS = {
    "experience": "疑似体验",
    "question": "提问",
    "trade": "换课或交易",
    "other": "一般提及",
}
PLACES = ("all", "post", "reply", "thread")
_WORD_EDGE_LEFT = r"(?<![a-z0-9_])"
_WORD_EDGE_RIGHT = r"(?![a-z0-9_])"


def day(value):
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise Problem("日期应写成 YYYY-MM-DD") from exc


def time_range(since=None, until=None, days=None):
    today = datetime.now(CN).date()
    end = day(until) if until else today
    if end.year < 2000 or end.year >= 9999:
        raise Problem("截止日超出可查范围")
    if days is not None:
        if since or not 1 <= days <= 36500:
            raise Problem("--days 在 1 至 36500 之间，不能和 --since 共用")
        start = end - timedelta(days=days - 1)
    else:
        start = day(since) if since else None
    if start and start > end:
        raise Problem("开始日期不能晚于结束日期")
    if (start and start.year < 2000) or end.year >= 9999:
        raise Problem("日期超出可查范围")
    lo = (
        int(datetime.combine(start, time.min, CN).timestamp())
        if start
        else int(bool(until))
    )
    hi = int(datetime.combine(end + timedelta(days=1), time.min, CN).timestamp())
    return lo, hi


def variants(word, aliases):
    word = fold(word)
    if not word:
        return ()
    items = [word]
    if word not in BROAD:
        matches = []
        for name, short in aliases.items():
            family = [fold(n) for n in [name, *short]]
            if word in family:
                matches.append(family)
        if len(matches) == 1:
            items.extend(v for v in matches[0] if v not in BROAD)
    return tuple(dict.fromkeys(items))


@lru_cache(maxsize=512)
def _pattern(word):
    left = _WORD_EDGE_LEFT if re.match(r"[a-z0-9_]", word[0]) else ""
    right = _WORD_EDGE_RIGHT if re.match(r"[a-z0-9_]", word[-1]) else ""
    return re.compile(left + re.escape(word) + right)


@dataclass(frozen=True)
class Query:
    groups: tuple
    any_term: bool = False
    exclude: tuple = ()

    def __post_init__(self):
        if (
            not self.groups
            or len(self.groups) > 12
            or any(not group for group in self.groups)
        ):
            raise Problem("请提供 1 至 12 组非空检索词")
        expanded = [w for group in self.groups for w in group]
        if (
            len(expanded) > 120
            or len(self.exclude) > 20
            or any(not word or len(word) > 128 for word in [*expanded, *self.exclude])
        ):
            raise Problem("查询过长，请减少同义词或每个词的长度")

    @classmethod
    def parse(cls, text, aliases, *, literal=False, any_term=False, exclude=()):
        if len(text) > 1024:
            raise Problem("请缩短检索词")
        terms = [text] if literal else re.split(r"[\s,，、]+", text.strip())
        groups = []
        for term in terms:
            terms_in_group = (
                [fold(term)]
                if literal
                else [
                    v for choice in term.split("|") for v in variants(choice, aliases)
                ]
            )
            groups.append(tuple(dict.fromkeys(terms_in_group)))
        return cls(
            tuple(dict.fromkeys(groups)), any_term, tuple(fold(w) for w in exclude)
        )

    def match(self, body, parent=""):
        if any(
            _pattern(w).search(body) or _pattern(w).search(parent) for w in self.exclude
        ):
            return None
        direct, related = [], []
        for group in self.groups:
            match = next((w for w in group if _pattern(w).search(body)), None)
            if match:
                direct.append(match)
            else:
                inherited = next(
                    (w for w in group if parent and _pattern(w).search(parent)), None
                )
                if inherited:
                    related.append(inherited)
                elif not self.any_term:
                    return None
        return (direct, related) if direct or related else None


def _rows(db, query, place, lo, hi):
    """SQL is a cheap broad pass. Token boundaries and exact logic are checked in Python."""
    context = place == "thread"
    clause = ["m.created>=?", "m.created<?"]
    params = [lo, hi]
    if place == "post":
        clause.append("m.part=''")
    if place == "reply":
        clause.append("m.part<>''")
    if place not in PLACES:
        raise Problem("未知检索范围")
    # For AND only the least expensive necessary group need be scanned.
    keys = (
        tuple(dict.fromkeys(w for g in query.groups for w in g))
        if query.any_term
        else min(query.groups, key=len)
    )
    also = " OR (m.part<>'' AND instr(p.norm,?)>0)" if context else ""
    clause.append(
        "(" + " OR ".join("(instr(m.norm,?)>0" + also + ")" for _ in keys) + ")"
    )
    for w in keys:
        params.extend((w, w) if context else (w,))
    sql = "SELECT m.pid,m.part,m.created,m.body,m.norm"
    sql += ",p.body,p.norm" if context else ",NULL,NULL"
    sql += " FROM messages m"
    if context:
        sql += " LEFT JOIN messages p ON m.part<>'' AND p.pid=m.pid AND p.part=''"
    yield from db.execute(sql + " WHERE " + " AND ".join(clause), params)


def kind_of(text):
    label = classify(text, [])
    if "交易" in label:
        return "trade"
    if "提问" in label:
        return "question"
    if "体验" in label:
        return "experience"
    return "other"


def clip(text, words, maximum=108):
    text = " ".join(text.split())
    if len(text) <= maximum:
        return text
    norm = fold(text)
    positions = [norm.find(fold(w)) for w in words if fold(w) in norm]
    # Preserve useful context for distant occurrences without exporting a whole post.
    if (
        len(positions) > 1
        and max(positions) - min(positions) > maximum - 25
        and maximum >= 90
    ):
        return (
            clip(text, [words[0]], maximum // 2)
            + " … "
            + clip(text, [words[-1]], maximum // 2)
        )
    start = max(
        0, min(len(text) - maximum, (min(positions) if positions else 0) - maximum // 3)
    )
    return (
        ("…" if start else "")
        + text[start : start + maximum]
        + ("…" if start + maximum < len(text) else "")
    )


@dataclass
class Hit:
    source: str
    pid: str
    part: str
    created: int
    text: str
    parent: str
    direct: list
    related: list
    kind: str

    def row(self):
        result = {
            "来源": SOURCES[self.source],
            "主帖编号": self.pid,
            "主帖时间": display(self.created) or "未注明",
            "位置": "回复" if self.part else "主帖",
            "分类": KINDS[self.kind],
            "直接命中": self.direct,
            "片段": clip(self.text, self.direct),
        }
        if self.related:
            result.update(
                主帖命中=self.related,
                主帖片段=clip(self.parent, self.related, 78),
                提示="依赖主帖语境，回复指向待核",
            )
        return result

    def order(self, sort):
        if sort == "newest":
            return (-self.created, self.pid, self.part)
        if sort == "oldest":
            return (self.created == 0, self.created, self.pid, self.part)
        return (
            -len(self.direct),
            -len(self.related),
            self.kind == "trade",
            -self.created,
            self.pid,
            self.part,
        )


def find(databases, query, *, place="all", kind="all", start=0, end=2**40):
    """A thread hit can join one reply to its own parent, never to another reply."""
    seen = set()
    for source, db in databases.items():
        for pid, part, created, body, norm, parent, parent_norm in _rows(
            db, query, place, start, end
        ):
            if (pid, part) in seen:
                continue
            matched = query.match(norm, parent_norm or "")
            if matched is None:
                continue
            label = kind_of(body)
            if kind != "all" and label != kind:
                continue
            seen.add((pid, part))
            yield Hit(source, pid, part, created, body, parent, *matched, label)


def collect(hits, *, limit=8, offset=0, sort="relevance", counts_only=False):
    if (
        sort not in ("relevance", "newest", "oldest")
        or not 1 <= limit <= 50
        or offset < 0
    ):
        raise Problem("请使用有效排序、1 至 50 的页长和非负偏移量")
    kinds = Counter()
    sources = Counter()
    threads = set()
    replies = total = 0
    best = []
    cut = offset + limit
    for h in hits:
        sources[SOURCES[h.source]] += 1
        kinds[KINDS[h.kind]] += 1
        threads.add(h.pid)
        replies += bool(h.part)
        total += 1
        if not counts_only:
            best.append(h)
            if len(best) > 2 * cut + 100:
                best.sort(key=lambda x: x.order(sort))
                del best[cut:]
    best.sort(key=lambda x: x.order(sort))
    return {
        "命中条数": total,
        "涉及主帖数": len(threads),
        "主帖命中": total - replies,
        "回复命中": replies,
        "分类分布": dict(kinds),
        "来源分布": dict(sources),
        "下一页偏移": cut if not counts_only and total > cut else None,
        "结果": [h.row() for h in best[offset:cut]],
    }


def newest(databases, start, end, *, limit=8, offset=0, kind="all"):
    """Merge dated main posts, paginating after filtering and cross-source deduplication."""

    def dated_rows(source, db):
        for pid, created, body in db.execute(
            """SELECT pid,created,body FROM messages
            WHERE part='' AND created>=? AND created<?
            ORDER BY created DESC, pid ASC""",
            (max(start, 1), end),
        ):
            yield Hit(source, pid, "", created, body, "", [], [], "")

    streams = [dated_rows(source, db) for source, db in databases.items()]
    seen = set()
    page = []
    following = None
    for hit in heapq.merge(*streams, key=lambda h: h.order("newest")):
        if hit.pid in seen:
            continue
        hit.kind = kind_of(hit.text)
        if kind != "all" and hit.kind != kind:
            continue
        seen.add(hit.pid)
        if len(seen) <= offset:
            continue
        if len(page) == limit:
            following = offset + limit
            break
        page.append(hit.row())
    return {"最新主帖": page, "下一页偏移": following}


def word_present(word, normalized):
    return bool(word and _pattern(word).search(normalized))


def coverage(databases, start, end):
    """Calendar evidence, independent of text matches. Missing days are not proof of inactivity."""
    dates = set()
    unknown = 0
    has_reply = False
    last = 0
    for db in databases.values():
        # Dates use creation of the main post, including for all attached replies.
        for day_id, n, latest in db.execute(
            """SELECT (created+28800)/86400, count(*), max(created)
                FROM messages WHERE part='' AND created<? GROUP BY 1""",
            (end,),
        ):
            if latest == 0:
                unknown += n
                continue
            last = max(last, latest)
            if latest >= start:
                dates.add(day_id)
        if db.execute(
            "SELECT 1 FROM messages WHERE part<>'' AND created>=? AND created<? LIMIT 1",
            (start, end),
        ).fetchone():
            has_reply = True
    day_end = (end - 1 + 28800) // 86400
    day_start = (start + 28800) // 86400 if start > 1 else min(dates, default=day_end)

    def fmt(i):
        return (date(1970, 1, 1) + timedelta(days=i)).isoformat()

    missing = []
    current = day_start
    for day_id in sorted(dates) + [day_end + 1]:
        if current < day_id:
            missing.append(
                {"起": fmt(current), "止": fmt(day_id - 1), "天数": day_id - current}
            )
        current = day_id + 1
    return {
        "起始日": fmt(day_start) if start > 1 or dates else None,
        "截止日": fmt(day_end),
        "截止日有主帖": day_end in dates,
        "截至该日最近主帖": display(last) or None,
        "有主帖的日期数": len(dates),
        "日期未知的主帖数": unknown,
        "本范围有回复正文": has_reply,
        "未见主帖区间数": len(missing) if start > 1 or dates else None,
        "最长未见主帖区间": max(missing, key=lambda g: g["天数"])
        if missing and (dates or start > 1)
        else None,
        "说明": "按北京时间主帖日期统计。日期有记录不能证明当天采集完整，缺少记录也不能证明当天无帖。",
    }


def availability(window, place, start):
    if not window["有主帖的日期数"] and (start or not window["日期未知的主帖数"]):
        return "所选日期范围没有可核实的主帖，无法判断是否有匹配内容。"
    if place == "reply" and not window["本范围有回复正文"]:
        return "所选资料没有回复正文，不能按评论数量推断回复内容。"
    return None
