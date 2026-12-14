#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""采集候选素材：Hacker News + Ask HN 每月帖 + RSS + GitHub，事件聚类、跨天去重、打分，输出 candidates.json。

用法示例：
  python3 collect.py --out .brief/2026-12-14
  python3 collect.py --hours 48 --limit 90 --excerpts 15 --out .brief/2026-12-14
所有参数见 --help。单个源失败只记录、不中断。

打分 = 来源基础分 × 时间衰减 + 跨源交叉加成 + 新域名加成 - 重复惩罚。
其中「跨源交叉」是核心：同一事件被 >=2 个独立域名同时报道，分数按 log2(域名数) 提升。
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import hashlib
import html
import json
import math
import os
import re
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET

import requests

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")
SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONFIG = os.path.join(SKILL_DIR, "references", "sources.json")
DEFAULT_STATE = os.path.join(SKILL_DIR, "state", "seen.json")
DEFAULT_HEALTH = os.path.join(SKILL_DIR, "state", "source_health.json")

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")

EN_STOP = set("""the and for with you how why what this that from are was were new now its not but
all can has have had will would could should out into over more than then them these those there
here about after before when where which who whom your our their his her one two three just like
get gets got use used using make makes made way ways time year day week""".split())
ZH_STOP = set("的了是在和不我你他她它这那有就也都而及与对从把被让给还又很更最")


def clean(text, limit=None):
    if not text:
        return ""
    text = html.unescape(text)
    text = TAG_RE.sub(" ", text)
    text = WS_RE.sub(" ", text).strip()
    return text[:limit] if limit else text


def host_of(url):
    try:
        h = urllib.parse.urlparse(url).netloc.lower()
    except Exception:
        return ""
    return h[4:] if h.startswith("www.") else h


def get(session, url, timeout=12, **kw):
    try:
        r = session.get(url, timeout=timeout, headers={"User-Agent": UA}, **kw)
        return r if r.status_code == 200 else None
    except Exception as e:
        print(f"  ! 请求失败 {url}: {type(e).__name__}", file=sys.stderr)
        return None


# ---------------- 时间窗 ----------------

def auto_hours(cfg, now=None):
    """按星期决定回看窗口：周一补周末，周末放宽，工作日默认 26 小时。"""
    w = cfg.get("window", {})
    d = (now or dt.datetime.now()).weekday()
    if d == 0:
        return int(w.get("monday_hours", 62))
    if d >= 5:
        return int(w.get("weekend_hours", 50))
    return int(w.get("weekday_hours", 26))


# ---------------- 采集器 ----------------

def fetch_hn(session, hours, min_points, cfg):
    cutoff = int(time.time()) - hours * 3600
    items, asks = [], []
    queries = [
        f"https://hn.algolia.com/api/v1/search?tags=story&numericFilters=created_at_i>{cutoff},points>{min_points}&hitsPerPage=100",
        "https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=60",
    ]
    for q in queries:
        r = get(session, q, timeout=15)
        if not r:
            continue
        try:
            hits = r.json().get("hits", [])
        except Exception:
            continue
        for h in hits:
            title = clean(h.get("title") or h.get("story_title") or "")
            discuss = f"https://news.ycombinator.com/item?id={h['objectID']}"
            item = dict(source="hn", title=title, url=h.get("url") or discuss, discuss=discuss,
                        points=h.get("points") or 0, comments=h.get("num_comments") or 0,
                        ts=h.get("created_at_i") or 0, excerpt=clean(h.get("story_text") or "", 300))
            # Ask HN 没有外链，正文是讨论本身：进"一句话"素材池，不参与正文条目排序
            if re.match(r"^Ask HN", title, re.I) or not h.get("url"):
                item["source"] = "hn_ask"
                item["url"] = discuss
                asks.append(item)
            else:
                items.append(item)
    print(f"  HN: {len(items)} 条 / Ask {len(asks)} 条", file=sys.stderr)
    return items, asks


CHATTER_HOSTS = ("twitter.com", "x.com", "news.ycombinator.com", "facebook.com",
                 "linkedin.com", "youtube.com", "youtu.be", "t.me")


def _is_chatter(u):
    h = host_of(u)
    return any(h == d or h.endswith("." + d) for d in CHATTER_HOSTS)


