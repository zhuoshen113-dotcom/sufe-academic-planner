"""Check local curriculum selection, source validation, and credit attribution."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from audit import PLAN, TARGETS, audit, clear_plan, configure_plan, identity, module

DEMO = ROOT / "examples/demo-plan.csv"


class Plans(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(configure_plan)
        self.path = Path(tmp.name)
        self.plan = {
            "cohort": "25级",
            "major": "演示专业",
            "targets": {"基础": 3, "方向课": 2},
            "courses": [
                {
                    "code": "TESTA（001100）",
                    "name": "演示甲",
                    "credits": 3,
                    "module": "基础",
                    "required": True,
                },
                {
                    "code": "TESTB",
                    "number": "001101",
                    "name": "演示乙",
                    "credits": 2,
                    "module": "方向课",
                    "required": True,
                    "direction": "示范",
                },
            ],
        }

    def save(self, filename, text):
        path = self.path / filename
        path.write_text(text, encoding="utf-8-sig")
        return path

    def json_plan(self):
        return self.save("plan.json", json.dumps(self.plan, ensure_ascii=False))

    def test_public_files_have_no_preselected_plan(self):
        cohort = json.loads((ROOT / "references/cohort.json").read_text("utf-8"))
        self.assertEqual(cohort, {"plan": {}, "art": {}, "groups": {}})
        profile = json.loads(
            (ROOT / "references/profile.example.json").read_text("utf-8")
        )
        self.assertEqual(profile["modules"], {})
        self.assertTrue(
            all(value is None for key, value in profile.items() if key != "modules")
        )

    def test_mismatch_never_reuses_previous_plan(self):
        for options in [
            {"plan_path": DEMO, "major": "另一专业"},
            {"plan_path": DEMO, "cohort": "2026"},
        ]:
            configure_plan(DEMO)
            with self.assertRaisesRegex(ValueError, "--plan"):
                configure_plan(**options)
            self.assertEqual(TARGETS, {})
            self.assertIsNone(audit(None, {})[0]["模块差额合计"])

    def test_table_and_clear_roundtrip(self):
        meta = configure_plan(DEMO, "2025 级", "演示专业")
        self.assertEqual(
            meta,
            {
                "cohort": "2025",
                "major": "演示专业",
                "class_filter": "演示班",
                "builtin": False,
            },
        )
        self.assertEqual(PLAN["TEST001"][3], "000001")
        r = audit(None, {"modules": {"基础模块": 4}})[0]
        self.assertEqual(r["模块目标合计"], 8)
        self.assertEqual(r["模块"]["基础模块"]["确认差额"], 1)
        self.assertIsNone(r["模块差额合计"])
        self.assertEqual(module("DEMO101", "甲"), "选修模块")
        self.assertIsNone(module("DEMO101", "乙"))
        self.assertEqual(configure_plan(None, "2025", "演示专业"), {})
        r = audit(None, {"modules": {"基础模块": 4}})[0]
        self.assertIsNone(r["培养计划"])
        self.assertEqual(r["模块"], {})
        self.assertIsNone(r["模块目标合计"])
        self.assertEqual(r["必修待核"], [])
        self.assertEqual(r["可选方向"], [])
        self.assertIn("未提供培养计划", r["提醒"][0])
        self.assertNotIn("TEST001", PLAN)
        self.assertEqual(identity("000001"), ("000001", "000001"))

    def test_number_alias_retake_direction_and_gaps(self):
        configure_plan(self.json_plan())
        grades = self.save(
            "grades.csv", "课程代码,学分,成绩\n001100,3,59\nTESTA,3,85\n001101,2,通过\n"
        )
        r, passed, failed, _ = audit(grades, {})
        self.assertEqual(passed, {"TESTA", "TESTB"})
        self.assertFalse(failed)
        self.assertEqual(r["学位绩点"]["当前GPA"], 1.85)
        self.assertEqual(r["模块"]["基础"]["按代码匹配"], 3)
        self.assertIsNone(r["模块"]["方向课"]["按代码匹配"])
        self.assertEqual(r["已过待归类或学分异常"], ["TESTB"])
        r = audit(grades, {"direction": "示范", "modules": {"基础": 3, "方向课": 1}})[0]
        self.assertEqual(r["模块"]["方向课"]["按代码匹配"], 2)
        self.assertEqual(r["模块差额合计"], 1)
        self.assertEqual(r["必修待核"], [])
        with self.assertRaisesRegex(ValueError, "direction"):
            audit(grades, {"direction": "其他方向"})
        with self.assertRaisesRegex(ValueError, "modules"):
            audit(grades, {"modules": {"其他模块": 3}})

    def test_distinct_numbers_and_pending(self):
        configure_plan(self.json_plan())
        grades = self.save(
            "grades.tsv",
            "课程代码\t课程编号\t学分\t成绩\nTESTA\t001111\t3\t85\n\t001101\t2\t待出分\n",
        )
        r = audit(grades, {"direction": "示范"})[0]
        self.assertIsNone(r["模块"]["基础"]["按代码匹配"])
        self.assertEqual(r["待出分或未识别"], ["TESTB"])
        self.assertEqual(r["必修待核"], ["TESTA", "TESTB"])
        self.assertEqual(r["逐门核对"]["TESTA 演示甲"], "待核")
        self.assertEqual(r["逐门核对"]["TESTB 演示乙"], "待出分或未识别")
        self.assertEqual(r["已过待归类或学分异常"], ["TESTA（001111）"])

    def test_tsv_numeric_code_and_module_only(self):
        plan = self.save(
            "local.tsv",
            "年级\t专业\t模块\t模块学分\t课程代码\t课程名称\t学分\t必修\n2025\t演示\t基础\t3\t001100\t样例\t3\t是\n2025\t演示\t实践\t2\t\t\t\t\n",
        )
        self.assertIsNone(configure_plan(plan)["class_filter"])
        grades = self.save("grade.csv", "课程编号,学分,成绩\n001100,3,A-\n")
        r = audit(grades, {})[0]
        self.assertEqual(r["模块目标合计"], 5)
        self.assertEqual(r["模块"]["基础"]["按代码匹配"], 3)
        self.assertIsNone(r["模块"]["实践"]["按代码匹配"])

    def test_invalid_or_ambiguous_inputs(self):
        row = self.plan["courses"][1]
        for change in [
            {"number": "001100"},
            {"number": "0011"},
            {"code": "TESTA"},
            {"code": "001100"},
            {"module": "未知"},
            {"credits": -1},
            {"required": None},
        ]:
            self.plan["courses"][1] = {**row, **change}
            with self.subTest(change=change), self.assertRaises(ValueError):
                configure_plan(self.json_plan())
        with self.assertRaisesRegex(ValueError, "重复键"):
            configure_plan(
                self.save("duplicate.json", '{"targets":{"基础":2,"基础":3}}')
            )
        for row in (
            "2026,演示,基础,3",
            "2025,另一专业,基础,3",
            "2025,演示,基础,4",
            "2025,演示,基础,nan",
        ):
            with self.subTest(row=row), self.assertRaises(ValueError):
                configure_plan(
                    self.save(
                        "bad.csv",
                        "年级,专业,模块,模块学分\n2025,演示,基础,3\n" + row + "\n",
                    )
                )

    def test_unknown_plan_can_still_report_records(self):
        clear_plan()
        grades = self.save("grades.csv", "课程代码,学分,成绩\n000001,2,75\n")
        r, passed, _, _ = audit(grades, {})
        self.assertIsNone(r["培养计划"])
        self.assertIsNone(r["模块差额合计"])
        self.assertEqual(r["学位绩点"]["当前GPA"], 2.7)
        self.assertEqual(passed, {"000001"})
