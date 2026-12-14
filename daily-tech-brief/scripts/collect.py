#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""采集候选素材：Hacker News + RSS + GitHub，去重、打分、输出 candidates.json。

用法示例：
  python3 collect.py --hours 30 --limit 60 --excerpts 25 --out .brief/2026-12-14
所有参数见 --help。失败的信息源只跳过并记录，不中断。
"""
import argparse
import datetime as dt
import hashlib
import html
import json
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

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")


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
        if r.status_code == 200:
            return r
        return None
    except Exception as e:
        print(f"  ! 请求失败 {url}: {type(e).__name__}", file=sys.stderr)
        return None


# ---------------- 采集器 ----------------

def fetch_hn(session, hours, min_points, cfg):
    """Hacker News：首页 + 近期高票。用 Algolia API（firebase 接口常被墙）。"""
    cutoff = int(time.time()) - hours * 3600
    items = []
    queries = [
        f"https://hn.algolia.com/api/v1/search?tags=story&numericFilters=created_at_i>{cutoff},points>{min_points}&hitsPerPage=80",
        "https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=60",
    ]
    for q in queries:
        r = get(session, q, timeout=15)
        if not r:
            continue
        for h in r.json().get("hits", []):
            url = h.get("url") or f"https://news.ycombinator.com/item?id={h['objectID']}"
            items.append(dict(
                source="hn",
                title=clean(h.get("title") or h.get("story_title") or ""),
                url=url,
                discuss=f"https://news.ycombinator.com/item?id={h['objectID']}",
                points=h.get("points") or 0,
                comments=h.get("num_comments") or 0,
                ts=h.get("created_at_i") or 0,
                excerpt=clean(h.get("story_text") or "", 300),
            ))
    print(f"  HN: {len(items)} 条原始", file=sys.stderr)
    return items


def parse_feed(content):
    """极简 RSS/Atom 解析，不依赖 feedparser。"""
    out = []
    try:
        root = ET.fromstring(content)
    except Exception:
        return out
    ns_atom = "{http://www.w3.org/2005/Atom}"
    # Atom
    for e in root.iter(f"{ns_atom}entry"):
        title = e.findtext(f"{ns_atom}title") or ""
        link = ""
        for l in e.findall(f"{ns_atom}link"):
            if l.get("rel") in (None, "alternate"):
                link = l.get("href") or ""
                break
        summary = (e.findtext(f"{ns_atom}summary") or e.findtext(f"{ns_atom}content") or "")
        date = (e.findtext(f"{ns_atom}published") or e.findtext(f"{ns_atom}updated") or "")
        out.append((clean(title), link, clean(summary, 500), date))
    # RSS 2.0
    for e in root.iter("item"):
        title = e.findtext("title") or ""
        link = e.findtext("link") or ""
        desc = e.findtext("description") or ""
        date = e.findtext("pubDate") or ""
        out.append((clean(title), link, clean(desc, 500), date))
    return out


def parse_date(s):
    for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S %Z",
                "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S"):
        try:
            d = dt.datetime.strptime(s.strip(), fmt)
            if d.tzinfo is None:
                d = d.replace(tzinfo=dt.timezone.utc)
            return int(d.timestamp())
        except Exception:
            continue
    return 0


def fetch_rss(session, feeds, hours):
    cutoff = int(time.time()) - hours * 3600
    items, ok, fail = [], 0, 0
    for f in feeds:
        r = get(session, f["url"], timeout=12)
        if not r:
            fail += 1
            continue
        ok += 1
        for title, link, summary, date in parse_feed(r.content)[:25]:
            if not link:
                continue
            ts = parse_date(date)
            if ts and ts < cutoff:
                continue
            items.append(dict(source="rss", feed=f.get("name") or host_of(f["url"]),
                              title=title, url=link, discuss="", points=0, comments=0,
                              ts=ts, excerpt=summary, weight=f.get("weight", 1.0),
                              host=host_of(f["url"])))
    print(f"  RSS: {len(items)} 条原始（成功 {ok} 源 / 失败 {fail} 源）", file=sys.stderr)
    return items


def fetch_github(session, cfg, days=10):
    """近 N 天新建、star 增长快的仓库，作为「工具」候选。"""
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
            items.append(dict(
                source="github",
                title=f"{repo['full_name']} — {(repo.get('description') or '').strip()}",
                url=repo["html_url"],
                discuss="", points=repo.get("stargazers_count") or 0,
                comments=0, ts=int(time.time()),
                excerpt=clean(repo.get("description") or "", 300),
                weight=cfg.get("github_weight", 1.2),
            ))
    print(f"  GitHub: {len(items)} 条原始", file=sys.stderr)
    return items


# ---------------- 打分与去重 ----------------

def load_state(path):
    if os.path.exists(path):
        try:
            return json.load(open(path, encoding="utf-8"))
        except Exception:
            pass
    return {"domains": {}, "urls": []}


def signature(item):
    t = re.sub(r"[^a-z0-9\u4e00-\u9fa5]+", "", (item["title"] or "").lower())
    return hashlib.md5((t + host_of(item["url"])).encode()).hexdigest()


def score(item, state, cfg, now):
    s = 0.0
    w = item.get("weight", 1.0)
    pt, cm = item.get("points") or 0, item.get("comments") or 0
    import math
    if item["source"] == "hn":
        s += 8 * (pt ** 0.5) + 5 * (cm ** 0.5)
        # 纯讨论帖没有外部链接，价值在于言论，不适合当正文条目
        if re.match(r"^Ask HN", item["title"] or "", re.I):
            s -= 150
    elif item["source"] == "github":
        s += 10 * w + 8 * math.log10(pt + 1)
    else:
        s += 20 * w
    age_h = max(0.0, (now - (item.get("ts") or now)) / 3600)
    s *= max(0.55, 1.0 - age_h / 72.0)

    host = host_of(item["url"])
    last = state.get("domains", {}).get(host)
    if last is None:
        item["novelty"] = "new"
        s += 12
    else:
        gap = (dt.date.today() - dt.date.fromisoformat(last)).days
        if gap <= cfg.get("repeat_penalty_days", 14):
            item["novelty"] = "recent"
            s -= 12
        else:
            item["novelty"] = "known"
    return round(s, 2)


def guess_category(item, cfg):
    host = host_of(item["url"])
    kw = re.compile(r"\b(tool|cli|app|library|framework|plugin|extension|release|v\d)\b", re.I)
    if item["source"] == "github" or host == "github.com":
        return "tool"
    if any(b in host for b in cfg.get("news_domains", [])):
        return "news"
    if kw.search(item["title"] or ""):
        return "tool"
    return "article"


def fetch_excerpt(session, url, limit=400):
    """抓文章 meta description / 首段，作为压缩素材，避免模型凭空编。"""
    r = get(session, url, timeout=10)
    if not r or "html" not in (r.headers.get("content-type") or "html"):
        return ""
    text = r.text[:400000]
    for pat in [r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)',
                r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)',
                r'<meta[^>]+content=["\']([^"\']{80,})["\'][^>]+name=["\']description']:
        m = re.search(pat, text, re.I)
        if m:
            return clean(m.group(1), limit)
    ps = re.findall(r"<p[^>]*>(.{60,}?)</p>", text, re.S)
    if ps:
        return clean(ps[0], limit)
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=30, help="时间窗，默认 30 小时")
    ap.add_argument("--limit", type=int, default=60, help="输出候选条数，默认 60")
    ap.add_argument("--excerpts", type=int, default=25, help="为前 N 条抓正文摘要，0 表示不抓")
    ap.add_argument("--min-points", type=int, default=80, help="HN 最低票数")
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--state", default=DEFAULT_STATE)
    ap.add_argument("--out", default=".brief/today")
    ap.add_argument("--no-github", action="store_true")
    args = ap.parse_args()

    cfg = json.load(open(args.config, encoding="utf-8")) if os.path.exists(args.config) else {}
    state = load_state(args.state)
    now = int(time.time())
    session = requests.Session()

    print("[1/3] 采集", file=sys.stderr)
    raw = []
    raw += fetch_hn(session, args.hours, args.min_points, cfg)
    raw += fetch_rss(session, cfg.get("feeds", []), args.hours)
    if not args.no_github:
        raw += fetch_github(session, cfg, days=cfg.get("github_days", 10))

    print("[2/3] 去重 / 过滤 / 打分", file=sys.stderr)
    blacklist = set(cfg.get("blacklist_hosts", []))
    seen_sig, items = set(), []
    for it in raw:
        if not it.get("title") or not it.get("url"):
            continue
        host = host_of(it["url"])
        if host in blacklist or not host:
            continue
        sig = signature(it)
        if sig in seen_sig:
            continue
        seen_sig.add(sig)
        if any(u in it["url"] for u in state.get("urls", [])):
            continue
        it["host"] = host
        it["category"] = guess_category(it, cfg)
        it["score"] = score(it, state, cfg, now)
        it["id"] = hashlib.md5(it["url"].encode()).hexdigest()[:8]
        items.append(it)

    items.sort(key=lambda x: -x["score"])
    # 同一域名最多保留 2 条，保证多样性
    picked, per_host = [], {}
    for it in items:
        if per_host.get(it["host"], 0) >= 2:
            continue
        per_host[it["host"]] = per_host.get(it["host"], 0) + 1
        picked.append(it)
        if len(picked) >= args.limit:
            break

    if args.excerpts > 0:
        print(f"[3/3] 为前 {args.excerpts} 条抓摘要", file=sys.stderr)
        for it in picked[:args.excerpts]:
            if not it.get("excerpt") and it["source"] != "hn" or (it["source"] == "hn" and not it.get("excerpt")):
                it["excerpt"] = fetch_excerpt(session, it["url"]) or it.get("excerpt", "")

    os.makedirs(args.out, exist_ok=True)
    out_file = os.path.join(args.out, "candidates.json")
    json.dump(dict(generated_at=dt.datetime.now().astimezone().isoformat(),
                   window_hours=args.hours, items=picked),
              open(out_file, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    new_cnt = sum(1 for i in picked if i.get("novelty") == "new")
    cats = {}
    for i in picked:
        cats[i["category"]] = cats.get(i["category"], 0) + 1
    print(f"\n候选 {len(picked)} 条 → {out_file}")
    print(f"新域名占比 {new_cnt/len(picked):.0%} | 分类 {cats}")
    for i, it in enumerate(picked[:15], 1):
        print(f"{i:>2}. [{it['score']:>6.1f}] {it['category']:<7} {it['title'][:60]}  ({it['host']})")


if __name__ == "__main__":
    main()
