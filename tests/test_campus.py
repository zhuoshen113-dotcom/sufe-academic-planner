"""Offline campus library, thread search, date semantics and teacher evidence."""

import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from test_workflow import DEMO, cli

from doraspider import archive, library, lookup
from doraspider.core import Problem
from doraspider.items import Post
from scripts import campus, campus_cli

HEADER = "学校编号,主帖编号,日期,主帖摘要,回复摘要\n"
ENTRIES = (
    "16,501,2021-03-15,请问中级微观经济学Ｍ.Ｎ.Ｙ的课怎么样？,我上过这门课，作业多。\n"
    "16,501,2021-03-15,请问中级微观经济学Ｍ.Ｎ.Ｙ的课怎么样？,考试题型固定。\n"
    "16,502,2021-03-16,我上过中微模拟乙老师的课，会点名。,\n"
    "16,503,2021-03-17,想换课 中微 MNY,\n"
    "16,504,2021-03-18,图书馆开门时间,\n"
    "16,505,2021-03-19,不同词 XMNY101 和 testMNY,\n"
    "22,506,2021-03-19,外校内容中微,\n"
)
SMALL_DATA = (
    "pid,school_id,create_time,content,risky,uid,nickname\r\n"
    "81,16,1615737600,中级微观经济学,0,9999,模拟账号\r\n"
    "82,16,1615755600,图书馆,0,1111,另一个账号\r\n"
    "83,16,1615755900,,0,1122,空白账号\r\n"
).encode("utf-8-sig")


class ArchiveResponse(io.BytesIO):
    status = 200

    def geturl(self):
        return archive.URL


