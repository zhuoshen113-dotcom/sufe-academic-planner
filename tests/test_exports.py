"""Synthetic portal exports only. No campus resources or third-party dependencies."""

import csv
import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from scripts import audit
from scripts.exports import normalize


class PortalExports(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "导出文件"
        self.out = self.root / "本地转换.csv"

    def convert(self, text, kind, encoding="utf-8-sig"):
        self.source.write_bytes(text.encode(encoding))
        return normalize(self.source, kind, self.out)

    def rows(self):
        with self.out.open(encoding="utf-8-sig", newline="") as stream:
            return list(csv.DictReader(stream))

    def test_multiple_terms_gb_and_no_identifier(self):
        report = self.convert(
            "模拟成绩单\n学号\t姓名\t课程编号\t课程中文名称\t课程学分\t总评成绩\t课程绩点\t学年\t学期\t学分绩点\t备注\n"
            "STUDENT42\t个人甲\tABC\t示例\t2\t59\t0\t2023-24\t1\t0\t隐私\n"
            "STUDENT42\t个人甲\tABC\t示例\t2\t85\t3.7\t2022-23\t2\t7.4\t隐私\n"
            "STUDENT42\t个人甲\tDEF\t实验\t1\t\t--\t2022-23\t2\t\t隐私\n",
            "grades",
            "gb18030",
        )
        self.assertEqual(report["rows"], 3)
        self.assertEqual(report["format"], "tsv")
        self.assertNotIn("term", report)
        self.assertTrue(report["warnings"])
        self.assertTrue(self.out.read_bytes().startswith(b"\xef\xbb\xbf"))
        self.assertEqual(audit.audit(self.out, {})[0]["学位绩点"]["明细GPA"], 1.85)
        self.assertEqual(self.rows()[1]["成绩"], "85")
        for term in ("STUDENT42", "个人甲", "隐私", "学号", "学期"):
            self.assertNotIn(term, str(report) + self.out.read_text("utf-8"))

    def test_separate_course_number(self):
        self.convert(
            "课程编号,课程代码,学分,成绩\n001234,demo,2,85\n001235,demo(001235),3,77\n,Test,1,通过\n001236,,1,80\n",
            "grades",
        )
        self.assertEqual(
            [r["课程代码"] for r in self.rows()],
            ["DEMO（001234）", "DEMO（001235）", "TEST", "001236"],
        )
        self.convert(
            "班号,课程号,课程编号,课程名称,学分,时间\n2,Demo,001234,课堂,2,周一 3-4 [1-12]",
            "offerings",
        )
        self.assertEqual(self.rows()[0]["课程代码"], "DEMO（001234）")
        with self.assertRaisesRegex(ValueError, "编号.*不一致"):
            self.convert(
                "课程编号,课程代码,学分,成绩\n001234,demo（001235）,2,87", "grades"
            )
        with self.assertRaisesRegex(ValueError, "表头重复"):
            self.convert("课程编号,课程编号,学分,成绩\n001234,001234,2,87", "grades")

    def test_enrolled_codes(self):
        report = self.convert(
            "课程序号,课程编号,课程代码,选课状态\n1,001234,Demo,已选\n2,,DEMO2,已选\n3,,,已选\n4,,,已选\n4,,x,已选\n5,,Y,已退课\n",
            "enrolled",
        )
        self.assertEqual(
            report["section_codes"],
            {"0001": "DEMO（001234）", "0002": "DEMO2", "0004": "X"},
        )
        self.assertEqual(
            json.loads(self.out.read_text(encoding="utf-8")),
            ["0001", "0002", "0003", "0004"],
        )
        report = self.convert("课程序号,课程编号\n1,001111", "enrolled")
        self.assertEqual(report["section_codes"], {"0001": "001111"})
        self.assertEqual(self.convert("班号\n1", "enrolled")["section_codes"], {})
        with self.assertRaisesRegex(ValueError, "班号"):
            self.convert("班号,课程代码\n1,X\n1,Y", "enrolled")

    def test_csv_offerings_aliases(self):
        report = self.convert(
            "课程序号,课程号,课程名,授课教师,教师首字母,学分,上课时间,人数,人数上限,学年,学期\n"
            '1.0,TEST01,示例,"模拟甲,DEMO NAME","MNJ,DN",2,星期一 第1-2节 单[1-15] 教室,12,12,2030-2031,2\n'
            '0001,TEST01,示例,"模拟甲\tDEMO NAME","MNJ\tDN",2,周三 3-4 [1-7] [12-16],12,12,2030-2031,2\n',
            "offerings",
        )
        self.assertEqual((report["rows"], report["source_rows"]), (1, 2))
        self.assertEqual((report["year"], report["term"]), ("2030-2031", "2"))
        row = self.rows()[0]
        self.assertEqual(row["班号"], "0001")
        self.assertEqual(row["时间"], "周一 1-2 单[1-15] 教室|周三 3-4 [1-7] [12-16]")
        self.assertEqual(row["教师"], "模拟甲、DEMO NAME")
        self.assertEqual(row["首字母"], "MNJ、DN")
        self.assertEqual(row["容量"], "12")

    def test_separate_columns(self):
        report = self.convert(
            "教学班号\t课程代码\t课程名称\t学分\t星期\t节次\t周次\t上课教室\t任课教师\t已选/容量\n"
            "７\tA1\t演示\t0\t2\t3-4\t1-16周（双）\t甲楼\t模拟甲 模拟乙\t30/35\n"
            "8\tB1\t其他\t2\t三\t1-2\t\t\t\t\n",
            "offerings",
            "utf-16",
        )
        self.assertEqual(report["rows"], 2)
        self.assertTrue(report["warnings"])
        a, b = self.rows()
        self.assertEqual(a["班号"], "0007")
        self.assertEqual(a["时间"], "周二 3-4 双[1-16] 甲楼")
        self.assertEqual(a["教师"], "模拟甲、模拟乙")
        self.assertEqual((a["人数"], a["容量"]), ("30", "35"))
        self.assertEqual(b["时间"], "待核")

    def test_offerings_html(self):
        html = """<html><table><tr><th colspan="5">导出</th></tr>
        <tr><th>班号</th><th>课程代码</th><th>课程名称</th><th>学分</th><th>上课时间地点</th></tr>
        <tr><td rowspan="2">3</td><td>A</td><td>示例</td><td>2</td><td>星期二第1节(1-16周)<br>周三4-5节 第1-8周</td></tr>
        <tr><td>A</td><td>示例</td><td>2</td><td>周四第8-9节 [2]</td></tr></table></html>"""
        report = self.convert(html, "offerings")
        self.assertEqual(report["format"], "html")
        self.assertEqual(
            self.rows()[0]["时间"], "周二 1-1 [1-16]|周三 4-5 [1-8]|周四 8-9 [2]"
        )
        with self.assertRaisesRegex(ValueError, "多张表"):
            self.convert(html * 2, "offerings")

    def test_enrolled(self):
        report = self.convert(
            "学年学期,课序号,选课状态,学号\n模拟上学期,13,已选,TEST01\n模拟上学期,0013,选中,TEST01\n模拟上学期,9,未选中,TEST01\n模拟上学期,92,已选,TEST01\n",
            "enrolled",
        )
        self.assertEqual(json.loads(self.out.read_text("utf-8")), ["0013", "0092"])
        self.assertEqual(report["term"], "模拟上学期")
        self.assertIsNone(report["year"])
        self.assertEqual((report["source_rows"], report["rows"]), (4, 2))
        self.assertNotIn("TEST01", str(report))

    def test_xlsx_sparse_inline_shared(self):
        with ZipFile(self.source, "w") as z:
            z.writestr("xl/sharedStrings.xml", "<sst><si><t>课程序号</t></si></sst>")
            z.writestr(
                "xl/worksheets/sheet1.xml",
                """<worksheet xmlns="urn:demo"><sheetData>
            <row><c r="A1" t="inlineStr"><is><t>教学班</t></is></c><c r="C1" t="s"><v>0</v></c></row>
            <row><c r="C2"><v>1</v></c></row>
            <row><c r="C3" t="inlineStr"><is><r><t>00</t></r><r><t>13</t></r></is></c></row>
            </sheetData></worksheet>""",
            )
        report = normalize(self.source, "enrolled", self.out)
        self.assertEqual(report["format"], "xlsx")
        self.assertEqual(json.loads(self.out.read_text("utf-8")), ["0001", "0013"])

    def test_formula_or_ambiguous(self):
        self.out.write_text("existing")
        for kind, text in [
            ("grades", "课程代码,学分,学分绩点\nA,2,7.4"),
            ("grades", "课程代码,学分,成绩,总评\nA,2,88,88"),
            ("grades", "课程代码,学分,成绩\nA,2,101"),
            ("grades", "课程代码,学分,成绩,学号\nA,2,77,1\nB,2,80,2"),
            ("grades", "课程代码,学分,成绩\nA,2"),
            ("grades", "课程代码,学分,成绩\nA,2,=2*50"),
            ("offerings", "班号,课程号,课程名称,学分\n12,A,示例,2"),
            ("offerings", "班号,课程号,课程名称,学分,时间\n12,A,示例,2,\n12,B,示例,2,"),
            ("enrolled", "序号,学号\n12,80086"),
            ("enrolled", "班号,学期\n3,1\n8,2"),
            ("enrolled", "班号,选课状态\n1,预选"),
            ("enrolled", "班号\nA002"),
            ("enrolled", "班号\n00351"),
            ("enrolled", "班号\n"),
        ]:
            with self.subTest(kind=kind, text=text), self.assertRaises(ValueError):
                self.convert(text, kind)
        self.assertEqual(self.out.read_text(), "existing")

    def test_formula_errors_in_xlsx(self):
        with ZipFile(self.source, "w") as z:
            z.writestr(
                "xl/worksheets/sheet1.xml",
                """<worksheet><sheetData>
            <row><c t="inlineStr"><is><t>课程序号</t></is></c></row>
            <row><c><f>42+2</f><v>44</v></c></row>
            </sheetData></worksheet>""",
            )
        with self.assertRaisesRegex(ValueError, "公式"):
            normalize(self.source, "enrolled", self.out)

    def test_template_preserves_zeros(self):
        src = Path(__file__).resolve().parents[1] / "examples/demo.csv"
        result = normalize(src, "offerings", self.out)
        self.assertFalse(result["warnings"])
        self.assertEqual(
            self.out.read_text(encoding="utf-8-sig"),
            src.read_text(encoding="utf-8-sig"),
        )
