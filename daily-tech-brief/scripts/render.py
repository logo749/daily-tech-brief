#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 picks.json（模型撰写的成品文字）渲染成 Markdown / HTML / JSON Feed，并更新归档索引。

picks.json 结构见 references/picks-schema.json。
用法：python3 render.py --picks .brief/2026-12-14/picks.json --out .brief/2026-12-14
      python3 render.py ... --no-index     # 不更新归档索引（回放旧稿时用）
"""
import argparse
import datetime as dt
import html as H
import json
import os
import re

ANCHOR_RE = re.compile(r"[^0-9a-zA-Z\u4e00-\u9fa5]+")


def md_escape(t):
    return (t or "").replace("[", "\\[").replace("]", "\\]")


def slug(name, used=None):
    s = ANCHOR_RE.sub("-", name or "").strip("-").lower() or "sec"
    if used is not None:
        base, i = s, 2
        while s in used:
            s = f"{base}-{i}"
            i += 1
        used.add(s)
    return s


def load_json(path, default):
    if os.path.exists(path):
        try:
            return json.load(open(path, encoding="utf-8"))
        except Exception:
            pass
    return default


def render_md(p, issue=None):
    L = []
    date = p.get("date") or dt.date.today().isoformat()
    title = p.get("issue_title") or "科技日报"
    L.append(f"# {title}（{date}）\n")
    meta_bits = [x for x in [f"第 {issue} 期" if issue else "", p.get("meta") or ""] if x]
    if meta_bits:
        L.append(f"*{' · '.join(meta_bits)}*\n")
    if p.get("intro"):
        L.append(p["intro"] + "\n")
    tldr = p.get("tldr") or []
    if tldr:
        L.append("**今日三句**\n")
        for line in tldr[:3]:
            L.append(f"- {line}")
        L.append("")

    # 目录：条目多的时候给个跳转，手机上省一次长滑
    secs = [s for s in (p.get("sections") or []) if s.get("items")]
    if sum(len(s["items"]) for s in secs) >= 8:
        used = set()
        L.append("**本期目录**\n")
        for s in secs:
            L.append(f"- [{s['name']}](#{slug(s['name'], used)})")
        if p.get("quotes"):
            L.append(f"- [一句话](#{slug('一句话', used)})")
        L.append("")

    lead = p.get("lead") or {}
    if lead.get("title"):
        L.append(f"## {lead['title']}\n")
        for para in lead.get("paragraphs", []):
            L.append(para + "\n")
        if lead.get("url"):
            src = lead.get("source") or "原文"
            L.append(f"[{src}]({lead['url']})\n")

    used = set()
    for sec in secs:
        L.append(f"## {sec['name']}\n")
        for i, it in enumerate(sec["items"], 1):
            head = f"{i}、[{md_escape(it['title'])}]({it['url']})"
            if it.get("tag"):
                head += f"（{it['tag']}）"
            L.append(head + "\n")
            if it.get("text"):
                L.append(it["text"] + "\n")

    quotes = p.get("quotes") or []
    if quotes:
        L.append("## 一句话\n")
        for q in quotes:
            L.append("> " + (q.get("text") or "").strip() + "\n")
            src = q.get("source") or ""
            if q.get("url"):
                L.append(f"—— [{src}]({q['url']})\n")
            elif src:
                L.append(f"—— {src}\n")

    if p.get("footer"):
        L.append("---\n")
        L.append(p["footer"] + "\n")
    return "\n".join(L)


HTML_TMPL = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>
:root{{--fg:#1a1a1a;--bg:#fdfdfc;--muted:#777;--line:#e6e6e3;--accent:#c0392b;--card:#f7f7f4}}
@media (prefers-color-scheme:dark){{:root{{--fg:#e8e8e6;--bg:#16171a;--muted:#999;--line:#2c2e33;--card:#1e2024}}}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--fg);
font:17px/1.75 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;
padding:56px 20px 96px}}
main{{max-width:720px;margin:0 auto}}
h1{{font-size:29px;line-height:1.35;margin:0 0 8px;letter-spacing:-.3px}}
h2{{font-size:19px;margin:44px 0 14px;padding-bottom:8px;border-bottom:1px solid var(--line);font-weight:600}}
.meta{{color:var(--muted);font-size:14px;margin-bottom:20px}}
.tldr{{background:var(--card);border-radius:10px;padding:14px 18px;margin:0 0 34px;font-size:15px}}
.tldr b{{display:block;font-size:13px;color:var(--muted);letter-spacing:.04em;margin-bottom:6px;font-weight:600}}
.tldr ul{{margin:0;padding-left:18px}}
.tldr li{{margin:2px 0}}
nav.toc{{font-size:14px;color:var(--muted);margin:0 0 30px}}
nav.toc a{{margin-right:14px;white-space:nowrap}}
p{{margin:0 0 16px}}
a{{color:var(--accent);text-decoration:none;border-bottom:1px solid rgba(192,57,43,.28)}}
a:hover{{border-bottom-color:var(--accent)}}
div.item{{margin:0 0 26px}}
div.item p{{margin:0}}
.t{{font-weight:600}}
.tag{{color:var(--muted);font-size:13px;font-weight:400;margin-left:6px}}
blockquote{{margin:22px 0;padding:0 0 0 18px;border-left:3px solid var(--line);color:#444}}
@media (prefers-color-scheme:dark){{blockquote{{color:#bbb}}}}
.src{{display:block;color:var(--muted);font-size:14px;margin-top:6px}}
.foot{{margin-top:56px;padding-top:18px;border-top:1px solid var(--line);color:var(--muted);font-size:14px}}
</style></head><body><main>
<h1>{h1}</h1>
<div class="meta">{meta}</div>
{tldr}
{toc}
{body}
</main></body></html>"""


