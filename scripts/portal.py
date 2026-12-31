"""Optional local browser handoff. Users log in and export a table themselves."""

import argparse
import asyncio
import csv
import json
import os
import re
import sys
import tempfile
import unicodedata
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from exports import _header, _select, _tables, normalize
from localdata import private_dir

_PORTAL = "https://portal.sufe.edu.cn/main.html"
_HOSTS = {"portal.sufe.edu.cn", "eams.sufe.edu.cn"}
_KINDS = {"grades": "成绩明细", "offerings": "全校任务", "enrolled": "个人已选课程"}
_FORMATS = {
    ".csv": {"csv", "tsv"},
    ".tsv": {"tsv"},
    ".txt": {"csv", "tsv"},
    ".htm": {"html"},
    ".html": {"html"},
    ".xlsx": {"xlsx"},
    ".xls": {"html", "csv", "tsv"},
}


def trusted(url):
    """Check the initiating page AND the download URL without logging either."""
    if not url or re.search(r"[\x00-\x20\x7f\\]", url):
        return False
    try:
        parsed = urlsplit(url)
        return (
            parsed.scheme == "https"
            and parsed.hostname in _HOSTS
            and parsed.netloc.lower() in {parsed.hostname, f"{parsed.hostname}:443"}
        )
    except ValueError:
        return False


def _term(label, *, year_only=False):
    """Read an explicit year range and/or semester. Reject unrecognised labels."""
    text = unicodedata.normalize("NFKC", str(label or ""))
    text = re.sub(r"\s+", "", text)
    if not text:
        return None, None
    year = None
    match = re.fullmatch(
        r"(20\d\d)(?:[-–—~至/](20\d\d))?(?:学年度|学年|年度)?[-/]?(.*)", text
    )
    if match:
        year, end, text = match.groups()
        if end and int(end) != int(year) + 1:
            raise ValueError("学年范围无效")
    if not text:
        return year, None
    part = re.fullmatch("第?([12一二])(?:学期)?", text)
    if not part or year_only:
        raise ValueError("学期字段格式不明，请核对教务导出表或使用本地文件导入")
    return year, part[1].translate(str.maketrans("一二", "12"))


def _target(folder, supplied):
    config = folder / "profile.json"
    if config.is_symlink():
        raise ValueError("个人配置不能是符号链接")
    saved = None
    if config.exists():
        profile = json.loads(config.read_text(encoding="utf-8-sig"))
        if not isinstance(profile, dict):
            raise ValueError("profile.json 格式无效")
        saved = profile.get("term")
    target = supplied or saved
    if not target and sys.stdin.isatty():
        target = input("本次开课学期（如 2030-2031 学年第一学期）> ").strip()
    if not target or not all(_term(target)):
        raise ValueError("导入课表须给出完整学期，例如 --term '2030-2031 学年第一学期'")
    if saved and _term(target) != _term(saved):
        raise ValueError("指定学期与 profile.json 不一致，请分学期使用不同目录")
    return target


def _check_term(report, expected, confirmed):
    if report["kind"] == "grades":
        return
    year, part = _term(report["term"])
    other, _ = _term(report["year"], year_only=True)
    if year and other and other != year:
        raise ValueError("导出表的学年和学期互相矛盾")
    source = year or other, part
    if (
        not expected
        or not all(_term(expected))
        or any(a and a != b for a, b in zip(source, _term(expected), strict=True))
    ):
        raise ValueError("导出表与指定学期不一致")
    if not all(source):
        if not confirmed:
            raise ValueError(
                "导出表缺少完整学年或学期。请本人核对页面学期后加 --confirm-term 再导出"
            )
        report["warnings"].append("导出表未列完整学期，使用本人核对的目标学期")


