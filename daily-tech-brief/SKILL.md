---
name: daily-tech-brief
description: 生成中文科技日报/信息简报（阮一峰《科技爱好者周刊》的日报版），流程为：从 Hacker News、个人博客 RSS、科技媒体和 GitHub 采集候选素材 → 按热度与新域名占比打分去重 → 由模型写中文转述 → 渲染成 Markdown 与 HTML。当用户要求"每日科技简报""今日科技动态""信息日报""类似阮一峰周刊的日报""每天帮我整理科技新闻"，或要求定时推送这类报告时使用。不适用于单篇文章摘要、纯新闻搜索、非科技领域日报。
---

# 科技日报生成

一条命令采集，一次撰写，一次渲染。脚本负责确定性的工作，你只负责"写得好"。

## 工作目录约定

中间产物放在当前项目目录的 `.brief/<YYYY-MM-DD>/` 下：

```
.brief/2026-12-14/
├── candidates.json              # collect.py 产出：候选素材 + 评分
├── picks.json                   # 你撰写：最终采用的内容与文字
├── 2026-12-14-科技日报.md
└── 2026-12-14-科技日报.html
```

脚本在本 SKILL 目录的 `scripts/` 下，用绝对路径调用。

## 流程

### 第 1 步：采集

```bash
python3 /home/user/.doubao/agent_mode/workspace/.user_skills/daily-tech-brief/scripts/collect.py \
  --hours 30 --limit 60 --excerpts 25 --out .brief/$(date +%F)
```

（下文 `$SKILL` 指 `/home/user/.doubao/agent_mode/workspace/.user_skills/daily-tech-brief`。Bash 每次调用是独立进程，环境变量不保留，**执行时请直接把 $SKILL 换成该绝对路径**。）

- 默认窗口 30 小时（覆盖隔夜），`--limit` 是候选池大小，`--excerpts 25` 会为前 25 条抓 meta 摘要。
- 想更宽用 `--hours 48 --limit 90`；只看硬核技术用 `--min-points 150`。
- 部分源被墙或限流（BBC、TechCrunch、Kottke 常见 403/000）会被跳过并打印失败数，**属正常现象，不要中断**。HN 走 Algolia API，不依赖常被墙的 Firebase 接口。
- 输出末尾会打印候选清单与"新域名占比"。低于 50% 说明选题收窄，可调大 `--hours` 或改 feed。
- 成功标志：`candidates.json` 存在且 `items` 非空。

### 第 2 步：读候选

用 `Read` 打开 `candidates.json`，每条含 `id/title/url/host/points/comments/excerpt/category/score/novelty`。

- `novelty=new` 表示该域名在本刊历史上没出现过，优先选，这是"新鲜感"的来源。
- `category` 为 `article/tool/news`，大致对应"值得一读/新工具/科技动态"。
- `excerpt` 只有一两句，**不足以支撑成稿**。

### 第 3 步：补读原文（必做）

- 头条：必须用 `web_fetch` 读全文。
- 其余条目：至少读 3–5 条，优先读 `excerpt` 为空或过短的。
- 取不到正文（付费墙、反爬）时，只用已有摘要里的信息写，不加推测；宁可少写一句。
- 严禁按标题猜内容。标题里没有的数字、因果、结论，一律不能写。

### 第 4 步：撰写 picks.json

先读 `references/style.md`（写作规范，必须遵守）与 `references/picks-schema.json`（字段结构）。

配额（日报版，总长 1800–2500 字）：

| 栏目 | 条数 | 每条字数 |
|---|---|---|
| lead 头条 | 1 | 300–500（3 段） |
| 值得一读 | 4–6 | 40–90 |
| 新工具 | 3–4 | 20–50 |
| 一句话 | 3–4 | ≤60 |

同一域名最多 2 条；同一主题（如三条都是模型发布）最多 2 条。

### 第 5 步：渲染与提交

```bash
python3 $SKILL/scripts/render.py --picks .brief/$(date +%F)/picks.json --out .brief/$(date +%F)
python3 $SKILL/scripts/commit.py --candidates .brief/$(date +%F)/candidates.json \
                                 --picks .brief/$(date +%F)/picks.json
```

`render.py` 产出 Markdown 与 HTML；`commit.py` 把采用过的域名与 URL 写入 `state/seen.json`，下次采集据此算"新域名"。**这一步不能跳过，否则每天重复推同一批链接。**

### 第 6 步：交付

- 用 `present_files` 交付 `.html`（排版好，优先）与 `.md`。
- 用户要"发飞书"时，用 lark-doc 技能把 Markdown 建成飞书文档再交付链接。
- 回复正文只给 3–5 句导读：今天的主线、最值得点开的一条、本期新域名占比。不要把整篇再贴一遍。

## 定时推送

用户要"每天早上自动发"时，用 doubao-cron-scheduler 技能创建定时任务，cron `0 9 * * *`（Asia/Shanghai），指令写：

> 执行 daily-tech-brief 技能，生成今天的科技日报，交付 Markdown 与 HTML，并在回复里给 5 句导读。

先手动跑通一次，确认 `state/seen.json` 已生成，再挂定时。

## 调参

- 更像周刊（少而深）：`--limit 25`，头条 800 字，只留"值得一读"和"一句话"。
- 更像快讯（短而广）：`--hours 18 --limit 120`，每条压到 30 字内。
- 换口味：编辑 `references/sources.json` 的 `feeds`（`name/url/weight`）与 `blacklist_hosts`，权重越高越容易进候选。
- 中文偏少时，把 `mp.weixin.qq.com` 移出黑名单并加中文 feed，但公众号链接常需登录才能读全文。

## 常见失败

| 现象 | 处理 |
|---|---|
| `candidates.json` 为空 | 全部源失败或网络问题；`--hours 72` 重试，或检查 `sources.json` |
| 候选全是 GitHub 项目 | 加 `--no-github`，或调低 `github_weight` |
| 两天内容高度重复 | 确认第 5 步跑了 `commit.py`，检查 `state/seen.json` |
| HTML 空白 | 检查 picks.json 的 `sections[].items` 是否为数组、URL 是否带协议头 |