def _hrefs(text):
    """HN 评论正文是 HTML 片段，链接在 href 里，纯文本化之后就没了，必须先抽出来。"""
    out = []
    for m in re.finditer(r'href="([^"]+)"', text or ""):
        u = html.unescape(m.group(1)).strip()
        if u.startswith("http"):
            out.append(u)
    return out


ASK_OPENER = re.compile(
    r"^(i'?v?e? ?(have|had)? ?been (working|building|tinkering) on|i'?m (working|building) on|"
    r"i am (working|building) on|we'?re (building|working on)|been working on|working on|"
    r"i built|i'?ve built|this (month|week) i)\s*[:\-–—,]?\s*", re.I)


def ask_title(text):
    """评论没有标题，取第一句当标题：去掉 URL、去掉「I've been working on」这类套话。"""
    t = re.sub(r"https?://\S+", " ", text or "")
    t = WS_RE.sub(" ", t).strip()
    t = re.sub(r"\s+([,.;:!?])", r"\1", t)      # URL 抠掉后留下的「 , 」
    t = re.sub(r"([(\[])\s*([)\] ])", "", t)     # 链接被抽走后留下的「()」
    t = re.sub(r"\s+([,.;:!?])", r"\1", t)      # 括注删掉后再清一次
    body = ASK_OPENER.sub("", t).strip()
    body = body.lstrip(" ,:;-–—")
    if len(body) >= 12:
        t = body
    m = re.match(r"(.{12,100}?[.!?。！？])\s", t)
    s = m.group(1) if m else t[:96]
    return s.strip(" .。!！")


def fetch_ask_threads(session, cfg, now):
    """挖 Ask HN 的「你在做什么」线程：每条顶层评论就是一个人在介绍自己的项目。

    这类帖每月一期、上千条评论，是全站个人项目密度最高的地方，但单条评论没有票数，
    所以按「线程热度 + 文本信息量 + 有没有外链」定价，并靠指纹与 URL 去重防跨期重复。
    只取顶层评论：回复多是补充细节或争论，没有独立信息。
    """
    acfg = cfg.get("hn_ask", {}) or {}
    pats = [p.lower() for p in (acfg.get("title_patterns") or ["what are you working on"])]
    days = int(acfg.get("lookback_days", 35))
    max_threads = int(acfg.get("max_threads", 2))
    max_comments = int(acfg.get("max_comments", 250))
    min_chars = int(acfg.get("min_chars", 120))
    cutoff = int(now) - days * 86400
    url = ("https://hn.algolia.com/api/v1/search_by_date?tags=story&hitsPerPage=200"
           f"&numericFilters=created_at_i>{cutoff}&query=Ask%20HN")
    r = get(session, url, timeout=20)
    if not r:
        return []
    try:
        hits = r.json().get("hits", [])
    except Exception:
        return []
    threads = [h for h in hits if any(p in (h.get("title") or "").lower() for p in pats)]
    threads.sort(key=lambda h: -(h.get("points") or 0))
    items = []
    for th in threads[:max_threads]:
        tid = th["objectID"]
        cr = get(session, "https://hn.algolia.com/api/v1/search?tags=comment,story_"
                          f"{tid}&hitsPerPage={max_comments}", timeout=25)
        if not cr:
            continue
        try:
            chits = cr.json().get("hits", [])
        except Exception:
            continue
        n = 0
        for c in chits:
            if str(c.get("parent_id")) != str(tid):
                continue
            raw_html = c.get("comment_text") or ""
            text = clean(raw_html)
            if len(text) < min_chars:
                continue
            title = ask_title(text)
            if len(title) < 8:
                continue
            links = [u for u in _hrefs(raw_html) if not _is_chatter(u)]
            if links:
                # 品名经常就是链接文字，抠掉后标题只剩半句；用域名补一个主语，
                # 好处是聚类能按域名认出「同一个项目又被提到」
                name = host_of(links[0])
                if name and name not in title.lower():
                    title = f"{name} — {title}"
            items.append(dict(
                source="hn_ask", title=title,
                url=links[0] if links else f"https://news.ycombinator.com/item?id={c['objectID']}",
                discuss=f"https://news.ycombinator.com/item?id={c['objectID']}",
                points=th.get("points") or 0, comments=0, ts=now,
                thread=clean(th.get("title") or "", 60), thread_id=tid,
                author=c.get("author"), posted_at=(c.get("created_at") or "")[:10],
                link_kind="external" if links else "thread",
                excerpt=text[:600], text=text, weight=1.0, lang="en"))
            n += 1
        print(f"  Ask HN「{(th.get('title') or '')[:36]}」{len(chits)} 条评论 → {n} 条可用", file=sys.stderr)
    return items


