"""Associate course and instructor mentions conservatively, never as scores."""

from collections import Counter, defaultdict

from . import lookup
from .library import fold

CAP = 15


def _usable(name):
    return (
        name
        and len(name) <= 100
        and name not in {"待定", "未知", "暂无", "无", "教师待定"}
    )


def _collisions(data):
    by_code = defaultdict(set)
    by_token = defaultdict(set)
    for row in data.get("courses", []):
        for name in row[3]:
            by_code[row[0]].add(name)
            abbr = data["teachers"].get(name, {}).get("i")
            if abbr:
                by_token[(row[0], fold(abbr))].add(name)
    return by_code, by_token


def _sample(hit, labels):
    row = hit.row()
    row["片段"] = lookup.clip(hit.text, labels)
    return row


def _add(entry, hit, terms, flag):
    entry["证据分布"][flag] += 1
    entry["分类分布"][lookup.KINDS[hit.kind]] += 1
    # Prefer direct, non-transaction mentions and visible first-hand replies.
    priority = (
        flag != "同文全名",
        hit.kind == "trade",
        hit.kind != "experience",
        hit.kind == "question",
        -hit.created,
        hit.pid,
    )
    pool = entry["_sample"]
    if len(pool) < 3 or priority < pool[-1][0]:
        row = _sample(hit, [*hit.direct, *terms])
        row["教师匹配"] = flag
        row["教师词"] = terms
        pool.append((priority, row))
        pool.sort(key=lambda pair: pair[0])
        del pool[3:]


def _finish(item):
    item["片段"] = [row for _, row in item.pop("_sample")]
    return item


def _course(group, teachers, dbs, data, by_code, collisions):
    c = group["code"]
    title = group["title"]
    terms = tuple(dict.fromkeys([*lookup.variants(title, data["aliases"]), fold(c)]))
    query = lookup.Query((terms,))
    tracked = {}
    names = set(teachers) | by_code[c]
    name_queries = {n: lookup.Query(((fold(n),),)) for n in names if _usable(n)}
    candidates = {}
    for name, teacher in teachers.items():
        if name not in name_queries:
            continue
        token = fold(teacher.get("initials", ""))
        if not 2 <= len(token) <= 12 or not token.isascii() or not token.isalpha():
            token = ""
        if token and token in terms:
            token = ""
        candidates[name] = token
        tracked[name] = {"证据分布": Counter(), "分类分布": Counter(), "_sample": []}
        if token and len(collisions[(c, token)]) > 1:
            tracked[name]["同课缩写重名"] = sorted(collisions[(c, token)])
        if len(teacher.get("rating_pages", [])) > 1 or "同名" in teacher.get(
            "status", ""
        ):
            tracked[name]["同名提示"] = "存在同名，姓名命中也须核对学院、学期及课程"
    total = multiple = 0
    kinds = Counter()
    for hit in lookup.find(dbs, query):
        total += 1
        kinds[lookup.KINDS[hit.kind]] += 1
        text = fold(hit.text)
        named = [n for n, q in name_queries.items() if q.match(text)]
        tokens = {t for t in candidates.values() if t and lookup.word_present(t, text)}
        linked = set(named)
        for t in tokens:
            linked.update(collisions[c, t])
        if len(linked) > 1:
            multiple += 1
        for n, token in candidates.items():
            if n in named:
                _add(
                    tracked[n],
                    hit,
                    [n],
                    "多教师同文，待核" if len(linked) > 1 else "同文全名",
                )
            elif token in tokens:
                # An ambiguous initial must never be assigned to individual teachers.
                if len(collisions[c, token]) != 1:
                    continue
                _add(
                    tracked[n],
                    hit,
                    [token],
                    "多教师同文，待核" if len(linked) > 1 else "仅缩写，待核",
                )
    return (
        {"课程文字命中": total, "含多位教师或歧义": multiple, "分类分布": kinds},
        {name: _finish(entry) for name, entry in tracked.items()},
    )


def attach(groups, dbs, data):
    """One scan per course. Never attach a reply to a teacher only named in its parent."""
    by_code, collisions = _collisions(data)
    per_course = defaultdict(dict)
    assigned = []
    standalone = {}
    skipped = 0
    for matches in groups.values():
        for group in matches:
            c = group["code"]
            if c:
                if c not in per_course and len(per_course) >= CAP:
                    skipped += 1
                    continue
                per_course[c].update({t["name"]: t for t in group["teachers"]})
                assigned.append(group)
            else:
                for t in group["teachers"]:
                    name = t["name"]
                    if _usable(name) and (name in standalone or len(standalone) < CAP):
                        if name not in standalone:
                            q = lookup.Query(((fold(name),),))
                            standalone[name] = lookup.collect(
                                lookup.find(dbs, q), limit=3
                            )
                        t["校圈同名线索"] = {
                            "说明": "仅姓名命中，课程及身份未核实",
                            **standalone[name],
                        }
                    else:
                        skipped += 1
    memo = {}
    for group in assigned:
        c = group["code"]
        if c not in memo:
            memo[c] = _course(group, per_course[c], dbs, data, by_code, collisions)
        group["校圈课程线索"], people = memo[c]
        for t in group["teachers"]:
            if t["name"] in people:
                t["校圈同课线索"] = people[t["name"]]
    return skipped
