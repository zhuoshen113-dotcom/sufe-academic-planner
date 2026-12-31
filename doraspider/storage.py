"""Prepare a complete set of exports in a temp directory before replacing any files."""

import csv
import json
import os
import tempfile
from dataclasses import asdict
from pathlib import Path

from .core import Problem, display, hits
from .items import Post
from .search import analyze, match_words


def safe_cell(v):
    if isinstance(v, str) and v.lstrip().startswith(
        ("=", "+", "-", "@", "＝", "＋", "－", "＠")
    ):
        return "'" + v
    return v


def csv_file(path, headings, records):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(headings)
        for row in records:
            w.writerow([safe_cell(v) for v in row])


def load(folder, source="online"):
    path = Path(folder) / "state.json"
    if not path.exists():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if doc.get("schema") != 1 or doc.get("source") != source:
            raise Problem("输出目录已被另一种数据来源或版本使用，请换一个目录。")
        return {k: Post(**v) for k, v in doc["records"].items()}
    except (ValueError, AttributeError, KeyError, TypeError) as exc:
        raise Problem("不能读取已有的 state.json，已停止以保护历史文件。") from exc


def save(scan, folder, source="online"):
    scan.validate()
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    records = dict(scan.previous)
    new = set(scan.items) - set(records)
    for key, post in scan.items.items():
        old = records.get(key)
        if old and post.comment_sum != 0 and not post.replies:
            post.replies = old.replies[:]
        records[key] = post
    records = dict(
        sorted(
            records.items(),
            key=lambda pair: (pair[1].create_time, int(pair[0])),
            reverse=True,
        )
    )
    current = [p for p in records.values() if p.create_time >= scan.cutoff]
    matched = {p.pid: hits(p, scan.words) for p in current}
    flagged = [p for p in current if matched[p.pid]]
    report = {
        "source": source,
        "checked_at": display(scan.now),
        "latest_in_response": display(scan.latest),
        "pages": scan.page_count,
        "details": scan.detail_count,
        "days": scan.days,
        "stop": scan.reason,
        "in_range_this_run": len(scan.items),
        "added": len(new),
        "skipped": scan.skipped,
        "retained": len(current),
        "course_matches": len(flagged),
        "saved_reply_texts": sum(len(p.replies) for p in current),
    }

    def rows(posts):
        for p in posts:
            yield [
                p.pid,
                display(p.create_time),
                p.content,
                p.comment_sum,
                p.zan_sum,
                "、".join(matched[p.pid]),
                len(p.replies),
            ]

    columns = [
        "主帖编号",
        "发布时间（北京时间）",
        "主帖正文",
        "评论数",
        "点赞数",
        "关键词",
        "已保存回复文字条数",
    ]
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        csv_file(root / "上财主帖.csv", columns, rows(current))
        csv_file(
            root / "本次新增.csv", columns, rows(p for p in current if p.pid in new)
        )
        csv_file(root / "选课线索.csv", columns, rows(flagged))
        csv_file(
            root / "可见回复.csv",
            ["主帖编号", "主帖发布时间（北京时间）", "主帖正文", "回复片段"],
            (
                [p.pid, display(p.create_time), p.content, t]
                for p in current
                for t in p.replies
            ),
        )
        csv_file(
            root / "师课对照.csv",
            [
                "主帖编号",
                "主帖时间（北京时间）",
                "来源",
                "内容分类",
                "教师候选",
                "课程代码候选",
                "歧义缩写",
                "内容",
            ],
            (
                [
                    p.pid,
                    display(p.create_time),
                    m["source"],
                    m["kind"],
                    "、".join(m["names"]),
                    "、".join(m["codes"]),
                    "、".join(m["ambiguous"]),
                    m["text"],
                ]
                for p in flagged
                for m in analyze(p)
                if match_words(m["text"], scan.words)
            ),
        )
        (root / "最近成功.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (root / "state.json").write_text(
            json.dumps(
                {
                    "schema": 1,
                    "source": source,
                    "records": {k: asdict(p) for k, p in records.items()},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        for p in sorted(root.iterdir(), key=lambda x: x.name == "state.json"):
            os.replace(p, folder / p.name)
    return report


def summary(report):
    latest = report["latest_in_response"] or "未返回帖子"
    return (
        f"本次响应中最新时间 {latest}（北京时间）\n"
        f"读取 {report['pages']} 页，窗口内 {report['in_range_this_run']} 条，新增 {report['added']} 条，"
        f"跳过 {report['skipped']} 条。\n窗口内已保存 {report['retained']} 条，"
        f"选课线索 {report['course_matches']} 条，回复文字 {report['saved_reply_texts']} 条。\n"
        f"停止原因　{report['stop']}"
    )
