---
name: daily-tech-brief
description: 生成中文科技日报/信息简报（阮一峰《科技爱好者周刊》的日报版）。流程：从 Hacker News、Ask HN 每月项目帖、55+ 个 RSS 源（个人博客、科技媒体、中文站点）、GitHub 与 GitHub 仓库跟踪采集候选 → 合并模型用搜索工具跑出的自然语言源结果 → 事件聚类做跨源交叉验证、标题指纹与 URL 跨天去重、关键词加权与来源配额打分 → 为高分候选存正文快照 → 模型读原文写中文转述并逐字引用 evidence → check.py 对照落盘原文核验 evidence 与数字 → enrich.py 抓封面图 → 渲染内联图片、带页内阅读弹窗的 Markdown/HTML/JSON Feed 并累积归档。当用户要求"每日科技简报""今日科技动态""信息日报""类似阮一峰周刊的日报""每天帮我整理科技新闻"，或要求定时推送这类报告时使用。不适用于单篇文章摘要、纯新闻搜索、非科技领域日报。
---

# 科技日报生成

脚本做确定性的活（采集、去重、聚类、打分、核验、配图、渲染），你只负责跑自然语言源、读原文、写好那几句话。**不要跳过 check.py**，它是唯一能拦住"编造链接、数字和证据"的环节。

`$SKILL` = 本技能目录（SKILL.md 所在目录）。Bash 每次调用是独立进程，执行时请直接写绝对路径。

## 工作目录

```
.brief/<YYYY-MM-DD>/
├── candidates.json        # collect.py：候选 + 打分 + 聚类信息 + prompts 列表
├── prompt_results.json    # 你写：自然语言源搜回来的条目（配置了 prompts 才有）
├── pages/NN.txt           # collect.py 存的高分候选正文快照（evidence 核验用）
├── picks.json             # 你写：成品文字 + evidence (+ 可选 body、image)
├── media/*.webp           # enrich.py 抓的封面图（render 会内联进 HTML）
├── <date>-科技日报.md/.html/.json
└── index.json / index.html # 期号与归档（render.py 维护）
```

## 信息源管理

所有源都在 `references/sources.json`：`feeds`（55 个 RSS，带 `id`、可用 `disabled` 停用）、`repos`（GitHub 仓库跟踪）、`prompts`（自然语言源）、`keywords`（`boost` 加权词 / `exclude` 屏蔽词）。不要手改 JSON，统一走 `sources.py`（原子写，UTF-8 不转义）：

```bash
python3 $SKILL/scripts/sources.py list                          # 看全部源与启停状态
python3 $SKILL/scripts/sources.py toggle --disable 少数派,cnbeta   # 停用（id 或名称，逗号分隔）
python3 $SKILL/scripts/sources.py toggle --enable 少数派
python3 $SKILL/scripts/sources.py add-feed --name "Hacker News Show" --url "https://hnrss.org/show"
python3 $SKILL/scripts/sources.py add-repo --repo owner/repo --name "显示名"   # 跟踪正式版/PR/commit
python3 $SKILL/scripts/sources.py add-prompt --name "B站AI实测" --prompt "检索最近 48 小时 B 站、知乎上本地 AI Agent 的热门实测"
python3 $SKILL/scripts/sources.py set-keywords --boost "agent,MCP,Claude" --exclude "招聘,广告"
python3 $SKILL/scripts/sources.py remove <id>
```

用户口头说"多关注 xx / 别推 xx"时，优先转成 `set-keywords` 或 `add-feed` / `add-repo` / `add-prompt` 落地，而不是只在本次写作时手动过滤。

## 流程

### 第 1 步：健康检查（每天跑一次，10 秒）

```bash
python3 $SKILL/scripts/probe.py --only-failing
```

只重试上次失败的源，成功的不重复探测。想全量重建用 `probe.py`，只看状态用 `probe.py --show`。连续失败 3 次的源会被 collect.py 自动降权，7 次后跳过——不要手工删 feed，让健康度自然淘汰。已停用的源会自动跳过。

### 第 2 步：先看有没有自然语言源要跑

`candidates.json` 里的 `prompts` 来自配置中的 `prompts`（如果没有配置就跳过本步）。每条 prompt 是一句自然语言任务，没有 RSS 的平台（B 站、知乎、Product Hunt、小红书……）靠它补齐。

对每条启用的 prompt，用搜索工具（`general_search` 等）找最近 48 小时的 2–5 条真实结果，写成 `prompt_results.json`：

```json
{"items": [
  {"prompt_id": "b-ai", "title": "条目标题", "url": "https://真实可访问的链接",
   "summary": "一两句原文要点（60–200 字，不要编）", "published_at": "2026-12-22T10:00:00+08:00"}
]}
```

规则：`url` 必须是搜索工具真实返回过的链接，**不许拼**；`prompt_id` 填配置里的 `id`；找不到宁可不写。collect.py 会把它们当成普通候选，统一过黑名单、去重、聚类、域名配额与打分（配额 `source_caps.prompt` 默认 3），不会绕过任何检查。

### 第 3 步：采集

