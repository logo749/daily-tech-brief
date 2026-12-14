# daily-tech-brief

一个可以交给 AI Agent 执行的「科技日报」技能：每天从 Hacker News、个人博客 RSS、科技媒体和 GitHub 采集素材，打分去重后写成中文简报，输出 Markdown 与 HTML。

设计参照阮一峰的《科技爱好者周刊》，但节奏是每日而非每周。核心不是爬虫，而是**把「什么值得看」变成可复现的规则**：热度、时间衰减、新域名占比、每域名条数上限。

## 它长什么样

`examples/2026-12-14-sample.md` 是一份真实产物：头条、值得一读 5 条、新工具 3 条、一句话 3 条，约 2200 字。

## 安装

```bash
git clone https://github.com/logo749/daily-tech-brief.git
cp -r daily-tech-brief/daily-tech-brief ~/.doubao/agent_mode/workspace/.user_skills/daily-tech-brief
```

技能目录需要落在 Agent 的 `.user_skills` 下才会被发现（不同环境路径不同，按实际调整）。

依赖：Python 3.9+ 与 `requests`。

## 三脚本结构

| 文件 | 作用 |
|---|---|
| `scripts/collect.py` | 采集 HN（Algolia API）+ RSS + GitHub，去重、打分、输出 `candidates.json` |
| `scripts/render.py` | 把 `picks.json` 渲染成 Markdown 与自包含 HTML |
| `scripts/commit.py` | 把本期采用的域名/URL 写入 `state/seen.json`，供下次去重 |

`SKILL.md` 是给 Agent 的流程说明，`references/style.md` 是写作规范（含反例），`references/sources.json` 是信息源与权重。

## 打分逻辑

```
分数 = 热度基准(开方压缩) × 时间衰减(72h 线性)
     + 新域名奖励(+12) / 近期重复惩罚(-12)
     - 同域名超限(每域名最多 2 条)
     - Ask HN 类无外链讨论帖(-150)
```

`state/seen.json` 记录历史，使每期「首次出现的域名」保持在 60% 以上——这是「每次都有新东西」的机制来源。

## 使用

直接对 Agent 说「生成今天的科技日报」。要固定时间推送，用定时任务挂 `0 9 * * *`。

## 已知限制

- 微信公众号链接需登录才能读全文，默认进黑名单，因此内容偏英文、偏技术。
- BBC、TechCrunch、Kottke 等源在部分网络环境返回 403/000，脚本会跳过并报告失败数。
- 标题里提取不到的数字不写，宁可条目变短，也不允许模型补全。
