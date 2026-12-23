#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""探测所有信息源是否可用，写入 state/source_health.json。

用法：
  python3 probe.py                    # 探测全部源
  python3 probe.py --only-failing     # 只重试当前标记为失败的源
  python3 probe.py --show             # 只打印当前健康状态，不联网

collect.py 读取同一份 health 文件：连续失败 >= soft_fail 降权，>= drop_after 直接跳过。
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import json
import os
import sys
import time

import requests

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONFIG = os.path.join(SKILL_DIR, "references", "sources.json")
DEFAULT_HEALTH = os.path.join(SKILL_DIR, "state", "source_health.json")

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")


def load(path, default):
    if os.path.exists(path):
        try:
            return json.load(open(path, encoding="utf-8"))
        except Exception:
            pass
    return default


def check(feed, timeout=12):
    t0 = time.time()
    try:
        r = requests.get(feed["url"], timeout=timeout, headers={"User-Agent": UA})
        body = r.content[:200000]
        ok = r.status_code == 200 and (b"<rss" in body or b"<feed" in body or b"<rdf" in body)
        return dict(name=feed["name"], url=feed["url"], ok=ok, status=r.status_code,
                    bytes=len(body), ms=int((time.time() - t0) * 1000))
    except Exception as e:
        return dict(name=feed["name"], url=feed["url"], ok=False, status=0,
                    bytes=0, ms=int((time.time() - t0) * 1000), error=type(e).__name__)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--health", default=DEFAULT_HEALTH)
    ap.add_argument("--only-failing", action="store_true")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--workers", type=int, default=12)
    args = ap.parse_args()

    cfg = load(args.config, {})
    health = load(args.health, {})
    feeds = [f for f in cfg.get("feeds", []) if not f.get("disabled") and f.get("enabled", True) is not False]

    if args.show:
        ok = sum(1 for f in feeds if health.get(f["name"], {}).get("ok"))
        print(f"{ok}/{len(feeds)} 个源当前可用")
        for f in feeds:
            h = health.get(f["name"], {})
            flag = "OK " if h.get("ok") else "FAIL"
            print(f"  {flag} fails={h.get('fails', 0):<2} {h.get('status', 0):<4} {f['name']}  {f['url']}")
        return

    todo = feeds
    if args.only_failing:
        todo = [f for f in feeds if not health.get(f["name"], {}).get("ok", False)]
    print(f"探测 {len(todo)} 个源 …", file=sys.stderr)

    results = []
    with cf.ThreadPoolExecutor(max_workers=args.workers) as ex:
        for res in ex.map(check, todo):
            results.append(res)

    now = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    for r in results:
        prev = health.get(r["name"], {})
        fails = 0 if r["ok"] else prev.get("fails", 0) + 1
        health[r["name"]] = {
            "url": r["url"], "ok": r["ok"], "status": r["status"],
            "fails": fails, "ms": r["ms"],
            "last_checked": now,
            "last_ok": now if r["ok"] else prev.get("last_ok"),
            "ok_count": prev.get("ok_count", 0) + (1 if r["ok"] else 0),
        }

    os.makedirs(os.path.dirname(args.health), exist_ok=True)
    json.dump(health, open(args.health, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    bad = [r for r in results if not r["ok"]]
    print(f"完成：{len(results) - len(bad)} 可用 / {len(bad)} 失败 → {args.health}")
    for r in sorted(bad, key=lambda x: x["name"]):
        print(f"  ✗ {r['name']:<18} status={r['status']:<4} {r.get('error', '')} {r['url']}")


if __name__ == "__main__":
    main()
