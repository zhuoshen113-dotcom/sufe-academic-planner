# 哆啦校圈搜索与更新

无需登录学校门户。使用 Python 3.10 或以上版本，在技能目录运行。默认输出 JSON，加 `--text` 看简明文本。Windows 可用 `py -3 -X utf8` 代替 `python`，macOS 可用 `python3`。

## 先判断能查到哪一天

| 目的 | 命令 | 读取范围 |
| --- | --- | --- |
| 检查是否拿到今天的上财主帖 | `python scripts/workflow.py latest --text` | 只看本次联网，默认一页，无正文 |
| 查看本次列表里的今日主帖 | `python scripts/workflow.py crawl --today --text` | 只看本次联网，默认最多显示 8 条主帖片段 |
| 查看本机库的日期与条数 | `python scripts/workflow.py search --stats --text` | 不联网 |
| 浏览本人库中最新的 5 条主帖 | `python scripts/workflow.py search --newest --limit 5 --text` | 排除日期未知的记录，按主帖编号去重 |
| 只在本机库查今日主帖 | `python scripts/workflow.py search --today --newest --text` | 不联网，没有覆盖时会说明 |

**当前限制**　2026 年 12 月 31 日实测，新版列表域名的[访问规则](https://cdn5.dolacc.com/robots.txt)对普通爬虫声明 `Disallow: /`。实测在规则检查阶段停止，未请求帖子列表。新版上财列表的真实响应、分页和近期正文仍待允许访问后验证。可用本人获准保存的近期导出或匿名摘记补充。不提供虚拟账号、微信凭证导入或自动登录。

`latest` 返回码 0 表示本次确实拿到了北京时间今天的主帖，2 表示访问或解析失败，3 表示可读取但没有取得今天的主帖。`crawl` 的 0 和 3 依据所选日期范围判定。出现当日主帖不能证明全天采集完整。没有获得数据也无法推断当天无人发帖。

## 免命令行使用

- Windows 双击 `search-campus.cmd`，macOS 在终端运行 `sh search-campus.command`，其他系统运行 `python scripts/workflow.py search --interactive`。
- 菜单 1 首次获取上财公开历史库，2 离线搜索，3 导入文件，4 尝试读取一页近期列表，5 使用虚构材料。选 4 时若本次失败，可能仍会搜索本机库，留意来源提示。
- 输入 `中微 给分|作业` 可查同时提及中微和给分或作业的帖子。按提示输入 n 翻页，输入空行返回菜单。

## 用本人获准的近期资料

先将材料放在代码仓库之外。示例中的路径可替换为本人文件的绝对路径。第一条仅查这份文件，第二条将它合并到本人库，第三条查保存后的结果。

```sh
python scripts/workflow.py search --input "~/sufe-private/校圈.csv" --source input --newest --text
python scripts/workflow.py search --input "~/sufe-private/校圈.csv" --save --stats
python scripts/workflow.py search "中微 作业" --source local --where thread --days 30 --text
```

- CSV 或 TSV 可用[校圈模板](campus.template.csv)。每行一条主帖和一条可选回复。同一主帖有多条回复时，重复主帖信息并分行填写回复。支持 UTF-8、带字节序标记的 UTF-16 和 GB18030。
- 学校编号填 16，或在学校列填上财、上海财经大学、SUFE。其他学校请用真实数字编号，并指定 `--school`。只有亲自核实缺少学校字段的材料均来自目标学校后，才加 `--confirm-school`。已标明其他学校的行会跳过。
- 主帖编号可填正整数，没有时留空，按学校、日期与主帖摘要生成本地标识。日期用 YYYY-MM-DD 或含时间的 ISO 日期。无时区按北京时间。日期未知可留空，此类主帖不进入日期筛选和最新列表。不要用导出日期代替发帖日期。
- 主帖摘要必填，回复摘要可以留空。请事先删除昵称、联系方式和能够识别个人的细节。工具会清理部分常见联系方式，仍需本人检查。重复导入同一主帖和回复不会重复计数。同编号主帖正文或日期被修正时会替换旧主帖和它的回复。
- JSON 支持记录数组、`data.posts`、`data.postDtl`，也可用每行一条记录的 JSONL 或 NDJSON。常用字段为 `school_id`、`id`、`create_time`、`content`、`replies`。回复可写成文本数组或含 `content` 的对象数组。时间支持秒和毫秒时间戳。也可指定旧版 `sync` 输出中含 `state.json` 的目录。
- 多个文件可重复传 `--input`。单批不超过 64 MiB、30 万条，单个 JSON 不超过 24 MiB。解析异常时撤销该批导入。留意报告的读取行、有效行、跳过行和资料库总量。以 `--source input` 检查当次文件时不使用 `--save`。
- 默认目录是 `~/.sufe-academic-planner/campus/`。可用 `--workspace "~/sufe-private/term"` 改为个人学期目录下的 `campus/`，以后复用同一参数。不同学校、公开历史库、本人导入与近期缓存各自分开。首次历史建库以外，只有显式 `--save` 才会保留此次查询的新材料。

## 用上财历史档案

```sh
python scripts/workflow.py search "中微 给分|考试" --history --text
python scripts/workflow.py search "中微" --source history --counts
python scripts/workflow.py search --history-file "~/Downloads/sufe_data.csv" --stats
```

首次使用 `--history` 从 GitHub 获取[指定版本的 sufe_data.csv](https://github.com/Franctoryer/dora-sufe-report/blob/8387f2fd954d8ce118552b3803d00501ffa89382/datasets/sufe_data.csv)，约 22.5 MB。GitHub 连接不稳定时，可在可访问 GitHub 的设备下载原始 CSV 后，用第三条命令离线建库。保持原始字节，避免用表格软件另存。校验文件长度、SHA-256、行数与学校编号后建库。已有库会直接复用。

经核实，档案含 124,343 条学校编号为 16 的原始记录，清理后有 124,339 条可搜索主帖。最早为北京时间 2024 年 1 月 1 日 00:04:57，最新为 2024 年 12 月 28 日 17:03:52。没有回复正文。评论数、提问数和词频都不足以说明教学质量。学校编号与日期只适用于这份档案。

## 搜索与比较教师

```sh
python scripts/workflow.py search "中微 MNY" --demo --where thread --text
python scripts/workflow.py search "中微 期末|作业" --exclude 换课 --sort newest --limit 5 --text
python scripts/workflow.py search "中微" --kind experience --where reply --text
python scripts/workflow.py search "中微" --since 2024-12-01 --until 2024-12-28 --counts
python scripts/workflow.py --workspace "~/sufe-private/term" --only teachers --query "课程名称" --campus
```

- 课程名和常见简称会扩展，空格分组，竖线分隔同组备选词。用 `--match any` 让组间任选，用 `--literal` 把输入视作一个词组并关闭别名。缩写忽略大小写和常见分隔点，不在更长的英数字串中匹配。没有开课表时，缩写无法确认具体教师。
- 默认分别查每条主帖与回复。用 `--where post` 只查主帖，`--where reply` 只查回复。`--where thread` 允许主帖和它的一条回复共同命中，不会跨回复拼凑。依赖上下文的结果需核实指向。
- `--kind` 可选 experience、question、trade、other。分类是文字线索，疑似体验需要人工核实。用 `--counts` 查看分布，`--limit` 限制每页 1 至 50 条，`--offset` 根据返回的下一页偏移继续查。日期以主帖为准，起止日均包括当天，回复沿用主帖日期。
- 默认联查已有库。用 `--source` 指定 history 历史档案、recent 已保存的公开列表、local 本人库、input 本次导入或 online 本次联网。查询日期未覆盖、未取得资料或仅查回复但缺少回复正文时，命中条数返回 null。
- 教师对比可用 `--campus-dir "~/.sufe-academic-planner"` 指定校圈库的上级目录。同课线索要求课程和教师在同一条主帖或回复中出现。同课缩写冲突时不向某位教师归属，跨课程同名、多人同文和缩写仍须复核。查询范围过大时按提示缩小到 15 门课以内。

## 联网行为与诊断

```sh
python scripts/workflow.py doctor
python scripts/workflow.py doctor --online
python scripts/workflow.py crawl "选课" --pages 2 --recent-days 7 --save --text
python scripts/workflow.py search "中微" --online --source online --text
python scripts/workflow.py --offerings examples/demo.csv --term 演示 --query "中微 MNY" --wechat
```

`doctor` 离线检查配置，`doctor --online` 检查站点规则，允许后读取一页上财列表，只输出状态、时间和计数。Windows 可使用 `check-network.cmd`，macOS 用 `sh check-network.command`。代理环境变量仅说明本机配置情况。

`latest`、`crawl`、`search --online` 和教师查询的 `--refresh-posts` 默认检查新版 Postlist。每次从最新列表开始，默认 1 页、每页请求 10 条，默认回看 30 天。不逐个枚举编号，不取登录凭证，不跨站补抓详情。只接收有可核实的本校标记、日期与可见正文的主帖和随附回复。普通查询词只在本机匹配。只有另加 `--site-keyword` 才会将指定文本放入允许请求的列表地址，服务端是否支持尚未验证。

每次独立查询最多 30 页，教师联查最多 3 页，请求间隔至少 2 秒并遵循站点限制。任一页访问或解析失败就丢弃整次返回。`--save` 只保存本次成功读取且符合日期范围的主帖和随附回复，包含未命中关键词的部分。文件导入加 `--save` 时会合并整个文件中符合校验的记录。旧版 `sync` 和 `--feed classic` 仅供兼容原有使用环境，程序不会在访问受限时自动换入口。

| 诊断字段 | 含义 |
| --- | --- |
| `checked_at`、`latest_in_response` | 北京时间检查时刻与响应中最新的可核实主帖时间，分别用于诊断与判断时效 |
| `stage=policy`、`list_requested=false` | 停在站点规则检查，未向列表发出请求 |
| `policy_denied`、`policy_invalid`、`policy_delay` | 路径限制访问、规则无法确认或间隔超过工具支持范围 |
| `proxy`、`dns`、`timeout`、`tls`、`connection` | 代理、解析、超时、证书或网络连接异常。可请管理员核对网络配置，保留证书校验 |
| `http_denied`、`rate_limited`、`redirect`、`http_error` | 访问受限、限流、跳转或其他 HTTP 异常，请停止重复请求 |
| `response_unusable`、`too_large` | 可能需要登录或验证、格式改变，或单页超过 2 MB |
| `ok=true`、`category=empty` | 收到可解析的空列表，无法判断实际上是否存在新帖 |

本人微信中有权查看的内容，可用 `--wechat` 生成课程和教师检索词，核对时间、学期和教师后按上面的模板保存允许使用的匿名摘要。原有[摘记模板](notes.template.csv)也可继续用于 `--notes`。微信扫码登录和学校门户登录均不授予脚本访问第三方小程序的权限。详见[微信小程序登录说明](https://developers.weixin.qq.com/miniprogram/dev/framework/open-ability/login.html)。

需要持续同步时，应向平台申请允许自动访问的上财只读接口或授权导出，并确认学校范围、字段、使用目的和频率。请勿把密码、验证码、会话令牌、完整原帖或个人资料放进公开仓库。
