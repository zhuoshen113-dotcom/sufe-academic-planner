# 上财锐评与同课反馈

## 在一次查询中更新评分

```sh
python scripts/workflow.py --only teachers --teacher "教师全名" --refresh-ratings
python scripts/workflow.py --offerings /tmp/term.csv --term "目标学期" --as-of "查询日期" --query "课程名称" --refresh-ratings --ratings-cache /tmp/sufe-cache
python scripts/workflow.py --offerings /tmp/term.csv --term "目标学期" --as-of "查询日期" --query "课程名称" --ratings /tmp/ratings.csv --ratings-cache /tmp/sufe-cache
```

将示例中的路径、姓名或课程换成自己的资料。按拼音缩写查老师或比较班次时，需要提供开课表。缺少首字母时会尝试按常用汉字估算，遇到多音字或生僻字请手动补充。

- **更新**　使用 `--refresh-ratings` 时，脚本先核对 [robots.txt](https://sufe.myrating.cn/robots.txt)，再读取[公开教师列表](https://sufe.myrating.cn/home/list.php)。名单在本地匹配，查询词、课表、成绩及登录凭据不会发往该站。每次最多两个请求，间隔至少 2 秒，遇到拒绝、跳转、登录或页面结构异常就停止。脚本不自动访问带查询参数的教师详情页。
- **离线**　`--ratings-cache` 指定仓库外的私有目录，文件名为 `sufe-teacher-ratings.json`。15 分钟内优先复用最近的成功结果。只读缓存时省略 `--refresh-ratings`。没有可用缓存时，仍可从个人版快照或本地评价表取得信息。
- **时效**　核对“更新状态”“来源”“列表查询时间”和各教师的 `rating_origin`、`rating_date`。更新时间是本次看到列表的时间，不代表评价的发表日期。联网失败会保留已有缓存。没有匹配到姓名时，已有快照反馈仍然只代表原快照。

## 合并本地反馈

填写[空白模板](ratings.template.csv)的副本并保存在仓库外，传给 `--ratings`。支持 UTF-8 CSV 或 TSV。每位教师每门课一行。下表为虚构示例。

| 教师 | 学院 | 课程代码 | 教师总评 | 评分人数 | 同课反馈 | 来源链接 | 查询日期 |
|---|---|---|---|---|---|---|---|
| 模拟乙 | 演示学院 | ECONB1101 | 4.2 | 5 | 虚构示例，课后有练习 | | 2026-01-01 |

教师必填。教师总评 1 至 5 分和评分人数须成对填写，也可一起留空。填写反馈时须同时提供课程代码，避免把其他课程意见当作本课证据。仅记录总评时可留空课程代码。来源链接选填，仅接受上财锐评教师详情页。查询日期选填，格式为 YYYY-MM-DD。只保留有权使用的摘要，去掉发帖人的身份和联系方式。

同名多条记录时查看 `rating_pages` 中的学院和链接，不合并打分。若本地记录提供的教师页或学院可以唯一对应，才选择该条。仅查姓名时，带课号的本地记录单列在 `local_course_records`。公开列表和本地表都匹配时，列表提供教师总评，本地记录补充按课程核对的反馈。评分人数不超过 6 人会标注小样本。教师总评无法证明某门课的给分、通过率或教学班质量。
