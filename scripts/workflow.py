"""Run from a project checkout or the unzipped skill, entirely offline by default."""

import argparse
import csv
import json
import math
import re
import sys
import tempfile
from datetime import date
from pathlib import Path
from zipfile import BadZipFile, ZipFile

SKILL = Path(__file__).resolve().parents[1]
ROOT = next(
    p for p in (SKILL, *SKILL.parents) if (p / "doraspider/catalog.json").is_file()
)
sys.path.insert(0, str(ROOT))
import localdata
from audit import COHORT, audit, configure_plan, identity, table
from choices import alternatives, checklist
from ratings import enrich
from timetable import Timetable, ids

from doraspider import search
from doraspider.core import Problem, clean, display, timestamp
from doraspider.items import Post
from doraspider.storage import load

PUBLIC_DATA = search.DATA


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
    return {
        "来源": report["source"],
        "最近成功": report["checked_at"],
        "该次响应最新时间": report["latest_in_response"],
        **matches(posts, results),
    }


def note_clues(path, results):
    posts = {}
    for i, row in table(path):
        body = clean(row.get("主帖摘要"))
        if not body or not {"日期", "主帖摘要"} <= row.keys():
            raise ValueError("请使用校圈摘记模板，填写主帖摘要，未知日期留空")
        stamp = row["日期"]
        if stamp:
            date.fromisoformat(stamp)
        answer = clean(row.get("回复摘要"))
        posts[i] = Post(
            "本地第" + str(i) + "行",
            body,
            timestamp(stamp) if stamp else 0,
            replies=[answer] if answer else [],
        )
    return {
        "来源": "本人摘记，未在线核验",
        "记录数": len(posts),
        **matches(posts, results),
    }


def matches(posts, results):
    people = {
        t["name"] for groups in results.values() for g in groups for t in g["teachers"]
    }
    codes = {g["code"] for groups in results.values() for g in groups}
    codes.discard("")
    found = []
    for post in sorted(posts.values(), key=lambda p: p.create_time, reverse=True):
        parent = False
        for row in search.analyze(post):
            names = people.intersection(row["names"])
            courses = codes.intersection(row["codes"])
            ambiguous = any(
                people.intersection(search.NAMES[search.key(s.split("（")[0])])
                for s in row["ambiguous"]
            )
            if codes and row["codes"] and not courses:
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
    return {"匹配线索数": len(found), "线索": found[:25]}


def parse(args):
    p = argparse.ArgumentParser(
        description="上财学业与选课规划，输出 JSON。子命令 init、portal、search、crawl、latest、doctor、sync。"
    )
    p.add_argument("--workspace", type=Path, help="本地个人目录，每人每学期一份")
    p.add_argument("--plan", type=Path, help="培养计划 CSV、TSV 或 JSON")
    p.add_argument("--cohort", help="核对入学年级")
    p.add_argument("--major", help="核对专业")
    p.add_argument("--class-filter", help="教学班关键词")
    p.add_argument("--arts", type=Path, help="当期艺术修养课清单")
    p.add_argument("--enrolled", type=Path, help="原已选明细或班号 JSON 数组")
    p.add_argument("--after", type=Path, help="变更后另存的已选课表，仅复核")
    p.add_argument(
        "--want",
        action="append",
        default=[],
        help="试排目标课程代码，逗号分隔，最多十门",
    )
    p.add_argument("--max-credits", type=float, default=30, help="组合试排的学分上限")
    p.add_argument(
        "--teacher", action="append", default=[], help="按教师全名查总评，免开课表"
    )
    p.add_argument("--ratings", type=Path, help="本人整理的评价 CSV、TSV")
    p.add_argument("--ratings-cache", type=Path, help="锐评列表本地缓存目录")
    p.add_argument("--notes", type=Path, help="本人获准使用的校圈摘记 CSV、TSV")
    p.add_argument(
        "--wechat",
        action="store_true",
        help="生成供本人在微信小程序中核对的检索词，不读取微信",
    )
    p.add_argument(
        "--refresh-ratings", action="store_true", help="更新锐评公开教师列表"
    )
    p.add_argument(
        "--refresh-posts", action="store_true", help="查询近 30 天校圈列表，限本次响应"
    )
    p.add_argument("--refresh", action="store_true", help="同时尝试更新锐评、校圈")
    p.add_argument("--campus", action="store_true", help="在教师对比中联查本机校圈库")
    p.add_argument("--campus-dir", type=Path, help="单独指定已有校圈库的个人目录")
    p.add_argument(
        "--history", action="store_true", help="按需下载、校验并联查上财公开历史库"
    )
    p.add_argument("--history-file", type=Path, help="从本机原始历史 CSV 建库并联查")
    p.add_argument("--post-pages", type=int, choices=(1, 2, 3), default=1)
    p.add_argument(
        "--snapshot", type=Path, help="个人版 ZIP，仅在本机读取课表及师评快照"
    )
    p.add_argument("--grades", type=Path, help="成绩明细表")
    p.add_argument("--profile", type=Path, help="本地 GPA、方向、已选与模块认定 JSON")
    p.add_argument("--offerings", type=Path, help="当前学期开课明细")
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
    if not math.isfinite(a.max_credits) or a.max_credits <= 0:
        p.error("学分上限应为正数")
    if a.base is not None and a.enrolled:
        p.error("--base 和 --enrolled 只能指定一个")
    a.campus = bool(a.campus or a.campus_dir or a.history or a.history_file)
    if a.refresh:
        a.refresh_posts = a.refresh_ratings = True
    a.want = [c for v in a.want for c in ids(v)]
    if not (a.query or a.teacher):
        a.query = list(dict.fromkeys(a.want + ids(a.add)))
    if not (a.query or a.teacher) and (
        a.only == "teachers"
        or a.posts
        or a.notes
        or a.refresh_posts
        or a.refresh_ratings
        or a.ratings
        or a.wechat
        or a.campus
    ):
        p.error("请提供 --query 查询课程或 --teacher 指定教师全名")
    if a.only == "audit" and (a.teacher or a.query or a.scope or a.after):
        p.error("单独核对成绩时请去掉课表和师评查询参数")
    return a


