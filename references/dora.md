# 哆啦校圈查询与网络诊断

## 先检查能否连接

本机已安装 Python 时，Windows 可运行根目录中的 `check-network.cmd`，macOS 可在终端执行 `sh check-network.command`。两者都只运行下面的在线诊断命令。

```sh
python scripts/workflow.py doctor
python scripts/workflow.py doctor --online
```

第一条命令离线运行。校圈诊断中的 `https_proxy_configured` 仅表示是否设置了 HTTPS 代理环境变量，不能据此判断本次连接经过哪里。第二条命令先检查 `cdn.dolacc.com` 的 `robots.txt`，规则允许时读取一页上财主帖列表。只输出状态、时间和计数，不显示代理地址、帖子正文或回复，不保存诊断数据。

| 返回值 | 如何判断 |
| --- | --- |
| `stage=policy` 或 `stage=list` | 分别表示检查访问规则、读取主帖列表两个阶段 |
| `category=proxy` | 代理隧道建立失败或代理明确拒绝。即使 `proxy_status=403`，也无法确认目标站是否拒绝。可请网络管理员检查代理策略 |
| `http_denied` | 收到 HTTP 401、403 或 451，可能来自站点或网关。停止自动更新 |
| `policy_denied`、`policy_invalid`、`policy_delay` | 规则限制访问、规则无法确认或请求间隔超出支持范围。本次未取得可用列表 |
| `dns`、`timeout`、`tls`、`connection` | 检查域名解析、网络连接、系统时间或证书信任设置。保留证书校验 |
| `rate_limited`、`redirect`、`http_error` | 限流、跳转或其他 HTTP 异常。遵守站点提示，避免连续重试 |
| `response_unusable`、`too_large` | 可能需要授权或验证、响应格式变化，或单页超过 2 MB。具体原因见 `message` |
| `ok=true` | 列表可解析。若 `category=empty`，本次返回空列表，暂时无法判断新帖情况 |

## 在比较教师时刷新

```sh
python scripts/workflow.py --offerings /tmp/term.csv --term "目标学期" --as-of "查询日期" --only teachers --query "课程名称" --refresh-posts --post-pages 1
```

替换示例路径、学期、日期和查询词。默认读 1 页，最多 3 页，每页请求 10 条。只匹配最近 30 天内的上财主帖及列表随附的可见回复。请求间隔至少 2 秒，并遵守站点的频率限制。每次都从最新列表开始，不请求帖子详情，不使用站点令牌或登录凭据。教师、缩写和课程只在本机匹配，查询词、个人课表和成绩不会发给校圈。

联动刷新只在内存处理，任一页失败就丢弃本次结果。核对 `checked_at` 和 `latest_in_response`，分别为检查时间和响应中的最新主帖时间，均为北京时间。最新主帖距今超过 48 小时会提示。没匹配到线索只能说明本次窗口内未检出。提问、回复数量及缩写重名均不足以判断教学口碑。

## 读取获准使用的本地材料

网络不可用时，可导入有权保存的 JSON。单页支持 `data.posts` 数组或 `data.postDtl` 对象，也可传入包含多页 JSON 的文件夹。

```sh
python scripts/workflow.py sync --input /tmp/posts.json --output /tmp/sufe-import
python scripts/workflow.py --offerings /tmp/term.csv --term "目标学期" --as-of "查询日期" --only teachers --query "课程名称" --posts /tmp/sufe-import
```

`sync` 会写出本地报告和历史记录。请将输入与输出放在仓库外的个人目录，使用前核对 `最近成功.json` 的来源和时间。自动脱敏无法识别所有个人信息，避免公开上传原帖、回复或状态文件。

## 在本人微信中核对

小程序登录凭证由对应开发者的服务器处理，登录状态有有效期。参见微信的 [小程序登录说明](https://developers.weixin.qq.com/miniprogram/dev/framework/open-ability/login.html) 和 [官方接口类型说明](https://github.com/wechat-miniprogram/api-typings/blob/master/types/wx/lib.wx.api.d.ts)。学校门户的浏览器配置只用于门户。微信电脑端扫码登录无法直接赋予脚本访问其他小程序的权限。这里未接入哆啦校圈的官方第三方登录服务。

1. 用 `--wechat` 在本机生成课程全称、教师名和简称组合。校圈刷新失败或没有匹配线索时也会给出检索词。
2. 在本人微信里打开小程序，按页面要求完成登录和学校认证。若客户端支持搜索，用检索词逐条核实课程、时间和重名情况。只在有权查看和保存的范围内整理摘要。
3. 复制[摘记模板](notes.template.csv)到自己的目录，命名为 `校圈摘记.csv`。每行填日期、主帖摘要和可选的回复摘要，日期用 YYYY-MM-DD，未知则留空。写清教师或课程，删除昵称、联系方式与身份细节。脚本不访问微信、不读剪贴板。本人摘记与线上结果分开显示。

```sh
python scripts/workflow.py --offerings examples/demo.csv --term 演示 --query "中微 MNY" --wechat
python scripts/workflow.py --workspace "~/sufe-private/term" --query "课程名称" --wechat
```

可用 `--notes` 显式指定摘记路径。如需要持续取数，可向平台申请只读接口或授权导出，核对可访问字段、用途和频率。请勿把小程序密钥、会话令牌或账号信息发给助手。