def render_html(p, issue=None):
    title = p.get("issue_title") or "科技日报"
    meta_bits = [x for x in [f"第 {issue} 期" if issue else "", p.get("meta") or ""] if x]
    tldr_html, toc_html = "", ""
    if p.get("tldr"):
        lis = "".join(f"<li>{H.escape(x)}</li>" for x in p["tldr"][:3])
        tldr_html = f'<div class="tldr"><b>今日三句</b><ul>{lis}</ul></div>'

    secs = [s for s in (p.get("sections") or []) if s.get("items")]
    if sum(len(s["items"]) for s in secs) >= 8:
        used = set()
        links = "".join(f'<a href="#{slug(s["name"], used)}">{H.escape(s["name"])}</a>' for s in secs)
        if p.get("quotes"):
            links += f'<a href="#{slug("一句话", used)}">一句话</a>'
        toc_html = f'<nav class="toc">{links}</nav>'

    body = []
    if p.get("intro"):
        body.append(f"<p>{H.escape(p['intro'])}</p>")
    lead = p.get("lead") or {}
    if lead.get("title"):
        body.append(f"<h2>{H.escape(lead['title'])}</h2>")
        for para in lead.get("paragraphs", []):
            body.append(f"<p>{H.escape(para)}</p>")
        if lead.get("url"):
            body.append(f'<p><a href="{H.escape(lead["url"])}">{H.escape(lead.get("source") or "原文")}</a></p>')
    used = set()
    for sec in secs:
        body.append(f'<h2 id="{slug(sec["name"], used)}">{H.escape(sec["name"])}</h2>')
        for it in sec["items"]:
            tag = f'<span class="tag">{H.escape(it["tag"])}</span>' if it.get("tag") else ""
            body.append(
                f'<div class="item"><p class="t"><a href="{H.escape(it["url"])}">{H.escape(it["title"])}</a>{tag}</p>'
                + (f'<p>{H.escape(it["text"])}</p>' if it.get("text") else "") + "</div>")
    if p.get("quotes"):
        body.append(f'<h2 id="{slug("一句话", used)}">一句话</h2>')
        for q in p["quotes"]:
            src = q.get("source") or ""
            src_html = f'<a href="{H.escape(q["url"])}">{H.escape(src)}</a>' if q.get("url") else H.escape(src)
            body.append(f'<blockquote>{H.escape(q.get("text", ""))}<span class="src">—— {src_html}</span></blockquote>')
    if p.get("footer"):
        body.append(f'<div class="foot">{H.escape(p["footer"])}</div>')
    return HTML_TMPL.format(title=H.escape(title), h1=H.escape(f"{title}（{p.get('date') or ''}）"),
                            meta=H.escape(" · ".join(meta_bits)), tldr=tldr_html, toc=toc_html,
                            body="\n".join(body))


