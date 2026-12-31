# 数据准备与更新

在本 Skill 目录调用 `python scripts/workflow.py`。默认仅使用专业规则，数据文件路径可以是绝对路径。本人数据放在版本库以外的私有临时目录，输入及输出均只保留本次核对所需的字段。门户访问由助手按用户要求完成，脚本本身不登录学校。普通查询无第三方依赖。

## 成绩与认定

- `--grades` 接受带表头的 UTF-8 CSV 或 TSV。按指定截止学期预先筛选，每次正式修读一行。保留未过和重修，删除重复抓取行。可以用课程代码、课程号、六位编号或代码带全角编号。学分必填。成绩或课程绩点至少有一列。不要把学分绩点填入绩点列。计绩可填“是”“否”或留空。通过制成绩写“通过”“不通过”，未出分写“待出分”。“免修不免试”不能当作已通过。
- `--profile` 接受本地 JSON，参照 profile.example.json。没有核实的值保留 null 或省略，零仅代表已确认的零。`gpa` 为门户累计值，`weight` 为该值对应的累计计绩学分，`future` 为未来拟计绩学分。填了门户 GPA 时必须取得配套分母才能预测。`direction` 为 advanced（卓越型）或 venture（创业型）。`base` 为已选班号字符串数组，显式给空数组表示不使用历史班次。课程编号保留前导零。
- modules 为教务认可总学分，按 general 通识、common 学科必修、commonOpt 学科选修、major 专业必修、majorOpt 专业选修、track 个性化、army 军训、sport 体育锻炼、practice 实践教育、paper 论文、intern 实习填写。按代码匹配只提供交叉校验，有模块认定才计算确认差额。未完全认定时逐项报告未知。不要把已选计为已修。
- 内置课程映射见 cohort.json 的 plan，依次为课程名、学分、模块、六位编号。仓库中 art 和 groups 留空。加载个人快照时才读取其艺术清单和班次信息。换学期须另核艺术清单与课程替代，不能直接用旧清单做认定。

## 课表与比较

```sh
python scripts/workflow.py --offerings examples/demo.csv --term 演示 --as-of 示例 --base 0001 --query "中微"
python scripts/workflow.py --offerings /tmp/term.csv --term "目标学期" --as-of "查询日期" --base "班号甲,班号乙" --scope plan --fit
python scripts/workflow.py --snapshot /tmp/sufe-academic-planner.zip --scope all --fit --offset 0 --limit 60
python scripts/workflow.py --snapshot /tmp/sufe-academic-planner.zip --scope arts --vacant
```

只查本专业用 plan，只查成绩中未见通过且不在待出分列表的课程用 focus，班级建议课表用 class，全校用 all。方向待核时 plan 不自动含方向课，应按两个方向分别试算或另查全校。默认含满员。只有用户要求时加 --vacant。--fit 仅筛选无已知冲突、时间完整且未选相同代码的新增班。逐页查完或用 --limit 0，不可把第一页条数当全校结果。每次调用独立，沿用试排时再次传入基础班号及累计变更。若无个人基准，显式给 --base ""，不能声称与个人时间相容。

使用 `--snapshot` 可从个人版 ZIP 直接读取两份 JSON，脚本不会解压、执行或复制压缩包里的代码。可单独用 `--base` 覆盖快照里的已选班号。配合新学期开课表使用时，不沿用原已选班号和原班次的评语。

新课表用 UTF-8 CSV 或 TSV，每个班号一行。班号、课程代码、课程名称、学分必填，必须包含时间列。时间示意为“周一 1-2 单[1-15] 二教101|周三 3-4 [1-8] [10-16] 三教202”。每段只写一个星期及一组节次，多段用竖线或单元格内换行分隔。教师和首字母以顿号分隔且一一对应。需要按拼音缩写查询时补齐首字母。导入新学期会清除旧班次和班号关联评论，教师页和评分仍为历史信息，须复核同名。用 --base 指定对应学期已选，或提供与 --term 完全相同的 profile.term 和 profile.base。

## 评价来源

上财锐评为学生运营网站。仓库未收录真实教师评价。新数据按[上财锐评](https://sufe.myrating.cn/)与教师详情页核实学院、课程、时间、评论指向和人数。新旧信息有差异时列出来源及日期。

仅在用户要求更新校圈或导入已有材料时调用 sync。只处理本人有权查看和保存的内容。输出目录放在版本库外，线上与导入分开。

```sh
python scripts/workflow.py sync --pages 3 --days 30 --output /tmp/sufe-posts
python scripts/workflow.py sync --input /tmp/posts.json --output /tmp/sufe-import
python scripts/workflow.py --snapshot /tmp/sufe-academic-planner.zip --only teachers --query "中微" --posts /tmp/sufe-posts
```

校圈同步基于[原主帖项目](https://github.com/Franctoryer/dora-sufe-report)与[后续列表实现](https://github.com/Franctoryer/dora-campus-guard)。导入支持 data.posts 数组或 data.postDtl 对象。同步工具遵守站点访问规则，遇登录、限流、验证或拒绝时停止。先看退出码和最近成功.json 的来源、检查时间、响应最新时间，再核对主帖和可见回复。--posts 检索状态文件中历次保留的资料，最多显示 25 条线索，时间是主帖时间。新教师、新缩写还要手工核对。严禁用演示数据、提问次数或回复数量估算口碑。历史在线试连曾遇到连接代理拒绝，本包不含真实新帖。
