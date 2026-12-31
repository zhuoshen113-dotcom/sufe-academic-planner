"""Offline school timetable, course-aware teacher aliases, and post classification."""

import json
import re
import unicodedata
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

DATA = json.loads(Path(__file__).with_name("catalog.json").read_text(encoding="utf8"))
TEACHERS = DATA["teachers"]
ROWS = DATA["courses"]


def norm(value):
    s = unicodedata.normalize("NFKC", value).casefold()
    s = re.sub(r"(?<=[a-z])[.·\-](?=[a-z])", "", s)
    s = re.sub(r"(?<=[a-z])\.(?![a-z])", "", s)
    return re.sub(r"(?<![a-z])li\s+tao(?![a-z])", "litao", s)


def key(value):
    return re.sub(r"[\s()]+", "", norm(value))


def course_index(rows, teachers):
    """Index one term independently so a new timetable does not inherit old sections."""
    BY_ID = {row[2]: row for row in rows}
    TEACHING = defaultdict(set)
    NAMES = defaultdict(set)
    CODES = defaultdict(set)
    BY_CODE = defaultdict(list)
    NAME_COURSES = defaultdict(set)
    for name, info in teachers.items():
        NAMES[key(name)].add(name)
        if info["i"]:
            NAMES[key(info["i"])].add(name)
        if "（" in name:
            NAMES[key(name.split("（")[1].rstrip("）"))].add(name)
    for row in rows:
        code, title, _serial, teachers, *_ = row
        for term in [code, code.split("（")[0], title, *DATA["aliases"].get(title, [])]:
            CODES[key(term)].add(code)
        NAME_COURSES[title].add(code)
        BY_CODE[code].append(row)
        for n in teachers:
            TEACHING[n].add(code)
    return BY_ID, TEACHING, NAMES, CODES, BY_CODE, NAME_COURSES


DEFAULT_INDEX = course_index(ROWS, TEACHERS)
BY_ID, TEACHING, NAMES, CODES, BY_CODE, NAME_COURSES = DEFAULT_INDEX


def order(code):
    p = DATA["priority"]
    return (p.index(code) if code in p else 100, code)