def norm_url(u):
    """URL 归一化：去锚点、去 utm、去 www 与尾斜杠，用于跨天判重。"""
    u = (u or "").split("#")[0]
    p = urllib.parse.urlparse(u)
    net = (p.netloc or "").lower()
    if net.startswith("www."):
        net = net[4:]
    qs = [(k, v) for k, v in urllib.parse.parse_qsl(p.query) if not k.startswith("utm_")]
    path = p.path.rstrip("/") or "/"
    return net + path + (("?" + urllib.parse.urlencode(qs)) if qs else "")


def parse_feed(content):
    out = []
    try:
        root = ET.fromstring(content)
    except Exception:
        return out
    ns = "{http://www.w3.org/2005/Atom}"
    for e in root.iter(f"{ns}entry"):
        link = ""
        for l in e.findall(f"{ns}link"):
            if l.get("rel") in (None, "alternate"):
                link = l.get("href") or ""
                break
        out.append((clean(e.findtext(f"{ns}title") or ""), link,
                    clean(e.findtext(f"{ns}summary") or e.findtext(f"{ns}content") or "", 500),
                    e.findtext(f"{ns}published") or e.findtext(f"{ns}updated") or ""))
    for e in root.iter("item"):
        out.append((clean(e.findtext("title") or ""), e.findtext("link") or "",
                    clean(e.findtext("description") or "", 500), e.findtext("pubDate") or ""))
    return out


def parse_date(s):
    for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S %Z",
                "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S"):
        try:
            d = dt.datetime.strptime((s or "").strip(), fmt)
            if d.tzinfo is None:
                d = d.replace(tzinfo=dt.timezone.utc)
            return int(d.timestamp())
        except Exception:
            continue
    return 0


def load_json(path, default):
    if os.path.exists(path):
        try:
            return json.load(open(path, encoding="utf-8"))
        except Exception:
            pass
    return default


def fetch_one_feed(session, feed, cutoff, cfg, health):
    """抓单个源，返回 (items, status)。健康度据此更新。"""
    name = feed.get("name") or host_of(feed["url"])
    h = health.get(name, {})
    soft = cfg.get("health", {}).get("soft_fail", 3)
    drop = cfg.get("health", {}).get("drop_after", 7)
    if h.get("fails", 0) >= drop:
        return [], "skipped"
    r = get(session, feed["url"], timeout=15)
    if not r:
        return [], "fail"
    w = float(feed.get("weight", 1.0))
    if h.get("fails", 0) >= soft:
        w *= 0.5  # 间歇失败的源降权，但不直接剔除
    out = []
    for title, link, summary, date in parse_feed(r.content)[:25]:
        if not link:
            continue
        ts = parse_date(date)
        if ts and ts < cutoff:
            continue
        out.append(dict(source="rss", feed=name, title=title, url=link, discuss="",
                        points=0, comments=0, ts=ts, excerpt=summary,
                        weight=w, lang=feed.get("lang", "en"), host=host_of(link)))
    return out, "ok"


def fetch_rss(session, feeds, cutoff, cfg, health, workers=8):
    items, stat = [], {"ok": 0, "fail": 0, "skipped": 0}
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fetch_one_feed, requests.Session(), f, cutoff, cfg, health): f for f in feeds}
        for fut in cf.as_completed(futs):
            got, st = fut.result()
            stat[st] = stat.get(st, 0) + 1
            items += got
    print(f"  RSS: {len(items)} 条原始（可用 {stat['ok']} / 失败 {stat['fail']} / 跳过 {stat['skipped']}）",
          file=sys.stderr)
    return items, stat


