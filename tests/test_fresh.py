"""Simulated public endpoints only. No test requires a network or a user account."""

import io
import json
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from doraspider.core import Problem
from doraspider.fresh import FEED, ORIGIN
from scripts import campus, dora

ALLOW = b"User-agent: *\nAllow: /"
BLOCK = b"User-agent: Googlebot\nDisallow:\n\nUser-agent: *\nDisallow: /\n"
NOW = int(time.time())


class Response(io.BytesIO):
    status = 200
    headers = {}


def page(*posts, **fields):
    return Response(json.dumps({"data": {"posts": posts, **fields}}).encode())


def entry(pid, **fields):
    return {
        "id": pid,
        "school_id": 16,
        "createtime": NOW,
        "name": "中微课示例",
        **fields,
    }


class Fresh(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.opts = ["--workspace", str(self.dir)]
        fake = patch("run.build_opener")
        self.request = fake.start().return_value.open
        self.addCleanup(fake.stop)
        delay = patch("run.time.sleep")
        delay.start()
        self.addCleanup(delay.stop)

    def run_feed(self, fixtures, **kwargs):
        self.request.reset_mock()
        self.request.side_effect = [Response(ALLOW), *fixtures]
        return dora.collect(feed="postlist", **kwargs)

    def test_robots_denial_no_list_no_persistence(self):
        self.request.side_effect = [Response(BLOCK)]
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            code = campus.crawl(self.opts + ["--save", "--today", "中微"])
        self.assertEqual(code, 2)
        report = json.loads(stdout.getvalue())
        self.assertEqual(report["本次联网"]["category"], "policy_denied")
        self.assertFalse(report["本次联网"]["list_requested"])
        self.assertIsNone(report["命中条数"])
        self.request.assert_called_once()
        self.assertEqual(
            self.request.call_args.args[0].full_url, ORIGIN + "/robots.txt"
        )
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_sufe_only_dates_cursor_and_dedup(self):
        report, posts = self.run_feed(
            [
                page(
                    entry(18, school_id=90),
                    entry(17, school_id=None),
                    entry(16, top=1),
                    entry(15),
                    entry(14, createtime=NOW + 900),
                    entry(13, deleted=1),
                    entry(12, top=1),
                ),
                page(entry(15), entry(11, createtime=NOW * 1000), hasMore=False),
            ],
            pages=3,
        )
        self.assertTrue(report["ok"])
        self.assertEqual(list(posts), ["16", "15", "12", "11"])
        self.assertEqual(report["skipped"], 5)
        self.assertEqual(report["pages"], 2)
        urls = [call.args[0].full_url for call in self.request.call_args_list[1:]]
        self.assertTrue(all(url.startswith(FEED + "?") for url in urls))
        params = [parse_qs(urlsplit(url).query, keep_blank_values=True) for url in urls]
        self.assertEqual([x["lastindex"] for x in params], [["-1"], ["15"]])
        self.assertEqual(params[0]["scId"], ["16"])
        self.assertEqual(params[1]["keyword"], [""])

    def test_no_cookies_headers_or_search_terms(self):
        status, _ = self.run_feed([page(entry(7))], keywords="本地关键词")
        self.assertTrue(status["ok"])
        req = self.request.call_args.args[0]
        self.assertNotIn("本地关键词", str(req.headers))
        self.assertFalse({"Cookie", "Authorization"} & set(req.headers))
        self.assertEqual(
            parse_qs(urlsplit(req.full_url).query, keep_blank_values=True)["keyword"],
            [""],
        )
        self.run_feed([page(entry(6))], site_keyword="图书馆")
        req = self.request.call_args.args[0]
        self.assertEqual(parse_qs(urlsplit(req.full_url).query)["keyword"], ["图书馆"])

    def test_same_school_top_level_and_replies(self):
        status, posts = self.run_feed(
            [
                page(
                    entry(
                        7,
                        school_id=None,
                        comments=[
                            {"content": "签到", "post_id": 7},
                            {"content": "错帖", "postId": 42},
                            {"content": "校外", "学校编号": "88"},
                            {"content": "受限", "is_private": 1},
                            {"content": "受限", "已隐藏": "是"},
                            {"content": "他校", "schoolId": 55},
                        ],
                    ),
                    scId=16,
                )
            ]
        )
        self.assertTrue(status["ok"])
        self.assertEqual(posts["7"].replies, ["签到"])
        self.assertFalse(self.run_feed([page(entry(7), scId=99)])[0]["ok"])

    def test_late_failure_is_not_success(self):
        for failure in [
            HTTPError(FEED, 429, "test", {}, io.BytesIO()),
            page(entry(4), needVerify=True),
            Response(b"<html>sign in</html>"),
            Response(b'{"code":403,"data":{"posts":[]}}'),
        ]:
            with self.subTest(failure=type(failure)):
                status, posts = self.run_feed([page(entry(5)), failure], pages=2)
                self.assertFalse(status["ok"])
                self.assertFalse(posts)
                self.assertEqual(status["latest_in_response"], "")
                self.assertEqual(status["in_range_this_run"], 0)

    def test_old_posts_not_passed_off_as_today(self):
        self.request.side_effect = [
            Response(ALLOW),
            page(entry(5, createtime=NOW - 3 * 86400)),
        ]
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(campus.latest(self.opts + ["--save"]), 3)
        old = json.loads(out.getvalue())
        self.assertFalse(old["本次取得今天主帖"])
        self.assertNotIn("中微课示例", out.getvalue())
        self.request.side_effect = [Response(BLOCK)]
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(campus.latest(self.opts + ["--save"]), 2)
        self.assertFalse(json.loads(out.getvalue())["资料库"])
        saved, _ = campus.execute(self.opts + ["--source", "recent", "中微"])
        self.assertEqual(saved["命中条数"], 1)
        self.assertEqual(saved["来源分布"], {"上次保存的公开列表": 1})

    def test_new_posts_and_separate_fallback(self):
        self.request.side_effect = [Response(ALLOW), page(entry(5))]
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(campus.latest(self.opts + ["--save"]), 0)
        self.assertTrue(json.loads(out.getvalue())["本次取得今天主帖"])
        self.request.side_effect = [Response(BLOCK)]
        report, _ = campus.execute(self.opts + ["--online", "--today", "中微"])
        self.assertFalse(report["本次联网"]["ok"])
        self.assertIn("仅查已有资料", report["状态"])
        self.assertNotIn("online", report["资料库"])
        self.assertEqual(report["命中条数"], 1)

    def test_unreadable_or_unverified_is_not_success(self):
        for post in (
            entry(1, name="A" * 64),
            entry(3, school_id=None),
            entry(4, encrypted=True),
            entry(6, name=""),
            entry(7, private=1),
            entry(5, schoolId=99),
        ):
            with self.subTest(post=post["id"]):
                meta, posts = self.run_feed([page(post)], pages=3)
                self.assertFalse(meta["ok"])
                self.assertEqual(self.request.call_count, 2)
                self.assertFalse(posts)
        with self.assertRaises(Problem):
            dora.collect(feed="postlist", details=1)
        with self.assertRaises(Problem):
            dora.collect(feed="other")
        with self.assertRaises(Problem):
            campus.crawl(["--history"])

    def test_crawl_shows_newest_only_from_live_response(self):
        self.request.side_effect = [
            Response(ALLOW),
            page(
                entry(901, createtime=NOW - 86400),
                entry(903),
                entry(902, createtime=NOW - 300),
            ),
        ]
        out = io.StringIO()
        with redirect_stdout(out):
            code = campus.crawl(self.opts + ["--save", "--limit", "2"])
        self.assertEqual(code, 0)
        report = json.loads(out.getvalue())
        self.assertEqual([r["主帖编号"] for r in report["最新主帖"]], ["903", "902"])
        self.assertEqual(report["下一页偏移"], 2)
        self.assertEqual(list(report["资料库"]), ["online"])
        self.request.side_effect = [
            Response(ALLOW),
            page(entry(900, createtime=NOW - 86400 * 5)),
        ]
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(campus.crawl(self.opts + ["--today"]), 3)
        self.assertFalse(json.loads(out.getvalue())["最新主帖"])
        self.request.side_effect = [Response(BLOCK)]
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(campus.crawl(self.opts), 2)
        self.assertFalse(json.loads(out.getvalue())["最新主帖"])
        self.assertNotIn("中微课示例", out.getvalue())

    def test_status_or_school_error_cannot_reuse_returned_rows(self):
        for fields in [
            {"code": 503},
            {"statusCode": 403},
            {"success": "false"},
            {"errcode": 429},
            {"school_id": 79},
            {"message": "Login required"},
        ]:
            with self.subTest(fields=fields):
                payload = {**fields, "data": {"posts": [entry(8)]}}
                status, rows = self.run_feed([Response(json.dumps(payload).encode())])
                self.assertFalse(rows)
                self.assertFalse(status["ok"])
                self.assertEqual(status["category"], "response_unusable")
        status, rows = self.run_feed([page(entry(8), status_code="500")])
        self.assertFalse(status["ok"])
        self.assertFalse(rows)

    def test_today_save_filters_dates_before_persistence(self):
        self.request.side_effect = [
            Response(ALLOW),
            page(entry(997, createtime=NOW - 4 * 86400)),
        ]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(campus.crawl(self.opts + ["--today", "--save"]), 3)
        self.assertFalse((self.dir / "campus").exists())
        self.request.side_effect = [
            Response(ALLOW),
            page(entry(996), entry(998, createtime=NOW - 4 * 86400)),
        ]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(campus.crawl(self.opts + ["--today", "--save"]), 0)
        saved, _ = campus.execute(self.opts + ["--source", "recent", "--newest"])
        self.assertEqual([row["主帖编号"] for row in saved["最新主帖"]], ["996"])