def query(q, *, data=None, index=None):
    """Return code groups, each with the requested instructors and their own sections."""
    data = DATA if data is None else data
    index = DEFAULT_INDEX if index is None else index
    BY_ID, TEACHING, NAMES, CODES, BY_CODE, NAME_COURSES = index
    ROWS = data["courses"]
    TEACHERS = data["teachers"]
    s = norm(q).strip()
    names = []
    codes = None
    serials = set()
    unknown = []
    if key(s) in CODES or key(s) in NAMES:
        tokens = [s]
    else:
        s = re.sub(r"(?<=[一-鿿])(?=[a-z0-9])|(?<=[a-z0-9])(?=[一-鿿])", " ", s)
        for title in NAME_COURSES:
            if title in s and ("和" in title or "与" in title):
                s = s.replace(
                    title, " " + title.replace("和", "~").replace("与", "^") + " "
                )
        s = re.sub(r"(?<=高数)\s+(?=ii|2)", "", s)
        for prefix in (
            "中微",
            "中级微观经济学",
            "统计学",
            "高数二",
            "高数2",
            "高数ii",
            "高数",
            "中级微观",
        ):
            if s.startswith(prefix):
                s = prefix + " " + s[len(prefix) :]
                break
        tokens = re.split(
            r"\s*(?:\bvs\.?\b|对比|比较|还是|老师|教师|教授|怎么选|哪个好|怎么样|和|与|、|[,，+&/|\s])\s*",
            s,
        )
    for token in tokens:
        t = key(token.replace("~", "和").replace("^", "与"))
        if not t:
            continue
        if t in BY_ID:
            serials.add(t)
        elif t in NAMES:
            names.append(NAMES[t])
        elif t in CODES:
            codes = (codes or set()) | CODES[t]
        else:
            partial = {r[0] for r in ROWS if t in key(r[1]) or t in key(r[0])}
            if partial:
                codes = (codes or set()) | partial
            else:
                unknown.append(token)
    if unknown or (not names and not codes and not serials):
        return []
    if serials:
        exact = {BY_ID[i][0] for i in serials}
        codes = codes & exact if codes is not None else exact
    if codes is None:
        codes = set(BY_CODE)
    for group in names:
        codes = codes.intersection(set().union(*(TEACHING[n] for n in group)))
    selected = set().union(*names)
    result = []
    for code in sorted(codes, key=order):
        relevant = defaultdict(list)
        for row in BY_CODE[code]:
            if serials and row[2] not in serials:
                continue
            for n in row[3] or ["待定"]:
                if not selected or n in selected:
                    relevant[n].append(row)
        if not relevant or any(not set(relevant).intersection(g) for g in names):
            continue
        group = []
        for n, rs in relevant.items():
            t = TEACHERS.get(n, {"i": "", "pages": []})
            pages = t["pages"]
            note = next(
                (data["notes"][r[2]] for r in rs if r[2] in data["notes"]), None
            )
            page = pages[0] if len(pages) == 1 else None
            flag, comment = note or (
                "同名待核" if len(pages) > 1 else "仅姓名匹配" if page else "暂无评价",
                "",
            )
            group.append(
                {
                    "name": n,
                    "initials": t["i"],
                    "score": page[1] if page and page[2] else None,
                    "votes": page[2] if page else None,
                    "source": page[3] if page else None,
                    "status": flag,
                    "feedback": comment,
                    "sections": [
                        {
                            "id": r[2],
                            "time": r[4],
                            "attendance": r[5] + "/" + r[6],
                            "conflicts": r[8],
                            "team": r[3],
                            "enrolled": r[2] in data["enrolled"],
                        }
                        for r in rs
                    ],
                }
            )
        result.append({"code": code, "title": BY_CODE[code][0][1], "teachers": group})
    return result


# Prefer longest full names. For very short
# Latin strings only accept standalone tokens with curricular context.
def matcher(strings):
    if not strings:
        return re.compile(r"(?!)")
    return re.compile(
        "|".join(map(re.escape, sorted(strings, key=lambda v: (-len(v), v))))
    )


LATIN = re.compile(r"(?<![a-z0-9_])[a-z]{2,14}(?![a-z0-9_])")
CONTEXT = re.compile(
    r"老师|教授|教师|选课|这门课|上课|作业|考试|答疑|给分|评分|期中|期末|重修|挂科|点名|考勤|绩点|求评|讲课|讲得|讲的|捞人"
)
QUESTION = re.compile(
    r"[?？]|有谁知道|几号考|求问|求评|求推荐|蹲|哪个好|怎么选|怎么样|有没有|请问|有人上过|给分如何|吗(?:\s|$)"
)
VS = re.compile(r"\bvs\b|对比|相比|怎么选|哪个好|还是|二选一|比较推荐")
EXP = re.compile(
    r"上过|修过|我上|我选|学过|上学期|我觉得|我感觉|我这学期|本人.*(?:分|绩点)"
)
EXCLUDE = re.compile(r"求购|收课|转课|出课|换课|有偿|收一节|出一门|收一门")


# Only multi-character titles and codes in prose. Avoid matching standalone
# fragments like 统计 within 数理统计, or treating 高数 I as 高数 II.
def text_index(names, codes):
    han = matcher([n for n in names if not n.isascii() and len(n) <= 5])
    titles = matcher(
        {
            a
            for a in codes
            if len(a) >= 2 and a not in {"统计", "概率", "微观", "宏观", "定价"}
        }
    )
    return han, titles


HAN_NAMES, COURSE_RE = text_index(TEACHERS, CODES)


