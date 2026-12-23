#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验 picks.json 是否可信：链接必须来自候选池，数字必须有素材出处，配额与字数合规。

用法：
  python3 check.py --picks .brief/2026-12-14/picks.json --candidates .brief/2026-12-14/candidates.json
  python3 check.py --picks ... --candidates ... --strict   # 把 WARN 也当失败

退出码：0 = 无错误；1 = 有 ERROR。ERROR 必须改完再渲染，WARN 建议改。
"""
import argparse
import html
import json
import os
import re
import sys
import urllib.parse

SEC_NAMES = {"值得一读", "新工具", "科技动态", "文摘", "一句话"}
TRIVIAL_NUM = set("0 1 2 3 4 5 6 7 8 9 10 11 12 13 20 30 50 60 80 90 100 2.0 3.0 4.0 5.0".split())
NUM_RE = re.compile(r"\d+(?:\.\d+)?")
CJK_RE = re.compile(r"[\u4e00-\u9fa5]")
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")


def norm_url(u):
    try:
        p = urllib.parse.urlparse((u or "").strip())
    except Exception:
        return (u or "").strip()
    host = p.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = p.path.rstrip("/")
    return f"{host}{path}"


def text_len(s):
    """中文按字算，英文按词折算，避免中英混排时字数判断失真。"""
    s = s or ""
    cjk = len(CJK_RE.findall(s))
    words = len(re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-.]*", s))
    return cjk + words


class Report:
    def __init__(self):
        self.err, self.warn = [], []

    def e(self, code, msg):
        self.err.append((code, msg))

    def w(self, code, msg):
        self.warn.append((code, msg))

    def dump(self):
        for code, msg in self.err:
            print(f"  ERROR [{code}] {msg}")
        for code, msg in self.warn:
            print(f"  WARN  [{code}] {msg}")
        print(f"\n{len(self.err)} 个错误 / {len(self.warn)} 个提醒")
        return 0 if not self.err else 1


def collect_numbers(s):
    return {m.group(0) for m in NUM_RE.finditer(s or "")}


def norm_txt(s):
    """压缩成便于逐字比对的形式：小写、去 markdown 标记、弯引号拉直、空白归一。"""
    s = html.unescape(s or "").lower()
    s = s.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    s = re.sub(r"[`*_~#>|]+", "", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--picks", required=True)
    ap.add_argument("--candidates", required=True)
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--max-total", type=int, default=3600)
    args = ap.parse_args()

    r = Report()
    if not os.path.exists(args.picks):
        print(f"找不到 {args.picks}")
        return 1
    p = json.load(open(args.picks, encoding="utf-8"))
    c = json.load(open(args.candidates, encoding="utf-8"))
    cand = {norm_url(i["url"]): i for i in c.get("items", [])}

    # 事实语料：候选的 标题 + 摘要 + collect.py 落盘的正文快照 pages/*.txt。
    # evidence 只能引用其中逐字出现过的片段；数字也必须在语料里出现过——
    # 模型写进 evidence 的内容不再反向并入语料（堵住自己证明自己的循环）。
    base_dir = os.path.dirname(os.path.abspath(args.candidates))
    corpus, page_ok, pages_missing = {}, {}, 0
    for k, v in cand.items():
        parts = [v.get("title") or "", v.get("excerpt") or ""]
        pf = v.get("page_file")
        if pf:
            full = os.path.join(base_dir, pf)
            if os.path.exists(full):
                try:
                    parts.append(open(full, encoding="utf-8").read())
                    page_ok[k] = True
                except Exception:
                    pages_missing += 1
            else:
                pages_missing += 1
        corpus[k] = " ".join(parts)
    norm_corpus = {k: norm_txt(v) for k, v in corpus.items()}
    evidence_pool = dict(corpus)
    verified, ev_total = 0, 0

    for field in ("date", "issue_title", "lead"):
        if not p.get(field):
            r.e("schema", f"缺少必填字段 {field}")
    lead = p.get("lead") or {}
    for f in ("title", "url", "paragraphs"):
        if not lead.get(f):
            r.e("schema", f"lead 缺少 {f}")

    used_hosts, all_text = {}, []

    # ---- 头条 ----
    lu = norm_url(lead.get("url"))
    if lu and lu not in cand:
        r.e("url", f"头条链接不在候选池：{lead.get('url')}")
    ln = text_len("".join(lead.get("paragraphs") or []))
    if ln < 200:
        r.e("length", f"头条只有 {ln} 字，至少 300 字（3 段）")
    elif ln > 900:
        r.w("length", f"头条 {ln} 字，偏长，建议压到 500 字内")
    if len(lead.get("paragraphs") or []) < 2:
        r.w("shape", "头条不足 2 段，读起来会太挤")
    if lu in cand:
        h = lu.split("/")[0]
        used_hosts[h] = used_hosts.get(h, 0) + 1
    all_text.append("".join(lead.get("paragraphs") or ""))

    # ---- 各栏目 ----
    secs = p.get("sections") or []
    if not secs:
        r.e("schema", "sections 为空，没有正文条目")
    counts = {}
    for sec in secs:
        name = sec.get("name") or ""
        items = sec.get("items") or []
        counts[name] = len(items)
        if name not in SEC_NAMES:
            r.w("section", f"栏目名「{name}」不在约定集合 {sorted(SEC_NAMES)} 内")
        lo, hi = {"值得一读": (3, 8), "新工具": (2, 6), "科技动态": (2, 8),
                  "文摘": (1, 6), "一句话": (0, 6)}.get(name, (1, 10))
        if not (lo <= len(items) <= hi):
            r.w("quota", f"「{name}」有 {len(items)} 条，建议 {lo}–{hi} 条")
        for it in items:
            u = norm_url(it.get("url"))
            if u not in cand:
                r.e("url", f"「{it.get('title')}」的链接不在候选池：{it.get('url')}")
            for f in ("title", "url", "text"):
                if not it.get(f):
                    r.e("schema", f"「{it.get('title') or '?'}」缺少 {f}")
            h = u.split("/")[0]
            used_hosts[h] = used_hosts.get(h, 0) + 1
            n = text_len(it.get("text") or "")
            if name == "值得一读" and not (30 <= n <= 130):
                r.w("length", f"「{it.get('title')}」{n} 字，建议 40–90 字")
            if name == "新工具" and n > 80:
                r.w("length", f"工具「{it.get('title')}」{n} 字，建议 20–50 字")
            ev = (it.get("evidence") or "").strip()
            if ev and u in cand:
                ev_total += 1
                if norm_txt(ev) in norm_corpus.get(u, ""):
                    verified += 1
                elif page_ok.get(u):
                    r.e("evidence", f"「{it.get('title')}」的 evidence 不是原文逐字片段：{ev[:40]}")
                else:
                    r.w("evidence", f"「{it.get('title')}」的 evidence 未能在素材中逐字找到（该条没有正文快照，无法核验）")
            elif not ev and u in cand:
                r.w("evidence", f"「{it.get('title')}」没有 evidence")
            all_text.append(it.get("text") or "")

    # ---- 一句话 ----
    for q in p.get("quotes") or []:
        n = text_len(q.get("text") or "")
        if n > 75:
            r.w("length", f"引言 {n} 字，建议 ≤60 字：{(q.get('text') or '')[:20]}…")
        qu = norm_url(q.get("url"))
        if q.get("url") and qu not in cand:
            r.w("url", f"引言出处不在候选池：{q.get('url')}")
        all_text.append(q.get("text") or "")

    # ---- 域名配额 ----
    for h, n in used_hosts.items():
        if n > 2:
            r.e("quota", f"{h} 用了 {n} 次，同一域名最多 2 次")

    # ---- 数字溯源 ----
    body = "\n".join(all_text)
    for num in sorted(collect_numbers(body)):
        if num in TRIVIAL_NUM or len(num) <= 1:
            continue
        if re.fullmatch(r"(19|20)\d\d", num):  # 年份不算事实性数字
            continue
        if not any(num in pool for pool in evidence_pool.values()) and num not in json.dumps(
                c, ensure_ascii=False):
            r.w("number", f"数字 {num} 没有在候选素材里出现，确认不是自己算的")

    # ---- 总量 ----
    total = text_len(body)
    if total > args.max_total:
        r.w("total", f"全文约 {total} 字，超过 {args.max_total}，手机上会读不完")

    # ---- 交付前提醒 ----
    if not p.get("footer"):
        r.w("meta", "没有 footer，建议写一句本期扫描量与采用量")
    md_links = LINK_RE.findall(json.dumps(p, ensure_ascii=False))
    if md_links:
        r.w("format", "picks.json 里出现了 Markdown 链接语法，render.py 会转义，直接用纯 URL 字段")

    print(f"校验 {args.picks}")
    print(f"候选池 {len(cand)} 条 | 采用 {sum(counts.values()) + (1 if lead.get('title') else 0)} 条 "
          f"| 栏目 {counts} | 正文快照 {len(page_ok)} 条"
          + (f"（{pages_missing} 条引用了缺失快照）" if pages_missing else ""))
    print(f"evidence 逐字命中 {verified}/{ev_total} 条")
    code = r.dump()
    if args.strict and r.warn:
        print("--strict：提醒也算失败")
        return 1
    return code


if __name__ == "__main__":
    sys.exit(main())
