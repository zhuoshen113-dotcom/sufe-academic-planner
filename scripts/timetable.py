"""Compare classes against the active simulation, regardless of seats."""

import re
import unicodedata
from bisect import bisect_right
from itertools import combinations

from audit import ACTIVE, COHORT, TARGETS, identity, module, number, table

from doraspider import search


def parse_slots(text):
    slots = set()
    for line in unicodedata.normalize("NFKC", text).replace("星期", "周").splitlines():
        if not line.strip():
            continue
        day = re.findall(r"周([一二三四五六日天])\s*(\d+)[-–—](\d+)", line)
        weeks = re.findall(r"([单双]?)\[(\d+)(?:[-–—](\d+))?\]", line)
        if len(day) != 1 or not weeks or len(weeks) != line.count("["):
            return set()
        d, start, end = day[0]
        if not 1 <= int(start) <= int(end) <= 30:
            return set()
        for parity, a, b in weeks:
            if not 1 <= int(a) <= int(b or a) <= 53:
                return set()
            for week in range(int(a), int(b or a) + 1):
                if parity and week % 2 != int(parity == "单"):
                    continue
                for period in range(int(start), int(end) + 1):
                    slots.add((d.replace("天", "日"), period, week))
    return slots


def ids(value):
    if isinstance(value, str):
        value = re.split("[,，、\\s]+", value.strip()) if value.strip() else []
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
        raise ValueError("班号须为字符串，保留前导零")
    return value


def guess_initials(name):
    """Approximate initials for GB2312 first-level characters. Never resolve identity."""
    thresholds = (
        -20319,
        -20284,
        -19776,
        -19219,
        -18711,
        -18527,
        -18240,
        -17923,
        -17418,
        -16475,
        -16213,
        -15641,
        -15166,
        -14923,
        -14915,
        -14631,
        -14150,
        -14091,
        -13319,
        -12839,
        -12557,
        -11848,
        -11056,
    )
    surname = {
        "曾": "Z",
        "单": "S",
        "仇": "Q",
        "区": "O",
        "解": "X",
        "查": "Z",
        "乐": "Y",
        "翟": "Z",
        "尉": "Y",
    }
    result = ""
    for pos, ch in enumerate(re.split("[（(]", name, maxsplit=1)[0].strip()):
        if pos == 0 and ch in surname:
            result += surname[ch]
            continue
        raw = ch.encode("gb2312", errors="ignore")
        if len(raw) != 2:
            return ""
        point = int.from_bytes(raw, "big") - 65536
        if not thresholds[0] <= point <= -10247:
            return ""
        result += "ABCDEFGHJKLMNOPQRSTWXYZ"[bisect_right(thresholds, point) - 1]
    return result


def import_term(path, term, as_of):
    if not term or not as_of:
        raise ValueError("更新开课表需提供 --term 和 --as-of")
    teachers = {}
    groups = {}
    rows = []

    def names(value):
        return [s.strip() for s in re.split("[,，、]", value) if s.strip()]

    for i, r in table(path):
        if (
            not all(r.get(k) for k in ["班号", "课程代码", "课程名称", "学分"])
            or "时间" not in r
        ):
            raise ValueError(f"第 {i} 行缺少班号、课程代码、课程名称、学分或时间列")
        serial = r["班号"]
        if serial in groups:
            raise ValueError("班号重复，每班占一行，合并所有时段后重新读取")
        c, _ = identity(r["课程代码"])
        staff = names(r.get("教师", ""))
        initials = names(r.get("首字母", ""))
        if initials and len(staff) != len(initials):
            raise ValueError("教师和缩写数量不一致")
        for j, n in enumerate(staff):
            old = search.TEACHERS.get(n, {"i": "", "pages": []})
            teachers[n] = dict(teachers.get(n, old))
            if initials:
                teachers[n]["i"] = initials[j].upper()
                teachers[n]["guessed"] = False
            elif not teachers[n]["i"]:
                teachers[n]["i"] = guess_initials(n)
                teachers[n]["guessed"] = bool(teachers[n]["i"])
        groups[serial] = [r["课程代码"], r.get("性质", ""), r.get("教学班", "")]
        credit = number(r["学分"], "课程学分", 30)
        rows.append(
            [
                c,
                r["课程名称"],
                serial,
                staff,
                r["时间"].replace("|", "\n"),
                r.get("人数") or "?",
                r.get("容量") or "?",
                str(credit),
                [],
            ]
        )
    if not rows:
        raise ValueError("开课表没有数据")
    return dict(
        search.DATA,
        term=term,
        date=as_of,
        courses=rows,
        teachers=teachers,
        enrolled=[],
        notes={},
    ), groups


