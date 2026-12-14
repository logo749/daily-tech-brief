#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把本期采用/未采用的素材写入 seen.json，供下次采集计算"新域名"与查重。

用法：python3 commit.py --candidates .brief/2026-12-14/candidates.json \
                        --picks .brief/2026-12-14/picks.json [--mark-candidates]
只有被采用的条目默认写入域名历史；加 --mark-candidates 会把全部候选域名也记入（更保守，重复率更低）。
"""
import argparse
import datetime as dt
import json
import os
import urllib.parse

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_STATE = os.path.join(SKILL_DIR, "state", "seen.json")


def host_of(url):
    h = urllib.parse.urlparse(url).netloc.lower()
    return h[4:] if h.startswith("www.") else h


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidates")
    ap.add_argument("--picks")
    ap.add_argument("--state", default=DEFAULT_STATE)
    ap.add_argument("--mark-candidates", action="store_true")
    args = ap.parse_args()

    state = {"domains": {}, "urls": []}
    if os.path.exists(args.state):
        state.update(json.load(open(args.state, encoding="utf-8")))
    today = dt.date.today().isoformat()

    urls, hosts = [], []
    if args.picks and os.path.exists(args.picks):
        p = json.load(open(args.picks, encoding="utf-8"))
        for sec in p.get("sections", []):
            for it in sec.get("items", []):
                urls.append(it["url"]); hosts.append(host_of(it["url"]))
        for q in p.get("quotes", []):
            if q.get("url"):
                urls.append(q["url"]); hosts.append(host_of(q["url"]))
        if (p.get("lead") or {}).get("url"):
            urls.append(p["lead"]["url"]); hosts.append(host_of(p["lead"]["url"]))

    if args.mark_candidates and args.candidates and os.path.exists(args.candidates):
        for it in json.load(open(args.candidates, encoding="utf-8")).get("items", []):
            hosts.append(host_of(it["url"]))

    for h in hosts:
        if h:
            state["domains"][h] = today
    known = set(state["urls"])
    state["urls"] = (state["urls"] + [u for u in urls if u not in known])[-8000:]

    os.makedirs(os.path.dirname(args.state), exist_ok=True)
    json.dump(state, open(args.state, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"state 已更新：{len(state['domains'])} 个域名 / {len(state['urls'])} 条 URL → {args.state}")


if __name__ == "__main__":
    main()