```bash
python3 $SKILL/scripts/collect.py --out .brief/$(date +%F) \
  [--prompt-results .brief/$(date +%F)/prompt_results.json]
```

- 时间窗**按星期自适应**：工作日 26h、周一 62h（补周末）、周末 50h。要覆盖长假用 `--hours 168`。
- `--limit 60` 是候选池大小，`--excerpts 15` 只给分数最高的 15 条抓正文并存快照到 `pages/`（`tier=full`，条目上会多一个 `page_file` 字段），其余靠 RSS 自带摘要（`tier=summary`）。全抓 60 条纯属浪费。
- `repos` 里每个仓库会拉：最多 2 个 `vX.Y` 正式版 release、3 个已合并 PR、4 个最近 commit，`source=github_repo`，带 `repo` 与 `update_type`。GitHub API 限流（匿名每小时 60 次）时自动回退 `releases.atom` / `commits/*.atom`，`stats.repo_status[].degraded=true` 只是提示，数据仍可用；配了 `GITHUB_TOKEN` 环境变量则用 token。
- Ask HN 的每月固定帖（"What are you working on" 之类）会被单独挖一遍：每条顶层评论是一个人在介绍自己的项目，`source=hn_ask`，标题形如 `daria.gg — D&D 会话助手`，评论原文在 `candidates.json` 的 `ask_items` 里（按 id 对应）。这类条目没有票数，按文本长度和有无比外链定价，配额 `source_caps.hn_ask` 默认 3 条。
- 输出末尾会打印可用源数、跨源交叉条数、新域名占比、正文快照数；`stats` 里有 `repo_items`、`prompt_items`、`dropped_keyword`。**跨源交叉 0–2 条说明聚类没起作用或今天确实没有共识事件**；可用源数低于 30 说明网络有问题，先跑 probe；配置了 prompt 但 `prompt_status[].count=0` 说明第 2 步没跑。

### 第 4 步：读候选

`Read` 打开 `candidates.json`，重点看几个字段：

- `tier`：`full` 表示已有正文快照 `page_file`，优先读 `pages/NN.txt`（比 web_fetch 省事、稳定；被截断或需要更多细节再 web_fetch 原文）。
- `cluster.hosts`：长度 ≥2 表示有 n 个独立域名报道同一事件，这是**今天最该上版面**的信号；长度 ≥4 基本可以直接当头条候选。
- `novelty`：`new` = 该域名在本刊第一次出现，是新鲜感来源；`recent` = 5 天内出现过，除非事件有新进展否则别选。
- `source=hn_ask`：来自 Ask HN 每月帖的个人项目，`category` 已标成 `tool`，最适合"新工具"栏目，但别超过 2 条。
- `source=github_repo`：你让跟踪的仓库更新（`update_type` 为 release / pr / commit）。只有正式版和合并 PR 值得写进"新工具/科技动态"，`commit` 基本只作背景。
- `source=prompt`：自然语言源搜回来的条目，和 RSS 同池同规则。
- `score` 只用来排序，不要把它当结论。

### 第 5 步：补读原文（必做）

- 头条必须读全文：先读 `pages/NN.txt`，不够再 `web_fetch`；`cluster` 大的事件，至少读两个不同来源，看口径是否一致。
- 其余条目至少读 3–5 条，优先读 `tier=full` 但 `page_file` 缺失（抓不到正文）或 `excerpt` 短的。
- 取不到正文（付费墙、反爬）时只用摘要里的事实，宁可不写数字。
- 严禁按标题猜内容。标题里没有的数字、因果、结论，一律不能写。

### 第 6 步：撰写 picks.json

先读 `references/style.md`（写作规范）与 `references/picks-schema.json`（字段）。要点：

- 头条 1 条 300–500 字 3 段；值得一读 4–6 条各 40–90 字；新工具 3–4 条各 20–50 字；一句话 3–4 条各 ≤60 字。
- 顶部 `tldr` 三句，是给没时间的人看的主线。
- 每条填 `evidence`，**从 `pages/NN.txt` 或 `excerpt` 里逐字复制**支撑数字的原句（不改写、不翻译、不加省略号）；没有正文快照的条目尤其要抄对，否则无法核验。
- 可选 `body`（字符串数组）：给值得读全文的 1–3 条多写 2–4 段页内正文（只写原文里有的信息），读者点标题时在弹窗里能读完，不用跳出去。没有把握就留空，弹窗会显示 `text`。
- 可选 `image`：一般不填，交给 enrich.py 自动抓封面。
- 同一域名最多 2 条，同一主题最多 2 条。

### 第 7 步：校验（不可跳过）

```bash
python3 $SKILL/scripts/check.py --picks .brief/$(date +%F)/picks.json \
                                --candidates .brief/$(date +%F)/candidates.json
```

- `[evidence]` 错误：evidence 在 标题 + 摘要 + 正文快照里找不到逐字匹配（有快照的条目报 ERROR，没快照的报 WARN）。**不要改 evidence 的文字去糊弄**，回原文找真实那句；找不到就说明这个数字/说法站不住，删掉。
- `[number]` 提醒：数字没在语料（标题/摘要/正文快照）里出现过——通常是你自己算的数或改写错的数，回原文核对或删掉。
- 其余 `ERROR` 必须改完：链接不在候选池（最常见的是模型自己拼了个 URL）、字数严重不对、同域名超过 2 条。

