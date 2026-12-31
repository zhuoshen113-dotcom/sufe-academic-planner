"""SUFE post updates. Python 3.10+, standard library only."""

import argparse
import re
import socket
import ssl
import sys
import time
from fnmatch import fnmatchcase
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import unquote
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser

from doraspider.core import DEFAULT_TERMS, DETAIL, HOST, Problem, Scan, decode
from doraspider.fresh import ORIGIN
from doraspider.storage import load, save, summary

AGENT = "DoraLatest/1.0"
MAX_BODY = 2_000_000


class AccessProblem(Problem):
    """Expose only a controlled diagnostic and, when known, the HTTP status."""

    def __init__(self, category, message, status=None):
        super().__init__(message)
        self.category = category
        self.status = status


def _http_problem(status, headers=None):
    keys = {key.lower() for key in headers or ()}
    if status == 407 or keys.intersection(
        {"proxy-authenticate", "x-mitmproxy-blocked-reason", "x-squid-error"}
    ):
        return AccessProblem(
            "proxy", f"代理返回 HTTP {status}，无法确认站点状态。", status
        )
    if status in (401, 403, 451):
        return AccessProblem(
            "http_denied",
            f"收到 HTTP {status} 访问拒绝，可能来自站点或网关，已停止。",
            status,
        )
    if status == 429:
        return AccessProblem("rate_limited", "HTTP 429 限流，请稍后再试。", status)
    if 300 <= status < 400:
        return AccessProblem("redirect", f"HTTP {status} 跳转，未跟随。", status)
    return AccessProblem("http_error", f"HTTP {status}，没有有效响应。", status)


def _network_problem(exc):
    reason = exc.reason if isinstance(exc, URLError) else exc
    tunnel = re.search(
        r"Tunnel connection failed(?:: (\d{3}))?", str(reason), re.IGNORECASE
    )
    if tunnel:
        status = int(tunnel[1]) if tunnel[1] else None
        return AccessProblem(
            "proxy", "代理未能建立 HTTPS 隧道，未收到目标站响应。", status
        )
    if isinstance(reason, ssl.SSLError):
        return AccessProblem("tls", "TLS 连接或证书校验失败，已停止。")
    if isinstance(reason, socket.gaierror):
        return AccessProblem("dns", "域名解析失败，请检查当前网络。")
    if isinstance(reason, TimeoutError):
        return AccessProblem("timeout", "连接或读取超时，请稍后再试。")
    return AccessProblem("connection", "连接或读取失败，请检查网络和服务状态。")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    def __init__(self, host=HOST):
        if host not in (HOST, ORIGIN):
            raise Problem("数据源无效")
        self.host = host
        self.open = build_opener(NoRedirect()).open
        self.last = None
        self.delay = 2.0
        self.policy = None
        self.disallowed = []

    def read(self, url):
        if not url.startswith(self.host + "/"):
            raise Problem("地址不属于数据源。")
        if self.last is not None:
            time.sleep(max(0, self.delay - (time.monotonic() - self.last)))
        self.last = time.monotonic()
        req = Request(
            url, headers={"User-Agent": AGENT, "Accept": "application/json, text/plain"}
        )
        try:
            with self.open(req, timeout=15) as r:
                if r.status != 200:
                    raise _http_problem(r.status, r.headers)
                body = r.read(MAX_BODY + 1)
        except HTTPError as exc:
            exc.close()
            problem = _http_problem(exc.code, exc.headers)
            if problem.category == "proxy":
                raise problem from exc
            if exc.code in (404, 410) and (
                url.endswith("/robots.txt") or url.startswith(DETAIL + "?")
            ):
                return None
            raise problem from exc
        except (URLError, TimeoutError, OSError, HTTPException) as exc:
            raise _network_problem(exc) from exc
        if len(body) > MAX_BODY:
            raise AccessProblem("too_large", "响应超过 2 MB，已停止。")
        return body

    def check_policy(self):
        self.policy = None
        self.disallowed.clear()
        raw = self.read(self.host + "/robots.txt")
        policy = RobotFileParser()
        if raw is None:
            policy.parse([])
        else:
            try:
                rules = raw.decode("utf-8-sig")
                lines = [line.partition("#")[0].strip() for line in rules.splitlines()]
                if any(lines) and (
                    rules.lstrip().startswith(("<", "{", "["))
                    or not any(
                        re.match(r"user-agent\s*:\s*\S", line, re.IGNORECASE)
                        for line in lines
                    )
                ):
                    raise ValueError
                policy.parse(rules.splitlines())
            except ValueError as exc:
                raise AccessProblem(
                    "policy_invalid", "无法确认站点访问规则，已停止。"
                ) from exc
            # Older RobotFileParser versions miss '*' and '$' and use the first
            # matching prefix. Conservatively respect applicable disallows as well.
            applies = has_rule = False
            for line in lines:
                if not line:
                    continue
                key, _, value = line.partition(":")
                key, value = key.strip().lower(), unquote(value.strip())
                if key == "user-agent":
                    if has_rule:
                        applies = has_rule = False
                    applies |= (
                        value == "*" or value.lower() in AGENT.split("/")[0].lower()
                    )
                else:
                    has_rule = True
                    if applies and key == "disallow" and value:
                        pattern = value[:-1] if value.endswith("$") else value + "*"
                        self.disallowed.append(
                            pattern.replace("[", "[[]").replace("?", "[?]")
                        )
                    if applies and key == "crawl-delay":
                        if not re.fullmatch(r"\d+(?:\.\d+)?", value):
                            raise AccessProblem(
                                "policy_invalid", "无法确认请求间隔，已停止。"
                            )
                        self.delay = max(self.delay, float(value))
        rate = policy.request_rate(AGENT)
        if rate and (not rate.requests or rate.seconds > 60 * rate.requests):
            raise AccessProblem("policy_delay", "请求频率超出本工具支持范围，已停止。")
        self.delay = max(
            self.delay,
            policy.crawl_delay(AGENT) or 0,
            rate.seconds / rate.requests if rate and rate.requests else 0,
        )
        if self.delay > 60:
            raise AccessProblem(
                "policy_delay", "站点要求的请求间隔超过本工具支持范围，已停止。"
            )
        self.policy = policy

    def fetch(self, url):
        if (
            not url.startswith(self.host + "/")
            or self.policy is None
            or not self.policy.can_fetch(AGENT, url)
            or any(
                fnmatchcase(unquote(url[len(self.host) :]), rule)
                for rule in self.disallowed
            )
        ):
            raise AccessProblem("policy_denied", "站点未允许访问该路径，已停止。")
        raw = self.read(url)
        return decode(raw) if raw is not None else None


