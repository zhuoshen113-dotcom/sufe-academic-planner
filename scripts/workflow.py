"""Run from a project checkout or the unzipped skill, entirely offline by default."""

import argparse
import csv
import json
import sys
from pathlib import Path
from zipfile import BadZipFile, ZipFile

SKILL = Path(__file__).resolve().parents[1]
ROOT = next(
    p for p in (SKILL, *SKILL.parents) if (p / "doraspider/catalog.json").is_file()
)
sys.path.insert(0, str(ROOT))
from audit import COHORT, audit
from timetable import Timetable

from doraspider import search
from doraspider.core import Problem, display
from doraspider.storage import load


def read_snapshot(path):
    """Read two known JSON resources in memory. Never extract or run archive files."""
    prefix = "sufe-academic-planner/"
    with ZipFile(path) as archive:

        def item(name):
            info = archive.getinfo(prefix + name)
            if info.file_size > 16 * 1024 * 1024 or info.flag_bits & 1:
                raise ValueError("快照过大或加密，请检查个人版安装包。")
            data = json.loads(archive.read(info))
            if not isinstance(data, dict):
                raise TypeError("快照数据格式错误")
            return data

        catalog = item("doraspider/catalog.json")
        cohort = item("references/cohort.json")
    required = {
        "teachers",
        "courses",
        "aliases",
        "notes",
        "term",
        "date",
        "priority",
        "enrolled",
    }
    if (
        not required <= catalog.keys()
        or not catalog["courses"]
        or not isinstance(cohort.get("groups"), dict)
    ):
        raise ValueError("缺少开课表，请传入个人版安装包或改用 --offerings")
    if {row[2] for row in catalog["courses"]} != set(cohort["groups"]):
        raise ValueError("快照的教学班编号与课程表不一致")
    return catalog, cohort


def local_clues(folder, results):
    report = json.loads((folder / "最近成功.json").read_text(encoding="utf8"))
    if report.get("source") not in ("online", "import"):
        raise ValueError("只允许已获准读取的线上或本地导入数据，不能使用演示结果")
    if not (folder / "state.json").is_file():
        raise ValueError("缺少校圈 state.json")
    posts = load(folder, report["source"])
    people = {
        t["name"] for groups in results.values() for g in groups for t in g["teachers"]
    }
    codes = {g["code"] for groups in results.values() for g in groups}
    if not codes:
        raise ValueError("请结合 --query 提供可匹配的课程、教师或班号")
    found = []
    for post in posts.values():
        parent = False
        for row in search.analyze(post):
            names = people.intersection(row["names"])
            courses = codes.intersection(row["codes"])
            ambiguous = any(
                people.intersection(search.NAMES[search.key(s.split("（")[0])])
                for s in row["ambiguous"]
            )
            if row["codes"] and not courses:
                continue
            if row["names"] and not names and not ambiguous:
                continue
            if not (names or courses or ambiguous or parent):
                continue
            if row["source"] == "主帖":
                parent = True
            scope = "指向待核"
            if ambiguous:
                scope = "缩写歧义"
            elif names and courses:
                scope = "同文提及，待核"
            elif names:
                scope = "仅教师"
            elif courses:
                scope = "仅课程"
            found.append(
                dict(
                    主帖编号=post.pid,
                    主帖时间=display(post.create_time),
                    范围=scope,
                    **row,
                )
            )
    return {
        "来源": report["source"],
        "最近成功": report["checked_at"],
        "该次响应最新时间": report["latest_in_response"],
        "历史保留线索数": len(found),
        "线索": found[:25],
    }


