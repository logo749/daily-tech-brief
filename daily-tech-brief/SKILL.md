---
name: daily-tech-brief
description: 生成中文科技日报/信息简报（阮一峰《科技爱好者周刊》的日报版），流程为：从 Hacker News、Ask HN 每月项目帖、55 个 RSS 源（个人博客、科技媒体、中文站点）与 GitHub 采集候选 → 事件聚类做跨源交叉验证、标题指纹与 URL 跨天去重、按来源配额打分 → 模型读原文写中文转述并标注 evidence → check.py 校验链接与数字 → 渲染 Markdown/HTML/JSON Feed 并累积归档。当用户要求"每日科技简报""今日科技动态""信息日报""类似阮一峰周刊的日报""每天帮我整理科技新闻"，或要求定时推送这类报告时使用。不适用于单篇文章摘要、纯新闻搜索、非科技领域日报。
---

# 科技日报生成

脚本做确定性的活（采集、去重、聚类、打分、校验、渲染），你只负责读原文和写好那几句话。**不要跳过 check.py**，它是唯一能拦住"编造链接和数字"的环节。

`$SKILL` = 本技能目录（SKILL.md 所在目录）。Bash 每次调用是独立进程，执行时请直接写绝对路径。

## 工作目录

```
.brief/<YYYY-MM-DD>/
├── candidates.json        # collect.py：候选 + 打分 + 聚类信息
├── picks.json             # 你写：成品文字 + evidence
├── <date>-科技日报.md/.html/.json
└── index.json / index.html  # 期号与归档（render.py 维护）
```

## 流程

### 第 1 步：健康检查（每天跑一次，10 秒）

```bash
python3 $SKILL/scripts/probe.py --only-failing
```

只重试上次失败的源，成功的不重复探测。想全量重建用 `probe.py`，只看状态用 `probe.py --show`。连续失败 3 次的源会被 collect.py 自动降权，7 次后跳过——不要手工删 feed，让健康度自然淘汰。

### 第 2 步：采集

```bash
python3 $SKILL/scripts/collect.py --out .brief/$(date +%F)
```

- 时间窗**按星期自适应**：工作日 26h、周一 62h（补周末）、周末 50h。要覆盖长假用 `--hours 120`。
- `--limit 60` 是候选池大小，`--excerpts 15` 只给分数最高的 15 条补抓正文摘要（`tier=full`），其余靠 RSS 自带摘要（`tier=summary`）。全抓 60 条纯属浪费。
- Ask HN 的每月固定帖（"What are you working on" 之类）会被单独挖一遍：每条顶层评论是一个人在介绍自己的项目，`source=hn_ask`，标题形如 `daria.gg — D&D 会话助手`，`text` 是评论全文。这类条目没有票数，按文本长度和有无比外链定价，配额 `source_caps.hn_ask` 默认 3 条。
- 输出末尾会打印可用源数、跨源交叉条数、新域名占比、Ask 线程条数。**跨源交叉 0–2 条说明聚类没起作用或今天确实没有共识事件**；可用源数低于 30 说明网络有问题，先跑 probe；Ask 线程 0 条说明当月帖还没发或已超出 `lookback_days`（默认 35 天）。

### 第 3 步：读候选

`Read` 打开 `candidates.json`，重点看四个字段：

- `tier`：`full` 表示已抓到正文摘要，优先读这些。
- `cluster.hosts`：长度 ≥2 表示有 n 个独立域名报道同一事件，这是**今天最该上版面**的信号；长度 ≥4 基本可以直接当头条候选。
- `novelty`：`new` = 该域名在本刊第一次出现，是新鲜感来源；`recent` = 5 天内出现过，除非事件有新进展否则别选。
- `source=hn_ask`：来自 Ask HN 每月帖的个人项目，`category` 已标成 `tool`，`thread` 字段是所在帖子标题，`posted_at` 是评论日期（`ts` 被故意设成今天，否则半衰期会把两周前的评论衰减到 0 分）。这类条目最适合"新工具"栏目，但别超过 2 条——它们是个人作品，不是行业事件。
- `score` 只用来排序，不要把它当结论。分数高的可能是"高票但没信息量"的讨论帖。

### 第 4 步：补读原文（必做）

- 头条必须 `web_fetch` 读全文；`cluster` 大的事件，至少读两个不同来源，看口径是否一致。
- 其余条目至少读 3–5 条，优先读 `tier=full` 但 `excerpt` 短的。
- 取不到正文（付费墙、反爬）时只用摘要里的事实，宁可不写数字。
- 严禁按标题猜内容。标题里没有的数字、因果、结论，一律不能写。

