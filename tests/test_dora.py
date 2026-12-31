"""Dora diagnostics use only synthetic, in-memory HTTP responses."""

import io
import json
import socket
import ssl
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from doraspider.core import HOST, LIST
from scripts.dora import doctor, refresh

ALLOW = b"User-agent: *\nAllow: /\n"
SECRET = "not-for-the-report"


class Response(io.BytesIO):
    status = 200
    headers = None


def page(pid, age=60):
    row = {
        "id": pid,
        "school_id": 16,
        "name": SECRET,
        "createtime": int(time.time()) - age,
        "comments": [{"content": "模拟回复"}],
    }
    return Response(json.dumps({"data": {"posts": [row]}}).encode())


def error(status, headers=None):
    return HTTPError(SECRET, status, SECRET, headers or {}, io.BytesIO(SECRET.encode()))


class Dora(unittest.TestCase):
    def setUp(self):
        opener = patch("run.build_opener")
        self.open = opener.start().return_value.open
        self.addCleanup(opener.stop)
        for name in ("run.time.sleep", "run.load", "run.save"):
            p = patch(name)
            mocked = p.start()
            self.addCleanup(p.stop)
            if name != "run.time.sleep":
                self.addCleanup(mocked.assert_not_called)

    def test_offline_and_limits(self):
        with patch.dict("os.environ", {"HTTPS_PROXY": SECRET}):
            report = doctor()
        self.assertTrue(report["https_proxy_configured"])
        self.assertNotIn(SECRET, json.dumps(report))
        self.assertIsNone(report["ok"])
        for pages in (0, -1, 4, 1.2, True, "2"):
            with self.assertRaises(ValueError):
                refresh(pages)
        self.open.assert_not_called()

    def test_doctor_gets_one_page_without_exposing_posts(self):
        self.open.side_effect = [Response(ALLOW), page(9)]
        report = doctor(online=True)
        self.assertTrue(report["ok"])
        self.assertNotIn(SECRET, json.dumps(report))
        self.assertIn("latest_in_response", report)
        self.assertEqual(report["in_range_this_run"], 1)
        policy, first = [call.args[0] for call in self.open.call_args_list]
        self.assertEqual(policy.full_url, HOST + "/robots.txt")
        self.assertTrue(first.full_url.startswith(LIST + "?"))
        self.assertEqual(first.get_method(), "GET")
        self.assertIsNone(first.data)
        self.assertFalse(
            first.has_header("Authorization") or first.has_header("Cookie")
        )
        query = parse_qs(urlsplit(first.full_url).query, keep_blank_values=True)
        self.assertEqual(query["keyword"], [""])
        self.assertEqual(query["scId"], ["16"])
        self.assertEqual(query["lastindex"], ["-1"])

    def test_policy_stops_before_list(self):
        for raw, category in [
            (b"User-agent: *\nDisallow: /", "policy_denied"),
            (b"User-agent: *\nDisallow: /*?*", "policy_denied"),
            (b"User-agent: *\nCrawl-delay: 120", "policy_delay"),
            (b"<html>Login</html>", "policy_invalid"),
            (b"Access denied", "policy_invalid"),
        ]:
            with self.subTest(category=category):
                self.open.reset_mock()
                self.open.side_effect = [Response(raw)]
                meta, posts = refresh()
                self.assertFalse(meta["ok"])
                self.assertEqual(meta["stage"], "policy")
                self.assertEqual(meta["category"], category)
                self.assertFalse(posts)
                self.open.assert_called_once()

    def test_proxy_and_http_denials_are_distinct(self):
        for failure, category, status, proxy_status in [
            (URLError("Tunnel connection failed: 403 " + SECRET), "proxy", None, 403),
            (error(407), "proxy", None, 407),
            (error(403, {"X-Mitmproxy-Blocked-Reason": SECRET}), "proxy", None, 403),
            (error(403), "http_denied", 403, None),
            (error(429), "rate_limited", 429, None),
            (error(302), "redirect", 302, None),
            (error(500), "http_error", 500, None),
            (URLError(socket.gaierror(SECRET)), "dns", None, None),
            (URLError(ssl.SSLError(SECRET)), "tls", None, None),
            (TimeoutError(SECRET), "timeout", None, None),
        ]:
            with self.subTest(category=category):
                self.open.side_effect = [failure]
                report = doctor(online=True)
                self.assertEqual(report["category"], category)
                self.assertEqual(report["http_status"], status)
                self.assertEqual(report["proxy_status"], proxy_status)
                self.assertFalse(report["ok"])
                self.assertNotIn(SECRET, json.dumps(report))

    def test_partial_results_and_denial_bodies_are_discarded(self):
        for failure in (
            error(403),
            Response(b'{"code":401,"message":"not-for-the-report"}'),
            Response(b"<html>not-for-the-report</html>"),
        ):
            self.open.side_effect = [Response(ALLOW), page(5), failure]
            meta, posts = refresh(3)
            self.assertFalse(meta["ok"])
            self.assertEqual(meta["stage"], "list")
            self.assertFalse(meta["latest_in_response"])
            self.assertFalse(posts)
            self.assertNotIn(SECRET, json.dumps(meta))

    def test_pagination_without_detail_requests(self):
        self.open.side_effect = [error(404), page(5), page(4), page(3)]
        meta, posts = refresh(3)
        self.assertTrue(meta["ok"])
        self.assertEqual(meta["pages"], 3)
        self.assertEqual(list(posts), ["5", "4", "3"])
        self.assertEqual(posts["5"].replies, ["模拟回复"])
        self.assertEqual(self.open.call_count, 4)

    def test_empty_or_old_data_does_not_claim_freshness(self):
        self.open.side_effect = [Response(ALLOW), Response(b'{"data":{"posts":[]}}')]
        meta, posts = refresh()
        self.assertEqual(meta["category"], "empty")
        self.assertFalse(posts)
        self.open.side_effect = [Response(ALLOW), page(7, age=31 * 86400)]
        meta, posts = refresh()
        self.assertIn("48", meta["message"])
        self.assertTrue(meta["latest_in_response"])
        self.assertFalse(posts)
