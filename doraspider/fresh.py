"""Read-only current Postlist client. Independent of the old Wxpostv2 spider.

A usable record requires a school marker, a public body and a timestamp.
Site rules are checked by Client before any list request. No identity headers,
credentials, opaque body decoding or alternate endpoint retries are used.
"""

from collections import Counter
from urllib.parse import urlencode

from .core import Problem, Scan, in_scope, integer, parse_post

ORIGIN = "https://cdn5.dolacc.com"
FEED = ORIGIN + "/index.php/api/Postlist/index"
_SCHOOL = ("school_id", "schoolId", "scId", "sc_id")


def _explicit(row):
    return any(integer(row.get(k)) == 16 for k in _SCHOOL)


def _gate(data):
    if not isinstance(data, dict) or not in_scope(data):
        raise Problem("列表学校或可见性不符，已停止")
    if any(
        str(data.get(k, "")).lower() in ("1", "true", "yes")
        for k in ("need_login", "needVerify", "needCaptcha", "requireLogin")
    ):
        raise Problem("服务要求本人验证，已停止读取")


class FreshScan(Scan):
    """Use only cursors from pages the service actually returned."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.details:
            raise Problem("新版仅支持列表自带的公开回复。不会跨站点补抓详情。")
        self.rejected = Counter()

    def skip(self, reason):
        self.skipped += 1
        self.rejected[reason] += 1

    def page_url(self, cursor):
        return (
            FEED
            + "?"
            + urlencode(
                dict(
                    toId=0,
                    scId=16,
                    pageSize=10,
                    lastindex=cursor,
                    keyword=self.site_keyword,
                )
            )
        )

    def walk(self):
        cursor = -1
        visited = set()
        for _ in range(self.pages):
            visited.add(cursor)
            data = yield self.page_url(cursor)
            _gate(data)
            records = data.get("posts")
            if not isinstance(records, list) or len(records) > 100:
                raise Problem("数据结构和公开列表定义不符，未保存本次结果")
            self.page_count += 1
            if not records:
                self.reason = "列表返回空页"
                break
            self.has_rows = True
            last_ordinary = None
            times = []
            for row in records:
                if not in_scope(row):
                    self.skip("其他学校或受限")
                    continue
                if not (_explicit(data) or _explicit(row)):
                    self.skip("缺少学校编号")
                    continue
                pid = integer(row.get("id"))
                if not pid:
                    self.skip("缺少主帖编号")
                    continue
                pinned = str(row.get("top", "0")).casefold() in {"true", "1"}
                if str(pid) in self.items:
                    self.skip("重复")
                    continue
                post = parse_post(row)
                if post is None:
                    self.skip("时间或公开正文不可用")
                    continue
                if not 946684800 <= post.create_time <= self.now:
                    self.skip("时间异常")
                    continue
                self.accept(post)
                if not pinned:
                    last_ordinary = pid
                    times.append(post.create_time)
            if self.rejected and not self.latest:
                raise Problem("没有可核实学校、时间和可读正文的公开上财主帖，停止翻页")
            if data.get("hasMore") is False or data.get("has_more") is False:
                self.reason = "列表已到末页"
                break
            if times and all(ts < self.cutoff for ts in times):
                self.reason = "非置顶主帖均早于所选窗口"
                break
            if not last_ordinary or last_ordinary in visited:
                self.reason = "没有可继续使用的非置顶游标"
                break
            cursor = last_ordinary
        self.validate()