def parse(args):
    p = argparse.ArgumentParser(
        description="上财商学院 2024 级市场营销学业与选课规划。输出 JSON，仅本地模拟。"
    )
    p.add_argument(
        "--snapshot", type=Path, help="个人版 ZIP，仅在本机读取课表及师评快照"
    )
    p.add_argument("--grades", type=Path, help="去标识的成绩 CSV 或 TSV")
    p.add_argument("--profile", type=Path, help="本地 GPA、方向、已选与模块认定 JSON")
    p.add_argument("--offerings", type=Path, help="更新后的开课表 CSV 或 TSV")
    p.add_argument("--term", help="开课表所属学期")
    p.add_argument("--as-of", help="开课表查询日期")
    p.add_argument("--base", help="已选班号，逗号分隔，代替旧课表")
    p.add_argument("--add", default="", help="模拟加课，同代码自动换班")
    p.add_argument("--remove", default="", help="模拟移除班号")
    p.add_argument(
        "--scope",
        choices=["focus", "plan", "class", "arts", "all"],
        help="重修线索、培养计划、班级、艺术或全校",
    )
    p.add_argument("--fit", action="store_true", help="只列时间可直接加入的班次")
    p.add_argument("--vacant", action="store_true", help="只列当时有余量的班次")
    p.add_argument("--limit", type=int, default=30, help="每次列出候选数量，0 表示全部")
    p.add_argument("--offset", type=int, default=0, help="跳过前几条候选")
    p.add_argument(
        "--query", action="append", default=[], help="同课教师比较，可重复传入"
    )
    p.add_argument("--posts", type=Path, help="已有校圈数据目录，结合 --query 使用")
    p.add_argument(
        "--only", choices=["audit", "schedule", "teachers", "full"], default="full"
    )
    a = p.parse_args(args)
    if a.limit < 0 or a.offset < 0:
        p.error("分页参数不得为负数")
    if a.only == "teachers" and not a.query:
        p.error("请给出 --query")
    if a.posts and not a.query:
        p.error("校圈线索需结合 --query")
    return a


def run(a):
    profile = json.loads(a.profile.read_text(encoding="utf-8-sig")) if a.profile else {}
    if not isinstance(profile, dict) or set(profile) - {
        "direction",
        "modules",
        "base",
        "gpa",
        "weight",
        "future",
        "term",
    }:
        raise ValueError("profile 仅接受模板中的字段")
    if a.snapshot:
        catalog, cohort = read_snapshot(a.snapshot)
        COHORT.update(art=cohort.get("art", {}), groups=cohort["groups"])
        search.use_catalog(catalog)
    audit_result, passed, failed, pending = audit(a.grades, profile)
    if a.only == "audit":
        return audit_result
    if not a.snapshot and not a.offerings:
        if a.only != "full" or a.base or a.scope or a.query or a.add or a.remove:
            raise ValueError(
                "未提供开课表。请用 --offerings 导入班次并指定 --term 与 --as-of，或提供 --snapshot 个人版 ZIP。"
            )
        return {
            "毕业与学位": audit_result,
            "选课与教师": "未导入课表，暂无法核对候选班次。",
        }
    if (
        not a.offerings
        and profile.get("term")
        and profile["term"] != search.DATA["term"]
    ):
        raise ValueError("目标学期与本地快照不同，请导入对应的 --offerings")
    timetable = Timetable(a, profile, passed, failed, pending)
    ratings_date = search.DATA["date"]
    if a.offerings and a.posts:
        search.use_catalog(timetable.data)
    result = {
        "学期": timetable.data["term"],
        "课表日期": timetable.data["date"],
        "教师评价快照": ratings_date,
        "班次数": len(timetable.rows),
        "已选来源": timetable.basis,
        "模拟班号": timetable.selected,
        "提示": "冲突按模拟班号重算，历史评语中的时间信息仅适用于原快照。满员班保留。考试、资格、先修和实时余量须另核。",
    }
    if not timetable.base:
        result["提示"] += "没有个人基准课表，不能判断与已有班次是否兼容。"
    if a.only == "full":
        result["毕业与学位"] = audit_result
    if a.only != "teachers":
        result["原课表"] = timetable.summary(timetable.base)
        result["试排"] = timetable.summary(timetable.selected, True)
    if a.scope:
        candidates = timetable.list_candidates(a.scope, a.fit, a.vacant)
        result["候选总数"] = len(candidates)
        result["候选"] = candidates[a.offset : a.offset + a.limit if a.limit else None]
    if a.query:
        result["同课教师"] = {q: timetable.compare(q) for q in a.query}
        if a.posts:
            result["校圈"] = local_clues(a.posts, result["同课教师"])
    return result


def main(args):
    if args and args[0] == "sync":
        from run import main as sync

        return sync(args[1:])
    opts = parse(args)
    try:
        print(json.dumps(run(opts), ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except (
        BadZipFile,
        ValueError,
        OSError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        csv.Error,
        Problem,
    ) as exc:
        print(f"无法完成核对　{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