def fetch_github(session, cfg, days=10):
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    urls = [
        f"https://api.github.com/search/repositories?q=created:>{since} stars:>150&sort=stars&order=desc&per_page=30",
        f"https://api.github.com/search/repositories?q=pushed:>{since} stars:>2000&sort=stars&order=desc&per_page=20",
    ]
    items = []
    for u in urls:
        r = get(session, u, timeout=15)
        if not r:
            continue
        try:
            data = r.json()
        except Exception:
            continue
        for repo in data.get("items", []):
            try:
                created = dt.date.fromisoformat((repo.get("created_at") or "")[:10])
                age_days = (dt.date.today() - created).days
            except Exception:
                age_days = 999
            items.append(dict(source="github",
                              title=f"{repo['full_name']} — {(repo.get('description') or '').strip()}",
                              url=repo["html_url"], discuss="",
                              points=repo.get("stargazers_count") or 0, comments=0,
                              ts=int(time.time()), repo_age_days=age_days,
                              excerpt=clean(repo.get("description") or "", 300),
                              weight=cfg.get("github_weight", 1.2), lang="en"))
    print(f"  GitHub: {len(items)} 条原始", file=sys.stderr)
    return items


# ---------------- 文本指纹与聚类 ----------------

def norm_title(t):
    t = (t or "").lower()
    t = re.sub(r"[^a-z0-9\u4e00-\u9fa5]+", " ", t)
    return WS_RE.sub(" ", t).strip()[:200]


def fp_of(title):
    return hashlib.md5(norm_title(title).encode()).hexdigest()[:16]


def lead_of(title):
    """取标题的主语段：GitHub 条目常写成「repo — 描述」，媒体常写「标题 — 站点」。

    只用主语段判断同事件，能避免描述里顺带提到的产品名把两个无关条目绑在一起。
    """
    t = title or ""
    for sep in (" — ", " – ", " | ", " - ", "：", ":"):
        if sep in t:
            head = t.split(sep)[0].strip()
            if len(head) >= 8:
                return head
    return t


def tokens(title):
    t = norm_title(lead_of(title))
    out = set(w for w in re.findall(r"[a-z0-9]{3,}", t) if w not in EN_STOP)
    for run in re.findall(r"[\u4e00-\u9fa5]{2,}", t):
        for i in range(len(run) - 1):
            bg = run[i:i + 2]
            if bg not in ZH_STOP:
                out.add(bg)
    return out


def jaccard(a, b):
    if not a or not b:
        return 0.0
    inter = len(a & b)
    return inter / float(len(a) + len(b) - inter)


def same_event(a, b, thr, ovl):
    """同事件判定，三条规则任一成立。

    1. 锚点词被完整包含（a ⊆ b 且 a 至少两个词）：中文媒体转述同一个产品名时最可靠。
    2. Jaccard 达标：措辞接近的改写。
    3. 重叠系数达标，且只在两侧词数相当时才用——否则两个词的短标题会被长条目「完全覆盖」。
    """
    if not a or not b:
        return False
    inter = len(a & b)
    if inter == 0:
        return False
    small, big = (a, b) if len(a) <= len(b) else (b, a)
    if len(small) >= 2 and small <= big:
        return True
    if inter / float(len(a) + len(b) - inter) >= thr:
        return True
    size_ratio = len(small) / float(len(big))
    if size_ratio >= 0.55 and inter >= 2 and inter / float(len(small)) >= ovl:
        return True
    return False


def cluster_items(items, cfg, base_scores):
    """星形聚类：按基础分从高到低，每条只跟「簇锚点」比，禁止 A~B、B~C 传递成团。

    并查集会链式合并：两篇都提到 Kubernetes 的无关文章，能连带把整页串成一个巨型簇，
    交叉加成随之失真。以锚点为唯一比较对象能避免这个问题，代价是同一簇内允许轻微不一致。
    """
    thr = cfg.get("cluster", {}).get("jaccard", 0.40)
    ovl = cfg.get("cluster", {}).get("overlap", 0.60)
    toks = {it["id"]: tokens(it["title"]) for it in items}
    order = sorted(items, key=lambda it: -base_scores.get(it["id"], 0.0))

    anchors = []  # [(anchor_id, token_set, [ids])]
    info = {}
    for it in order:
        t = toks[it["id"]]
        hit = None
        if len(t) >= 3:
            for ai, (aid, at, members) in enumerate(anchors):
                if same_event(t, at, thr, ovl):
                    hit = ai
                    break
        if hit is None:
            anchors.append((it["id"], t, [it["id"]]))
            hit = len(anchors) - 1
        else:
            anchors[hit][2].append(it["id"])

    for ci, (aid, at, members) in enumerate(anchors, 1):
        # Ask 线程的评论本身是散文，随便两条都可能共享「ai agent」这类词，算进跨源会把
        # 「多源交叉」这个信号稀释掉，所以它的域名不参与跨源统计。
        hosts = sorted({(next(x for x in items if x["id"] == m).get("host") or "")
                        for m in members
                        if next(x for x in items if x["id"] == m).get("source") != "hn_ask"})
        hosts = [h for h in hosts if h]
        for m in members:
            info[m] = dict(cid=ci, size=len(members), hosts=hosts)
    return info


