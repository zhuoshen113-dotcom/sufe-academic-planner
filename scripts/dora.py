"""Bounded, read-only SUFE post checks. No query terms or local files are sent."""

import os
from http.client import HTTPException

import run
from doraspider.core import HOST, Problem, Scan, display


def refresh(pages: int = 1) -> tuple[dict, dict]:
    """Collect only the current response in memory. Discard partial runs on failure."""
    if type(pages) is not int or not 1 <= pages <= 3:
        raise ValueError("联动校圈查询仅支持 1–3 页。")
    scan = Scan({}, pages=pages, days=30, details=0)
    meta = {
        "source": "online",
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
        client = run.Client()
        client.check_policy()
        meta["stage"] = "list"
        run.sync(scan, client.fetch)
    except run.AccessProblem as exc:
        if exc.category.startswith("policy_"):
            meta["stage"] = "policy"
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
            in_range_this_run=len(scan.items),
            skipped=scan.skipped,
            stop=scan.reason,
        )
        return meta, scan.items
    meta["stop"] = meta["message"]
    return meta, {}


def doctor(online: bool = False) -> dict:
    """Expose connectivity diagnostics only, even when posts are available."""
    report = {
        "host": HOST,
        "online": online,
        "https_proxy_configured": bool(
            os.getenv("https_proxy") or os.getenv("HTTPS_PROXY")
        ),
    }
    if online:
        status, _ = refresh(pages=1)
        report.update(status)
    else:
        report.update(
            ok=None,
            stage="local",
            category="offline",
            message="仅检查本机配置。使用 doctor --online 测试站点规则和一页上财列表。",
        )
    return report
