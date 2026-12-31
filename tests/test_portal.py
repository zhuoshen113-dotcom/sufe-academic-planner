"""All inputs are synthetic. The browser, portal, network and school accounts are never used."""

import asyncio
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import portal
from localdata import check_term, discover, enrollment

SEM = "2030–2031 学年第二学期"
SCHEDULE = "班号,课程代码,课程名称,学分,时间,人数,容量,学年,学期\n7,X,演示,2,周四 1-2 [1-4],10,10,2030-2031,2\n"


class Portal(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve() / "staff"
        self.folder.mkdir()
        self.path = self.folder.parent / "download"
        self.opts = SimpleNamespace(
            workspace=self.folder,
            kind="grades",
            term=None,
            confirm_term=False,
            timeout=1,
        )

    def test_exact_origins(self):
        for accepted in (
            "https://portal.sufe.edu.cn/main.html",
            "https://eams.sufe.edu.cn:443/path?q=1",
        ):
            self.assertTrue(portal.trusted(accepted))
        for rejected in (
            "http://portal.sufe.edu.cn/",
            "https://eams.sufe.edu.cn@invalid.test/",
            "https://eams.sufe.edu.cn.invalid.test/",
            "https://invalid.test/#https://eams.sufe.edu.cn/",
            "https://eams.sufe.edu.cn:8443/",
            "https://bad@portal.sufe.edu.cn/",
            "https://portal.sufe.edu.cn./",
            "data:text/plain,abc",
            "blob:https://portal.sufe.edu.cn/abc",
            "about:blank",
            "https://portal.sufe.edu.cn\\@bad",
            "https://portal.sufe.edu.cn\n/",
            "https://[bad",
        ):
            with self.subTest(url=rejected):
                self.assertFalse(portal.trusted(rejected))

    def test_private_profile(self):
        self.assertEqual(portal._profile(self.folder, False), "")
        self.assertFalse((self.folder / ".browser").exists())
        remembered = portal._profile(self.folder, True)
        self.assertEqual(remembered, str(self.folder / ".browser"))
        self.assertEqual(portal._profile(self.folder, True), remembered)
        (self.folder / ".git").mkdir()
        (self.folder / ".git" / "HEAD").write_text("ref: refs/heads/main")
        with self.assertRaises(ValueError):
            portal._profile(self.folder, True)

    def test_symlink(self):
        try:
            (self.folder / ".browser").symlink_to(
                self.folder.parent, target_is_directory=True
            )
        except OSError:
            self.skipTest("no permission to create symbolic links")
        with self.assertRaises(ValueError):
            portal._profile(self.folder, True)

    def test_term_checks(self):
        (self.folder / "profile.json").write_text(json.dumps({"term": SEM}))
        self.assertEqual(portal._target(self.folder, None), SEM)
        with self.assertRaises(ValueError):
            portal._target(self.folder, "2030-2031-1")
        for label in ("2030-2031-2", "2030-2031 学年度 第二学期", "2030至2031学年2"):
            self.assertEqual(portal._term(label), ("2030", "2"))
        self.path.write_text(SCHEDULE, encoding="utf-8")
        for term in ("2030-2031-1", "2031-2032-2", "2030-2034-2"):
            with self.assertRaises(ValueError):
                portal.store(self.path, self.folder, "offerings", ".csv", term, True)
        self.assertEqual([x.name for x in self.folder.iterdir()], ["profile.json"])
        result = portal.store(self.path, self.folder, "offerings", ".csv", SEM)
        self.assertEqual(result["记录数"], 1)
        opts = SimpleNamespace(
            workspace=self.folder, base=None, posts=None, ratings_cache=None
        )
        discover(opts)
        self.assertEqual(opts.offerings.name, result["文件"])
        report = portal.normalize(
            opts.offerings, "offerings", self.folder.parent / "processed.csv"
        )
        check_term({"offerings": report}, SEM)
        with self.assertRaises(ValueError):
            check_term({"offerings": report}, "2030-2031 学年第一学期")

    def test_reloaded_enrollment_retains_code(self):
        self.path.write_text(
            "课程序号,课程编号,课程代码,学期\n2,012345,EXAMPLE,2030-2031-2\n3,,,2030-2031-2",
            encoding="utf-8",
        )
        result = portal.store(self.path, self.folder, "enrolled", ".csv", SEM)
        self.assertNotIn("EXAMPLE", str(result))
        reloaded = portal.normalize(
            self.folder / result["文件"], "enrolled", self.folder.parent / "ids.json"
        )
        self.assertEqual(reloaded["section_codes"], {"0002": "EXAMPLE（012345）"})
        check_term({"enrolled": reloaded}, SEM)

    def test_unconfirmed_enrollment(self):
        self.path.write_text("课程序号,学生姓名\n7,虚拟甲\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "confirm-term"):
            portal.store(self.path, self.folder, "enrolled", ".csv", SEM)
        result = portal.store(self.path, self.folder, "enrolled", ".csv", SEM, True)
        self.assertTrue(result["提示"])
        ids, report = enrollment(
            self.folder / result["文件"], self.folder.parent, "enrolled"
        )
        self.assertEqual(ids, ["0007"])
        check_term({"enrolled": report}, SEM)
        with self.assertRaises(ValueError):
            check_term({"enrolled": report}, "2030-2031 学年第一学期")

    def test_reject_wrong_export(self):
        self.path.write_text(SCHEDULE, encoding="utf-8")
        for kind, ext in (
            ("grades", ".csv"),
            ("enrolled", ".csv"),
            ("offerings", ".xlsx"),
            ("offerings", ".exe"),
        ):
            with self.assertRaises(ValueError):
                portal.store(self.path, self.folder, kind, ext, SEM)
        self.assertFalse(list(self.folder.iterdir()))

    def test_no_partial_writes(self):
        self.path.write_text(
            "课程代码,学分,成绩,学号\nDEMO,2,85,STU42", encoding="utf-8"
        )
        before = self.folder / "grades.csv"
        before.write_text("existing")
        with (
            patch.object(portal.os, "replace", side_effect=PermissionError),
            self.assertRaises(PermissionError),
        ):
            portal.store(self.path, self.folder, "grades", ".csv")
        self.assertEqual(list(self.folder.iterdir()), [before])
        self.assertEqual(before.read_text(), "existing")

    def test_options_without_browser(self):
        called = AsyncMock(return_value={"记录数": 1})
        with (
            patch.object(portal, "_browser", called),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(
                portal.main(
                    ["--workspace", str(self.folder), "--kind", "grades", "--remember"]
                ),
                0,
            )
        self.assertTrue(called.await_args.args[0].remember)
        with (
            patch.object(portal, "_browser", called),
            patch.object(sys.stdin, "isatty", return_value=False),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(portal.main(["--workspace", str(self.folder)]), 2)
        self.assertEqual(called.await_count, 1)

    def fake_download(self):
        events = {}
        tab = SimpleNamespace(on=events.__setitem__, url="https://portal.sufe.edu.cn/")
        context = SimpleNamespace(pages=[tab], on=events.__setitem__)
        download = SimpleNamespace(
            page=tab,
            url="https://eams.sufe.edu.cn/file?id=private",
            suggested_filename="../../anything.csv",
            cancel=AsyncMock(),
            path=AsyncMock(return_value=self.path),
        )

        async def goto(url, **_kwargs):
            self.assertEqual(url, "https://portal.sufe.edu.cn/main.html")
            events["download"](download)

        tab.goto = goto
        return context, download

    def receive(self, context):
        with contextlib.redirect_stderr(io.StringIO()):
            return asyncio.run(portal._receive(context, self.path.parent, self.opts))

    def test_browser_handoff(self):
        self.path.write_text(
            "课程代码,学分,总评,学号\nDEMO,2,88,STU42\n", encoding="utf-8"
        )
        context, download = self.fake_download()
        output = self.receive(context)
        download.path.assert_awaited_once()
        self.assertNotIn("anything", str(output))
        self.assertNotIn("private", str(output))
        self.assertNotIn("STU42", (self.folder / output["文件"]).read_text("utf-8-sig"))
        self.assertEqual(len(list(self.folder.iterdir())), 1)

    def test_download_and_page_must_both_be_approved(self):
        for page in (False, True):
            context, download = self.fake_download()
            (download.page if page else download).url = "https://invalid.test/"
            with self.assertRaises(ValueError):
                self.receive(context)
            download.cancel.assert_awaited_once()
            download.path.assert_not_awaited()