# ---------------- 打分 ----------------

def score_item(item, cfg, seen, now, cluster=None):
    sc = cfg.get("scoring", {})
    s = 0.0
    pt = item.get("points") or 0
    cm = item.get("comments") or 0
    w = float(item.get("weight", 1.0))

    if item["source"] == "hn":
        s += float(sc.get("hn_points", 8.0)) * math.sqrt(pt)
        s += float(sc.get("hn_comments", 5.0)) * math.sqrt(cm)
    elif item["source"] == "github":
        s += float(sc.get("github_base", 10.0)) * w
        s += float(sc.get("github_star_log", 8.0)) * math.log10(pt + 1)
        # 「新工具」栏目要的是刚出现的项目：老牌高星仓库（public-apis 之类）常年霸榜，
        # 半年以上没有任何新鲜度，压掉。
        if (item.get("repo_age_days") or 0) > 180:
            s -= float(sc.get("github_stale_penalty", 28.0))
    elif item["source"] == "hn_ask":
        # Ask 线程里的一条评论：没有票数，用文本长度当信息量，有外链再加一点——
        # 光讲想法不给链接的，多半还没东西可看。
        s += float(sc.get("hn_ask_base", 16.0))
        s += min(float(sc.get("hn_ask_len_cap", 20.0)),
                 len(item.get("text") or "") / float(sc.get("hn_ask_len_div", 60.0)))
        if item.get("link_kind") == "external":
            s += float(sc.get("hn_ask_link_bonus", 6.0))
    else:
        s += float(sc.get("rss_base", 20.0)) * w

    # 时间：指数衰减，半衰期默认 20 小时；比线性截断更平滑，旧闻不会突然归零
    half = float(cfg.get("window", {}).get("half_life_hours", 20))
    age_h = max(0.0, (now - (item.get("ts") or now)) / 3600.0)
    s *= 0.5 ** (age_h / half)

    # 跨源交叉：同一事件被 n 个独立域名报道，才是「今天真的重要」
    if cluster and item["source"] != "hn_ask":
        nh = len(cluster.get("hosts") or [])
        ccfg = cfg.get("cluster", {})
        if nh >= ccfg.get("min_hosts", 2):
            s += min(float(ccfg.get("max_boost", 21.0)),
                     float(ccfg.get("boost_per_host", 7.0)) * math.log2(nh))
        item["cluster"] = dict(cid=cluster["cid"], size=cluster["size"], hosts=cluster["hosts"])

    host = item.get("host") or host_of(item["url"])
    last = seen.get("domains", {}).get(host)
    if last is None:
        item["novelty"] = "new"
        s += float(sc.get("novelty_new", 12.0))
    else:
        try:
            gap = (dt.date.today() - dt.date.fromisoformat(last)).days
        except Exception:
            gap = 999
        if gap <= cfg.get("repeat_penalty_days", 5):
            item["novelty"] = "recent"
            s -= float(sc.get("novelty_recent", 12.0))
        else:
            item["novelty"] = "known"
    return round(s, 2)


def guess_category(item, cfg):
    host = host_of(item["url"])
    if item["source"] == "hn_ask":
        return "tool"
    if item["source"] == "github":
        return "tool"
    if any(d in host for d in cfg.get("news_domains", [])):
        return "news"
    if re.search(r"\b(tool|cli|app|library|framework|plugin|extension|release|v\d|game)\b",
                 item.get("title") or "", re.I):
        return "tool"
    return "article"


