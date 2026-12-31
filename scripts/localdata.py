"""Select local exports for one person and one term. Never search outside the named folder."""

import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path

if __package__:
    from .audit import identity, plans
    from .exports import normalize
else:
    from audit import identity, plans
    from exports import normalize

ROOT = Path(__file__).resolve().parents[1]
TYPES = {".csv", ".tsv", ".xlsx", ".xls", ".html", ".htm", ".txt"}
FILES = {
    "grades": (("grades", "成绩单", "成绩明细", "我的成绩"), TYPES),
    "offerings": (("offerings", "全校任务", "全校开课表", "全校开课课表"), TYPES),
    "enrolled": (("enrolled", "已选课程", "我的课表", "个人课表"), TYPES | {".json"}),
    "plan": (("plan", "培养计划"), {".csv", ".tsv", ".json"}),
    "ratings": (("ratings", "教师评价"), {".csv", ".tsv"}),
    "notes": (("notes", "校圈摘记"), {".csv", ".tsv"}),
    "snapshot": (("snapshot", "sufe-academic-planner"), {".zip"}),
    "profile": (("profile", "个人配置"), {".json"}),
    "arts": (("arts", "艺术修养清单"), {".csv", ".tsv"}),
}


def private_dir(path):
    path = path.expanduser().resolve()
    if (
        ROOT == path
        or ROOT in path.parents
        or any(
            mark.is_file() or (mark / "HEAD").exists() or (mark / "objects").exists()
            for mark in (part / ".git" for part in (path, *path.parents))
        )
    ):
        raise ValueError("个人目录应在 Skill 和 Git 仓库之外，请使用单独的私人目录")
    return path