def _check_schema(path, kind, extension):
    fmt, tables = _tables(path)
    if fmt not in _FORMATS.get(extension, set()):
        raise ValueError("文件格式与扩展名不符")
    rows, i, fields = _select(tables, kind)
    keys = {_header(x) for x in rows[i]} - {None}
    if kind != "grades" and {"成绩", "绩点"} & keys:
        raise ValueError("成绩表不能作为课表")
    if kind == "enrolled" and "状态" not in fields and {"人数", "容量"} & keys:
        raise ValueError("含班次人数且无选中状态，无法确认是个人已选明细")
    if kind == "offerings" and {"学号", "姓名"} & keys:
        raise ValueError("含学生身份列，无法确认是全校任务")


def _with_term(staged, kind, term, section_codes):
    """Keep the checked semester available for later localdata.check_term calls."""
    year, semester = _term(term)
    result = staged.with_name("dated.csv")
    with (
        staged.open(encoding="utf-8-sig", newline="") as source,
        result.open("w", encoding="utf-8-sig", newline="") as target,
    ):
        if kind == "enrolled":
            columns = ["班号", "课程代码"]
            rows = (
                [serial, section_codes.get(serial, "")] for serial in json.load(source)
            )
        else:
            rows = csv.reader(source)
            columns = next(rows)
        writer = csv.writer(target)
        writer.writerow([*columns, "学年", "学期"])
        writer.writerows([*row, year, semester] for row in rows)
    return result


def store(path, folder, kind, extension, term=None, confirmed=False):
    """Only validated, normalized data crosses from the browser into the workspace."""
    root = private_dir(folder)
    if kind not in _KINDS or extension not in _FORMATS:
        raise ValueError("只接收指定类型的教务导出表格")
    with tempfile.TemporaryDirectory(prefix=".portal-", dir=root) as work:
        staged = Path(work) / "normalized"
        try:
            report = normalize(path, kind, staged)
            _check_schema(path, kind, extension)
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            raise ValueError(
                "下载表格与所选类型或格式不符，请核对导出列、格式和学期。可改用本地文件导入"
            ) from exc
        if kind != "grades":
            term = _target(root, term)
            _check_term(report, term, confirmed)
            staged = _with_term(staged, kind, term, report.get("section_codes", {}))
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        out = root / f"{kind}-{stamp}.csv"
        if out.exists() or out.is_symlink():
            raise ValueError("目标文件已存在，请稍后重试")
        staged.chmod(0o600)
        os.replace(staged, out)
    return {
        "文件": out.name,
        "类型": _KINDS[kind],
        "目标学期": term,
        "记录数": report["rows"],
        "提示": report["warnings"],
    }


def _profile(folder, remember):
    if not remember:
        return ""
    folder = private_dir(folder)
    profile = folder / ".browser"
    if profile.is_symlink() or private_dir(profile) != profile:
        raise ValueError("专用浏览器目录不能链接到其他目录")
    profile.mkdir(mode=0o700, exist_ok=True)
    return str(profile)


async def _launch(engine, profile, temporary, browser, playwright_error):
    channels = ("chrome", "msedge", "chromium") if browser == "auto" else (browser,)
    for channel in channels:
        try:
            return await engine.launch_persistent_context(
                user_data_dir=profile,
                headless=False,
                channel=None if channel == "chromium" else channel,
                accept_downloads=True,
                downloads_path=temporary,
            )
        except playwright_error:
            pass
    raise ValueError(
        "无法打开有界面浏览器。请检查本机 Chrome 或 Edge、桌面权限及专用目录是否正被占用"
    )