def fetch_excerpt(session, url, limit=400):
    r = get(session, url, timeout=10)
    if not r or "html" not in (r.headers.get("content-type") or "html"):
        return ""
    text = r.text[:400000]
    for pat in [r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)',
                r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)']:
        m = re.search(pat, text, re.I)
        if m:
            return clean(m.group(1), limit)
    ps = re.findall(r"<p[^>]*>(.{60,}?)</p>", text, re.S)
    return clean(ps[0], limit) if ps else ""


# ---------------- 主流程 ----------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=0, help="时间窗；0=按星期自适应")
    ap.add_argument("--limit", type=int, default=60)
    ap.add_argument("--excerpts", type=int, default=15, help="为分数最高的 N 条补抓正文摘要")
    ap.add_argument("--min-points", type=int, default=0, help="HN 最低票数；0=读配置")
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--state", default=DEFAULT_STATE)
    ap.add_argument("--health", default=DEFAULT_HEALTH)
    ap.add_argument("--out", default=".brief/today")
    ap.add_argument("--no-github", action="store_true")
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()

    cfg = load_json(args.config, {})
    seen = load_json(args.state, {"domains": {}, "urls": [], "fps": {}})
    health = load_json(args.health, {})
    now = int(time.time())
    hours = args.hours or auto_hours(cfg)
    min_points = args.min_points or int(cfg.get("scoring", {}).get("min_points", 80))
    session = requests.Session()

    print(f"[1/4] 采集（窗口 {hours}h）", file=sys.stderr)
    raw, asks = fetch_hn(session, hours, min_points, cfg)
    asked = fetch_ask_threads(session, cfg, now)
    rss, rstat = fetch_rss(session, cfg.get("feeds", []), now - hours * 3600, cfg, health, args.workers)
    raw += rss + asked
    if not args.no_github:
        raw += fetch_github(session, cfg, days=cfg.get("github_days", 10))

    print("[2/4] 过滤 / 去重", file=sys.stderr)
    blacklist = set(cfg.get("blacklist_hosts", []))
    # 噪声模式：服务状态页、漏洞库条目、纯登录/错误页，都不是「值得读的东西」
    NOISE_HOST = re.compile(r"^(status|health|uptime|downdetector)\.", re.I)
    NOISE_PATH = re.compile(r"/(status|uptime|healthz?)/?$", re.I)
    NOISE_TITLE = re.compile(r"^(CVE-\d{4}-\d+|v?\d+\.\d+\.\d+ released?$)", re.I)
    known_fp = dict(seen.get("fps", {}) or {})
    fp_cut = (dt.date.today() - dt.timedelta(days=cfg.get("fingerprint_days", 21))).isoformat()
    known_fp = {k: v for k, v in known_fp.items() if v >= fp_cut}
    # URL 也归一再比一次：同一项目换个标题再出现（Ask 线程尤其常见）时，指纹抓不住
    known_urls = {norm_url(u) for u in (seen.get("urls") or [])}
    seen_sig, items, dropped_dup, dropped_url = set(), [], 0, 0
    for it in raw:
        if not it.get("title") or not it.get("url"):
            continue
        host = host_of(it["url"])
        if not host or host in blacklist:
            continue
        path = urllib.parse.urlparse(it["url"]).path or "/"
        if NOISE_HOST.match(host) or NOISE_PATH.search(path) or NOISE_TITLE.match(it["title"].strip()):
            continue
        if norm_url(it["url"]) in known_urls:
            dropped_url += 1
            continue
        fp = fp_of(it["title"])
        if fp in known_fp:
            dropped_dup += 1
            continue
        key = (norm_title(it["title"]), host)
        if key in seen_sig:
            continue
        seen_sig.add(key)
        it["host"] = host
        it["fp"] = fp
        it["id"] = hashlib.md5(it["url"].encode()).hexdigest()[:8]
        it["category"] = guess_category(it, cfg)
        items.append(it)
    print(f"  指纹去重 {dropped_dup} 条，URL 去重 {dropped_url} 条，剩 {len(items)} 条", file=sys.stderr)

    print("[3/4] 聚类 / 打分", file=sys.stderr)
    # 先用不含交叉加成的基础分排序，再以基础分最高的条目为锚聚类，最后叠加加成
    base = {it["id"]: score_item(it, cfg, seen, now, None) for it in items}
    cinfo = cluster_items(items, cfg, base)
    for it in items:
        it["base_score"] = base[it["id"]]
        it["score"] = score_item(it, cfg, seen, now, cinfo.get(it["id"]))
    items.sort(key=lambda x: -x["score"])

    cap = int(cfg.get("scoring", {}).get("per_host_cap", 2))
    caps = cfg.get("scoring", {}).get("source_caps", {}) or {}
    cap_hn = int(caps.get("hn", 10))
    cap_gh = int(caps.get("github", 6))
    cap_ask = int(caps.get("hn_ask", 3))
    cap_feed = int(caps.get("rss", 2))
    picked, per_host, per_src, per_cluster = [], {}, {}, {}
    cluster_cap = int(cfg.get("scoring", {}).get("per_cluster_cap", 2))
    for it in items:
        h = it["host"]
        if per_host.get(h, 0) >= cap:
            continue
        cid = (it.get("cluster") or {}).get("cid")
        # 同一事件最多留 2 条（不同视角），防止一桩新闻占掉半个版面
        if cid is not None and per_cluster.get(cid, 0) >= cluster_cap:
            continue
        # 来源配额：HN 高票会压过独立博客，按来源限流，把位置留给不同的信息来源
        if it["source"] == "hn":
            key, limit = "hn", cap_hn
        elif it["source"] == "github":
            key, limit = "github", cap_gh
        elif it["source"] == "hn_ask":
            key, limit = "hn_ask", cap_ask
        else:
            key, limit = f"rss:{it.get('feed') or h}", cap_feed
        # 被 >=2 个独立域名同时报道的事件，允许突破配额（这正是更该上版面的那类）
        boosted = len(((it.get("cluster") or {}).get("hosts")) or []) >= 2
        if not boosted and per_src.get(key, 0) >= limit:
            continue
        per_host[h] = per_host.get(h, 0) + 1
        per_src[key] = per_src.get(key, 0) + 1
        if cid is not None:
            per_cluster[cid] = per_cluster.get(cid, 0) + 1
        picked.append(it)
        if len(picked) >= args.limit:
            break

    full_n = min(args.excerpts, len(picked)) if args.excerpts > 0 else 0
    for rank, it in enumerate(picked):
        it["tier"] = "full" if rank < full_n else "summary"
    if full_n:
        print(f"[4/4] 为前 {full_n} 条补抓摘要", file=sys.stderr)
        for it in picked[:full_n]:
            if len(it.get("excerpt") or "") < 80:
                it["excerpt"] = fetch_excerpt(session, it["url"]) or it.get("excerpt", "")

    cross = sum(1 for i in picked if len(((i.get("cluster") or {}).get("hosts")) or []) >= 2)
    stats = dict(
        window_hours=hours,
        feeds_total=len(cfg.get("feeds", [])),
        feeds_ok=rstat.get("ok", 0),
        feeds_fail=rstat.get("fail", 0),
        feeds_skipped=rstat.get("skipped", 0),
        raw_items=len(raw),
        ask_items=len(asked),
        after_dedup=len(items),
        dropped_fingerprint=dropped_dup,
        dropped_url=dropped_url,
        candidates=len(picked),
        cross_source=cross,
        clusters=len({(i.get("cluster") or {}).get("size") for i in picked if i.get("cluster")}),
        new_domain_ratio=round(sum(1 for i in picked if i.get("novelty") == "new") / max(1, len(picked)), 3),
    )

    os.makedirs(args.out, exist_ok=True)
    out_file = os.path.join(args.out, "candidates.json")
    json.dump(dict(generated_at=dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                   stats=stats, ask_items=asks[:20], items=picked),
              open(out_file, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print(f"\n候选 {len(picked)} 条 → {out_file}")
    print(f"源 {stats['feeds_ok']}/{stats['feeds_total']} 可用 | 跨源交叉 {cross} 条 | "
          f"新域名 {stats['new_domain_ratio']:.0%} | 指纹去重 {dropped_dup} 条 | "
          f"Ask 线程 {len(asked)} 条")
    for i, it in enumerate(picked[:15], 1):
        ch = len(((it.get("cluster") or {}).get("hosts")) or [])
        tag = f"×{ch}" if ch >= 2 else "  "
        print(f"{i:>2}. [{it['score']:>6.1f}] {tag} {it['category']:<7} {it['title'][:58]}  ({it['host']})")


if __name__ == "__main__":
    main()
