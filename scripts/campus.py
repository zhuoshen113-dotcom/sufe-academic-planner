"""Unified on-device search, with explicitly requested source updates."""

import argparse
import json
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from doraspider import archive, imports, library, lookup, search
from doraspider.core import Problem
from doraspider.items import Post

if __package__:
    from . import dora
else:
    import dora


@dataclass
class Sources:
    workspace: Path | None = None
    school: int = 16
    history: bool = False
    history_file: Path | None = None
    online: bool = False
    feed: str = "postlist"
    input: tuple = ()
    confirmed: bool = False
    save: bool = False
    source: str = "all"
    pages: int = 1
    recent_days: int = 30
    details: int = 0
    site_keyword: str = ""
    demo: bool = False

    def validate(self):
        if self.demo and (
            self.source != "all"
            or self.input
            or self.online
            or self.history
            or self.history_file
            or self.save
            or self.school != 16
        ):
            raise Problem("--demo 单独使用，不联网也不混入个人资料")
        if self.school != 16 and (self.history or self.history_file or self.online):
            raise Problem(
                "已验证的历史库和公开查询地址仅限上财，其他学校可用 --input 导入获准材料"
            )
        if self.save and not (self.online or self.input):
            raise Problem("--save 需要 --online 或 --input。历史库自动保存在本人目录。")
        if self.site_keyword and (
            not self.site_keyword.strip()
            or len(self.site_keyword) > 64
            or self.site_keyword != self.site_keyword.strip()
        ):
            raise Problem("站内检索词须为 1 至 64 个字符")
        if self.feed == "postlist" and self.details:
            raise Problem("新版仅支持列表随附的公开回复，请去掉 --details")
        if not self.online and (
            self.pages != 1
            or self.recent_days != 30
            or self.site_keyword
            or self.details
        ):
            raise Problem("使用网络参数需显式提供 --online")
        if self.source != "all":
            if self.online and self.source != "online":
                raise Problem("查询来源和 --online 不一致")
            if self.input and self.source not in ("local", "input"):
                raise Problem("查询来源和 --input 不一致")
            if self.source == "input" and (not self.input or self.save):
                raise Problem("仅查本次导入需提供 --input，且不与 --save 共用")
            if (self.history or self.history_file) and self.source != "history":
                raise Problem("查询来源和历史库选项不一致")
            if self.source == "online" and not self.online:
                raise Problem("仅查本次联网结果需加 --online")


def sample():
    return [
        Post(
            "101",
            "请问中级微观经济学 MNY 怎么样？",
            1609470000,
            replies=[
                "我上过这门课，每周有作业，期末需要复习。",
                "模拟乙老师课后会答疑。",
            ],
        ),
        Post("102", "我上过中微，MNB 老师有小测和课堂作业。", 1609556400),
        Post("103", "求换课，中微还有人退吗？", 1609642800),
        Post("104", "图书馆周末开放吗？", 1609729200, replies=["请看官方开放公告。"]),
    ]


