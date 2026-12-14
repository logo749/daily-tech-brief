---
name: daily-tech-brief
description: 生成中文科技日报（阮一峰《科技爱好者周刊》的日报版）。从 Hacker News、个人博客 RSS、科技媒体与 GitHub 采集候选，打分聚类后由模型读完原文写出 picks.json，渲染成带期号与归档的中文日报。用户要求生成今日科技日报、做一份类似阮一峰周刊的信息汇总、或每天固定推送科技资讯时使用。
---

# 科技日报生成

把"今天技术圈发生了什么"做成一份 1800–2500 字的中文日报，每条都带原始链接、都经过量化排序，写作风格向阮一峰周刊的条目靠。

分五步：**探测源 → 采集候选 → 模型写作 → 机器校验 → 渲染并记账**。前两步全自动，第三步必须由模型读原文完成，中间不许跳。

## 目录

```
daily-tech-brief/
├── SKILL.md
├── references/
│   ├── sources.json      # 55 个源、打分权重、白黑名单
│   ├── picks-schema.json # picks.json 结构约束
│   └── style.md          # 写作规范：条目骨架、硬性规则、反面例子
├── scripts/
│   ├── probe.py          # 源健康探测
│   ├── collect.py        # 采集 + 打分 + 聚类 + 配额
│   ├── check.py          # 校验 picks.json
│   ├── render.py         # 渲染 md/html/feed/归档页
│   ├── commit.py         # 写回状态
│   └── backtest.py       # 回测历史快照
├── state/                # 运行时状态，不入库
│   ├── seen.json         # 历史上过报的 URL 与标题指纹
│   └── source_health.json
└── examples/2026-12-14-sample.md
```

## 第 0 步：准备

先定工作目录，把当天产物放在 `<工作目录>/<YYYY-MM-DD>/` 下。所有脚本都用相对自身位置的配置，可在任何 cwd 运行。

## 第 1 步：探测源（可选，源报错时再做）

```bash
python3 scripts/probe.py            # 全量探测，写 state/source_health.json
python3 scripts/probe.py --only-failing   # 只重探上次失败的
python3 scripts/probe.py --show     # 看健康表，不探测
```

探测只判断"能不能拿到并解析"，不判断内容好坏。稳定在 46–47/55 可用属正常，剩下的多为反爬或 SSL 问题。若可用数突然掉一半，先怀疑网络出口，不要先去改源。

## 第 2 步：采集候选

```bash
python3 scripts/collect.py --out <工作目录>/<YYYY-MM-DD>
```

产出 `candidates.json`。时间窗按星期自适应：工作日 26 小时、周一 62 小时（补上周五晚到周日的空档）、周末 50 小时；要固定窗口用 `--hours`。

打分要点：

- HN 按票数与评论数加权，GitHub 按 star 对数加权，RSS 按源权重。
- 域名新鲜度加分：新域名 +12，近 N 天未出现 +12（数据来自 state/seen.json）。
- 时间衰减是指数式 `0.5 ** (age / 20h)`，不是线性。
- 老仓库惩罚：创建超过 180 天的 GitHub 项目扣 28 分，避免高星老库霸榜。
- 去重：URL 归一化 + 标题指纹（md5 前 16 位，保留 21 天）双轨。
- 噪声过滤：状态页、健康检查页、CVE 编号、纯版本号标题直接丢。
- 跨源聚类：同一事件被多家报道时加分（每多一源 +7，封顶 +21），星形聚类而非传递合并。
- 配额：同域名最多 2 条，HN 最多 10 条、GitHub 最多 6 条、单个 RSS 源最多 2 条，同一事件簇最多 2 条。跨源条目可突破单源配额。

跑完看 stdout 的"候选 N 条 / 源 M/55 可用 / 跨源 X 条 / 新域名 Y% / 指纹去重 Z 条"，这几项能立刻看出是不是当天的正常水位（正常：候选 50–70、源 45±2、跨源 4–8、新域名 90%+）。

## 第 3 步：模型写作

这步不能用脚本代做，必须自己读候选、必要时补读原文，然后写 `picks.json`（结构见 `references/picks-schema.json`，文体见 `references/style.md`）。