def wechat_search(groups):
    rows = []
    for matches_ in groups.values():
        for group in matches_:
            title = group["title"] if group["code"] else ""
            short = next(iter(search.DATA["aliases"].get(title, [])), title)
            for teacher in group["teachers"]:
                name = teacher["name"]
                if name == "待定":
                    continue
                terms = [name]
                if title:
                    terms.insert(0, title + " " + name)
                    if teacher.get("initials"):
                        terms.insert(1, short + " " + teacher["initials"])
                row = {"课程代码": group["code"], "教师": name, "检索词": terms}
                if row not in rows:
                    rows.append(row)
    return {
        "状态": "本地生成，未访问微信",
        "按课核对": rows,
        "用法": "在微信打开哆啦校圈，确认学校，按教师全名或课程简称检索。将有权使用的匿名摘要放入校圈摘记.csv。核实同名与缩写，不把提问当评价。",
    }


def add_reviews(result, a, timetable):
    groups = {q: timetable.compare(q) for q in a.query}
    for name in a.teacher:
        name = name.strip()
        if not name:
            raise ValueError("请提供教师全名")
        if name in groups and groups[name]:
            continue
        groups[name] = [
            dict(
                code="",
                title="未指定课程",
                teachers=[
                    dict(
                        name=name,
                        initials="",
                        score=None,
                        votes=None,
                        source=None,
                        status="暂无评价",
                        feedback="",
                        sections=[],
                    )
                ],
            )
        ]
    if not groups:
        return
    result["同课教师"] = groups
    if a.ratings_cache:
        a.ratings_cache = localdata.private_dir(a.ratings_cache)
    result["评价核对"] = enrich(
        groups, ratings=a.ratings, refresh=a.refresh_ratings, cache=a.ratings_cache
    )
    if not any(groups.values()):
        return
    if a.campus or a.refresh_posts:
        from campus import link_reviews

        link_reviews(result, groups, a, timetable.data if timetable else PUBLIC_DATA)
    if a.wechat:
        result["微信检索单"] = wechat_search(groups)
    if a.posts or a.notes or a.refresh_posts:
        data = dict(timetable.data if timetable else PUBLIC_DATA)
        data["teachers"] = dict(data["teachers"])
        for n in a.teacher:
            data["teachers"].setdefault(n.strip(), dict(i="", pages=[]))
        search.use_catalog(data)
        if a.notes:
            result["校圈摘记"] = note_clues(a.notes, groups)
        if a.posts:
            result["校圈"] = local_clues(a.posts, groups)
        if a.refresh_posts:
            from dora import collect

            meta, posts = collect(pages=a.post_pages, feed="postlist")
            result["校圈本次查询"] = meta
            if meta["ok"]:
                meta.update(matches(posts, groups))
            if not meta["ok"] or not meta.get("匹配线索数"):
                result["微信检索单"] = wechat_search(groups)


def run(a):
    with tempfile.TemporaryDirectory(prefix="sufe-import-") as temp:
        return calculate(a, Path(temp))