def render_feed(p, issue=None):
    """JSON Feed 1.1：给阅读器/RSS 代理用，一期刊一条，正文是 Markdown。"""
    date = p.get("date") or dt.date.today().isoformat()
    return {
        "version": "https://jsonfeed.org/version/1.1",
        "title": "科技日报",
        "home_page_url": p.get("home_page_url") or "",
        "items": [{
            "id": f"daily-tech-brief/{date}",
            "title": f"{p.get('issue_title') or '科技日报'}（{date}）",
            "content_text": render_md(p, issue),
            "date_published": f"{date}T09:00:00+08:00",
            "tags": [s.get("name") for s in (p.get("sections") or []) if s.get("name")],
        }],
    }


def update_index(index_path, entry):
    idx = load_json(index_path, {"issues": []})
    issues = [i for i in idx.get("issues", []) if i.get("date") != entry["date"]]
    issues.append(entry)
    issues.sort(key=lambda x: x.get("date") or "")
    for n, it in enumerate(issues, 1):
        it["issue"] = n
    idx["issues"] = issues
    json.dump(idx, open(index_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return idx


def render_index(idx, out_dir):
    rows = []
    for it in reversed(idx.get("issues", [])):
        rows.append(f'<li><a href="{H.escape(it.get("html") or "")}">{H.escape(it.get("title") or "")}</a>'
                    f'<span>第 {it.get("issue")} 期 · {it.get("date")}</span></li>')
    page = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>科技日报 归档</title>
<style>body{{max-width:720px;margin:0 auto;padding:56px 20px;background:#fdfdfc;color:#1a1a1a;
font:17px/1.7 -apple-system,"PingFang SC",sans-serif}}
@media(prefers-color-scheme:dark){{body{{background:#16171a;color:#e8e8e6}}a{{color:#e07a6f}}}}
h1{{font-size:24px}}ul{{list-style:none;padding:0}}li{{padding:12px 0;border-bottom:1px solid #e6e6e3}}
li a{{text-decoration:none;font-weight:600}}li span{{display:block;color:#888;font-size:13px}}
a{{color:#c0392b}}</style></head><body><h1>科技日报 · 归档</h1><ul>{''.join(rows)}</ul></body></html>"""
    path = os.path.join(out_dir, "index.html")
    open(path, "w", encoding="utf-8").write(page)
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--picks", required=True)
    ap.add_argument("--out", default=None)
    ap.add_argument("--index", default=None, help="期号与归档索引文件，默认 <out>/index.json")
    ap.add_argument("--no-index", action="store_true")
    args = ap.parse_args()

    p = json.load(open(args.picks, encoding="utf-8"))
    date = p.get("date") or dt.date.today().isoformat()
    out_dir = args.out or os.path.dirname(os.path.abspath(args.picks))
    os.makedirs(out_dir, exist_ok=True)
    index_path = args.index or os.path.join(out_dir, "index.json")

    issue = None
    if not args.no_index:
        idx = load_json(index_path, {"issues": []})
        issue = 1 + max([i.get("issue", 0) for i in idx.get("issues", [])] or [0])

    md_path = os.path.join(out_dir, f"{date}-科技日报.md")
    html_path = os.path.join(out_dir, f"{date}-科技日报.html")
    feed_path = os.path.join(out_dir, f"{date}-科技日报.json")
    open(md_path, "w", encoding="utf-8").write(render_md(p, issue))
    open(html_path, "w", encoding="utf-8").write(render_html(p, issue))
    json.dump(render_feed(p, issue), open(feed_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    if not args.no_index:
        idx = update_index(index_path, {
            "date": date, "issue": issue, "title": p.get("issue_title") or "科技日报",
            "md": md_path, "html": html_path, "json": feed_path,
        })
        render_index(idx, out_dir)
        print(f"第 {issue} 期，归档共 {len(idx['issues'])} 期 → {os.path.join(out_dir, 'index.html')}")
    print(md_path)
    print(html_path)
    print(feed_path)


if __name__ == "__main__":
    main()
