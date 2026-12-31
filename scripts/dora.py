"""Read public SUFE pages. Only an explicit site_keyword is sent to the list."""

import os
from http.client import HTTPException

import run
from doraspider.core import DEFAULT_TERMS, HOST, Problem, Scan, display
from doraspider.fresh import ORIGIN, FreshScan


def refresh(pages: int = 1) -> tuple[dict, dict]:
    """Collect only the current response in memory. Discard partial runs on failure."""
    if type(pages) is not int or not 1 <= pages <= 3:
        raise ValueError("联动校圈查询仅支持 1–3 页。")
    return collect(pages=pages)


def collect(
    *, pages=1, days=30, details=0, keywords="", site_keyword="", feed="classic"
) -> tuple[dict, dict]:
    """Read one bounded window. Never combine partial scans with an earlier result."""
    if feed not in ("postlist", "classic"):
        raise Problem("不支持的校圈列表类型")
    host = ORIGIN if feed == "postlist" else HOST
    scan_type = FreshScan if feed == "postlist" else Scan
    scan = scan_type(
        {},
        pages=pages,
        days=days,
        details=details,
        keywords=keywords or DEFAULT_TERMS,
        site_keyword=site_keyword,
    )
    meta = {
        "source": "online",
        "feed": feed,
        "rules": host + "/robots.txt",
        "list_requested": False,
        "site_keyword_requested": bool(site_keyword),
        "details": 0,
        "ok": False,
        "stage": "policy",
        "http_status": None,
        "proxy_status": None,
        "checked_at": display(scan.now),
        "latest_in_response": "",
        "pages": 0,
        "days": scan.days,
        "in_range_this_run": 0,
        "skipped": 0,
        "stop": "",
    }
    try:
        client = run.Client(host)
        client.check_policy()
        meta["stage"] = "list"

        def fetch(url):
            meta["list_requested"] = True
            return client.fetch(url)

        run.sync(scan, fetch)
    except run.AccessProblem as exc:
        if exc.category.startswith("policy_"):
            meta["stage"] = "policy"
            if scan.page_count == 0:
                meta["list_requested"] = False
        meta["proxy_status" if exc.category == "proxy" else "http_status"] = exc.status
        meta.update(category=exc.category, message=str(exc))
    except Problem as exc:
        # core.decode and Scan emit fixed diagnostics, never a response body.
        meta.update(category="response_unusable", message=str(exc))
    except (OSError, ValueError, OverflowError, HTTPException):
        # Never echo proxy configuration, paths, or unexpected text from a server.
        meta.update(
            category="connection", message="无法完成连接或读取，请检查网络配置。"
        )
    else:
        message = "已读取校圈上财列表，匹配范围仅限本次响应。"
        if not scan.latest:
            message = "接口返回空列表，无法判断近期是否有新帖。"
        elif scan.now - scan.latest > 48 * 3600:
            message = "响应中的最新主帖已超过 48 小时，请核实时效。"
        meta.update(
            ok=True,
            category="ok" if scan.latest else "empty",
            message=message,
            http_status=200,
            latest_in_response=display(scan.latest),
            pages=scan.page_count,
            details=scan.detail_count,
            in_range_this_run=len(scan.items),
            skipped=scan.skipped,
            stop=scan.reason,
            seen_today=bool(
                scan.latest and display(scan.latest)[:10] == display(scan.now)[:10]
            ),
            skipped_reasons=dict(getattr(scan, "rejected", {})),
        )
        return meta, scan.items
    meta["skipped_reasons"] = dict(getattr(scan, "rejected", {}))
    meta["stop"] = meta["message"]
    return meta, {}


def doctor(online: bool = False, *, feed="classic") -> dict:
    """Expose connectivity diagnostics only, even when posts are available."""
    report = {
        "host": ORIGIN if feed == "postlist" else HOST,
        "online": online,
        "https_proxy_configured": bool(
            os.getenv("https_proxy") or os.getenv("HTTPS_PROXY")
        ),
    }
    if online:
        status, _ = collect(pages=1, feed=feed)
        report.update(status)
    else:
        report.update(
            ok=None,
            stage="local",
            category="offline",
            message="仅检查本机配置。使用 doctor --online 测试站点规则和一页上财列表。",
        )
    return report
