"""Small terminal entry for students without an agent host. No shell interpolation."""

if __package__:
    from .campus import execute, summary
else:
    from campus import execute, summary

from doraspider.core import Problem


def _show(args):
    try:
        result, _ = execute(args)
    except (OSError, ValueError, Problem) as exc:
        print("没有完成本次操作。", exc)
        return False
    print(summary(result))
    return bool(result["资料库"])


def interactive(workspace=None):
    base = ["--workspace", str(workspace)] if workspace else []
    intro = """上财校圈搜索
1  使用上财历史库。首次从 GitHub 下载约 22.5 MB，校验后在个人目录保留检索库
2  离线查询已有资料
3  导入本机文件。可用原始 sufe_data.csv 或本人获准保存的校圈资料
4  尝试查询上财近期公开列表。只读一页，不发送搜索词
5  用虚构帖子演示，不读取个人资料
0  退出"""
    try:
        while True:
            print("\n" + intro)
            action = input("请选择 0 到 5 > ").strip()
            if not action or action == "0":
                return 0
            options = list(base)
            if action == "1":
                print("正在校验历史库。仅在缺少缓存时下载，不含回复正文。")
                if not _show(base + ["--history", "--stats"]):
                    continue
            elif action == "2":
                if not _show(base + ["--stats"]):
                    continue
            elif action == "3":
                path = input("请粘贴本机资料路径 > ").strip().strip('"').strip("'")
                if not path:
                    continue
                if (
                    input(
                        "是否为项目说明中的上财历史原始 CSV？输入 y 确认，否则按个人导入 > "
                    ).casefold()
                    == "y"
                ):
                    params = ["--history-file", path]
                else:
                    params = ["--input", path, "--save"]
                    if (
                        input(
                            "将摘要保存在本人电脑。已获准使用且全部为上财资料？输入 y 确认 > "
                        ).casefold()
                        != "y"
                    ):
                        continue
                    params.append("--confirm-school")
                if not _show(base + params + ["--stats"]):
                    continue
            elif action == "4":
                options += ["--online"]
            elif action == "5":
                options = ["--demo"]
            else:
                continue
            print("空格表示同时包含，竖线表示任选，如 中微 给分|作业。输入空行回菜单。")
            while True:
                q = input("检索 > ").strip()
                if not q:
                    break
                offset = 0
                try:
                    # Execute each online search once. Page locally over the returned results.
                    result, _ = execute(options + ["--query=" + q, "--limit", "50"])
                    rows = result.get("结果", [])
                    while True:
                        page = {
                            **result,
                            "结果": rows[offset : offset + 5],
                            "下一页偏移": None,
                        }
                        print(summary(page))
                        offset += 5
                        if offset >= len(rows):
                            if result.get("下一页偏移"):
                                print(
                                    "交互模式最多显示前 50 条。可增加关键词或用命令行 --offset 50 翻页。"
                                )
                            break
                        if (
                            input("输入 n 看下一页，回车换词 > ").strip().casefold()
                            != "n"
                        ):
                            break
                except (ValueError, OSError, Problem) as exc:
                    print("本次查询失败。", exc)
                except SystemExit:
                    print("请检查关键词。")
                if action == "4":
                    break
    except (EOFError, KeyboardInterrupt):
        print("\n查询结束。")
        return 0