### 第 8 步：配图与渲染

```bash
python3 $SKILL/scripts/enrich.py --picks .brief/$(date +%F)/picks.json --out .brief/$(date +%F)
python3 $SKILL/scripts/render.py --picks .brief/$(date +%F)/picks.json --out .brief/$(date +%F)
python3 $SKILL/scripts/commit.py --candidates .brief/$(date +%F)/candidates.json \
                                 --picks .brief/$(date +%F)/picks.json
```

- `enrich.py` 给头条与各条目抓 `og:image`（GitHub 仓库直接拼社交卡片图），压成 720×420 webp 存 `media/`，把相对路径写回 `picks.json` 的 `image`。封面图能拿到 60% 以上就算正常，个别拿不到不影响；`--max 16` 控制条数，`--force` 重抓。
- `render.py` 自动分配期号（读 `index.json`）、生成目录锚点、Markdown/HTML/JSON Feed，并刷新归档页 `index.html`。**HTML 是单文件**：封面图以 base64 内联，不请求任何外链；点条目标题或缩略图在页内弹窗阅读（有 `body` 显示全文段落，否则显示 `text` 并提示去原文），支持 ←/→ 切换、Esc 关闭、手机左右滑动、右上角明暗切换。回放旧稿加 `--no-index`，否则期号会被重排。
- `commit.py` 写入域名、URL 和标题指纹。**不跑这一步，第二天会重复推同一批链接。** 当天候选池里还有不少想留到以后用的（Ask 线程尤其明显），加 `--mark-candidates` 会把整个候选池一起记账。

### 第 9 步：交付

- `present_files` 交付 `.html`（优先）与 `.md`；要发飞书就用 lark-doc 把 Markdown 建成文档。
- 回复正文给 3–5 句导读：今天主线、最值得点开的一条、本期跨源交叉几条。不要把整篇贴一遍。

## 调参与回测

改 `references/sources.json` 里的权重后，**不要只看当天 top10 顺眼就收**：

```bash
python3 $SKILL/scripts/backtest.py --snapshots ".brief/*/candidates.json" \
  --config-b /tmp/new-sources.json --top 10
```

它用历史快照重算排序，输出两套权重下 top10 的重叠率与位移明细。重叠低于 60% 说明改动足够激进，抽两三期人工确认新排法确实更合口味再定稿。没有快照可回放时，先跑几天攒数据。

主要旋钮：`scoring.hn_points`（HN 票数权重）、`scoring.source_caps`（`hn` 10、`github` 6、`github_repo` 4、`prompt` 3、`hn_ask` 3、`rss` 2）、`scoring.github_repo_base`/`prompt_base`（跟踪仓库与 prompt 条目的基础分）、`keywords.boost`（命中一个 +5，封顶 +15）、`cluster.jaccard`、`repeat_penalty_days`（默认 5 天）。

## 定时推送

用户要"每天早上自动发"时，用 doubao-cron-scheduler 建任务，cron `0 9 * * *`（Asia/Shanghai），指令：

> 执行 daily-tech-brief 技能，生成今天的科技日报，交付 Markdown 与 HTML，并在回复里给 5 句导读。

先手动跑通一次，确认 `state/seen.json` 里有 fps 与 urls，再挂定时。仓库里的 `.github/workflows/collect.yml` 只能做采集那一段（写作与 prompt 搜索需要模型），别把它当全自动方案。

## 常见失败

| 现象 | 处理 |
|---|---|
| `candidates.json` 为空 | 全部源失败；`probe.py` 看哪些挂了，`--hours 72` 重试 |
| 可用源数突然掉一半 | 网络出口问题，不是配置问题；先 probe 再改配置 |
| 候选全是 GitHub 项目 | `--no-github`，或调低 `github_weight`、检查 `github_stale_penalty` |
| 仓库跟踪显示"Atom 回退" | GitHub API 匿名限流，正常；设 `GITHUB_TOKEN` 可恢复完整数据 |
| 配了 prompt 但 `prompt_status.count=0` | 第 2 步还没用搜索工具跑，补 `prompt_results.json` 后重跑 collect |
| Ask 线程 0 条 | 当月帖未发、超出 `lookback_days`，或 Algolia 挂了；不致命，当普通一天过 |
| 一条新闻占了半个版面 | `per_cluster_cap`（默认 2）没生效，确认聚类是否把它并成了一簇 |
| 两天内容高度重复 | 第 8 步是否跑了 commit.py；`state/seen.json` 的 `fps` 是否为空 |
| check.py 报链接不在候选池 | 模型编了 URL；从 candidates.json 里复制真实链接 |
| check.py 报 evidence 不是逐字片段 | 回 `pages/` 原文找真实句子；找不到就删数字，别改 evidence |
| 封面图抓不到 | 站点没有 og:image 或反爬；不影响交付，HTML 会用纯文字排版 |
| 期号错乱 | `index.json` 被手工改过；或回放旧稿时忘了 `--no-index` |