@contextmanager
def opened(spec, keywords="", *, save_window=None):
    spec.validate()
    school = spec.school
    report = {
        "学校": "上海财经大学" if school == 16 else f"学校编号 {school}（本地材料）",
        "学校编号": school,
        "提示": [],
    }
    folder = library.directory(spec.workspace) if not spec.demo else None
    dbs = {}

    def eligible(key):
        return spec.source == "all" or spec.source == key

    with ExitStack() as stack:

        def open_db(source, save=False):
            db = stack.enter_context(
                library.database(folder if save else None, school, source, write=True)
            )
            return db

        if spec.demo:
            dbs["demo"] = open_db("demo")
            library.ingest(dbs["demo"], sample(), school)
            report["提示"].append("虚构演示，不能作为实际选课证据。")
        if spec.online:
            status, posts = dora.collect(
                feed=spec.feed,
                pages=spec.pages,
                days=spec.recent_days,
                details=spec.details,
                keywords=keywords,
                site_keyword=spec.site_keyword,
            )
            report["本次联网"] = status
            if not status["ok"] or not posts:
                report["提示"].append(status["message"] + " 本次未取得窗口内可用新帖。")
            else:
                dbs["online"] = open_db("online")
                library.ingest(dbs["online"], posts.values(), school)
                if spec.save:
                    keep = [
                        p
                        for p in posts.values()
                        if save_window is None
                        or save_window[0] <= p.create_time < save_window[1]
                    ]
                    if keep:
                        saved = open_db("recent", True)
                        report["保存本次列表"] = library.ingest(saved, keep, school)
                    else:
                        report["提示"].append(
                            "本次列表没有所选日期内的主帖，未写入本机库。"
                        )
                if status["skipped"] or status["category"] != "ok":
                    report["提示"].append(
                        "列表中存在无法确认的记录，请核对本次联网状态。"
                    )
        if spec.input:
            key = "local" if spec.save else "input"
            dbs[key] = open_db(key, spec.save)
            report["导入"] = library.ingest(
                dbs[key], imports.read_posts(spec.input, school, spec.confirmed), school
            )
        if spec.history or spec.history_file:
            history = open_db("history", True)
            try:
                report["历史库"] = archive.install(history, spec.history_file)
                dbs["history"] = history
            except Problem as exc:
                report["历史库"] = {
                    "状态": "未导入",
                    "来源链接": archive.SOURCE,
                    "原因": str(exc),
                }
                report["提示"].append(str(exc))
        if not spec.demo:
            for key in library.SAVED:
                if (
                    key in dbs
                    or not eligible(key)
                    or (key == "history" and school != 16)
                ):
                    continue
                path = library.location(folder, school, key)
                if not path.is_file():
                    continue
                try:
                    database = stack.enter_context(
                        library.database(folder, school, key)
                    )
                    if library.info(database)["主帖"]:
                        dbs[key] = database
                except Problem as exc:
                    report["提示"].append(
                        library.SOURCES[key] + "读取失败。" + str(exc)
                    )
        dbs = {
            k: dbs[k]
            for k in ("demo", "online", "input", "recent", "local", "history")
            if k in dbs
        }
        report["资料库"] = {key: library.info(db) for key, db in dbs.items()}
        if "history" in dbs:
            report["历史来源"] = archive.SOURCE
            report["提示"].append(
                "公开档案只有历史主帖。评论数不能还原回复，也不能代表口碑。"
            )
        if not dbs:
            report["提示"].append(
                "未取得可检索数据。可在 search 中加 --history 查旧主帖，或用 --input 指定获准的近期资料。"
                if school == 16
                else "本校暂无数据，请用 --input 指定获准的资料。"
            )
        report["状态"] = "可检索" if dbs else "无可用资料"
        if dbs and spec.online and "online" not in dbs:
            report["状态"] = "本次未取得窗口内新帖，仅查已有资料"
        if dbs and spec.online and not report["本次联网"]["ok"]:
            report["状态"] = "联网失败，仅查已有资料"
        yield dbs, report