def sync(scan, fetch):
    job = scan.walk()
    try:
        url = next(job)
        while True:
            data = fetch(url)
            url = job.send(data)
    except StopIteration:
        return scan


def demo(now):
    return {
        "posts": [
            {
                "id": 5002,
                "school_id": 16,
                "createtime": now - 3600,
                "name": "【模拟】请问高数怎么复习？",
                "commentsum": 2,
                "comments": [{"content": "【模拟】建议复习例题。"}],
            },
            {
                "id": 5001,
                "school_id": 16,
                "createtime": now - 7200,
                "name": "【模拟】图书馆开放安排",
                "commentsum": 0,
            },
            {
                "id": 5000,
                "school_id": 17,
                "createtime": now - 8100,
                "name": "【模拟】其他学校",
            },
        ]
    }


def main(args=None):
    parser = argparse.ArgumentParser(
        description="哆啦校圈 · 上财主帖更新，默认读取最近 30 天内的前 5 页。"
    )
    parser.add_argument(
        "--pages", type=int, default=5, help="最多 1–30 页，每页请求 10 条"
    )
    parser.add_argument(
        "--days", type=int, default=30, help="保留在报表中的最近天数，1–365"
    )
    parser.add_argument(
        "--details",
        type=int,
        default=0,
        help="最多补读 0–20 条正文缺失或与选课相关的详情",
    )
    parser.add_argument(
        "--keywords", default=DEFAULT_TERMS, help="覆盖选课线索关键词，以逗号分隔"
    )
    parser.add_argument(
        "--output", type=Path, help="输出文件夹，默认在线、导入、演示相互隔离"
    )
    parser.add_argument(
        "--full", action="store_true", help="即使遇到已收录整页仍在页数上限内继续"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--demo", action="store_true", help="使用模拟内容，完全离线")
    group.add_argument(
        "--input",
        type=Path,
        metavar="JSON",
        help="导入本地获准使用的上财单页 JSON 或目录",
    )
    opts = parser.parse_args(args)
    source = "demo" if opts.demo else "import" if opts.input else "online"
    dest = (
        opts.output
        or Path.home()
        / ".sufe-academic-planner"
        / (
            {"demo": "demo-output", "import": "import-output", "online": "output"}[
                source
            ]
        )
    )
    try:
        from scripts.localdata import private_dir

        dest = private_dir(dest)
        scan = Scan(
            load(dest, source),
            opts.pages,
            opts.days,
            opts.details,
            opts.keywords,
            full=opts.full,
        )
        if opts.demo:
            print("离线示例，内容完全虚构。")
            scan.import_data(demo(scan.now))
            scan.reason = "演示结束"
        elif opts.input:
            files = (
                sorted(opts.input.glob("*.json"))
                if opts.input.is_dir()
                else [opts.input]
            )
            if not files:
                raise Problem("输入文件夹中没有 JSON。")
            for path in files:
                if path.stat().st_size > MAX_BODY:
                    raise Problem("输入单页超过 2 MB。")
                scan.import_data(decode(path.read_bytes()))
            scan.reason = "本地数据导入完成"
        else:
            print(f"正在读取上财最新帖子，最多 {scan.pages} 页。", flush=True)
            client = Client()
            client.check_policy()
            sync(scan, client.fetch)
        report = save(scan, dest, source)
        print(summary(report))
        if scan.latest and scan.now - scan.latest > 48 * 3600:
            print("提醒　本次最新帖距今已超过 48 小时，请核实数据时效。")
        print("结果目录　" + str(dest.resolve()))
        return 0
    except (Problem, OSError, ValueError) as exc:
        print(
            f"更新失败　{exc}\n本次未确认成功，请勿将旧文件当作本次新结果。",
            file=sys.stderr,
        )
        return 2
    except KeyboardInterrupt:
        print("操作中止。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
