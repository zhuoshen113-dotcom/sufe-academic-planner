"""Bounded classroom search. No registration calls."""

from itertools import combinations


def alternatives(timetable, courses, vacant, cap):
    t = timetable
    codes = list(dict.fromkeys(c.strip().upper() for c in courses))
    if not codes or len(codes) > 10:
        raise ValueError("请提供 1 至 10 个不同课程代码")
    if any(not t.times[i] for i in t.selected):
        return {"方案": [], "提示": "基准课表有未确定时段，暂不能自动组合。"}
    if any(j in t.conflicts(i, t.selected) for i, j in combinations(t.selected, 2)):
        return {"方案": [], "提示": "基准课表已有冲突，请先调整。"}
    seen = {t.code(i) for i in t.selected}
    reasons = {}
    options = {}
    for c in codes:
        if c in seen:
            reasons[c] = "已在试排中"
            continue
        if c in t.passed or c in t.pending or c == "GEPE1001":
            reasons[c] = "已过、待出分或学校指定，未自动加入"
            continue
        available = []
        for i in t.rows:
            if t.code(i) != c or not t.times[i] or t.conflicts(i, t.selected):
                continue
            d = t.describe(i, t.selected)
            if vacant and d["已满"] is not False:
                continue
            available.append(i)
        if not available:
            reasons[c] = "未找到符合时段与筛选条件的同代码班次"
        else:
            options[c] = available

    def cost(ids):
        # Most requested courses first. Prefer avoiding closed / uncertain seats.
        seats = [t.describe(i, t.selected)["已满"] for i in ids]
        return (-len(ids), seats.count(True), seats.count(None), tuple(ids))

    def credits(ids):
        return sum(float(t.rows[k][7]) for k in ids)

    beam = [()]
    budget = cap - credits(t.selected)
    for code, items in sorted(options.items(), key=lambda pair: len(pair[1])):
        if all(float(t.rows[i][7]) > budget for i in items):
            reasons[code] = "剩余可用学分不足"
            continue
        expanded = beam.copy()
        for partial in beam:
            for i in items:
                if credits(partial) + float(t.rows[i][7]) <= budget and not t.conflicts(
                    i, partial
                ):
                    expanded.append((*partial, i))
        beam = sorted(expanded, key=cost)[:128]
    variants = []
    for seq in beam:
        if not seq:
            continue
        chosen = [*t.selected, *seq]
        result = t.summary(chosen)
        result["本轮加入"] = [t.describe(i, chosen) for i in seq]
        result["仍未排入"] = [c for c in codes if c not in {t.code(i) for i in chosen}]
        variants.append(result)
        if len(variants) == 3:
            break
    return {
        "目标代码": codes,
        "已选或暂不加入": reasons,
        "学分上限": cap,
        "方案": variants,
        "提示": "保留当前试排，优先覆盖课程、减少满员班。最多返回三套候选，未验证考试、先修及选课资格，未提交。",
    }


def checklist(t, observed=None):
    result = t.summary(t.selected)
    warnings = []
    if result["超出常规30学分"]:
        warnings.append("超过常规学分上限")
    if result["冲突班号"]:
        warnings.append("上课时间冲突，核对是否获准重修免修不免试")
    if result["时间待核"]:
        warnings.append("时段待核")
    if result["新增满员"]:
        warnings.append("有待释放名额的班次")
    if result["模拟移除"]:
        warnings.append("退课可能无法选回，先核对替补及专业学分")
    if result["已通过需核实"]:
        warnings.append("已有通过记录")
    if any(t.code(i) in t.pending for i in result["模拟增加"]):
        warnings.append("拟加课程存在未出分记录")
    if any(t.describe(i, t.selected)["已满"] is None for i in result["模拟增加"]):
        warnings.append("部分课程容量未知")
    if not t.base:
        warnings.append("个人基准课表未核实")

    def item(i):
        row = t.describe(i, t.selected)
        return {
            k: row[k] for k in ("班号", "课程", "名称", "教师", "学分", "时间", "人数")
        }

    answer = {
        "状态": "本地模拟，未提交",
        "学期": t.data["term"],
        "拟加": [item(i) for i in result["模拟增加"]],
        "拟退": [item(i) for i in result["模拟移除"]],
        "核对项": warnings,
        "操作前": "在门户重新核对学期、班号、资格、考试安排、余量与替补风险。只对本人确认的变更逐项操作。",
    }
    if observed is not None:
        wanted = set(t.selected)
        actual = set(observed)
        answer["新课表复核"] = {
            "与目标一致": actual == wanted,
            "目标中有但未查到": sorted(wanted - actual),
            "课表中额外出现": sorted(actual - wanted),
            "说明": "仅比较所提供的两组班号，不能证明操作经过或实时状态。",
        }
    return answer
