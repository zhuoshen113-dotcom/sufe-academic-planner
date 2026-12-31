"""Integration tests for the standalone skill. All names and inputs are synthetic."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from test_workflow import ROOT, cli


class Integration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.args = ("--workspace", self.folder)
        self.profile = self.folder / "profile.json"
        self.write(
            "profile.json",
            json.dumps(
                {"term": "2030-2031 学年第一学期", "major": "演示专业", "cohort": "25"}
            ),
        )
        shutil.copyfile(ROOT / "examples/demo-plan.csv", self.folder / "培养计划.csv")
        shutil.copyfile(ROOT / "examples/demo.csv", self.folder / "全校任务.csv")
        self.write("已选课程.csv", "班号,课程代码\n1,TEST001\n")

    def write(self, name, content):
        target = self.folder / name
        target.write_text(content, encoding="utf-8-sig")
        return target

    def test_private_folder(self):
        initial = self.profile.read_bytes()
        cli("init", *self.args)
        self.assertEqual(self.profile.read_bytes(), initial)
        self.assertIn(
            "仓库", cli("init", "--workspace", ROOT / "should-not-exist", fail=True)
        )
        self.write(".git", "gitdir: example\n")
        self.assertIn("仓库", cli("init", *self.args, fail=True))

    def test_switches_and_crosswalk(self):
        self.write("成绩单.csv", "课程代码,课程编号,学分,成绩\nTEST001,000001,2,85\n")
        doc = cli(*self.args, "--scope", "class", "--fit", "--want", "ECONB1101")
        self.assertEqual(doc["候选总数"], 2)
        self.assertEqual(doc["毕业与学位"]["模块"]["基础模块"]["按代码匹配"], 2)
        self.assertNotIn("section_codes", str(doc))
        self.assertEqual(doc["组合试排"]["方案"][0]["模拟增加"], ["0004"])
        self.assertEqual(doc["组合试排"]["方案"][1]["新增满员"], ["0002"])
        doc = cli(*self.args, "--max-credits", "3", "--want", "ECONB1101")
        self.assertIn("学分不足", doc["组合试排"]["已选或暂不加入"]["ECONB1101"])
        self.assertIn("不一致", cli(*self.args, "--term", "2030-2", fail=True))
        self.assertIn("仅适用", cli(*self.args, "--major", "另一专业", fail=True))

    def test_numeric_alias_and_art(self):
        self.write("arts.csv", "课程编号\n000001\n")
        r = cli(*self.args, "--base", "", "--scope", "arts", "--want", "000001")
        self.assertEqual(r["候选"][0]["班号"], "0001")
        self.assertEqual(r["组合试排"]["方案"][0]["模拟增加"], ["0001"])
        self.assertEqual(r["同课教师"]["000001"][0]["code"], "TEST001")

    def test_compare_after(self):
        new = self.write("已选课程 (1).csv", "班号,课程代码\n1,TEST001\n2,ECONB1101")
        result = cli(*self.args, "--add", "0002", "--after", new)
        self.assertEqual(result["原课表"]["总学分"], 2)
        self.assertTrue(result["变更清单"]["新课表复核"]["与目标一致"])
        self.assertIn(
            "同一份", cli(*self.args, "--enrolled", new, "--after", new, fail=True)
        )
        self.write("已选课程 (1).csv", "班号,课程代码\n1,OTHER")
        self.assertIn("不一致", cli(*self.args, "--after", new, fail=True))
        self.write("已选课程.csv", "班号,课程代码,学期\n1,TEST001,2030-2")
        self.assertIn("学期不一致", cli(*self.args, "--after", new, fail=True))

    def test_teacher_directory_is_optional(self):
        self.write(
            "ratings.csv",
            "教师,教师总评,评分人数,课程代码,同课反馈\n模拟乙,4.2,5,ECONB1101,虚构反馈\n",
        )
        self.write(
            "校圈摘记.csv",
            "日期,主帖摘要,回复摘要\n2030-01-02,中微 MNY 怎么样？,我上过这门课，练习多。\n",
        )
        self.write("成绩单.csv", "无关数据")
        a = cli(*self.args, "--only", "teachers", "--teacher", "模拟乙")
        t = a["同课教师"]["模拟乙"][0]["teachers"][0]
        self.assertEqual(t["local_course_records"][0]["feedback"], "虚构反馈")
        self.assertNotIn("校圈摘记", a)
        r = cli(*self.args, "--only", "teachers", "--query", "中微 MNY", "--wechat")
        self.assertNotIn("模拟班号", r)
        self.assertEqual(r["微信检索单"]["按课核对"][0]["检索词"][1], "中微 MNY")
        self.assertEqual(r["校圈摘记"]["匹配线索数"], 2)
        self.assertEqual(r["校圈摘记"]["线索"][0]["kind"], "提问求推荐")
        self.assertEqual(r["同课教师"]["中微 MNY"][0]["teachers"][0]["votes"], 5)

    def test_approximate_initials(self):
        self.write(
            "全校任务.csv",
            "班号,课程代码,课程名称,学分,时间,教师\n1,TEST001,演示,2,周一 1-2 [1-16],示例甲",
        )
        teacher = cli(*self.args, "--query", "slj")["同课教师"]["slj"][0]["teachers"][0]
        self.assertIn("估算", teacher["initials_note"])

    def test_offline_doctor(self):
        r = cli("doctor")
        self.assertIsNone(r["ok"])
        self.assertEqual(r["category"], "offline")
        self.assertNotIn("线索", r)
