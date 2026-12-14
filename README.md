# daily-tech-brief

生成中文科技日报的 Skill：脚本负责采集、去重、聚类、打分、校验、渲染，模型只负责读原文和写那几句话。

产物长这样：[examples/2026-12-14-sample.md](examples/2026-12-14-sample.md)。

## 它和"抓新闻"有什么不同

三个地方做了取舍：

**跳源交叉才叫重要。** 一条新闻单独出现在某个博客里，大概率是噪声；同时被 7 个独立域名报道，才是今天真发生的事。`collect.py` 先按标题主语段做聚类（星形聚类，禁止 A~B、B~C 传递成团），再按 `log2(独立域名数)` 给分数加成。

**标题指纹跳天查重。** 只比对 URL 会被"同一篇文章换了子域名或加了 query"绕过去，所以状态里存标题归一化后的指纹，默认保留 21 天。同一事件在一期里最多留 2 条，防止一桩新闻占掉半个版面。

**数字必须能溯源。** 每条正文带一个 `evidence` 字段，抄原文里支撑数字的短句；`check.py` 会校验所有链接确实来自候选池（拦模型自造 URL），并提醒文中出现但素材里找不到的数字。

## 结构

```
daily-tech-brief/
├── SKILL.md                   # 技能本体：流程、配额、排障
├── scripts/
│   ├── probe.py               # 源健康探测，写 state/source_health.json
│   ├── collect.py             # 采集 + 聚类 + 打分 → candidates.json
│   ├── check.py               # 校验 picks.json（链接、数字、配额、字数）
│   ├── render.py              # → Markdown / HTML / JSON Feed，维护期号与归档
│   ├── commit.py              # 写 seen.json（域名/URL/指纹）
│   └── backtest.py            # 用历史快照回放，对比两套权重的排序差异
├── references/
│   ├── sources.json           # 55 个源 + 权重 + 打分参数
│   ├── style.md               # 写作规范与反例
│   └── picks-schema.json      # 成稿字段
└── state/                     # 运行时状态（不进版本库）
```

`.github/workflows/collect.yml` 每天在 CI 里跑一次采集，把快照提交到 `snapshots/`，写作仍在本地触发——模型那一步 CI 干不了，别指望全自动。

## 用法

把 `daily-tech-brief/` 整个目录放进技能目录（如 `~/.doubao/agent_mode/workspace/.user_skills/`），然后直接说"生成今天的科技日报"，或按 `SKILL.md` 里的命令手动跑：

```bash
python3 daily-tech-brief/scripts/probe.py --only-failing
python3 daily-tech-brief/scripts/collect.py --out .brief/$(date +%F)
# ……写 picks.json……
python3 daily-tech-brief/scripts/check.py --picks .brief/$(date +%F)/picks.json \
                                          --candidates .brief/$(date +%F)/candidates.json
python3 daily-tech-brief/scripts/render.py --picks .brief/$(date +%F)/picks.json --out .brief/$(date +%F)
python3 daily-tech-brief/scripts/commit.py --candidates .brief/$(date +%F)/candidates.json \
                                           --picks .brief/$(date +%F)/picks.json
```

只依赖 `requests` 和标准库，不需要 feedparser。RSS 用极简正则/ElementTree 解析，坏源跳过不中断。

## 已知限制

- 源的可达性随网络环境波动，`probe.py` 的结果只代表本机当时的网络。国内网络下 BBC、Kottke、部分 Google 域名经常连不上，属于正常现象。
- 打分是启发式，不是语义理解。标题短到两个词时（如"GPT-6.3 Astra"）聚类容易失效，所以加了"主语段"和"包含即同事件"两条规则兜底，但仍可能漏并。
- 日报的编辑判断仍靠模型读原文，`check.py` 只拦得住编造链接和找不到出处的数字，拦不住"读了但理解偏了"。
- CI 工作流不持久化 `seen.json`，跑在 CI 里的采集没有跳天去重；跳天去重只在本地连续运行时有效。

## 参考

信息源的取舍参考了阮一峰《科技爱好者周刊》423 期的外链统计（19,731 条外链、8,262 个域名，81.8% 的域名只出现过一次，`github.com` 覆盖全部 423 期）。结论是：不要把源池押在少数大站上，长尾和一次性的个人博客才是新鲜感的主要来源——这也是 `sources.json` 最终扩到 55 个源的理由。
