#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""信息源与关键词管理：查看 / 启停 / 增删 RSS、GitHub 仓库跟踪、自然语言 prompt 源。

所有改动都是原子的（写临时文件再 os.replace），格式固定 2 空格缩进、UTF-8 中文不转义，
方便直接 git diff。被 toggle 停用的源仍保留在配置里，方便随时 re-enable；
只有 remove 才会真正从配置中删除（或直接手改 references/sources.json 也可以）。

用法示例：
  python3 sources.py list
  python3 sources.py toggle --enable 36氪 --disable 少数派
  python3 sources.py add-feed --name "Hacker News Show" --url "https://hnrss.org/show" --weight 1.0
  python3 sources.py add-repo --repo umeiko/umeko-desktop --name "Umeko Desktop"
  python3 sources.py add-prompt --name "B 站 AI 实测" --prompt "检索最近 48 小时 B 站/知乎上本地 AI Agent 的热门实测"
  python3 sources.py set-keywords --boost "agent,MCP,Claude" --exclude "招聘,广告"
  python3 sources.py remove hn-ask-something
"""
import argparse
import hashlib
import json
import os
import re
import sys
import urllib.parse

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONFIG = os.path.join(SKILL_DIR, "references", "sources.json")

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")


def load_json(path, default):
    if os.path.exists(path):
        try:
            return json.load(open(path, encoding="utf-8"))
        except Exception:
            pass
    return default


def save_atomic(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def _slug(text, fallback=""):
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:40]
    return s or fallback


def _hash_id(prefix, text):
    return f"{prefix}-{hashlib.md5((text or '').encode()).hexdigest()[:6]}"


def _ensure_ids(cfg):
    """给每条 feed / repo / prompt 分配稳定 id；返回是否有改动。"""
    changed = False
    for f in cfg.get("feeds") or []:
        if not f.get("id"):
            f["id"] = _slug(f.get("name"), "") or _hash_id("feed", f.get("url", ""))
            changed = True
    for r in cfg.get("repos") or []:
        if not r.get("id"):
            r["id"] = _slug(r.get("repo", ""), "") or _hash_id("repo", r.get("repo", ""))
            changed = True
    for p in cfg.get("prompts") or []:
        if not p.get("id"):
            p["id"] = _slug(p.get("name"), "") or _hash_id("prompt", p.get("prompt", ""))
            changed = True
    return changed


def _match(entry, key):
    key = (key or "").strip()
    return key in (entry.get("id"), entry.get("name"), entry.get("repo"))


def _find(cfg, key):
    """按 id、name 或 repo 在所有源里找，返回 (section, index, entry) 或 None。"""
    for sec in ("feeds", "repos", "prompts"):
        for i, e in enumerate(cfg.get(sec) or []):
            if _match(e, key):
                return sec, i, e
    return None


def _validate_url(url):
    u = (url or "").strip()
    p = urllib.parse.urlparse(u)
    if p.scheme not in ("http", "https") or not p.netloc or any(c.isspace() for c in u):
        raise ValueError(f"无效 URL（只接受 http/https）：{url}")
    return u


def _validate_repo(repo):
    r = (repo or "").strip().strip("/")
    m = re.match(r"^https?://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", r)
    if m:
        r = m.group(1)
    if r.endswith(".git"):
        r = r[:-4]
    if not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", r) or ".." in r:
        raise ValueError(f"无效仓库（应为 owner/repo）：{repo}")
    return r


def _fmt_row(on, e):
    return f"  [{'x' if on else ' '}] {e.get('id', ''):<22} {e.get('name', ''):<22} {e.get('url', '')}"


def cmd_list(args):
    cfg = load_json(args.config, {})
    if _ensure_ids(cfg):
        save_atomic(args.config, cfg)
    feeds = cfg.get("feeds") or []
    repos = cfg.get("repos") or []
    prompts = cfg.get("prompts") or []
    if args.json:
        print(json.dumps({"feeds": feeds, "repos": repos, "prompts": prompts,
                          "keywords": cfg.get("keywords", {})}, ensure_ascii=False, indent=2))
        return 0
    print(f"配置：{args.config}")
    print(f"RSS {sum(1 for f in feeds if not f.get('disabled'))}/{len(feeds)} 启用 | "
          f"仓库跟踪 {sum(1 for r in repos if r.get('enabled', True))}/{len(repos)} | "
          f"Prompt 源 {sum(1 for p in prompts if p.get('enabled', True))}/{len(prompts)}")
    kw = cfg.get("keywords") or {}
    print(f"关键词 boost={kw.get('boost') or []} exclude={kw.get('exclude') or []}")
    print("\nRSS：")
    for f in feeds:
        print(_fmt_row(not f.get("disabled"), f) + f"  w={f.get('weight', 1.0)}")
    if repos:
        print("\nGitHub 仓库跟踪：")
        for r in repos:
            print(_fmt_row(r.get("enabled", True), r) + f"  w={r.get('weight', 1.3)}")
    if prompts:
        print("\n自然语言 Prompt 源：")
        for p in prompts:
            print(_fmt_row(p.get("enabled", True), p) + f"  → {(p.get('prompt') or '')[:60]}")
    return 0


def cmd_toggle(args):
    cfg = load_json(args.config, {})
    _ensure_ids(cfg)
    changed, unknown = [], []

    def _split(vals):
        out = []
        for v in vals or []:
            out += [x.strip() for x in re.split(r"[,，]", v) if x.strip()]
        return out
    for key in _split(args.enable):
        hit = _find(cfg, key)
        if not hit:
            unknown.append(key); continue
        sec, _, e = hit
        e.pop("disabled", None)
        if sec in ("repos", "prompts"):
            e["enabled"] = True
        changed.append(f"+{key}")
    for key in _split(args.disable):
        hit = _find(cfg, key)
        if not hit:
            unknown.append(key); continue
        sec, _, e = hit
        if sec == "feeds":
            e["disabled"] = True
        else:
            e["enabled"] = False
        changed.append(f"-{key}")
    save_atomic(args.config, cfg)
    print(json.dumps({"changed": changed, "unknown": unknown}, ensure_ascii=False))
    return 1 if unknown else 0


def cmd_add_feed(args):
    cfg = load_json(args.config, {})
    _ensure_ids(cfg)
    url = _validate_url(args.url)
    feeds = cfg.setdefault("feeds", [])
    if any(f.get("url") == url for f in feeds):
        print(f"已存在同 URL 的源：{url}", file=sys.stderr)
        return 1
    fid = args.id or _slug(args.name, "") or _hash_id("feed", url)
    if any(f.get("id") == fid for f in feeds):
        print(f"id 已被占用：{fid}", file=sys.stderr)
        return 1
    entry = {"id": fid, "name": args.name, "url": url,
             "weight": float(args.weight), "lang": args.lang}
    feeds.append(entry)
    save_atomic(args.config, cfg)
    print(json.dumps({"added": "feed", "entry": entry}, ensure_ascii=False))
    return 0


def cmd_add_repo(args):
    cfg = load_json(args.config, {})
    _ensure_ids(cfg)
    repo = _validate_repo(args.repo)
    repos = cfg.setdefault("repos", [])
    if any(r.get("repo") == repo for r in repos):
        print(f"已在跟踪该仓库：{repo}", file=sys.stderr)
        return 1
    entry = {"id": args.id or _slug(repo, "") or _hash_id("repo", repo),
             "name": args.name or repo.split("/")[-1], "repo": repo,
             "url": f"https://github.com/{repo}",
             "weight": float(args.weight), "enabled": True}
    repos.append(entry)
    save_atomic(args.config, cfg)
    print(json.dumps({"added": "repo", "entry": entry}, ensure_ascii=False))
    return 0


def cmd_add_prompt(args):
    cfg = load_json(args.config, {})
    _ensure_ids(cfg)
    text = (args.prompt or "").strip()
    if len(text) < 6:
        print("--prompt 至少 6 个字，写清要搜什么、这几天、关注哪些平台", file=sys.stderr)
        return 1
    prompts = cfg.setdefault("prompts", [])
    pid = args.id or _slug(args.name, "") or _hash_id("prompt", text)
    entry = {"id": pid, "name": args.name, "prompt": text,
             "category": args.category, "weight": float(args.weight), "enabled": True}
    for i, p in enumerate(prompts):
        if p.get("id") == pid:
            prompts[i] = entry
            save_atomic(args.config, cfg)
            print(json.dumps({"updated": "prompt", "entry": entry}, ensure_ascii=False))
            return 0
    prompts.append(entry)
    save_atomic(args.config, cfg)
    print(json.dumps({"added": "prompt", "entry": entry}, ensure_ascii=False))
    return 0


def cmd_remove(args):
    cfg = load_json(args.config, {})
    _ensure_ids(cfg)
    hit = _find(cfg, args.key)
    if not hit:
        print(f"找不到：{args.key}", file=sys.stderr)
        return 1
    sec, i, e = hit
    cfg[sec].pop(i)
    save_atomic(args.config, cfg)
    print(json.dumps({"removed": sec, "entry": e.get("id") or e.get("name")}, ensure_ascii=False))
    return 0


def cmd_set_keywords(args):
    cfg = load_json(args.config, {})
    kw = cfg.setdefault("keywords", {"boost": [], "exclude": []})
    kw.setdefault("boost", [])
    kw.setdefault("exclude", [])
    def _split(v):
        return [x.strip() for x in re.split(r"[,，]", v or "") if x.strip()]
    if args.boost is not None:
        kw["boost"] = _split(args.boost)
    if args.exclude is not None:
        kw["exclude"] = _split(args.exclude)
    save_atomic(args.config, cfg)
    print(json.dumps({"keywords": kw}, ensure_ascii=False))
    return 0


def main():
    ap = argparse.ArgumentParser(description="管理 daily-tech-brief 的信息源")
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list", help="列出全部源与关键词")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("toggle", help="启用/停用源（支持 id 或名称，逗号分隔）")
    p.add_argument("--enable", action="append")
    p.add_argument("--disable", action="append")
    p.set_defaults(func=cmd_toggle)

    p = sub.add_parser("add-feed", help="添加 RSS/Atom 源")
    p.add_argument("--name", required=True)
    p.add_argument("--url", required=True)
    p.add_argument("--id", default="")
    p.add_argument("--weight", type=float, default=1.0)
    p.add_argument("--lang", default="en", choices=["en", "zh"])
    p.set_defaults(func=cmd_add_feed)

    p = sub.add_parser("add-repo", help="跟踪一个 GitHub 仓库的正式版 release / 已合并 PR / commit")
    p.add_argument("--repo", required=True)
    p.add_argument("--name", default="")
    p.add_argument("--id", default="")
    p.add_argument("--weight", type=float, default=1.3)
    p.set_defaults(func=cmd_add_repo)

    p = sub.add_parser("add-prompt", help="添加一条自然语言信息源（由模型搜索后写入 prompt_results.json）")
    p.add_argument("--name", required=True)
    p.add_argument("--prompt", required=True)
    p.add_argument("--category", default="ai")
    p.add_argument("--id", default="")
    p.add_argument("--weight", type=float, default=1.25)
    p.set_defaults(func=cmd_add_prompt)

    p = sub.add_parser("remove", help="从配置中删除一个源（按 id 或名称）")
    p.add_argument("key")
    p.set_defaults(func=cmd_remove)

    p = sub.add_parser("set-keywords", help="设置加权词 / 屏蔽词（逗号分隔）")
    p.add_argument("--boost", default=None)
    p.add_argument("--exclude", default=None)
    p.set_defaults(func=cmd_set_keywords)

    args = ap.parse_args()
    try:
        return args.func(args)
    except ValueError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())