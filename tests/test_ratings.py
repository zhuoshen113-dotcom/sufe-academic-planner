"""Only fabricated instructor identifiers and offline responses are used here."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import ratings as r


def entry(course="DEMO1"):
    t = {
        "name": "示例甲",
        "score": None,
        "votes": None,
        "status": "暂无评价",
        "feedback": "",
    }
    return {"示例甲": [{"code": course, "teachers": [t]}]}, t


HEADER = "教师,学院,课程代码,教师总评,评分人数,同课反馈,来源链接,查询日期\n"
PAGE = r.SITE + "/Detail/tsearch.php?tid=aaa"
ROWS = [("示例甲", "演示学院", "4.5", 3, PAGE)]
DUPLICATES = ROWS + [
    ("示例甲", "其他学院", "4.0", 8, r.SITE + "/Detail/tsearch.php?tid=bbb")
]
TABLE = """<table><tr><th>姓名</th><th>学院</th><th>评分</th><th>评分人数</th></tr>
<tr><td><a href="/Detail/tsearch.php?tid=aaa">示例甲</a></td><td>演示学院</td><td>4.5</td><td>3</td></tr></table>"""


class RatingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.csv = self.directory / "ratings.csv"

    def test_public_listing_only(self):
        data, t = entry("")
        with (
            patch.object(
                r,
                "_read",
                side_effect=["User-agent: *\nDisallow: /*?*\nCrawl-delay: 4", TABLE],
            ) as read,
            patch.object(r.time, "sleep") as sleep,
        ):
            meta = r.enrich(data, refresh=True)
        self.assertEqual(meta["更新状态"], "联网成功")
        sleep.assert_called_once_with(4)
        self.assertEqual(
            [arg.args[0] for arg in read.call_args_list],
            [r.SITE + "/robots.txt", r.LIST],
        )
        self.assertEqual(t["score"], "4.5")
        self.assertEqual(t["source"], PAGE)
        self.assertEqual(t["status"], "仅姓名匹配")
        self.assertIn("sample_warning", t)

    def test_denied_or_incomplete(self):
        for rule in ["/", "/home/", "/*list.php$"]:
            with patch.object(
                r, "_read", return_value="User-agent: *\nDisallow: " + rule
            ) as read:
                self.assertEqual(
                    r.enrich(entry()[0], refresh=True)["更新状态"], "联网失败"
                )
                self.assertEqual(read.call_count, 1)
        for doc in [
            TABLE[:-8],
            "<form>登录</form>",
            TABLE.replace("评分人数", "人气"),
            TABLE.replace("/Detail", "https://example.invalid/Detail"),
        ]:
            with self.assertRaises(ValueError):
                r._parse(doc)

    def test_local_only_correct_course(self):
        self.csv.write_text(
            HEADER + "示例甲,演示学院,demo1,4.2,9,模拟反馈,,2026-01-01\n",
            encoding="utf-8-sig",
        )
        data, t = entry()
        other, teacher = entry("DEMO2")
        data["另一课"] = other["示例甲"]
        with patch.object(r, "_fetch", side_effect=AssertionError):
            self.assertEqual(r.enrich(data, ratings=self.csv)["更新状态"], "未联网")
        self.assertEqual(t["score"], "4.2")
        self.assertEqual(t["feedback"], "模拟反馈")
        self.assertIsNone(teacher["score"])
        self.assertFalse(teacher["feedback"])
        no_course, teacher = entry("")
        r.enrich(no_course, ratings=self.csv)
        self.assertEqual(teacher["local_course_records"][0]["course_code"], "DEMO1")
        self.assertFalse(teacher["feedback"])

    def test_missing_inputs_and_unrated(self):
        for line in [
            "示例甲,,,4,,笔记,,",
            "示例甲,,,,,笔记,,",
            "示例甲,,DEMO1,9,8,,,",
            "示例甲,,DEMO1,4,8,,https://example.invalid,",
        ]:
            self.csv.write_text(HEADER + line + "\n", encoding="utf8")
            with self.assertRaises(ValueError):
                r.enrich(entry()[0], ratings=self.csv)
        self.assertEqual(
            r._parse(TABLE.replace(">4.5<", "><").replace(">3<", "><"))[0][2:4],
            (None, 0),
        )

    def test_name_ambiguity(self):
        data, t = entry()
        with patch.object(r, "_fetch", return_value=DUPLICATES):
            r.enrich(data, refresh=True)
            self.assertIsNone(t["score"])
            self.assertIn("同名", t["status"])
            self.assertEqual(len(t["rating_pages"]), 2)
            self.csv.write_text(
                HEADER + "示例甲,演示学院,DEMO1,,,虚构评语,,\n", encoding="utf8"
            )
            r.enrich(data, ratings=self.csv, refresh=True)
            self.assertEqual(t["source"], PAGE)
            self.assertEqual(t["feedback"], "虚构评语")

    def test_cache_recent_or_failed(self):
        with patch.object(r, "_fetch", return_value=ROWS) as fetch:
            r.enrich(entry()[0], cache=self.directory, refresh=True)
            meta = r.enrich(entry()[0], cache=self.directory, refresh=True)
            self.assertEqual(fetch.call_count, 1)
            self.assertIn("缓存", meta["更新状态"])
        file = self.directory / "sufe-teacher-ratings.json"
        doc = json.loads(file.read_text(encoding="utf8"))
        doc["checked_at"] = "2020-01-01T00:00:00+08:00"
        file.write_text(json.dumps(doc), encoding="utf8")
        saved = file.read_bytes()
        data, t = entry()
        with patch.object(r, "_fetch", side_effect=TimeoutError):
            meta = r.enrich(data, refresh=True, cache=self.directory)
        self.assertEqual(meta["更新状态"], "联网失败")
        self.assertEqual(meta["来源"], "本地缓存")
        self.assertEqual(file.read_bytes(), saved)
        self.assertEqual(t["score"], "4.5")
        self.assertEqual(t["rating_date"], doc["checked_at"])
        with self.assertRaises(ValueError):
            r.enrich(data, cache=r.ROOT / "private")