顺序：

1. 读 candidates.json，先只看 title/url/score/hosts，挑出 15–20 条备选。
2. 对备选里要看细节的（约 6–10 条），`web_fetch` 原文，拿到真实数字、机制、适用范围。摘要不足以支撑数字的，一律不写数字。
3. 按 style.md 写：每条先给事实、再给机制、最后给判断；标题中文转述；不要形容词堆砌。
4. `tldr` 写三句互不重复的主线句；每条都带 `evidence`，抄 1–2 句原文里支撑数字的话（不显示在成品里，用于事后核对）。
5. 头条 300–500 字 3 段；值得一读 4–6 条；新工具 3–4 条；一句话 3–4 条。

写 picks 时最容易出的三个错：URL 手打写错（一定要从 candidates.json 复制）、同一域名超过 2 条、把摘要里的模糊说法写成确定结论。

## 第 4 步：机器校验

```bash
python3 scripts/check.py --picks <目录>/picks.json --candidates <目录>/candidates.json
python3 scripts/check.py --picks ... --candidates ... --strict   # WARN 也算失败
```

校验项：必填字段、URL 是否真在候选池里（归一化去 www 和尾斜杠后比对）、同域名条数、头条字数、栏目条数区间、tldr 句数与长度、正文数字能否在 evidence 或候选摘要里找到出处、Markdown 链接语法。

ERROR 必须改；WARN 里"数字无出处"最值得看一眼——多数时候确实是把估值写成了实值。check 拦不住的是理解偏差和对因果关系的误读，那部分只能靠回原文。

## 第 5 步：渲染与记账

```bash
python3 scripts/render.py --picks <目录>/picks.json --out <目录>/
python3 scripts/commit.py --candidates <目录>/candidates.json --picks <目录>/picks.json
```

render 会按期号自增（读 index.json）、注入今日三句、条目 ≥8 条时生成锚点目录、同时输出 md/html/feed.xml，并重写归档页 index.html。**回放历史日期必须加 `--no-index`**，否则期号会被推高。

commit 写回 seen.json 的 domains/urls/fps（指纹按 21 天裁剪，域名保留最近 3000 条）。这一步漏了，明天的"新域名加分"就是错的。

最后把 md 链接与 html 交付给用户。

## 调参与回测

改 `references/sources.json` 的权重后不要凭感觉，用回测验证：

```bash
python3 scripts/backtest.py --snapshots state/snapshots/* --config-a references/sources.json --config-b /tmp/alt.json --top 8
```

输出新配置下的 top-K 重叠率与位移条数。重叠 100% 说明改动没起作用；重叠骤降到 50% 以下说明动了太多。

## 常见故障

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 可用源数从 46 掉到 20 | 网络出口问题或 DNS 污染 | 换网络重试，别改代码 |
| 候选里大量 status / outage | 噪声过滤规则没命中 | 往 blacklist_hosts 或 NOISE_HOST 补域名 |
| 一条 HN 帖压制全榜 | 单源配额失效 | 检查 source_caps 是否被覆盖，看 per_host_cap |
| 跨源只有 0–1 条 | 聚类阈值太严或标题主语不同 | 看 same_event 命中的 lead_of 结果，再调 jaccard/overlap |
| 成簇后把不相关项目并进来 | 短标题被长标题完全覆盖 | 词数比 ≥0.55 的约束不能去掉 |
| 期号连续跳号 | 回放旧日期没加 --no-index | 手动修 index.json，养成回放必加开关的习惯 |
| check 报 URL 不存在 | 手打了 URL 或链接带追踪参数 | 从 candidates.json 复制，去掉 utm_* |

## 自动化

`.github/workflows/collect.yml` 已配每日 01:00 UTC（北京 09:00）只跑探测与采集，把快照上传成 artifact。写作环节需要模型读原文，不放在 CI 里。

## 已知限制

源可达性随网络环境变化；两三个词的短标题做聚类会失效；check 只能抓住形式错误；CI 不持久化 seen.json，跨天的新鲜度加分要本地跑才有。
