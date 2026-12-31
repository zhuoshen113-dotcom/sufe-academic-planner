"""Local SUFE credit audit. Never infer a missing course from a missing row."""

import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

if __package__:
    from . import plans
else:
    import plans

table = plans.table
number = plans.number

COHORT = json.loads(
    (Path(__file__).resolve().parents[1] / "references/cohort.json").read_text("utf8")
)
SCALE = [
    (90, "A", 4),
    (85, "A-", 3.7),
    (82, "B+", 3.3),
    (78, "B", 3),
    (75, "B-", 2.7),
    (72, "C+", 2.3),
    (68, "C", 2),
    (64, "C-", 1.7),
    (60, "D", 1),
    (0, "F", 0),
]
LETTERS = {letter: gp for _, letter, gp in SCALE}


# Keep shared mappings stable for timetable.py, which imports these by name.
PLAN = COHORT["plan"]
NUMBERS = {}
TARGETS = {}
DIRECTIONS = {}
REQUIRED = set()
ACTIVE = {}


def clear_plan():
    """Disable curriculum assumptions for stand-alone course/teacher searches."""
    for mapping in (PLAN, NUMBERS, TARGETS, DIRECTIONS, REQUIRED, ACTIVE):
        mapping.clear()


def configure_plan(plan_path=None, cohort=None, major=None):
    """Clear any previous plan, then activate only a plan supplied by the user."""
    clear_plan()
    if plan_path is None:
        return {}
    meta, targets, rows, directions, required = plans.read_plan(plan_path)
    if (cohort is not None and plans.year(cohort) != meta["cohort"]) or (
        major is not None
        and (not isinstance(major, str) or major.strip() != meta["major"])
    ):
        raise ValueError(
            f"当前计划仅适用于 {meta['cohort']} 级{meta['major']}，请用 --plan 提供与所选年级、专业一致的培养计划"
        )
    ACTIVE.update(meta)
    PLAN.update(rows)
    TARGETS.update(targets)
    DIRECTIONS.update(directions)
    REQUIRED.update(required)
    NUMBERS.update({row[3]: c for c, row in PLAN.items() if row[3]})
    return meta


def identity(value):
    raw, num = plans.split_code(value)
    code = NUMBERS.get(raw, raw)
    expected = PLAN[code][3] if code in PLAN else None
    if num and ((expected and expected != num) or NUMBERS.get(num, code) != code):
        return f"{raw}（{num}）", num
    return code, num or expected or raw


def module(code, direction):
    if code not in PLAN or (code in DIRECTIONS and DIRECTIONS[code] != direction):
        return None
    return PLAN[code][2]


def read_grade(row, i):
    def get(*keys):
        return next((row[k] for k in keys if row.get(k)), "")

    raw = get("课程代码", "课程号", "课程编码", "code")
    serial = get("课程编号")
    if raw and serial:
        code, embedded = plans.split_code(raw)
        if embedded and embedded != serial:
            raise ValueError(f"第 {i} 行课程代码与课程编号不一致")
        raw = f"{code}（{serial}）"
    code, num = identity(raw or serial)
    credit = number(get("学分", "课程学分", "credits"), f"第 {i} 行学分", 30)
    raw = unicodedata.normalize(
        "NFKC", get("成绩", "总评成绩", "最终成绩", "分数", "总评", "score")
    ).upper()
    point = get("课程绩点", "绩点", "gpa")
    gp = number(point, f"第 {i} 行绩点", 4) if point else None
    if not any(
        k in row
        for k in (
            "成绩",
            "总评成绩",
            "最终成绩",
            "分数",
            "总评",
            "score",
            "绩点",
            "课程绩点",
            "gpa",
        )
    ):
        raise ValueError("需有成绩或课程绩点列，不可用学分绩点代替")
    status = None
    inferred = None
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", raw):
        score = number(raw, f"第 {i} 行成绩", 100)
        inferred = next(g for v, _, g in SCALE if score >= v)
        status = score >= 60
    elif raw in LETTERS or raw == "不及格":
        inferred = LETTERS.get(raw, 0)
        status = inferred > 0
    elif raw in ("P", "合格", "通过"):
        status = True
        gp = None
    elif raw in ("NP", "不合格", "未通过", "不通过"):
        status = False
        gp = None
    elif not raw and gp is not None:
        status = gp > 0
    else:
        gp = None
    counting = get("计绩", "计入绩点").upper()
    if counting in ("否", "不计", "0", "N", "NO"):
        gp = None
    elif counting not in ("", "是", "计", "1", "Y", "YES"):
        raise ValueError(f"第 {i} 行计绩须为是、否或留空")
    elif inferred is not None:
        if gp is not None and gp != inferred:
            raise ValueError(
                f"第 {i} 行成绩与绩点不一致，先核对补考记载、计绩标记和列名"
            )
        gp = inferred
    return code, num, credit, status, gp


