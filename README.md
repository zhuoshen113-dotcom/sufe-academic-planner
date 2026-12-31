# 上财学业与选课助手

一个在 Codex 对话中使用的 Skill。支持按培养计划查毕业缺口、估算 GPA、试排课程，以及用课程名、班号或教师姓名首字母比较同课班次。不会提交选课或退课。

**适用范围**　毕业核对内置上海财经大学商学院 2024 级市场营销本科培养计划。其他专业可以使用课表和教师查询，毕业要求应根据本人年级与专业另行核实。这里的结果仅用于规划，学分认定和学位审查以学校为准。

## 安装

下载仓库 ZIP 并解压，将含有 `SKILL.md` 的文件夹改名为 `sufe-academic-planner`，放进项目的 `.agents/skills/` 目录。也可以在目标项目根目录运行以下命令。

```sh
git clone https://github.com/zhuoshen113-dotcom/sufe-academic-planner.git .agents/skills/sufe-academic-planner
```

在该项目打开一个新的 Codex 对话，输入下面任一句。运行脚本需要 Python 3.10 或更新版本，无需安装第三方依赖。

> $sufe-academic-planner 用示例课表比较中微 MNY 和 MNB，假设我已选 0001。满员班也保留。

> $sufe-academic-planner 按我的成绩单和教务认定逐项核对毕业学分，把待出分课程和重修单独列出来。

> $sufe-academic-planner 按我提供的全校开课表和已选班号，给两套不冲突的方案，优先补必修。

## 一分钟试用

在这个仓库目录运行下列命令。演示数据均为虚构，无需登录。

```sh
python scripts/workflow.py --offerings examples/demo.csv --term 演示 --as-of 示例 --base 0001 --only teachers --query "中微 MNY MNB"
```

预期结果如下。

| 演示班号 | 教师 | 人数 | 与 0001 的关系 |
| --- | --- | --- | --- |
| 0002 | 模拟乙 MNY | 30/30 | 双周上课，与单周的 0001 错开。可作为满员备选 |
| 0003 | 模拟丙 MNB | 21/30 | 在部分教学周的周一第 2 节冲突 |

## 换成自己的资料

按需填写下列文件的副本。请把自己的文件保存在仓库外，保留班号前导零。

| 想做的事 | 准备什么 |
| --- | --- |
| 核对毕业和 GPA | [成绩模板](references/grades.template.csv) 和 [教务认定模板](references/profile.example.json) |
| 查老师、试排课程 | [开课表模板](references/offerings.template.csv)，可参考[虚构示例](examples/demo.csv)。另提供个人已选班号 |
| 核验校规 | [毕业、学位与选课说明](references/rules.md) |
| 使用本地快照和校圈线索 | [输入格式及更新方式](references/inputs.md) |

公开版不含真实课表、成绩、教师评分、校内附件或校圈帖子。教学周、单双周和节次均参与冲突检查，考试安排、实时余量和选课资格须另查。脚本默认离线，明确运行校圈在线更新命令时才请求第三方站点。查询门户需要可用的授权会话，切勿将凭据写入仓库。校圈接口可能不可用，未取得的数据不能作为评价依据。

本项目为非官方辅助工具。校圈字段及更新方式参考 [原主帖项目](https://github.com/Franctoryer/dora-sufe-report) 与 [后续列表实现](https://github.com/Franctoryer/dora-campus-guard)。离线测试可运行 `python -m unittest discover -s tests -v`。
