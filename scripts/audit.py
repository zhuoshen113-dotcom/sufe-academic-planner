"""Local SUFE credit audit. Never infer a missing course from a missing row."""

import csv
import json
import re
import unicodedata
from collections import Counter
from math import isfinite
from pathlib import Path

COHORT = json.loads(
    (Path(__file__).resolve().parents[1] / "references/cohort.json").read_text("utf8")
)
PLAN = COHORT["plan"]
NUMBERS = {v[3]: c for c, v in PLAN.items()}
TARGETS = {
    "general": ("通识教育", 67),
    "common": ("学科必修", 18),
    "commonOpt": ("学科选修", 9),
    "major": ("专业必修", 10),
    "majorOpt": ("专业选修", 12),
    "track": ("个性化培养", 9),
    "army": ("军训", 2),
    "sport": ("体育锻炼", 1),
    "practice": ("实践教育", 12),
    "paper": ("毕业论文", 4),
    "intern": ("毕业实习", 4),
}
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


def table(path):
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        sep = "\t" if "\t" in f.readline() else ","
        f.seek(0)
        reader = csv.DictReader(f, delimiter=sep, strict=True)
        titles = [h.strip() for h in reader.fieldnames or []]
        if not titles or len(set(titles)) != len(titles):
            raise ValueError("缺少表头或列名重复")
        for idx, row in enumerate(reader, 2):
            if None in row or None in row.values():
                raise ValueError(f"第 {idx} 行列数与表头不一致")
            yield idx, {k.strip(): v.strip() for k, v in row.items()}


def number(value, field, limit=300):
    try:
        n = float(value)
        if isinstance(value, bool) or not isfinite(n) or not 0 <= n <= limit:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError(f"{field} 应为 0 至 {limit} 的数值") from None
    return n


def identity(value):
    raw = unicodedata.normalize("NFKC", value).strip().upper()
    m = re.fullmatch(r"([A-Z0-9_-]+)(?:\s*\((\d+)\))?", raw)
    if not m:
        raise ValueError("课程代码无效")
    code, num = m.groups()
    if code in NUMBERS:
        return NUMBERS[code], code
    if num and code in PLAN and PLAN[code][3] != num:
        return f"{code}（{num}）", num
    return code, num or (PLAN[code][3] if code in PLAN else code)


def module(code, direction):
    if code not in PLAN:
        return None
    tag = PLAN[code][2]
    if tag in ("advanced", "venture"):
        return "track" if direction == tag else None
    return tag


def read_grade(row, i):
    def get(*keys):
        return next((row[k] for k in keys if row.get(k)), "")

    code, num = identity(get("课程代码", "课程号", "课程编码", "code"))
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
    if direction not in (None, "advanced", "venture"):
        raise ValueError("direction 应为 advanced 或 venture，未核实请留空或填 null")
    approved = profile.get("modules", {})
    if not isinstance(approved, dict) or set(approved) - set(TARGETS):
        raise ValueError("请核对 modules 的模块键名")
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
        else:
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
    result = {
        "明细条数": len(records),
        "已通过去重门数": len(passed) if records else None,
        "模块": rows,
        "模块差额合计": sum(gaps) if None not in gaps else None,
        "学位绩点": forecast(profile, weight, points),
        "重点课程": {
            c + " " + PLAN[c][0]: state(c) for c in sorted(failed) if c in PLAN
        },
        "已过待归类或学分异常": manual,
        "待出分或未识别": sorted(pending),
        "未见通过的挂科记录": sorted(failed),
        "艺术清单匹配学分": art if records and COHORT["art"] else None,
        "提醒": [
            "通识小计之和 65 与目标 67 不符",
            "专业必修四门合计 11 与小计 10 不符，四门逐门核",
            "另核外语、通识限选分布、艺术、方向、第二课堂、实习与论文。试排不抵扣缺口。",
        ],
    }
    if records:
        result["逐门核对"] = {
            c + " " + r[0]: state(c)
            for c, r in PLAN.items()
            if r[2] in ("general", "common", "major") or c in passed
        }
    return result, set(passed), failed - pending, pending