def forecast(data, weight, points):
    result = {
        "明细计绩学分": weight,
        "明细GPA": round(points / weight, 4) if weight else None,
    }
    official = data.get("gpa")
    if official is not None:
        gp = number(official, "教务 GPA", 4)
        weight = (
            number(data["weight"], "教务计绩学分")
            if data.get("weight") is not None
            else None
        )
        result["依据"] = "教务累计值"
    else:
        if data.get("weight") is not None:
            raise ValueError("手填累计计绩学分须同时提供累计 GPA")
        gp = points / weight if weight else None
        result["依据"] = "仅导入记录估算" if gp is not None else "待核对"
    result.update(
        当前GPA=round(gp, 4) if gp is not None else None,
        使用计绩学分=weight or None,
        学位参考线=1.6,
    )
    if gp is not None:
        diff = round(gp - 1.6, 6)
        result.update(
            距参考线=diff,
            位置="高于" if diff > 0 else "低于" if diff < 0 else "临界，需核实",
        )
    if data.get("future") is not None:
        extra = number(data["future"], "未来计绩学分")
        if extra and gp is not None and weight:
            need = (1.6 * (weight + extra) - gp * weight) / extra
            result["未来计绩学分"] = extra
            result["恰达1.6所需均绩"] = (
                round(need, 4)
                if 0 <= need <= 4
                else ("零绩点仍高于参考线" if need < 0 else "即使4.0也不足")
            )
            result["假设未来均绩对应累计GPA"] = {
                str(x): round((gp * weight + x * extra) / (weight + extra), 4)
                for x in (0, 1, 2, 3, 4)
            }
        else:
            result["预测"] = "需要当前 GPA、正的累计和未来计绩学分"
    return result


def audit(grades, profile):
    direction = profile.get("direction")
    choices = sorted(set(DIRECTIONS.values()))
    if ACTIVE and direction is not None and direction not in choices:
        raise ValueError(
            "direction 不在当前计划中，未核实请填 null。"
            + ("可选方向为 " + "、".join(choices) if choices else "")
        )
    approved = profile.get("modules", {}) if ACTIVE else {}
    if not isinstance(approved, dict) or any(
        tag not in TARGETS and value is not None for tag, value in approved.items()
    ):
        raise ValueError("请核对 modules 的模块键名。导入计划时须使用计划中的模块名称")
    passed = {}
    failed = set()
    pending = set()
    matched = Counter()
    manual = []
    weight = points = 0
    records = list(table(grades)) if grades else []
    if grades and not records:
        raise ValueError("成绩表没有数据行")
    for i, row in records:
        c, num, w, status, gp = read_grade(row, i)
        if gp is not None:
            points += w * gp
            weight += w
        if status is True:
            if c in passed and passed[c][1] != w:
                raise ValueError(f"{c} 通过记录学分不一致，须核对")
            passed[c] = (num, w)
        elif status is False:
            failed.add(c)
        else:
            pending.add(c)
    failed -= passed.keys()
    art = 0
    for c, (num, w) in passed.items():
        tag = module(c, direction)
        if tag and w == PLAN[c][1]:
            matched[tag] += w
        elif ACTIVE:
            manual.append(c)
        if num in COHORT["art"]:
            art += w
    rows = {}
    for tag, (name, target) in TARGETS.items():
        value = approved.get(tag)
        done = number(value, name) if value is not None else None
        rows[name] = {
            "要求": target,
            "按代码匹配": matched.get(tag),
            "门户认可": done,
            "确认差额": max(0, target - done) if done is not None else None,
        }

    def state(code):
        if code in passed:
            return "已通过，认定待核" if code in manual else "已通过"
        if code in pending:
            return "待出分或未识别"
        if code in failed:
            return "有未通过记录，核对补考与重修"
        return "待核"

    gaps = [m["确认差额"] for m in rows.values()]
    reminders = []
    if ACTIVE:
        reminders.append(
            "仅核对导入计划中列出的模块和课程，另核特殊认定、替代课和实践环节。试排不抵扣缺口。"
        )
    else:
        reminders.append(
            "未提供培养计划，仅核对成绩和绩点。用 --plan 导入本人适用的计划后可核对模块和必修课。"
        )
    if choices and not direction:
        reminders.append("未确认培养方向，方向专属课程暂不计入。")
    result = {
        "培养计划": dict(ACTIVE) if ACTIVE else None,
        "可选方向": choices,
        "模块目标合计": sum(m["要求"] for m in rows.values()) if rows else None,
        "明细条数": len(records),
        "已通过去重门数": len(passed) if records else None,
        "模块": rows,
        "模块差额合计": sum(gaps) if gaps and None not in gaps else None,
        "学位绩点": forecast(profile, weight, points),
        "重点课程": {
            c + " " + PLAN[c][0]: state(c) for c in sorted(failed) if c in PLAN
        },
        "已过待归类或学分异常": manual,
        "待出分或未识别": sorted(pending),
        "未见通过的挂科记录": sorted(failed),
        "艺术清单匹配学分": art if records and COHORT["art"] else None,
        "提醒": reminders,
    }
    result["逐门核对"] = {
        c + " " + r[0]: state(c)
        for c, r in PLAN.items()
        if (c in REQUIRED and module(c, direction)) or c in passed
    }
    result["必修待核"] = [
        c
        for c in PLAN
        if c in REQUIRED and module(c, direction) and (c not in passed or c in manual)
    ]
    return result, set(passed), failed - pending, pending