class Timetable:
    def __init__(self, opts, profile, passed, failed, pending):
        self.passed, self.failed, self.pending = passed, failed, pending
        self.direction = profile.get("direction")
        self.class_filter = (
            getattr(opts, "class_filter", None)
            or profile.get("class_filter")
            or ACTIVE.get("class_filter")
        )
        self.custom = bool(opts.offerings)
        if self.custom:
            self.data, self.groups = import_term(opts.offerings, opts.term, opts.as_of)
            self.index = search.course_index(
                self.data["courses"], self.data["teachers"]
            )
        else:
            if opts.term or opts.as_of:
                raise ValueError("不能给旧快照更改学期或日期。请同时传入 --offerings")
            self.data, self.groups, self.index = (
                search.DATA,
                COHORT["groups"],
                search.DEFAULT_INDEX,
            )
        self.rows = self.index[0]
        self.times = {i: parse_slots(r[4]) for i, r in self.rows.items()}
        self.base = ids(
            opts.base
            if opts.base is not None
            else profile.get("base", self.data["enrolled"])
        )
        self.basis = (
            "本次输入"
            if opts.base is not None or "base" in profile
            else "本地快照"
            if self.base
            else "无个人课表"
        )
        if (
            self.custom
            and opts.base is None
            and "base" in profile
            and profile.get("term") != opts.term
        ):
            raise ValueError(
                "个人课表与新开课表须为同一学期，请核实 profile.term 或显式输入 --base"
            )
        self.check(self.base)
        self.selected = self.change(ids(opts.remove), ids(opts.add))

    def code(self, i):
        c = self.rows[i][0]
        raw = self.groups[i][0]
        if "（" in c and "（" in raw:
            return identity(raw)[0]
        return c

    def check(self, seq):
        for i in seq:
            if i not in self.rows:
                raise ValueError(f"本学期开课表没有班号 {i}，请确认前导零与学期")
        if len({self.code(i) for i in seq}) != len(seq):
            raise ValueError("请为同一课程只指定一个班号")

    def change(self, remove, add):
        self.check(add)
        if not set(remove) <= set(self.base):
            raise ValueError("模拟移除的课程不在原课表")
        choices = {self.code(i): i for i in self.base if i not in remove}
        for i in add:
            if self.code(i) in self.passed and i not in self.base:
                raise ValueError(f"{i} 已有通过记录，不可再次选修")
            choices[self.code(i)] = i
        if any(
            self.code(i) == "GEPE1001" and i not in choices.values() for i in self.base
        ) or any(self.code(i) == "GEPE1001" and i not in self.base for i in add):
            raise ValueError("体育锻炼由学校指定，不能在试排中自行选退或换班")
        return list(choices.values())

    def conflicts(self, i, selected):
        return [
            x
            for x in selected
            if x != i
            and self.code(x) != self.code(i)
            and not self.times[x].isdisjoint(self.times[i])
        ]

    def describe(self, i, selected):
        c = self.code(i)
        r = self.rows[i]
        tag = module(c, self.direction)
        raw, kind, group = self.groups[i]
        num = identity(raw)[1]
        full = int(r[5]) >= int(r[6]) if r[5].isdigit() and r[6].isdigit() else None
        replace = next((x for x in selected if self.code(x) == c and x != i), None)
        art = bool(num and num in COHORT["art"]) if COHORT["art"] else None
        return {
            "班号": i,
            "课程": c,
            "名称": r[1],
            "教师": r[3],
            "学分": float(r[7]),
            "时间": r[4],
            "人数": r[5] + "/" + r[6],
            "已满": full,
            "冲突": self.conflicts(i, selected),
            "时间待核": not self.times[i],
            "同课替换": replace,
            "模块": TARGETS[tag][0] if tag else kind or "待核",
            "艺术清单": art,
            "教学班": group,
            "已通过": c in self.passed,
            "成绩待核": c in self.pending,
        }

    def summary(self, selected, details=False):
        rows = [self.describe(i, selected) for i in selected]
        total = sum(r["学分"] for r in rows)
        pairs = [
            [i, j]
            for i, j in combinations(selected, 2)
            if j in self.conflicts(i, selected)
        ]
        result = {
            "总学分": total,
            "超出常规30学分": total > 30,
            "模拟移除": [i for i in self.base if i not in selected],
            "模拟增加": [i for i in selected if i not in self.base],
            "新增满员": [
                r["班号"] for r in rows if r["已满"] and r["班号"] not in self.base
            ],
            "冲突班号": pairs,
            "时间待核": [i for i in selected if not self.times[i]],
            "已通过需核实": [r["班号"] for r in rows if r["已通过"]],
        }
        if details:
            result["班次"] = rows
        return result

    def list_candidates(self, scope, fit, open_only):
        if scope == "class" and not self.class_filter:
            raise ValueError(
                "请用 --class-filter 提供班级关键词，或导入含班级关键词的计划"
            )
        if scope == "plan" and not ACTIVE:
            raise ValueError("按培养计划筛选需要先导入 --plan")
        if scope == "arts" and not COHORT["art"]:
            raise ValueError("未提供艺术修养清单，不能判断艺术课程归属")
        rows = []
        for i in self.rows:
            c = self.code(i)
            if i in self.selected or c in self.passed or c == "GEPE1001":
                continue
            if scope == "focus" and c not in self.failed:
                continue
            if scope == "plan" and not module(c, self.direction):
                continue
            if scope == "class" and self.class_filter not in self.groups[i][2]:
                continue
            item = self.describe(i, self.selected)
            if scope == "arts" and not item["艺术清单"]:
                continue
            if open_only and item["已满"] is not False:
                continue
            if fit and (
                item["冲突"]
                or item["同课替换"]
                or item["时间待核"]
                or any(not self.times[k] for k in self.selected)
            ):
                continue
            rows.append(item)
        return sorted(
            rows,
            key=lambda x: (
                bool(x["冲突"]) or x["时间待核"],
                x["课程"] not in self.failed,
                x["班号"],
            ),
        )

    def compare(self, q):
        if re.fullmatch("[0-9]{6}", q.strip()):
            q = identity(q)[0]
        groups = search.query(q, data=self.data, index=self.index)
        for g in groups:
            for t in g["teachers"]:
                if self.data["teachers"].get(t["name"], {}).get("guessed"):
                    t["initials_note"] = "根据姓名估算，生僻字、多音字须复核"
                for s in t["sections"]:
                    d = self.describe(s["id"], self.selected)
                    s.update(
                        conflicts=d["冲突"],
                        enrolled=s["id"] in self.base,
                        simulated=s["id"] in self.selected,
                        replace=d["同课替换"],
                        full=d["已满"],
                        unknown_time=d["时间待核"],
                        passed=d["已通过"],
                        credits=d["学分"],
                        target=d["教学班"],
                    )
        return groups