def parse(args, *, live_only=False):
    p = argparse.ArgumentParser(
        allow_abbrev=False,
        prog="workflow.py crawl" if live_only else "workflow.py search",
        description=(
            "仅查本次上财公开列表。默认显示最新的 8 条主帖，可加关键词或 --stats。"
            if live_only
            else "哆啦校圈搜索。默认只读本机库，不需要课表或微信凭据。"
        ),
    )
    p.add_argument("words", nargs="*", help="检索词，空格表示同时包含，竖线表示任选")
    p.add_argument("--query", "-q", help="也可用此参数指定检索词")
    p.add_argument(
        "--workspace", type=Path, help="本人目录，默认 ~/.sufe-academic-planner"
    )
    if live_only:
        p.set_defaults(
            school=16,
            demo=False,
            history=False,
            history_file=None,
            input=(),
            confirm_school=False,
            online=True,
            feed="postlist",
            details=0,
            source="online",
        )
        p.add_argument(
            "--save", action="store_true", help="仅保存本次成功读取的公开列表到本机"
        )
    else:
        p.add_argument(
            "--interactive",
            action="store_true",
            help="上财校圈中文交互菜单，可与 --workspace 一起使用",
        )
        p.add_argument(
            "--school", default="上财", help="上财、SUFE、16，其他学校仅支持本地编号"
        )
        p.add_argument("--demo", action="store_true", help="只使用内置虚构材料")
        p.add_argument(
            "--history",
            action="store_true",
            help="首次下载并校验固定版本的公开上财历史 CSV，再次使用本机库",
        )
        p.add_argument(
            "--history-file", type=Path, help="从本机校验导入原版 sufe_data.csv"
        )
        p.add_argument(
            "--input",
            action="append",
            type=Path,
            default=[],
            help="经许可的 CSV、TSV、JSON、JSONL 或 sync 目录，可重复",
        )
        p.add_argument(
            "--confirm-school",
            action="store_true",
            help="本人确认缺少学校字段的行均属于当前学校",
        )
        p.add_argument(
            "--save",
            action="store_true",
            help="将本次 --input 或 --online 资料保留到本机库",
        )
        p.add_argument(
            "--online",
            action="store_true",
            help="只读检查上财近期公开列表，本次新结果默认不落盘",
        )
        p.add_argument(
            "--feed",
            choices=["postlist", "classic"],
            default="postlist",
            help="列表格式，默认 Postlist。旧版仅兼容已有使用环境。",
        )
        p.add_argument(
            "--details",
            type=int,
            default=0,
            help="旧列表联网补读符合条件的公开详情页上限，0–20",
        )
        p.add_argument(
            "--source",
            choices=["all", "history", "local", "input", "recent", "online"],
            default="all",
            help="只查指定库，recent 为已保存列表，online 为本次联网，input 为本次导入",
        )
    p.add_argument(
        "--site-keyword",
        default="",
        help="明确同意将这段文字作为站内关键词发送，服务端是否支持尚未确认",
    )
    p.add_argument("--pages", type=int, default=1, help="联网读取页数上限，1–30")
    p.add_argument(
        "--recent-days",
        type=int,
        default=30,
        help="本次联网回看天数，1–365，不限制历史库",
    )
    p.add_argument("--stats", action="store_true", help="只查看各库记录条数与日期")
    p.add_argument(
        "--newest",
        action="store_true",
        help="无检索词时浏览有日期的最新主帖，有检索词时按主帖时间倒序",
    )
    p.add_argument(
        "--counts", action="store_true", help="只输出命中数和分布，不显示片段"
    )
    p.add_argument(
        "--literal", action="store_true", help="把查询当成一个词组，不扩展课程别名"
    )
    p.add_argument("--match", choices=["all", "any"], default="all")
    p.add_argument(
        "--exclude", action="append", default=[], help="排除含有该词的结果，可重复"
    )
    p.add_argument(
        "--kind",
        choices=["all", *lookup.KINDS],
        default="all",
        help="疑似体验、提问、交易或一般提及",
    )
    p.add_argument(
        "--where",
        choices=lookup.PLACES,
        default="all",
        help="独立匹配、主帖、回复、主帖连同单条回复",
    )
    p.add_argument(
        "--today", action="store_true", help="只看北京时间今天发布的主帖及所附回复"
    )
    p.add_argument("--since", help="主帖日期下限，含当天，YYYY-MM-DD")
    p.add_argument("--until", help="主帖日期上限，含当天，YYYY-MM-DD")
    p.add_argument(
        "--days", type=int, help="截至 --until 或今天的天数，限制所选全部来源"
    )
    p.add_argument(
        "--sort",
        choices=["relevance", "newest", "oldest"],
    )
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--limit", type=int, default=8, help="每页 1 至 50 条，默认 8 条")
    p.add_argument("--text", action="store_true", help="终端简明文本，默认 JSON")
    a = p.parse_args(args)
    if a.words and a.query:
        p.error("检索词只需提供一次")
    a.query = (a.query or " ".join(a.words)).strip()
    if live_only:
        a.newest = a.newest or (not a.query and not a.stats and not a.counts)
    if a.newest and a.sort and a.sort != "newest":
        p.error("--newest 与其他排序方式不能共用")
    a.sort = a.sort or ("newest" if a.newest or live_only else "relevance")
    if (
        a.newest
        and not a.query
        and (
            a.where not in ("all", "post") or a.exclude or a.literal or a.match != "all"
        )
    ):
        p.error("浏览最新主帖时只支持日期和分类筛选，搜索回复或限定词时请提供检索词")
    if (
        not a.query
        and not a.newest
        and not a.stats
        and not (a.history or a.history_file or a.input or a.online)
    ):
        p.error('请给检索词，或加 --stats 查看资料库。如 search "中微" --history')
    if a.limit < 1 or a.limit > 50 or a.offset < 0:
        p.error("页长应为 1 至 50，偏移量不得为负")
    a.school = imports.school_number(a.school)
    return a


