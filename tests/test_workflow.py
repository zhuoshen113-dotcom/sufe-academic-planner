"""Public tests use only synthetic inputs. No network or portal credentials required."""

import json
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO = (
    "--offerings",
    "examples/demo.csv",
    "--term",
    "演示",
    "--as-of",
    "示例",
    "--base",
    "0001",
)


def cli(*args, fail=False):
    proc = subprocess.run(
        [sys.executable, "scripts/workflow.py", *args],
        cwd=ROOT,
        capture_output=True,
        check=False,
        encoding="utf-8",
    )
    if fail:
        if proc.returncode != 2:
            raise AssertionError(proc.stdout + proc.stderr)
        return proc.stderr
    if proc.returncode:
        raise AssertionError(proc.stderr)
    return proc.stdout if args[0] == "sync" else json.loads(proc.stdout)


class Workflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_defaults(self):
        result = cli("--only", "audit")
        self.assertIsNone(result["学位绩点"]["当前GPA"])
        self.assertIsNone(result["模块差额合计"])
        self.assertFalse(result["模块"])
        self.assertIsNone(result["培养计划"])
        self.assertEqual(result["重点课程"], {})
        self.assertIn("未提供开课表", cli("--query", "中微", fail=True))

    def test_compare(self):
        q = "中微 MNY MNB"
        teachers = cli(*DEMO, "--query", q)["同课教师"][q][0]["teachers"]
        rows = {t["initials"]: t["sections"][0] for t in teachers}
        self.assertEqual(set(rows), {"MNB", "MNY"})
        self.assertEqual(rows["MNB"]["conflicts"], ["0001"])
        self.assertTrue(rows["MNY"]["full"])
        self.assertFalse(rows["MNY"]["conflicts"])

    def test_fit_and_vacancy(self):
        args = (*DEMO, "--scope", "all", "--fit")
        self.assertEqual([x["班号"] for x in cli(*args)["候选"]], ["0002", "0004"])
        self.assertEqual([x["班号"] for x in cli(*args, "--vacant")["候选"]], ["0004"])

    def test_swap(self):
        doc = cli(*DEMO, "--base", "0001,0003", "--add", "0002")
        self.assertEqual(doc["试排"]["模拟移除"], ["0003"])
        self.assertEqual(doc["试排"]["新增满员"], ["0002"])
        self.assertEqual(doc["试排"]["冲突班号"], [])
        self.assertEqual(doc["原课表"]["冲突班号"], [["0001", "0003"]])

    def test_retake(self):
        f = self.tmp / "scores.csv"
        f.write_text(
            "课程代码,学分,成绩\nECONB1101,3,59\nECONB1101,3,85\nX,1,通过\nY,2,待出分\n",
            encoding="utf-8",
        )
        r = cli("--only", "audit", "--plan", "examples/demo-plan.csv", "--grades", f)
        self.assertEqual(r["模块"]["基础模块"]["按代码匹配"], 3)
        self.assertEqual(r["学位绩点"]["当前GPA"], 1.85)
        self.assertEqual(r["待出分或未识别"], ["Y"])
        self.assertIn("通过", cli(*DEMO, "--grades", f, "--add", "0002", fail=True))

    def test_profile(self):
        f = self.tmp / "profile.json"
        f.write_text(
            json.dumps(
                {"gpa": 2.4, "weight": 100, "future": 20, "modules": {"基础模块": 2}}
            )
        )
        r = cli("--only", "audit", "--plan", "examples/demo-plan.csv", "--profile", f)
        self.assertEqual(r["模块"]["基础模块"]["确认差额"], 3)
        self.assertEqual(r["学位绩点"]["假设未来均绩对应累计GPA"]["3"], 2.5)
        self.assertIsNone(r["模块差额合计"])

    def test_snapshot_is_data_only(self):
        path = self.tmp / "snapshot.zip"
        catalog = json.loads((ROOT / "doraspider/catalog.json").read_text("utf-8"))
        catalog.update(
            term="模拟",
            date="示例",
            courses=[
                [
                    "TEST",
                    "示例课",
                    "0007",
                    ["示例甲"],
                    "周三 1-2 [1-10]",
                    "8",
                    "9",
                    "2",
                    [],
                ]
            ],
            teachers={"示例甲": {"i": "SLJ", "pages": []}},
            enrolled=["0007"],
        )
        with zipfile.ZipFile(path, "w") as bundle:
            bundle.writestr(
                "sufe-academic-planner/doraspider/catalog.json", json.dumps(catalog)
            )
            bundle.writestr(
                "sufe-academic-planner/references/cohort.json",
                json.dumps({"groups": {"0007": ["TEST", "", ""]}}),
            )
            bundle.writestr("sufe-academic-planner/run.py", "raise AssertionError()")
        self.assertEqual(cli("--snapshot", path)["试排"]["总学分"], 2)
        self.assertEqual(cli("--snapshot", path, *DEMO)["模拟班号"], ["0001"])

    def test_local_posts(self):
        f = self.tmp / "posts.json"
        f.write_text(
            json.dumps(
                {
                    "data": {
                        "posts": [
                            {
                                "id": 1234,
                                "school_id": 16,
                                "createtime": int(time.time()) - 100,
                                "name": "我上过中微 MNY 老师的课",
                            }
                        ]
                    }
                }
            )
        )
        dest = self.tmp / "out"
        cli("sync", "--input", f, "--output", dest)
        result = cli(*DEMO, "--query", "中微 MNY", "--posts", dest)
        self.assertEqual(result["校圈"]["线索"][0]["names"], ["模拟乙"])
        cli("sync", "--demo", "--output", self.tmp / "demo")
        self.assertIn(
            "演示",
            cli(*DEMO, "--query", "中微", "--posts", self.tmp / "demo", fail=True),
        )

    def test_public_data(self):
        d = json.loads((ROOT / "doraspider/catalog.json").read_text("utf8"))
        for k in ("enrolled", "courses", "teachers", "priority", "notes"):
            self.assertFalse(d[k])
        self.assertFalse(
            json.loads((ROOT / "references/cohort.json").read_text("utf8"))["groups"]
        )
