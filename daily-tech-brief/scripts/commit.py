#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把本期采用（或全部候选）写入 seen.json：域名、URL、标题指纹，供下次采集算"新域名"与跨天查重。

用法：python3 commit.py --candidates .brief/2026-12-14/candidates.json \\
                        --picks .brief/2026-12-14/picks.json [--mark-candidates]

指纹（fps）按标题归一化后取 md5，能抓住"同一篇文章换了链接或子域名"的重复，
仅比对 URL 时这种情况会被漏掉。默认保留 21 天（references/sources.json 的 fingerprint_days）。
"""
import argparse
import datetime as dt
import json
import os
import urllib.parse

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_STATE = os.path.join(SKILL_DIR, "state", "seen.json")
DEFAULT_CONFIG = os.path.join(SKILL_DIR, "references", "sources.json")


def host_of(url):
    h = urllib.parse.urlparse(url or "").netloc.lower()
    return h[4:] if h.startswith("www.") else h


def load(path, default):
    if os.path.exists(path):
        try:
            return json.load(open(path, encoding="utf-8"))
        except Exception:
            pass
    return default


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidates")
    ap.add_argument("--picks")
    ap.add_argument("--state", default=DEFAULT_STATE)
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--mark-candidates", action="store_true")
    args = ap.parse_args()

    cfg = load(args.config, {})
    state = load(args.state, {"domains": {}, "urls": [], "fps": {}})
    state.setdefault("domains", {})
    state.setdefault("urls", [])
    state.setdefault("fps", {})
    today = dt.date.today().isoformat()

    urls, hosts, fps = [], [], {}
    if args.picks and os.path.exists(args.picks):
        p = load(args.picks, {})
        for sec in p.get("sections", []):
            for it in sec.get("items", []):
                urls.append(it.get("url"))
        for q in p.get("quotes", []):
            if q.get("url"):
                urls.append(q["url"])
        if (p.get("lead") or {}).get("url"):
            urls.append(p["lead"]["url"])

    cand = load(args.candidates, {}) if args.candidates else {}
    cand_items = cand.get("items", []) if isinstance(cand, dict) else []
    by_url = {i.get("url"): i for i in cand_items}
    for u in urls:
        it = by_url.get(u) or {}
        hosts.append(host_of(u))
        if it.get("fp"):
            fps[it["fp"]] = today
        elif it.get("title"):
            import hashlib
            import re
            t = re.sub(r"[^a-z0-9\u4e00-\u9fa5]+", " ", (it["title"] or "").lower()).strip()[:200]
            fps[hashlib.md5(t.encode()).hexdigest()[:16]] = today

    if args.mark_candidates:
        for it in cand_items:
            hosts.append(host_of(it.get("url")))
            if it.get("fp"):
                fps[it["fp"]] = today

    for h in hosts:
        if h:
            state["domains"][h] = today

    known = set(state["urls"])
    state["urls"] = (state["urls"] + [u for u in urls if u and u not in known])[-8000:]

    keep_days = int(cfg.get("fingerprint_days", 21))
    cutoff = (dt.date.today() - dt.timedelta(days=keep_days)).isoformat()
    state["fps"] = {k: v for k, v in state["fps"].items() if v >= cutoff}
    state["fps"].update(fps)
    state["domains"] = dict(sorted(state["domains"].items(), key=lambda kv: kv[1])[-3000:])

    os.makedirs(os.path.dirname(args.state), exist_ok=True)
    json.dump(state, open(args.state, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"state 已更新：{len(state['domains'])} 域名 / {len(state['urls'])} URL / "
          f"{len(state['fps'])} 指纹（保留 {keep_days} 天）→ {args.state}")


if __name__ == "__main__":
    main()