class Campus(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.base = ["--workspace", str(self.folder)]
        self.src = self.write("校圈.csv", HEADER + ENTRIES)
        self.load = ["--input", str(self.src)]
        stub = patch.multiple(
            archive,
            SIZE=len(SMALL_DATA),
            DIGEST=hashlib.sha256(SMALL_DATA).hexdigest(),
            ROWS=3,
        )
        stub.start()
        self.addCleanup(stub.stop)

    def write(self, name, text, encoding="utf-8-sig"):
        path = self.folder / name
        path.write_text(text, encoding=encoding, newline="")
        return path

    def execute(self, *args):
        return campus.execute([*self.base, *args])[0]

    def test_history_download_once_and_offline_reuse(self):
        with patch("doraspider.archive.build_opener") as creator:
            f = creator.return_value.open
            f.return_value = ArchiveResponse(SMALL_DATA)
            result = self.execute("--history", "中微")
            self.assertEqual(result["历史库"]["跳过行"], 1)
            self.assertEqual(result["资料库"]["history"]["主帖"], 2)
            self.assertEqual(result["命中条数"], 1)
            self.assertEqual(
                self.execute("--history", "中微")["历史库"]["状态"], "复用本机历史库"
            )
            self.assertEqual(self.execute("图书馆")["命中条数"], 1)
            f.assert_called_once()
            sent = f.call_args.args[0]
            self.assertEqual(sent.full_url, archive.URL)
            self.assertFalse(
                sent.has_header("Cookie") or sent.has_header("Authorization")
            )
        db = (self.folder / "campus/16-history.sqlite3").read_bytes()
        self.assertNotIn("模拟账号".encode(), db)
        self.assertEqual(list(self.folder.glob("*.csv")), [self.src])

    def test_history_file_checksum_and_rollback(self):
        path = self.folder / "sufe_data.csv"
        path.write_bytes(SMALL_DATA[:-1] + b"x")
        r = self.execute("--history-file", str(path), "中微")
        self.assertFalse(r["资料库"])
        self.assertIsNone(r["命中条数"])
        path.write_bytes(SMALL_DATA)
        with patch.object(archive, "ROWS", 8):
            self.assertFalse(
                self.execute("--history-file", str(path), "中微")["资料库"]
            )
        self.assertEqual(
            self.execute("--history-file", str(path), "中微")["命中条数"], 1
        )
        with self.assertRaisesRegex(Problem, "历史库"):
            self.execute("--input", str(path), "中微")

    def test_demo_without_cache_and_shell(self):
        result = self.execute(
            "--demo", "中微 MNY", "--where", "thread", "--kind", "experience"
        )
        self.assertEqual(result["回复命中"], 1)
        self.assertIn("主帖命中", result["结果"][0])
        self.assertFalse((self.folder / "campus").exists())
        with self.assertRaises(Problem):
            self.execute("--demo", "--online", "中微")
        with (
            patch("builtins.input", side_effect=["5", "中微", "", "0"]),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertEqual(campus_cli.interactive(self.folder), 0)
            self.assertIn("虚构演示", out.getvalue())
        self.assertFalse((self.folder / "campus").exists())

    def test_file_encodings_and_dedup(self):
        for enc in ("utf-16", "gb18030", "utf-8"):
            self.src = self.write(
                "笔记.tsv", (HEADER + ENTRIES).replace(",", "\t"), enc
            )
            doc = self.execute("--input", str(self.src), "--save", "中微")
            self.assertEqual(doc["导入"]["主帖"], 5)
            self.assertEqual(doc["导入"]["回复"], 2)
            self.assertEqual(doc["导入"]["跳过行"], 1)
            self.assertEqual(doc["命中条数"], 3)
        self.assertEqual(self.execute("中微", "--literal")["命中条数"], 2)
        self.assertEqual(self.execute("MNY")["命中条数"], 2)
        self.assertEqual(self.execute("中微 MNY", "--exclude", "换课")["命中条数"], 1)
        self.assertEqual(self.execute("中微", "--kind", "experience")["命中条数"], 1)

    def test_thread_scope_stays_with_one_reply(self):
        self.assertEqual(self.execute(*self.load, "中微 作业")["命中条数"], 0)
        row = self.execute(*self.load, "中微 作业", "--where", "thread")["结果"][0]
        self.assertEqual(row["位置"], "回复")
        self.assertIn("主帖片段", row)
        self.assertEqual(
            self.execute(*self.load, "考试 作业", "--where", "thread")["命中条数"], 0
        )
        self.assertEqual(
            self.execute(*self.load, "考试|作业", "--where", "reply")["命中条数"], 2
        )
        self.assertEqual(
            self.execute(*self.load, "考试 作业", "--match", "any")["命中条数"], 2
        )

    def test_exact_days_unknown_and_pagination(self):
        result = self.execute(
            *self.load, "--until", "2021-03-16", "--days", "2", "中微"
        )
        self.assertEqual(result["命中条数"], 2)
        self.assertEqual(result["时间覆盖"]["有主帖的日期数"], 2)
        self.assertTrue(result["时间覆盖"]["截止日有主帖"])
        absent = self.execute(
            *self.load, "--since", "2021-04-01", "--until", "2021-04-04", "中微"
        )
        self.assertIsNone(absent["命中条数"])
        self.assertEqual(absent["时间覆盖"]["最长未见主帖区间"]["天数"], 4)
        self.assertEqual(
            self.execute(*self.load, "不可能的词", "--until", "2021-03-19")["命中条数"],
            0,
        )
        first = self.execute(*self.load, "中微", "--sort", "oldest", "--limit", "1")
        self.assertEqual(first["下一页偏移"], 1)
        self.assertEqual(first["结果"][0]["主帖编号"], "501")
        nxt = self.execute(*self.load, "中微", "--sort", "oldest", "--offset", "1")
        self.assertEqual(nxt["结果"][0]["主帖编号"], "502")
        self.assertIsNone(nxt["下一页偏移"])
        self.assertEqual(self.execute(*self.load, "中微", "--counts")["结果"], [])
        for args in (
            ["--today", "--days", "7"],
            ["--days", "-1"],
            ["--since", "bad"],
            ["--since", "2022-01-01", "--until", "2021-01-01"],
        ):
            with self.assertRaises(Problem):
                self.execute(*self.load, "中微", *args)

    def test_timezones_and_missing_dates(self):
        path = self.write(
            "日记.csv",
            HEADER + "16,100,2021-01-01T16:02:03+00:00,选课,\n16,101,,选课,\n",
        )
        a = ["--input", str(path), "选课"]
        self.assertEqual(self.execute(*a)["命中条数"], 2)
        dated = self.execute(*a, "--since", "2021-01-02", "--until", "2021-01-02")
        self.assertEqual(dated["命中条数"], 1)
        self.assertEqual(dated["结果"][0]["主帖时间"], "2021-01-02 00:02:03")
        self.assertIsNone(self.execute(*a, "--where", "reply")["命中条数"])

    def test_separate_schools_and_missing_marker(self):
        self.execute(*self.load, "--save", "--stats")
        self.execute(*self.load, "--save", "--stats", "--school", "22")
        self.assertEqual(self.execute("外校", "--school", "22")["命中条数"], 1)
        for school in ("16", "上财", "SUFE", "上海财经大学"):
            self.assertEqual(self.execute("外校", "--school", school)["命中条数"], 0)
        for flag in ("--online", "--history"):
            with self.assertRaises(Problem):
                self.execute("中微", "--school", "22", flag)
        path = self.write(
            "摘记.csv", "日期,主帖摘要,回复摘要\n2021-01-01,自编问答,模拟回答\n"
        )
        with self.assertRaisesRegex(Problem, "学校信息"):
            self.execute("自编", "--input", str(path))
        self.assertEqual(
            self.execute("自编", "--input", str(path), "--confirm-school")["命中条数"],
            1,
        )

    def test_json_state_nondisclosure_and_update(self):
        content = "课程心得　微信号 abcDE12345，电话１３８００００００００ demo@example.org https://example.org"
        data = {
            "data": {
                "postDtl": {
                    "id": 515,
                    "school_id": 16,
                    "createtime": 1609920000,
                    "name": content,
                    "nickname": "发帖人甲",
                    "uid": 434343,
                },
                "replies": [
                    {"content": "课程反馈", "post_id": 515},
                    {"content": "隐私回复", "private": True},
                    {"content": "不符", "post_id": 516},
                ],
            }
        }
        path = self.write("帖子.json", json.dumps(data))
        result = self.execute("--input", str(path), "--save", "课程")
        self.assertEqual(result["主帖命中"], 1)
        self.assertEqual(result["回复命中"], 1)
        db = (self.folder / "campus/16-local.sqlite3").read_bytes()
        for k in (
            "发帖人甲",
            "434343",
            "abcDE12345",
            "13800000000",
            "example.org",
            "隐私回复",
            "不符",
        ):
            self.assertNotIn(k.encode(), db)
        other = self.write(
            "更正.jsonl",
            json.dumps(
                {
                    "pid": 515,
                    "school_id": 16,
                    "create_time": 1609920000,
                    "content": "订正文",
                }
            )
            + "\n",
        )
        self.execute("--input", str(other), "--save", "--stats")
        self.assertEqual(self.execute("订正")["命中条数"], 1)
        self.assertEqual(self.execute("课程反馈")["命中条数"], 0)

    def test_incomplete_ingest_rolls_back(self):
        self.execute(*self.load, "--save", "--stats")
        f = self.write(
            "异常.jsonl",
            json.dumps({"pid": 501, "school_id": 16, "content": "错误更新"}) + "\n{bad",
        )
        with self.assertRaises(Problem):
            self.execute("--input", str(f), "--save", "--stats")
        self.assertEqual(self.execute("中微")["命中条数"], 3)
        f = self.write("拒绝.json", json.dumps({"code": 403, "data": {"posts": []}}))
        with self.assertRaises(Problem):
            self.execute("--input", str(f), "--save", "--stats")
        self.assertFalse(self.execute("--school", "77", "--stats")["资料库"])

    def test_sync_folder_and_reject_demo(self):
        path = self.folder / "state.json"
        path.write_text(
            json.dumps(
                {
                    "schema": 1,
                    "source": "import",
                    "records": {
                        "3": {
                            "pid": "3",
                            "content": "教学",
                            "school_id": 16,
                            "create_time": 1615747600,
                            "replies": ["讲义"],
                        }
                    },
                }
            )
        )
        r = self.execute("--input", str(self.folder), "讲义", "--where", "reply")
        self.assertEqual(r["回复命中"], 1)
        path.write_text('{"schema":1,"source":"demo","records":{}}')
        with self.assertRaises(Problem):
            self.execute("--input", str(self.folder), "--save", "--stats")

    def test_cli_bridge_and_no_timetable(self):
        cli("search", *self.base, *self.load, "--save", "--stats")
        query = cli("--campus-dir", self.folder, "--query", "中微")
        self.assertEqual(query["校圈搜索"]["中微"]["命中条数"], 3)
        query = cli(*DEMO, "--campus-dir", self.folder, "--query", "中微 MNY")
        row = query["同课教师"]["中微 MNY"][0]["teachers"][0]["校圈同课线索"]
        self.assertEqual(row["证据分布"], {"同文全名": 1, "仅缩写，待核": 2})
        self.assertNotIn("我上过这门课", str(row))
        person = cli(
            "--teacher", "模拟乙", "--only", "teachers", "--campus-dir", self.folder
        )
        self.assertEqual(
            person["同课教师"]["模拟乙"][0]["teachers"][0]["校圈同名线索"]["命中条数"],
            1,
        )

    def test_ambiguous_initials_with_same_course(self):
        self.execute(*self.load, "--save", "--stats")
        path = self.write(
            "课表.csv",
            "班号,课程代码,课程名称,学分,时间,教师,首字母\n1,A1,中级微观经济学,3,周一 1-2 [1-12],模拟乙,MNY\n2,A1,中级微观经济学,3,周二 1-2 [1-12],模拟一,MNY\n",
        )
        query = cli(
            "--offerings",
            path,
            "--term",
            "演示",
            "--query",
            "中微 MNY",
            "--campus-dir",
            self.folder,
        )
        t = query["同课教师"]["中微 MNY"][0]["teachers"]
        self.assertEqual(len(t), 2)
        for teacher in t:
            entry = teacher["校圈同课线索"]
            self.assertIn("同课缩写重名", entry)
            self.assertNotIn("仅缩写，待核", entry["证据分布"])

    def test_corrupt_cache_symlink_and_repo_guard(self):
        self.execute(*self.load, "--save", "--stats")
        db = self.folder / "campus/16-local.sqlite3"
        db.write_bytes(b"not a database")
        result = self.execute("中微")
        self.assertFalse(result["资料库"])
        self.assertIn("损坏", str(result))
        self.assertEqual(db.read_bytes(), b"not a database")
        with self.assertRaises(ValueError):
            library.directory(Path(__file__).resolve().parent)
        try:
            (self.folder / "campus/16-history.sqlite3").symlink_to(db)
        except OSError:
            self.skipTest("symbolic links disabled")
        with self.assertRaises(Problem):
            self.execute("--stats")

    def test_special_characters_and_bounded_output(self):
        for arbitrary in (
            "' OR 1=1 --",
            "%",
            "_",
            "[.*]",
            '"',
            ";drop table messages;",
        ):
            self.assertEqual(
                self.execute(*self.load, arbitrary, "--literal")["命中条数"], 0
            )
        with library.database(None, 16, "input") as db:
            library.ingest(
                db, [Post("1", "甲" * 225 + "中微" + "乙" * 320, 1609920000)], 16
            )
            q = lookup.Query.parse("中微", {})
            row = lookup.collect(lookup.find({"input": db}, q))["结果"][0]
            self.assertIn("中微", row["片段"])
            self.assertLess(len(row["片段"]), 120)

    def test_newest_local_only_dates_and_page_after_dedup(self):
        self.execute(*self.load, "--save", "--stats")
        small = self.write(
            "补充.csv",
            HEADER
            + "16,504,2021-03-18,图书馆开门时间,\n16,510,,中微日期不详,\n16,511,2021-03-20,中微补充,\n",
        )
        args = ["--input", str(small), "--newest"]
        one = self.execute(*args, "--source", "input")
        self.assertEqual(list(one["资料库"]), ["input"])
        self.assertEqual([h["主帖编号"] for h in one["最新主帖"]], ["511", "504"])
        all_rows = self.execute(*args)
        self.assertEqual(
            [h["主帖编号"] for h in all_rows["最新主帖"]],
            ["511", "505", "504", "503", "502", "501"],
        )
        self.assertTrue(all(h["位置"] == "主帖" for h in all_rows["最新主帖"]))
        page = self.execute(*args, "--offset", "2", "--limit", "2")
        self.assertEqual(page["下一页偏移"], 4)
        self.assertEqual(page["最新主帖"], all_rows["最新主帖"][2:4])
        self.assertNotIn("最新主帖", self.execute(*args, "--counts"))
        self.assertNotIn("最新主帖", self.execute(*args, "--stats"))
        self.assertNotIn("日期不详", campus.summary(one))
        self.assertIn("中微补充", campus.summary(one))
        self.assertEqual(self.execute(*args, "中微")["结果"][0]["主帖编号"], "511")
        self.assertEqual(self.execute(*args, "--today")["最新主帖"], [])
        with self.assertRaises(Problem):
            self.execute("--source", "input", "--newest")
        with self.assertRaises(Problem):
            self.execute(*args, "--source", "input", "--save")

    def test_newest_offline_school_filter_and_blank_template(self):
        self.assertEqual(
            [
                h["主帖编号"]
                for h in self.execute(*self.load, "--newest", "--school", "22")[
                    "最新主帖"
                ]
            ],
            ["506"],
        )
        template = (
            Path(__file__).resolve().parents[1] / "references" / "campus.template.csv"
        )
        self.assertEqual(template.read_text(encoding="utf-8-sig"), HEADER)
        with self.assertRaisesRegex(Problem, "未找到"):
            self.execute("--input", str(template), "--newest")

    def test_failed_or_demo_export_does_not_enter_library(self):
        row = {"school_id": 16, "content": "测试记录", "id": 1}
        for data in [
            {"code": 503, "data": {"posts": [row]}},
            {"data": {"message": "login required", "posts": [row]}},
            [row, {**row, "demo": True}],
        ]:
            with self.subTest(data=data):
                file = self.write("错误.json", json.dumps(data))
                with self.assertRaises(Problem):
                    self.execute("--input", str(file), "--save", "--stats")
                self.assertFalse(self.execute("--stats")["资料库"])