def use_catalog(data):
    """Use this session's course and teacher names for local post analysis."""
    global \
        DATA, \
        TEACHERS, \
        ROWS, \
        DEFAULT_INDEX, \
        BY_ID, \
        TEACHING, \
        NAMES, \
        CODES, \
        BY_CODE, \
        NAME_COURSES, \
        HAN_NAMES, \
        COURSE_RE
    DATA = data
    TEACHERS = DATA["teachers"]
    ROWS = DATA["courses"]
    DEFAULT_INDEX = course_index(ROWS, TEACHERS)
    BY_ID, TEACHING, NAMES, CODES, BY_CODE, NAME_COURSES = DEFAULT_INDEX
    HAN_NAMES, COURSE_RE = text_index(TEACHERS, CODES)
    wanted.cache_clear()


def identify(text):
    compact = norm(text)
    flat = re.sub(r"[() ]", "", compact)
    flat = re.sub(
        r"高数(?:1|一|i(?!i))|高等数学经管类i(?!i)|数理统计学|社会统计学|金融统计学|高等数学i(?!i)",
        " ",
        flat,
    )
    flat = re.sub(r"(?<!数理)(?<!社会)(?<!金融)统计(?=课|[a-z])", "统计学", flat)
    matched = list(dict.fromkeys(m.group() for m in COURSE_RE.finditer(flat)))
    codes = set().union(*(CODES[a] for a in matched))
    named = list(dict.fromkeys(HAN_NAMES.findall(compact)))
    clues = bool(codes or named or CONTEXT.search(compact))
    unresolved = []
    for tok in LATIN.findall(compact):
        candidates = NAMES.get(tok)
        if not candidates or (len(tok) <= 2 and not clues):
            continue
        if tok == "fm" and re.search(r"电台|广播|收音机|调频|喜马拉雅", compact):
            continue
        if codes:
            compatible = {n for n in candidates if TEACHING[n] & codes}
            if not compatible:
                if any(key(n) == tok for n in candidates):
                    named.extend(n for n in candidates if key(n) == tok)
                continue
            candidates = compatible
        if len(candidates) == 1:
            named.extend(candidates)
        else:
            unresolved.append(
                tok.upper() + "（" + " / ".join(sorted(candidates)) + "）"
            )
    return (
        list(dict.fromkeys(named)),
        sorted(codes, key=order),
        list(dict.fromkeys(unresolved)),
    )


def classify(text, names):
    s = norm(text)
    if EXCLUDE.search(s):
        return "求换课或交易"
    if QUESTION.search(s):
        return "对比提问" if len(names) > 1 or VS.search(s) else "提问求推荐"
    if EXP.search(s) and CONTEXT.search(s):
        return "疑似上课体验，待核"
    if len(names) > 1 or VS.search(s):
        return "对比提及，待核"
    return "一般提及"


@lru_cache(maxsize=128)
def wanted(words):
    n, c, other = set(), set(), []
    for word in words:
        k = key(word)
        if k in NAMES:
            n.update(NAMES[k])
        elif k in CODES:
            c.update(CODES[k])
        else:
            other.append((word, norm(word)))
    return n, c, other


def match_words(text, words):
    target, classes, other = wanted(tuple(words))
    s = norm(text)
    named, codes, ambiguous = identify(s)
    result = [n for n in named if n in target]
    result.extend(BY_CODE[c][0][1] for c in codes if c in classes)
    for item in ambiguous:
        if any(n in target for n in NAMES[key(item.split("（")[0])]):
            result.append("缩写待核 " + item)
    result.extend(word for word, t in other if t in s)
    return list(dict.fromkeys(result))


def analyze(post):
    out = []
    for i, text in enumerate([post.content, *post.replies]):
        names, codes, ambiguous = identify(text)
        out.append(
            {
                "source": "回复" if i else "主帖",
                "kind": classify(text, names),
                "text": text,
                "names": names,
                "codes": codes,
                "ambiguous": ambiguous,
            }
        )
    return out