def calculate(a, tmp):
    search.use_catalog(PUBLIC_DATA)
    COHORT.update(art={}, groups={})
    localdata.discover(a)
    if (
        a.teacher
        and not (a.query or a.scope or a.after or a.base or a.remove)
        and a.only == "teachers"
    ):
        result = {}
        add_reviews(result, a, None)
        return result
    if (
        a.campus
        and a.query
        and not (
            a.offerings
            or a.snapshot
            or a.scope
            or a.want
            or a.add
            or a.remove
            or a.teacher
            or a.after
            or a.grades
            or a.posts
            or a.notes
            or a.refresh_ratings
        )
        and a.only in ("teachers", "full")
    ):
        from campus import keyword_fallback

        return keyword_fallback(a)
    profile = json.loads(a.profile.read_text(encoding="utf-8-sig")) if a.profile else {}
    if not isinstance(profile, dict) or set(profile) - {
        "direction",
        "modules",
        "base",
        "gpa",
        "weight",
        "future",
        "term",
        "as_of",
        "cohort",
        "major",
        "class_filter",
    }:
        raise ValueError("profile 仅接受模板中的字段")
    if a.term and profile.get("term") and a.term != profile["term"]:
        parts = localdata.term_parts(a.term)
        if not all(parts) or parts != localdata.term_parts(profile["term"]):
            raise ValueError("指定学期与个人配置学期不一致，请分别使用对应的目录")
    configure_plan(
        a.plan, a.cohort or profile.get("cohort"), a.major or profile.get("major")
    )
    a.want = [identity(c)[0] for c in a.want]
    if a.only == "teachers" and a.base is None and not a.enrolled:
        a.base = []
    if a.offerings:
        a.as_of = a.as_of or profile.get("as_of")
    reports = localdata.prepare(a, profile, tmp)
    if a.snapshot and a.only != "audit":
        catalog, cohort = read_snapshot(a.snapshot)
        if not a.offerings:
            COHORT.update(art=cohort.get("art", {}), groups=cohort["groups"])
            localdata.check_term(reports, catalog["term"])
        search.use_catalog(catalog)
    if a.arts:
        art = {}
        for i, r in table(a.arts):
            num = r.get("课程编号", "")
            if not re.fullmatch(r"[0-9]{6}", num):
                raise ValueError(f"第 {i} 行艺术课程编号须为六位数字")
            art[num] = r.get("课程名称", "")
        COHORT["art"] = art
    audit_result, passed, failed, pending = audit(a.grades, profile)
    if a.only == "audit":
        return {**audit_result, "导入": reports}
    if not a.snapshot and not a.offerings:
        if (
            a.only == "schedule"
            or a.base is not None
            or a.scope
            or a.query
            or a.add
            or a.remove
            or a.after
        ):
            raise ValueError(
                "未提供开课表。请用 --offerings 和 --term 导入班次，或用 --teacher 查教师全名。校圈关键词可用 search 子命令。"
            )
        result = {
            "毕业与学位": audit_result,
            "导入": reports,
            "选课与教师": "未导入课表，暂无法核对候选班次。",
        }
        add_reviews(result, a, None)
        return result
    if (
        not a.offerings
        and profile.get("term")
        and profile["term"] != search.DATA["term"]
    ):
        raise ValueError("目标学期与本地快照不同，请导入对应的 --offerings")
    timetable = Timetable(a, profile, passed, failed, pending)
    localdata.validate_sections(timetable, reports)
    result = {
        "学期": timetable.data["term"],
        "课表日期": timetable.data["date"],
        "导入": reports,
        "教师评价快照": search.DATA["date"],
        "班次数": len(timetable.rows),
        "已选来源": timetable.basis,
        "模拟班号": timetable.selected,
        "提示": "冲突按模拟班号重算，历史评语只适用于原快照。考试、资格、先修和实时余量须另核。",
    }
    if not timetable.base:
        result["提示"] += "没有个人基准课表，不能判断与已有班次是否兼容。"
    if a.only == "teachers":
        for k in ("导入", "已选来源", "模拟班号"):
            result.pop(k)
    if a.only == "full":
        result["毕业与学位"] = audit_result
    if a.only != "teachers":
        result["原课表"] = timetable.summary(timetable.base)
        result["试排"] = timetable.summary(timetable.selected, True)
    if a.scope:
        candidates = timetable.list_candidates(a.scope, a.fit, a.vacant)
        result["候选总数"] = len(candidates)
        result["候选"] = candidates[a.offset : a.offset + a.limit if a.limit else None]
    if a.want:
        result["组合试排"] = alternatives(timetable, a.want, a.vacant, a.max_credits)
    if a.add or a.remove or a.after:
        result["变更清单"] = checklist(timetable, getattr(a, "observed", None))
    add_reviews(result, a, timetable)
    return result


def main(args):
    if args and args[0] == "sync":
        from run import main as sync

        return sync(args[1:])
    if args and args[0] == "portal":
        from portal import main as portal

        return portal(args[1:])
    try:
        if args and args[0] == "crawl":
            from campus import crawl

            return crawl(args[1:])
        if args and args[0] == "latest":
            from campus import latest

            return latest(args[1:])
        if args and args[0] in ("search", "dora", "校圈"):
            from campus import main as campus_main

            return campus_main(args[1:])
        if args and args[0] == "init":
            p = argparse.ArgumentParser(
                description="在仓库外建立个人目录，不覆盖已有配置"
            )
            p.add_argument("--workspace", type=Path, required=True)
            result = localdata.create(p.parse_args(args[1:]).workspace)
        elif args and args[0] == "doctor":
            from dora import doctor

            p = argparse.ArgumentParser(description="诊断哆啦校圈连接，不保留帖子")
            p.add_argument(
                "--online", action="store_true", help="尝试访问规则及一页公开列表"
            )
            p.add_argument(
                "--feed",
                choices=["postlist", "classic"],
                default="postlist",
                help="诊断新版或旧版列表",
            )
            opts = p.parse_args(args[1:])
            result = doctor(opts.online, feed=opts.feed)
        else:
            result = run(parse(args))
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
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