async def _receive(ctx, temp, options):
    pending = asyncio.get_running_loop().create_future()

    def receive(download):
        if not pending.done():
            # Capture initiating origin immediately, before any subsequent navigation.
            pending.set_result(
                (download, trusted(download.page.url) and trusted(download.url))
            )

    def closed(*_):
        if not pending.done():
            pending.set_result(None)

    ctx.on("close", closed)
    ctx.on("page", lambda new: new.on("download", receive))
    for tab in ctx.pages:
        tab.on("download", receive)
    page = ctx.pages[0] if ctx.pages else await ctx.new_page()
    await page.goto(_PORTAL, wait_until="commit", timeout=45000)
    print(
        f"请在浏览器中本人登录或扫码，确认学期，手动导出{_KINDS[options.kind]}。只接收下一份下载。请勿在终端或聊天中输入凭据。",
        file=sys.stderr,
        flush=True,
    )
    event = await asyncio.wait_for(pending, timeout=options.timeout)
    if not event:
        raise ValueError("浏览器已关闭，没有导入")
    download, allowed = event
    ext = Path(download.suggested_filename).suffix.lower()
    if not allowed or ext not in _FORMATS:
        await download.cancel()
        raise ValueError(
            "来源或扩展名未通过检查，仅支持上财门户和教务系统的 HTTPS 表格下载"
        )
    path = await asyncio.wait_for(download.path(), timeout=120)
    if not path or path.is_symlink() or path.resolve().parent != Path(temp).resolve():
        raise ValueError("无法验证临时下载文件")
    return store(
        path, options.workspace, options.kind, ext, options.term, options.confirm_term
    )


async def _browser(options):
    try:
        from playwright.async_api import Error, async_playwright
    except ImportError as exc:
        raise ValueError(
            "可选浏览器助手需要 Playwright。请在本机安装 playwright，或直接传入已导出的本地文件"
        ) from exc
    profile = _profile(options.workspace, options.remember)
    try:
        with tempfile.TemporaryDirectory(prefix="sufe-download-") as temp:
            async with async_playwright() as pw:
                context = await _launch(
                    pw.chromium, profile, temp, options.browser, Error
                )
                try:
                    return await _receive(context, temp, options)
                finally:
                    await context.close()
    except Error as exc:
        # Playwright errors may contain URLs, ticket parameters or local paths.
        raise ValueError(
            "本机浏览器无法完成门户访问或下载。请检查校园网络、登录状态和浏览器窗口"
        ) from exc


def main(args):
    parser = argparse.ArgumentParser(
        description="打开本机上财门户，由本人登录并手动导出一张表"
    )
    parser.add_argument(
        "--workspace", required=True, type=Path, help="每人每学期单独使用的本地私有目录"
    )
    parser.add_argument(
        "--kind", choices=list(_KINDS), help="选择要导入的表，留空时在本人终端选择"
    )
    parser.add_argument("--term", help="开课学期，也可在 profile.json 中填写")
    parser.add_argument(
        "--confirm-term",
        action="store_true",
        help="本人已核对页面学期，仅用于表中学期信息不完整时",
    )
    parser.add_argument(
        "--remember",
        action="store_true",
        help="在私人目录的 .browser 中保留专用浏览器状态",
    )
    parser.add_argument(
        "--browser", choices=["auto", "chrome", "msedge", "chromium"], default="auto"
    )
    parser.add_argument(
        "--timeout", type=int, default=600, help="等待下载的秒数，默认 600 秒"
    )
    opts = parser.parse_args(args)
    try:
        if not opts.kind and sys.stdin.isatty():
            value = input(
                "本次导出 1 成绩明细、2 全校任务、3 个人已选课程，输入序号 > "
            ).strip()
            opts.kind = dict(zip("123", _KINDS, strict=True)).get(value)
        if opts.kind not in _KINDS:
            raise ValueError("请明确指定 --kind grades、offerings 或 enrolled")
        if opts.timeout <= 0:
            raise ValueError("等待时间应大于零")
        opts.workspace = private_dir(opts.workspace)
        opts.term = (
            None if opts.kind == "grades" else _target(opts.workspace, opts.term)
        )
        opts.workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
        result = asyncio.run(_browser(opts))
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (EOFError, KeyboardInterrupt):
        print("本人已取消操作", file=sys.stderr)
        return 130
    except asyncio.TimeoutError:  # noqa: UP041 - separate exception on Python 3.10
        print("等待导出超时，请重新运行", file=sys.stderr)
    except (OSError, UnicodeError, json.JSONDecodeError):
        print(
            "无法读取配置、临时文件或写入个人目录，请核对本地文件权限及格式",
            file=sys.stderr,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
    return 2
