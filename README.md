# daily-tech-brief

生成中文科技日报的 Skill：脚本负责采集、去重、聚类、打分、校验、渲染，模型只负责读原文和写那几句话。

产物长这样：[examples/2026-12-14-sample.md](examples/2026-12-14-sample.md)。

## 它和"抓新闻"有什么不同

四个地方做了取舍：

**多源交叉才叫重要。** 一条新闻单独出现在某个博客里，大概率是噪声；同时被 7 个独立域名报道，才是今天真发生的事。`collect.py` 先按标题主语段做聚类（星形聚类，禁止 A~B、B~C 传递成团），再按 `log2(独立域名数)` 给分数加成。

**Ask HN 的每月帖是项目矿脉。** 「What are you working on」这类帖每月一期、上千条评论，几乎每条顶层评论都是一个人在介绍自己刚做的东西，信息密度比首页高得多，而且这些项目往往还没来得及被任何媒体写过。`collect.py` 会单独挖这类帖：只取顶层评论，评论没有票数就按文本长度、有没有外链定价，再用 `source_caps.hn_ask`（默认 3）限流——它是个人作品，不该占掉版面。

**标题指纹逐日查重。** 只比对 URL 会被"同一篇文章换了子域名或加了 query"绕过去，所以状态里存标题归一化后的指纹，默认保留 21 天；URL 也归一化后再比一次，因为同一个项目下个月换个标题再出现在 Ask 帖里，只能靠 URL 认出来。同一事件在一期里最多留 2 条，防止一桩新闻占掉半个版面。

**数字必须能溯源，而且是逐字核验。** 每条正文带一个 `evidence` 字段，从原文里逐字复制支撑数字的句子。`collect.py` 会给分数最高的候选存一份正文快照 `pages/NN.txt`，`check.py` 把 evidence 与 标题 + 摘要 + 快照做逐字比对：有快照却对不上直接报错，不再把模型自己写的 evidence 当成出处（堵住自证循环）。所有链接必须来自候选池，文中数字在语料里找不到会提醒。

**信息源可以按口味增删。** `sources.py` 管理三类源：55 个 RSS（可停用不删）、GitHub 仓库跟踪（正式版 release、已合并 PR、commit，API 限流自动回退 Atom）、自然语言 prompt 源（B 站、知乎这类没 RSS 的地方，由模型搜索后写入 `prompt_results.json`，和 RSS 一样进候选池、走同样的去重聚类配额），外加 `boost`/`exclude` 关键词。配置就是一份 `sources.json`，原子写、可 diff。

**日报本身是单文件网页。** `enrich.py` 抓 `og:image`（GitHub 仓库直接拼社交卡片）压成 720×420 webp，`render.py` 把封面图 base64 内联进 HTML，离线可看、不请求外链；点标题或缩略图在页内弹窗读摘要/全文段落，←/→ 切换、Esc 关闭、手机左右滑动、右上角明暗切换。

## 结构

```
daily-tech-brief/
├── SKILL.md                   # 技能本体：流程、配额、排障
├── scripts/
│   ├── probe.py               # 源健康探测，写 state/source_health.json
│   ├── sources.py             # 信息源管理：list/toggle/add-feed/add-repo/add-prompt/remove/set-keywords
│   ├── collect.py             # 采集 + Ask 线程 + 仓库跟踪 + prompt 源 + 聚类打分 + 正文快照 → candidates.json
│   ├── check.py               # 校验 picks.json（链接、evidence 逐字核验、数字、配额、字数）
│   ├── enrich.py              # 抓封面图 → media/*.webp，写回 picks.json 的 image
│   ├── render.py              # → Markdown / HTML（内联图 + 页内阅读弹窗）/ JSON Feed，维护期号与归档
│   ├── commit.py              # 写 seen.json（域名/URL/指纹）
│   └── backtest.py            # 用历史快照回放，对比两套权重的排序差异
├── references/
│   ├── sources.json           # 源 + 仓库跟踪 + prompt 源 + 关键词 + 权重 + 打分参数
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
python3 daily-tech-brief/scripts/enrich.py --picks .brief/$(date +%F)/picks.json --out .brief/$(date +%F)
python3 daily-tech-brief/scripts/render.py --picks .brief/$(date +%F)/picks.json --out .brief/$(date +%F)
python3 daily-tech-brief/scripts/commit.py --candidates .brief/$(date +%F)/candidates.json \
                                           --picks .brief/$(date +%F)/picks.json
```

只依赖 `requests` 和标准库，不需要 feedparser（装了 Pillow 时封面图会压成 webp，没装则只保存 350KB 以内原图）。RSS 用极简正则/ElementTree 解析，坏源跳过不中断。

想调整信息源，用 `sources.py`（都写回 `references/sources.json`）：

```bash
python3 daily-tech-brief/scripts/sources.py list
python3 daily-tech-brief/scripts/sources.py toggle --disable 少数派,cnbeta
python3 daily-tech-brief/scripts/sources.py add-repo --repo owner/repo
python3 daily-tech-brief/scripts/sources.py add-prompt --name "B站AI实测" --prompt "检索最近 48 小时 B 站、知乎上本地 AI Agent 的热门实测"
python3 daily-tech-brief/scripts/sources.py set-keywords --boost "agent,MCP" --exclude "招聘,广告"
```

## 已知限制

- 源的可达性随网络环境波动，`probe.py` 的结果只代表本机当时的网络。国内网络下 BBC、Kottke、部分 Google 域名经常连不上，属于正常现象。
- 打分是启发式，不是语义理解。标题短到两个词时（如"GPT-6.3 Astra"）聚类容易失效，所以加了"主语段"和"包含即同事件"两条规则兜底，但仍可能漏并。
- Ask 帖的评论是作者自述，容易把"准备做"写成"做了"；它能提供线索，但要不要上版面还得看有没有可访问的产品页。
- 日报的编辑判断仍靠模型读原文，`check.py` 能拦编造链接、对不上原文的 evidence 和找不到出处的数字，拦不住"读了但理解偏了"。
- GitHub 仓库跟踪走匿名 API 时每小时只有 60 次额度，用完了回退到 releases.atom / commits atom（拿不到已合并 PR）；设 `GITHUB_TOKEN` 环境变量可恢复。
- 自然语言 prompt 源的结果要靠模型用搜索工具先搜出来写进 `prompt_results.json`，脚本不会自己去搜。
- CI 工作流不持久化 `seen.json`，跑在 CI 里的采集没有逐日去重；逐日去重只在本地连续运行时有效。

## 参考

信息源的取舍参考了阮一峰《科技爱好者周刊》423 期的外链统计（19,731 条外链、8,262 个域名，81.8% 的域名只出现过一次，`github.com` 覆盖全部 423 期）。结论是：不要把源池押在少数大站上，长尾和一次性的个人博客才是新鲜感的主要来源——这也是 `sources.json` 最终扩到 55 个源的理由。
