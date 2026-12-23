#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给 picks.json 的条目补封面图：抓 og:image / twitter:image（GitHub 仓库直接拼社交卡片图），
压缩成 720×420 webp 存到 <out>/media/，并把相对路径写回条目的 image 字段。

render.py 会把图片内联成 base64 塞进 HTML，所以日报是单文件、离线可看、不请求外链。
没有封面图的条目不勉强：render.py 会按纯文字排版。

用法：
  python3 enrich.py --picks .brief/2026-12-14/picks.json --out .brief/2026-12-14
  python3 enrich.py --picks ... --out ... --force     # 重新抓已有 image 的条目
  python3 enrich.py --picks ... --out ... --max 12    # 最多处理 12 条（默认 16）
"""
import argparse
import concurrent.futures as cf
import hashlib
import html
import io
import json
import os
import re
import sys
import urllib.parse

import requests

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")
MAX_DOWNLOAD = 6 * 1024 * 1024
MAX_INLINE_RAW = 350 * 1024   # 没有 PIL 时，只接受 350KB 以内的原图

try:
    from PIL import Image
    HAS_PIL = True
except Exception:
    HAS_PIL = False


def _github_repo(url):
    m = re.match(r"^https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", url or "")
    if not m or m.group(1).lower() in ("topics", "trending", "search", "explore", "settings", "sponsors", "features"):
        return ""
    return f"{m.group(1)}/{m.group(2).removesuffix('.git')}"


def find_image_url(session, page_url):
    slug = _github_repo(page_url)
    if slug:
        return f"https://opengraph.githubassets.com/1/{slug}"
    try:
        r = session.get(page_url, timeout=10, headers={"User-Agent": UA, "Accept": "text/html,*/*"})
        if r.status_code != 200:
            return ""
        head = r.text[:250000]
    except Exception:
        return ""
    pats = (
        r'<meta[^>]+(?:property|name)=["\'](?:og:image|og:image:secure_url|twitter:image)["\'][^>]+content=["\']([^"\']+)',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:image|og:image:secure_url|twitter:image)["\']',
    )
    for pat in pats:
        m = re.search(pat, head, re.I)
        if m:
            u = html.unescape(m.group(1)).strip()
            if u.startswith("//"):
                u = "https:" + u
            return urllib.parse.urljoin(r.url, u)
    return ""


def _process_one(args):
    idx, url, media_dir, force, existing = args
    if existing and not force:
        return idx, existing, "skip"
    key = hashlib.md5(url.encode()).hexdigest()[:10]
    session = requests.Session()
    img_url = find_image_url(session, url)
    if not img_url:
        return idx, "", "no-image"
    try:
        r = session.get(img_url, timeout=12, headers={"User-Agent": UA, "Accept": "image/*,*/*"})
        if r.status_code != 200 or len(r.content) < 800 or len(r.content) > MAX_DOWNLOAD:
            return idx, "", f"bad-image:{r.status_code}"
        raw = r.content
    except Exception as e:
        return idx, "", f"error:{type(e).__name__}"
    if HAS_PIL:
        try:
            im = Image.open(io.BytesIO(raw)).convert("RGB")
            im.thumbnail((720, 420))
            # 居中裁切到 720×420 以内的统一比例（12:7）
            dst = os.path.join(media_dir, key + ".webp")
            im.save(dst, "WEBP", quality=80, method=6)
            return idx, f"media/{key}.webp", f"ok:{os.path.getsize(dst) // 1024}KB"
        except Exception as e:
            return idx, "", f"pil-error:{type(e).__name__}"
    # 没有 PIL：小图原样保存
    if len(raw) > MAX_INLINE_RAW:
        return idx, "", "too-big-no-pil"
    ext = ".png" if raw[:4] == b"\x89PNG" else ".jpg" if raw[:2] == b"\xff\xd8" else ""
    if not ext:
        return idx, "", "unknown-format"
    dst = os.path.join(media_dir, key + ext)
    open(dst, "wb").write(raw)
    return idx, f"media/{key}{ext}", f"ok-raw:{len(raw) // 1024}KB"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--picks", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--max", type=int, default=16)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    picks_path = os.path.abspath(args.picks)
    base = os.path.dirname(picks_path)
    out_dir = os.path.abspath(args.out)
    media_dir = os.path.join(out_dir, "media")
    os.makedirs(media_dir, exist_ok=True)
    p = json.load(open(picks_path, encoding="utf-8"))

    targets = []   # (ref, url)
    lead = p.get("lead") or {}
    if lead.get("url"):
        targets.append(("lead", lead, lead["url"]))
    for sec in p.get("sections") or []:
        for it in sec.get("items") or []:
            if it.get("url"):
                targets.append(("item", it, it["url"]))
    targets = targets[:args.max]

    jobs = []
    for ref, it, url in targets:
        existing = it.get("image") or ""
        if existing and not os.path.exists(os.path.join(base, existing)):
            existing = ""
        jobs.append((len(jobs), url, media_dir, args.force, existing))
    by_idx = {}
    with cf.ThreadPoolExecutor(max_workers=args.workers) as ex:
        for idx, rel, status in ex.map(_process_one, jobs):
            by_idx[idx] = (rel, status)

    ok = 0
    for idx, (ref, it, url) in enumerate(targets):
        rel, status = by_idx.get(idx, ("", "?"))
        if rel:
            it["image"] = rel
            ok += 1
        print(f"  {'✓' if rel else '·'} {status:<14} {url[:70]}", file=sys.stderr)
    json.dump(p, open(picks_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"封面图 {ok}/{len(targets)} 条 → {media_dir}" + ("" if HAS_PIL else "（未安装 Pillow，仅保存 350KB 以内原图）"))
    return 0


if __name__ == "__main__":
    sys.exit(main())