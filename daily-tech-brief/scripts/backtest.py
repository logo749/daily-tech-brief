#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用历史 candidates.json 快照回放打分，判断改权重到底动了什么。

用法：
  python3 backtest.py --snapshots .brief/2026-12-1*/candidates.json
  python3 backtest.py --snapshots .brief/*/candidates.json --config-b /tmp/new-sources.json --top 10

没有回放，"调权重"就是拍脑袋：只能看到今天 top10 顺眼，看不出有多少天量把好条目挤下去。
快照里的 base_score（不含交叉加成）用来做对比，交叉加成依赖当时的聚类，回放时重算。
"""
import argparse
import datetime as dt
import glob
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("collect", os.path.join(HERE, "collect.py"))
C = importlib.util.module_from_spec(spec)
spec.loader.exec_module(C)

SKILL_DIR = os.path.dirname(HERE)
DEFAULT_CONFIG = os.path.join(SKILL_DIR, "references", "sources.json")


def load(path, default=None):
    if path and os.path.exists(path):
        return json.load(open(path, encoding="utf-8"))
    return default


def ts_of(snap):
    s = snap.get("generated_at")
    if s:
        try:
            return int(dt.datetime.fromisoformat(s).timestamp())
        except Exception:
            pass
    return int(dt.time.time())


def rank(snap, cfg, top):
    now = ts_of(snap)
    items = [dict(it) for it in snap.get("items", [])]
    for it in items:
        it.pop("cluster", None)
    base = {it["id"]: C.score_item(dict(it), cfg, {"domains": {}}, now, None) for it in items}
    cinfo = C.cluster_items(items, cfg, base)
    for it in items:
        it["score"] = C.score_item(dict(it), cfg, {"domains": {}}, now, cinfo.get(it["id"]))
    items.sort(key=lambda x: -x["score"])
    return items[:top], {it["id"]: it for it in items}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshots", nargs="+", required=True)
    ap.add_argument("--config-a", default=DEFAULT_CONFIG)
    ap.add_argument("--config-b", default="")
    ap.add_argument("--top", type=int, default=10)
    args = ap.parse_args()

    paths = []
    for pat in args.snapshots:
        paths += sorted(glob.glob(pat))
    if not paths:
        print("没有匹配到快照文件")
        return 1

    cfg_a = load(args.config_a, {})
    cfg_b = load(args.config_b, cfg_a) if args.config_b else None

    print(f"回放 {len(paths)} 份快照，top-{args.top}")
    if cfg_b:
        print(f"A = {os.path.basename(args.config_a)}   B = {os.path.basename(args.config_b)}\n")
    else:
        print("只算一套配置：把 B 也跑一遍即可看出改动的边际影响\n")

    rows, overlaps = [], []
    for path in paths:
        snap = load(path, {})
        date = os.path.basename(os.path.dirname(path)) or snap.get("generated_at", "")
        top_a, all_a = rank(snap, cfg_a, args.top)
        if cfg_b:
            top_b, all_b = rank(snap, cfg_b, args.top)
        else:
            top_b, all_b = top_a, all_a
        ids_a = {i["id"] for i in top_a}
        ids_b = {i["id"] for i in top_b}
        ov = len(ids_a & ids_b) / max(1, args.top)
        overlaps.append(ov)
        moved = []
        for i in top_a:
            if i["id"] not in all_b:
                continue
            pos_b = next((n for n, x in enumerate(top_b, 1) if x["id"] == i["id"]), None)
            pos_a = next((n for n, x in enumerate(top_a, 1) if x["id"] == i["id"]), None)
            if pos_b and pos_b != pos_a:
                moved.append((pos_a, pos_b, i["title"][:48]))
        rows.append((date, ov, len(moved), moved))

    for date, ov, n, moved in rows:
        print(f"{date}: top{args.top} 重叠 {ov:.0%}，位移 {n} 条")
        for pa, pb, t in moved[:3]:
            print(f"    {pa} → {pb}  {t}")

    avg = sum(overlaps) / len(overlaps)
    print(f"\n平均重叠 {avg:.0%}")
    if cfg_b:
        print("重叠低于 60% 说明这次改权重足够激进，务必抽 2–3 期人工看一遍排名是否更合口味。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