def execute(args, *, live_only=False):
    a = parse(args, live_only=live_only)
    if a.today and (a.since or a.until or a.days is not None):
        raise Problem("--today 不能与其他日期条件共用")
    lo, hi = lookup.time_range(a.since, a.until, 1 if a.today else a.days)
    spec = Sources(
        workspace=a.workspace,
        school=a.school,
        history=a.history,
        history_file=a.history_file,
        online=a.online,
        feed=a.feed,
        input=tuple(a.input),
        confirmed=a.confirm_school,
        save=a.save,
        source=a.source,
        pages=a.pages,
        recent_days=a.recent_days,
        details=a.details,
        site_keyword=a.site_keyword,
        demo=a.demo,
    )
    q = None
    if a.query:
        q = lookup.Query.parse(
            a.query,
            search.DATA["aliases"] if a.school == 16 else {},
            literal=a.literal,
            any_term=a.match == "any",
            exclude=a.exclude,
        )
    keywords = ",".join(w for group in q.groups for w in group) if q else ""
    with opened(spec, keywords, save_window=(lo, hi)) as (dbs, result):
        unavailable = None
        if dbs:
            window = lookup.coverage(dbs, lo, hi)
            result["时间覆盖"] = window
            unavailable = lookup.availability(window, a.where, lo)
            if unavailable:
                result["提示"].append(unavailable)
            elif not window["截止日有主帖"] and not a.demo:
                result["提示"].append(
                    "截止日没有可核实的主帖，不能据此声称已更新到该日。"
                )
        if a.newest and not (q or a.stats or a.counts):
            result["日期口径"] = "按北京时间主帖日期倒序，排除日期未知的记录"
            result.update(
                lookup.newest(dbs, lo, hi, limit=a.limit, offset=a.offset, kind=a.kind)
            )
            if dbs and not unavailable and not result["最新主帖"]:
                result["提示"].append(
                    "本页没有可显示的带日期主帖，请核对时间、分类和偏移量。"
                )
        if q and not a.stats:
            result["检索组"] = [list(g) for g in q.groups]
            result["匹配方式"] = "任一组" if q.any_term else "同时满足各组"
            result["日期口径"] = "北京时间主帖日期，回复按所属主帖统计"
            if dbs and not unavailable:
                hits = lookup.find(dbs, q, place=a.where, kind=a.kind, start=lo, end=hi)
                result.update(
                    lookup.collect(
                        hits,
                        limit=a.limit,
                        offset=a.offset,
                        sort=a.sort,
                        counts_only=a.counts,
                    )
                )
                if not result["命中条数"]:
                    result["提示"].append(
                        "本次范围内没有匹配项。可减少限定词、换用课程全称或核对资料日期。"
                    )
            else:
                result.update(命中条数=None, 结果=[])
    return result, a.text


def summary(result):
    lines = [result["学校"] + " · " + result["状态"]]
    for row in result["资料库"].values():
        first = row["最早主帖"][:10] or "未注明"
        last = row["最新主帖"][:10] or "未注明"
        lines.append(
            f"{row['来源']}　{row['主帖']} 主帖，{row['回复']} 回复，{first} 至 {last}"
        )
    if "本次联网" in result:
        status = result["本次联网"]
        lines.append("本次联网　" + status["message"])
        if not status["ok"]:
            lines.append(f"检查结果　{status['category']}　{status['rules']}")
    if "时间覆盖" in result:
        cov = result["时间覆盖"]
        lines.append(
            f"截至 {cov['截止日']}，最近可核实的主帖 {cov['截至该日最近主帖'] or '未取得'}。日期有记录也不能证明当天完整。"
        )
    if result.get("命中条数") is not None:
        lines.append(
            f"共 {result['命中条数']} 条，涉及 {result['涉及主帖数']} 个主帖，回复命中 {result['回复命中']} 条"
        )
    if "最新主帖" in result or "结果" in result:
        for h in result.get("最新主帖", result.get("结果", [])):
            lines.append(f"\n{h['主帖时间']}  {h['来源']} / {h['位置']} / {h['分类']}")
            if h.get("主帖片段"):
                lines.append("主帖语境　" + h["主帖片段"])
            lines.append(h["片段"])
        if result.get("下一页偏移") is not None:
            lines.append(f"下一页可加 --offset {result['下一页偏移']}")
    for note in result["提示"]:
        if note not in lines:
            lines.append("· " + note)
    return "\n".join(lines)


