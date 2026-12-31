# 本地资料和命令

## 每人每学期一个目录

在含 `SKILL.md` 的目录运行。示例中的 `~/sufe-private/term` 可替换为任意仓库外的个人目录，Windows 建议用带引号的绝对路径。

```sh
python scripts/workflow.py init --workspace "~/sufe-private/term"
python scripts/workflow.py --workspace "~/sufe-private/term" --only audit
python scripts/workflow.py --workspace "~/sufe-private/term" --scope all --fit --limit 0
```

初始化会保留已有配置。使用 `--workspace` 时仅读取指定目录顶层的约定文件和相关缓存。每次运行重新选择，支持下载文件名中的数字后缀，如 `成绩单 (2).xlsx`、`全校任务-20310102.csv`。同类导出取修改时间最近一份，时间相同或存在多份计划、配置、快照时明确指定路径。显式指定的路径优先。文件时间仅供参考，导出时间请用 `--as-of` 说明。

| 用途 | 文件名举例 | 参数或说明 |
| --- | --- | --- |
| 个人配置 | profile.json | `--profile`，[配置模板](profile.example.json) |
| 执行计划 | 培养计划.csv、plan.json | `--plan`，[导入计划](plans.md) |
| 成绩明细 | 成绩单.xlsx、grades.csv | `--grades`，[教务导出格式](exports.md) |
| 全校任务 | 全校任务.xlsx、offerings.csv | `--offerings`，配合 `--term` 或配置中的 term |
| 原已选明细 | 已选课程.csv、enrolled.json | `--enrolled`，JSON 为保留前导零的班号字符串数组 |
| 操作后课表 | 另存到不同文件 | `--after`，原课表必须单独保留 |
| 艺术修养 | 艺术修养清单.csv、arts.tsv | `--arts`，列名为课程编号、课程名称，编号六位 |
| 锐评 | 教师评价.csv、ratings.csv | `--ratings`，[同课反馈](ratings.md)，更新时列表缓存于 ratings-cache |
| 校圈摘记 | 校圈摘记.csv、notes.tsv | `--notes`，也可用 `--wechat` 或 `--refresh-posts` 联查本机摘记和 posts 目录 |
| 校圈检索库 | campus 子目录 | 用 `search --input` 指定获准的文件，加 `--save` 后可用 `--campus` 联查。[模板](campus.template.csv)和[命令](dora.md) |
| 已有课表快照 | snapshot.zip | `--snapshot`，只读取约定格式的两份 JSON，不解压执行，不采用快照中的培养计划 |

## 成绩与计划

将年级、专业、目标学期分别填入 `cohort`、`major`、`term`。学期建议写成“2030-2031 学年第一学期”。入学年级和专业用于交叉核对本地计划，不能代替计划。方向 `direction` 须与计划原文一致。班级建议课表可用 `class_filter` 或 `--class-filter` 过滤教学班。可省略或留空的配置用 null，零表示确认的零。

成绩先筛到核对学期。累计值 `gpa` 取自教务，`weight` 是对应累计计绩学分，`future` 是未来拟计绩学分。已认定学分写入 `modules`，键为本地计划的模块名称。认定缺失时仅报告代码匹配和待核。见[毕业与学位](rules.md)。

## 选课与换班

```sh
python scripts/workflow.py --plan examples/demo-plan.csv --offerings examples/demo.csv --term 演示 --scope class --fit --base 0001
python scripts/workflow.py --offerings examples/demo.csv --term 演示 --base 0001 --want ECONB1101 --max-credits 8
python scripts/workflow.py --offerings examples/demo.csv --term 演示 --base 0001,0003 --add 0002
```

- `--scope` 可用 all 全校、class 教学班、plan 计划内、focus 未通过且非待出分、arts 艺术清单。名单默认每次 30 条，用 `--limit 0` 看全部，或用 `--offset` 翻页。保留满员班，`--vacant` 只保留有已知余量的班次。`--fit` 检查已知周次和节次，排除时间待核与同课换班。
- `--base` 使用逗号分隔的原班号，覆盖配置或目录的已选表。配置 `base` 使用字符串数组，须与开课学期相符。仅有全校开课表时不能断言与个人课表兼容。
- `--want` 最多给十个课程代码，用逗号分隔。每轮最多保留 128 个组合，优先覆盖目标课程，再减少满员班。最多给三套可行建议，未穷举。默认上限为 30 学分，可按实际要求改。适用政策须核对当期通知。
- `--add` 模拟同代码换班或新增，`--remove` 模拟移除。每次调用独立，重新传入基准和累计变更。本人操作后保留原参数，加 `--after` 复核。班号在不同学期可能重复，有代码时一并检查。

## 教师查询和联网

```sh
python scripts/workflow.py --offerings examples/demo.csv --term 演示 --query "中微 MNY MNB" --wechat
python scripts/workflow.py --workspace "~/sufe-private/term" --only teachers --query "课程名称" --refresh
python scripts/workflow.py --only teachers --teacher "教师全名" --refresh-ratings
python scripts/workflow.py search "中微 作业|考试" --workspace "~/sufe-private/term" --counts
python scripts/workflow.py --workspace "~/sufe-private/term" --only teachers --query "课程名称" --campus
python scripts/workflow.py doctor --online
```

`--only teachers` 默认不从目录引入个人成绩和已选班号，需要核对冲突时显式提供基准。多次传入 `--query` 可分别查询，多次传入 `--teacher` 可直接查多个全名。使用 `--refresh` 同时尝试[上财锐评](ratings.md)与[哆啦校圈](dora.md)。本次响应、历史快照、缓存和本人笔记需区分。某一来源连接失败仍可使用其他结果。

本机工具无法保证网络通畅或第三方接口持续可用。需要登录门户时使用[本人登录与导入](portal.md)。个人文件和分析结果不得随公开版分发。