### 第 5 步：撰写 picks.json

先读 `references/style.md`（写作规范）与 `references/picks-schema.json`（字段）。要点：

- 头条 1 条 300–500 字 3 段；值得一读 4–6 条各 40–90 字；新工具 3–4 条各 20–50 字；一句话 3–4 条各 ≤60 字。
- 顶部 `tldr` 三句，是给没时间的人看的主线。
- 每条填 `evidence`，抄原文里支撑数字的短句。
- 同一域名最多 2 条，同一主题最多 2 条。

### 第 6 步：校验（不可跳过）

```bash
python3 $SKILL/scripts/check.py --picks .brief/$(date +%F)/picks.json \
                                --candidates .brief/$(date +%F)/candidates.json
```

`ERROR` 必须改完：链接不在候选池（最常见的是模型自己拼了个 URL）、字数严重不对、同域名超过 2 条。`WARN` 逐条判断，尤其是 `[number] 数字没有在候选素材里出现`——那通常意味着你自己算了一个数，要么补 evidence，要么删掉。

### 第 7 步：渲染与提交

```bash
python3 $SKILL/scripts/render.py --picks .brief/$(date +%F)/picks.json --out .brief/$(date +%F)
python3 $SKILL/scripts/commit.py --candidates .brief/$(date +%F)/candidates.json \
                                 --picks .brief/$(date +%F)/picks.json
```

`render.py` 自动分配期号（读 `index.json`）、生成目录锚点、Markdown/HTML/JSON Feed，并刷新归档页 `index.html`。回放旧稿加 `--no-index`，否则期号会被重排。

`commit.py` 写入域名、URL 和标题指纹。**不跑这一步，第二天会重复推同一批链接。** 当天候选池里还有不少想留到以后用的（Ask 线程尤其明显，147 条里只用 3 条），加 `--mark-candidates` 会把整个候选池一起记账，避免同一批项目连续几天反复浮现。

### 第 8 步：交付

- `present_files` 交付 `.html`（优先）与 `.md`；要发飞书就用 lark-doc 把 Markdown 建成文档。
- 回复正文给 3–5 句导读：今天主线、最值得点开的一条、本期跨源交叉几条。不要把整篇贴一遍。

## 调参与回测

改 `references/sources.json` 里的权重后，**不要只看当天 top10 顺眼就收**：

```bash
python3 $SKILL/scripts/backtest.py --snapshots ".brief/*/candidates.json" \
  --config-b /tmp/new-sources.json --top 10
```

它用历史快照重算排序，输出两套权重下 top10 的重叠率与位移明细。重叠低于 60% 说明改动足够激进，抽两三期人工确认新排法确实更合口味再定稿。没有快照可回放时，先跑几天攒数据。

主要旋钮：`scoring.hn_points`（HN 票数权重，调高会让 HN 更主导）、`scoring.source_caps`（每个来源能占几个候选位，`hn` 默认 10、`hn_ask` 默认 3）、`cluster.jaccard`（同事件判定松紧，调低会并入更多但更容易误并）、`repeat_penalty_days`（默认 5 天）。

## 定时推送

用户要"每天早上自动发"时，用 doubao-cron-scheduler 建任务，cron `0 9 * * *`（Asia/Shanghai），指令：

> 执行 daily-tech-brief 技能，生成今天的科技日报，交付 Markdown 与 HTML，并在回复里给 5 句导读。

先手动跑通一次，确认 `state/seen.json` 里有 fps 与 urls，再挂定时。仓库里的 `.github/workflows/collect.yml` 只能做采集那一段（写作需要模型），别把它当全自动方案。

## 常见失败

| 现象 | 处理 |
|---|---|
| `candidates.json` 为空 | 全部源失败；`probe.py` 看哪些挂了，`--hours 72` 重试 |
| 可用源数突然掉一半 | 网络出口问题，不是配置问题；先 probe 再改配置 |
| 候选全是 GitHub 项目 | `--no-github`，或调低 `github_weight`、检查 `github_stale_penalty` |
| Ask 线程 0 条 | 当月帖未发、超出 `lookback_days`，或 Algolia 挂了；不致命，当普通一天过 |
| 一条新闻占了半个版面 | `per_cluster_cap`（默认 2）没生效，确认聚类是否把它并成了一簇 |
| 两天内容高度重复 | 第 7 步是否跑了 commit.py；`state/seen.json` 的 `fps` 是否为空 |
| check.py 报链接不在候选池 | 模型编了 URL；从 candidates.json 里复制真实链接 |
| 期号错乱 | `index.json` 被手工改过；或回放旧稿时忘了 `--no-index` |
