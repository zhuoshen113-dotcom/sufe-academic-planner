# 上财学业与选课助手

在对话中核对毕业学分、估算 GPA、试排课表和比较同课教师。适用于不同年级和专业，按每个人提供的培养计划核对。没有培养计划也可以查课、比老师和算绩点。

## 开始使用

从仓库的 **Code → Download ZIP** 下载。解压后，找到直接包含 `SKILL.md` 和 `scripts` 的目录，将它命名为 `sufe-academic-planner`。保留整个目录，单独复制 Markdown 会缺少脚本和模板。

- **Codex**　把上述目录放到项目的 `.agents/skills/` 下，打开新对话并输入 `$sufe-academic-planner`。
- **WorkBuddy**　在「专家·技能·连接器 → 技能 → 添加技能」中上传技能包。若客户端要求 ZIP，使用仅包含该技能目录的压缩包。参考[技能安装说明](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Skills-Market)。脚本需要客户端允许执行本地 Python 和读取指定文件。
- **命令行**　进入技能目录，使用 Python 3.10 或以上版本。离线功能只用标准库。Windows 可用 `py -3 -X utf8`，macOS 可用 `python3`。

先在对话里试一句，无需登录。

> 用演示课表，假设已选 0001。比较中微的 MNY 和 MNB，满员也保留，再推荐一个时间合适的班。

演示中，0002 已满，单双周与 0001 错开。0003 有余量，但上课时间冲突。另一个班 0004 有余量且无已知冲突。也可以在命令行试跑。

```sh
python scripts/workflow.py --plan examples/demo-plan.csv --offerings examples/demo.csv --term 演示 --base 0001 --query "中微 MNY MNB" --want ECONB1101
```

## 换成自己的资料

在仓库外为每人、每个选课学期单独建一个私人目录。需要哪些功能就放入对应文件，文件名可用下表中的中文名。每次查询会重新读取，重复导出时按修改时间选择最新一份。培养计划和配置有多份时需明确指定。

| 想做什么 | 所需资料 | 对话示例 |
| --- | --- | --- |
| 核对毕业要求 | [培养计划](references/plans.md)、成绩单、[教务认定](references/profile.example.json) | 对照我的执行计划，列出必修待核和各模块确认差额。 |
| 估算绩点 | 成绩单，或教务累计 GPA 与计绩学分 | 把已出分和在修分开，估算下学期的绩点变化。 |
| 选课与换班 | [全校任务、已选课程](references/exports.md)和目标学期 | 保留已选，按教学周找无冲突班次，给两个方案，满员班做备选。 |
| 比较教师 | 开课表，或直接给教师全名 | 按课程和教师缩写比较班次，查锐评并标注人数和日期。 |
| 复核变更 | 原课表和重新导出的已选明细 | 对照刚才的方案，看哪些班还没出现在新课表。 |

```sh
python scripts/workflow.py init --workspace "~/sufe-private/term"
python scripts/workflow.py --workspace "~/sufe-private/term" --only audit
python scripts/workflow.py --workspace "~/sufe-private/term" --term "目标学期" --scope all --fit --limit 0
```

将路径和学期换成自己的内容。填好目录中的 `profile.json` 后可省去重复的学期参数。[输入与命令说明](references/inputs.md)列出了文件名、字段、数据来源和更多示例。

## 登录与更新

- [上财门户](references/portal.md)可用本机浏览器助手。本人完成登录和导出，脚本检查来源、表格类型及学期后导入。可选 `--remember` 复用个人电脑上的专用浏览器配置。会话过期时仍需本人验证。
- [上财锐评](references/ratings.md)可在比较教师时用 `--refresh-ratings` 更新公开列表。只查询教师总评和样本数，同课反馈可另行导入。遇到同名或样本少时请核实。
- [哆啦校圈](references/dora.md)可用 `doctor --online` 检查本机连接。Windows 可运行 `check-network.cmd`，macOS 可运行 `sh check-network.command`。加 `--refresh-posts` 时尝试读取允许公开访问的近期列表。无法访问时可用 `--wechat` 生成微信检索词，导入自己有权使用的匿名摘记。工具不接管微信账号，无法保证实时更新。

选课变更只生成模拟清单，须本人在教务系统操作。毕业与学位认定以学校审核为准。请勿将个人资料、浏览器目录或校圈内容放进仓库、技能包或公开链接。运行环境如涉及云端模型，请先核对客户端的数据处理设置。

## 验证与来源

```sh
python -m unittest discover -s tests
```

测试使用虚构材料和模拟响应。校圈数据格式参考 [dora-sufe-report](https://github.com/Franctoryer/dora-sufe-report) 和 [dora-campus-guard](https://github.com/Franctoryer/dora-campus-guard)。本项目为非官方规划工具。