def main(args, *, live_only=False):
    if "--interactive" in args:
        if __package__:
            from .campus_cli import interactive
        else:
            from campus_cli import interactive
        p = argparse.ArgumentParser(description="上财校圈中文菜单")
        p.add_argument("--interactive", action="store_true")
        p.add_argument("--workspace", type=Path)
        opts = p.parse_args(args)
        return interactive(opts.workspace)
    result, text_mode = execute(args, live_only=live_only)
    print(
        summary(result)
        if text_mode
        else json.dumps(result, ensure_ascii=False, indent=2)
    )
    if live_only:
        if not result["本次联网"]["ok"]:
            return 2
        if not result.get("时间覆盖", {}).get("有主帖的日期数"):
            return 3
        return 0
    return (
        0
        if result["资料库"]
        or not any(k in result for k in ("本次联网", "历史库", "命中条数"))
        else 2
    )


def link_reviews(result, groups, opts, data):
    """Look up related material locally, with a separate explicit historical opt-in."""
    from doraspider import evidence

    spec = Sources(
        workspace=opts.campus_dir or opts.workspace,
        history=opts.history,
        history_file=opts.history_file,
    )
    try:
        with opened(spec) as (dbs, report):
            if dbs:
                report["时间覆盖"] = lookup.coverage(dbs, *lookup.time_range())
                skipped = evidence.attach(groups, dbs, data)
                report["提示"].append(
                    "同课线索要求在同一条主帖或回复中出现课程和教师，只有缩写或存在重名时需再核实。历史提及不等于当前评价。"
                )
                if skipped:
                    report["提示"].append(
                        f"本轮已分别核对前 {evidence.CAP} 门课程或姓名范围内的资料，{skipped} 组未核对，请缩小查询范围。"
                    )
            result["校圈资料库"] = report
    except (ValueError, Problem, OSError) as exc:
        result["校圈资料库"] = {"状态": "未读取", "提示": [str(exc)]}


def keyword_fallback(opts):
    """Allow an ordinary skill question to search the campus library without a timetable."""
    spec = Sources(
        workspace=opts.campus_dir or opts.workspace,
        history=opts.history,
        history_file=opts.history_file,
        online=opts.refresh_posts,
        pages=opts.post_pages,
    )
    queries = {q: lookup.Query.parse(q, search.DATA["aliases"]) for q in opts.query}
    with opened(spec) as (dbs, report):
        result = {
            "校圈资料库": report,
            "提示": "没有开课表，按关键词搜索，未核实任课关系或教师缩写。",
        }
        if dbs:
            report["时间覆盖"] = lookup.coverage(dbs, *lookup.time_range())
            result["校圈搜索"] = {
                q: lookup.collect(lookup.find(dbs, parsed))
                for q, parsed in queries.items()
            }
        return result


def latest(args):
    """An unambiguous live-only command for desktop checks. Never use a cached success."""
    p = argparse.ArgumentParser(
        prog="workflow.py latest",
        description="只检查本次上财公开列表，不回退到历史档案。默认不保存，不显示正文。",
    )
    p.add_argument("--workspace", type=Path)
    p.add_argument(
        "--save", action="store_true", help="保存通过校验的本次列表，方便随后离线检索"
    )
    p.add_argument("--pages", type=int, default=1)
    p.add_argument("--text", action="store_true")
    opts = p.parse_args(args)
    cmd = ["--online", "--source", "online", "--stats", "--pages", str(opts.pages)]
    if opts.workspace:
        cmd.extend(["--workspace", str(opts.workspace)])
    if opts.save:
        cmd.append("--save")
    result, _ = execute(cmd)
    current = result.get("时间覆盖", {}).get("截止日有主帖", False)
    result["本次取得今天主帖"] = current
    result["提示"].append(
        "本次看到今天的主帖，未确认全量。"
        if current
        else "本次未取得今天的主帖，不能判断今天是否有新帖。"
    )
    print(
        summary(result)
        if opts.text
        else json.dumps(result, ensure_ascii=False, indent=2)
    )
    return 0 if current else 3 if result["本次联网"]["ok"] else 2


def crawl(args):
    """Fetch only live Postlist items. Do not fall back to other providers."""
    if any(
        v.split("=", 1)[0]
        in {
            "--feed",
            "--source",
            "--input",
            "--history",
            "--history-file",
            "--demo",
            "--interactive",
            "--online",
        }
        for v in args
    ):
        raise Problem("crawl 只查本次新版公开列表。导入、历史或其他来源请用 search。")
    return main(args, live_only=True)