def create(path):
    path = private_dir(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    file = path / "profile.json"
    if file.is_symlink():
        raise ValueError("拒绝链接到其他位置的配置文件")
    if not file.exists():
        with file.open("x", encoding="utf8") as f:
            json.dump(
                dict(
                    cohort=None,
                    major=None,
                    term=None,
                    direction=None,
                    gpa=None,
                    weight=None,
                    future=None,
                    modules={},
                ),
                f,
                ensure_ascii=False,
                indent=2,
            )
    return {
        "个人目录": str(path),
        "配置": "profile.json，保留已有内容",
        "用法": "每人每学期单独目录。放入成绩单、全校任务、已选课程等导出表后用 --workspace 读取。",
    }


def discover(opts):
    if not opts.workspace:
        return
    folder = private_dir(opts.workspace)
    if not folder.is_dir():
        raise ValueError("个人目录不存在，请先用 init --workspace 建立目录")
    opts.workspace = folder
    mode = getattr(opts, "only", "full")
    posts_requested = getattr(opts, "wechat", False) or getattr(
        opts, "refresh_posts", False
    )
    inventory = [f for f in folder.iterdir() if not f.is_symlink() and f.is_file()]
    for name, (stems, endings) in FILES.items():
        if mode == "audit" and name not in ("profile", "grades", "plan", "arts"):
            continue
        if (
            mode == "teachers"
            and opts.teacher
            and not opts.query
            and name not in ("ratings", "notes")
        ):
            continue
        if mode == "teachers" and name in ("grades", "enrolled", "arts"):
            continue
        if name == "notes" and not posts_requested:
            continue
        if getattr(opts, name, None) or (name == "enrolled" and opts.base is not None):
            continue
        found = []
        for file in inventory:
            after = getattr(opts, "after", None)
            if name == "enrolled" and after and file.samefile(after):
                continue
            stem = unicodedata.normalize("NFKC", file.stem).casefold().strip()
            if file.suffix.lower() not in endings:
                continue
            if any(
                re.fullmatch(
                    re.escape(prefix) + r"(?:\s*\(\d+\)|[-_ ]\d[\d._ -]*)?", stem
                )
                for prefix in stems
            ):
                found.append(file)
        if not found:
            continue
        if len(found) > 1 and name in ("profile", "plan", "snapshot"):
            raise ValueError(f"发现多份 {name} 文件，请显式指定 --{name} 或仅保留一份")
        found.sort(key=lambda p: p.stat().st_mtime_ns, reverse=True)
        if (
            len(found) > 1
            and found[0].stat().st_mtime_ns == found[1].stat().st_mtime_ns
        ):
            raise ValueError(f"发现同时更新的多份 {name} 文件，请显式指定 --{name}")
        setattr(opts, name, found[0])
    if (
        posts_requested
        and not opts.posts
        and not (folder / "posts").is_symlink()
        and (folder / "posts" / "state.json").is_file()
    ):
        opts.posts = folder / "posts"
    if not opts.ratings_cache and not (folder / "ratings-cache").is_symlink():
        opts.ratings_cache = folder / "ratings-cache"


def term_parts(term):
    """Extract comparable start-year / semester, keeping unparseable labels unknown."""
    raw = unicodedata.normalize("NFKC", str(term or "")).strip()
    years = re.match(r"^(20\d\d)(?:\s*[-/–—~至]\s*(20\d\d|\d{2})(?!\d))?", raw)
    if years:
        if years[2] and int(years[2]) not in (
            int(years[1]) + 1,
            (int(years[1]) + 1) % 100,
        ):
            raise ValueError("导出表或目标学年范围无效")
        raw = raw[years.end() :].strip(" -/")
    n = re.fullmatch(r"(?:学年度?)?\s*第?\s*([12一二])\s*(?:学期)?", raw)
    return (
        years[1] if years else None,
        n[1].translate(str.maketrans("一二", "12")) if n else None,
    )


def check_term(reports, term):
    expected = list(term_parts(term))
    for key in ("offerings", "enrolled", "after"):
        if key not in reports:
            continue
        report = reports[key]
        y, part = term_parts(report.get("term"))
        if report.get("year"):
            stated = term_parts(report["year"])[0]
            if not stated and re.fullmatch(r"20[0-9]{2}", report["year"]):
                stated = report["year"]
            if y and stated and y != stated:
                raise ValueError("同一张表的学期、学年不一致")
            y = y or stated
        if not (y and part):
            notice = "表内学期信息不全，须与导出页面核实"
            if notice not in report.setdefault("warnings", []):
                report["warnings"].append(notice)
        for i, val in enumerate((y, part)):
            if val and expected[i] and val != expected[i]:
                raise ValueError("开课表、个人课表或指定学期不一致，请分学期核对")
            if val:
                expected[i] = val


def enrollment(path, tmp, key):
    target = tmp / (key + ".json")
    if path.suffix.lower() == ".json":
        values = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(values, list) or not all(
            isinstance(v, str) and v.strip() for v in values
        ):
            raise ValueError("已选 JSON 应为保留前导零的班号字符串数组")
        return values, dict(kind=key, rows=len(values), format="json")
    report = normalize(path, "enrolled", target)
    return json.loads(target.read_text(encoding="utf-8-sig")), report


def prepare(opts, profile, tmp):
    reports = {}
    for key in ("grades", "offerings"):
        path = getattr(opts, key)
        if path is None or (opts.only == "audit" and key == "offerings"):
            continue
        if key == "offerings" and not opts.as_of:
            opts.as_of = (
                datetime.fromtimestamp(path.stat().st_mtime).isoformat(
                    timespec="minutes"
                )
                + "（文件时间，查询时间待核）"
            )
        target = tmp / (key + ".csv")
        reports[key] = normalize(path, key, target)
        setattr(opts, key, target)
    if opts.only != "audit":
        if opts.enrolled is not None:
            opts.base, reports["enrolled"] = enrollment(opts.enrolled, tmp, "enrolled")
        if opts.after is not None:
            if opts.enrolled and opts.after.samefile(opts.enrolled):
                raise ValueError("不能将同一份文件作为原课表和变更后的课表")
            if (
                opts.base is None
                and "base" not in profile
                and not (opts.snapshot and not opts.offerings)
            ):
                raise ValueError("复核前请单独指定原已选明细或 --base")
            opts.observed, reports["after"] = enrollment(opts.after, tmp, "after")
        if opts.offerings:
            opts.term = opts.term or profile.get("term") or None
            if not opts.term:
                raise ValueError("请用 --term 或 profile.json 中的 term 指明学期")
        check_term(reports, opts.term or profile.get("term"))
    return reports


def validate_sections(timetable, reports):
    """Never treat a reused section number as proof the course is the same."""
    for key in ("enrolled", "after"):
        report = reports.get(key, {})
        for section, raw in report.pop("section_codes", {}).items():
            if not raw or section not in timetable.groups:
                continue
            source = timetable.groups[section][0]
            left, ln = plans.split_code(raw)
            right, rn = plans.split_code(source)
            same = identity(raw)[0] == identity(source)[0] or left == rn or right == ln
            if not same or (ln and rn and ln != rn):
                raise ValueError(
                    f"班号 {section} 对应课程代码与全校任务不一致，请核对导出文件和学期"
                )
