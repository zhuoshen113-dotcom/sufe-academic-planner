"""On-device, school-scoped text library. Only public post IDs, times and cleaned text."""

import hashlib
import os
import re
import sqlite3
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path

from .core import Problem, display

SOURCES = {
    "history": "上财公开历史主帖",
    "local": "本人导入",
    "recent": "上次保存的公开列表",
    "online": "本次公开列表",
    "input": "本次导入",
    "demo": "虚构演示",
}
SAVED = ("recent", "local", "history")
SCHEMA = 1
MAIN = ""
# Keep ASCII word boundaries. Remove spaces between CJK characters and around dots in initials.
_DOTS = re.compile(r"(?<=[a-z])[.·-](?=[a-z])")
_SPACE = re.compile(r"\s+")
_HAN_SPACE = re.compile(r"(?<=[一-鿿]) (?=[一-鿿])")


def fold(text):
    text = unicodedata.normalize("NFKC", text).strip().casefold()
    text = _DOTS.sub("", text)
    return _HAN_SPACE.sub("", _SPACE.sub(" ", text))


def directory(base):
    from scripts.localdata import private_dir

    parent = private_dir(Path(base) if base else Path.home() / ".sufe-academic-planner")
    folder = parent / "campus"
    if folder.is_symlink() or private_dir(folder) != folder:
        raise Problem("校圈目录不能链接到其他位置")
    return folder


def location(folder, school, source):
    if source not in SAVED or not isinstance(school, int) or school <= 0:
        raise ValueError("资料来源或学校编号无效")
    path = folder / f"{school}-{source}.sqlite3"
    if path.is_symlink() or any(
        Path(str(path) + suffix).is_symlink() for suffix in ("-wal", "-shm", "-journal")
    ):
        raise Problem("校圈数据文件不能是符号链接")
    return path


def _schema(db, school, source, write):
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA temp_store=MEMORY")
    if write:
        with db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                db.execute(
                    """CREATE TABLE library (version INTEGER, school INTEGER, source TEXT, updated INTEGER, total INTEGER, replies INTEGER, first INTEGER, last INTEGER)"""
                )
                db.execute(
                    "INSERT INTO library VALUES(?,?,?,0,0,0,0,0)",
                    (SCHEMA, school, source),
                )
                db.execute("""CREATE TABLE messages(
                    pid TEXT NOT NULL, part TEXT NOT NULL, created INTEGER NOT NULL,
                    body TEXT NOT NULL, norm TEXT NOT NULL, PRIMARY KEY(pid,part)) WITHOUT ROWID""")
    identity = db.execute("SELECT version,school,source FROM library").fetchall()
    if identity != [(SCHEMA, school, source)]:
        raise Problem("校圈资料库来源、学校或版本不匹配，未读取或覆盖")


@contextmanager
def database(folder, school, source, *, write=False):
    """folder=None makes an isolated temporary database; never open a supplied DB as code."""
    db = None
    try:
        if folder is None:
            db = sqlite3.connect(":memory:")
            write = True
        else:
            path = location(folder, school, source)
            if write:
                folder.mkdir(mode=0o700, parents=True, exist_ok=True)
                if not path.exists():
                    # Work within the per-person folder. Never clobber a pre-existing file.
                    try:
                        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    except FileExistsError:
                        pass
                    else:
                        os.close(fd)
            if not path.is_file() or path.is_symlink() or path.stat().st_nlink != 1:
                raise Problem("无法安全打开校圈文件，请使用本人专用目录")
            db = sqlite3.connect(
                path.as_uri() + ("?mode=rw" if write else "?mode=ro"),
                uri=True,
                timeout=20,
            )
        _schema(db, school, source, write)
        yield db
    except sqlite3.Error as exc:
        raise Problem(
            "校圈资料库忙、空间不足或文件损坏。请结束其他写入，检查目录或换新目录重建。"
        ) from exc
    finally:
        if db is not None:
            db.close()


def info(db):
    school, source, stamp, total, replies, first, last = db.execute(
        "SELECT school,source,updated,total,replies,first,last FROM library"
    ).fetchone()
    return {
        "学校编号": school,
        "来源": SOURCES[source],
        "主帖": total,
        "回复": replies,
        "最早主帖": display(first),
        "最新主帖": display(last),
        "本机入库时间": display(stamp),
    }


def ingest(db, posts, school, *, expected=None, allow_empty=False):
    """All-or-nothing import. Replayed rows and identical replies are idempotent."""
    checked = received = 0
    with db:
        db.execute("BEGIN IMMEDIATE")
        for post in posts:
            checked += 1
            if post is None:
                continue
            if post.school_id != school:
                raise Problem("校圈资料混入其他学校，已撤销本次写入")
            received += 1
            # Text and timestamps can be corrected. Do not retain stale replies across changed questions.
            if expected is None:
                db.execute(
                    """DELETE FROM messages WHERE pid=? AND EXISTS
                    (SELECT 1 FROM messages WHERE pid=? AND part='' AND (created!=? OR body!=?))""",
                    (post.pid, post.pid, post.create_time, post.content),
                )
            db.execute(
                "INSERT OR REPLACE INTO messages VALUES(?,?,?,?,?)",
                (post.pid, MAIN, post.create_time, post.content, fold(post.content)),
            )
            for reply in post.replies:
                part = hashlib.sha256(reply.encode("utf8")).hexdigest()[:24]
                db.execute(
                    "INSERT OR IGNORE INTO messages VALUES(?,?,?,?,?)",
                    (post.pid, part, post.create_time, reply, fold(reply)),
                )
        if expected is not None and checked != expected:
            raise Problem("原始行数与已核对的历史数据不一致，未保存")
        if not received and not allow_empty:
            raise Problem(
                "未找到可导入的本校公开主帖，请核实学校、时间和可见性。原库未变。"
            )
        if received:
            total, replies, first, last = db.execute("""SELECT
                sum(part=''), sum(part!=''),
                min(nullif(created,0)),max(created) FROM messages""").fetchone()
            db.execute(
                "UPDATE library SET updated=?,total=?,replies=?,first=?,last=?",
                (int(time.time()), total, replies, first or 0, last or 0),
            )
    return {
        "读取行": checked,
        "有效行": received,
        "跳过行": checked - received,
        **info(db),
    }
