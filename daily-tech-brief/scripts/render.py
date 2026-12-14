#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 picks.json（由模型撰写的成品文字）渲染成 Markdown / HTML。

picks.json 结构见 references/picks-schema.json。
用法：python3 render.py --picks .brief/2026-12-14/picks.json --out .brief/2026-12-14
"""
import argparse
import datetime as dt
import html as H
import json
import os
import re


def md_escape(t):
    return (t or "").replace("[", "\\[").replace("]", "\\]")


def render_md(p):
    L = []
    date = p.get("date") or dt.date.today().isoformat()
    title = p.get("issue_title") or "科技日报"
    L.append(f"# {title}（{date}）\n")
    if p.get("intro"):
        L.append(p["intro"] + "\n")

    lead = p.get("lead") or {}
    if lead.get("title"):
        L.append(f"## {lead['title']}\n")
        for para in lead.get("paragraphs", []):
            L.append(para + "\n")
        if lead.get("url"):
            L.append(f"[原文链接]({lead['url']})（{lead.get('source') or ''}）\n".replace("（）", ""))

    for sec in p.get("sections", []):
        if not sec.get("items"):
            continue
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
                L.append(f"—— [{src}]({q['url']})\n".replace("[]", ""))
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
:root{{--fg:#1a1a1a;--bg:#fdfdfc;--muted:#777;--line:#e6e6e3;--accent:#c0392b}}
@media (prefers-color-scheme:dark){{:root{{--fg:#e8e8e6;--bg:#16171a;--muted:#999;--line:#2c2e33}}}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--fg);
font:17px/1.75 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;
padding:56px 20px 96px}}
main{{max-width:720px;margin:0 auto}}
h1{{font-size:29px;line-height:1.35;margin:0 0 8px;letter-spacing:-.3px}}
h2{{font-size:19px;margin:44px 0 14px;padding-bottom:8px;border-bottom:1px solid var(--line);font-weight:600}}
.meta{{color:var(--muted);font-size:14px;margin-bottom:34px}}
p{{margin:0 0 16px}}
a{{color:var(--accent);text-decoration:none;border-bottom:1px solid rgba(192,57,43,.28)}}
a:hover{{border-bottom-color:var(--accent)}}
.item{{margin:0 0 26px}}
.item .t{{font-weight:600}}
.item .tag{{color:var(--muted);font-size:13px;font-weight:400;margin-left:6px}}
blockquote{{margin:22px 0;padding:0 0 0 18px;border-left:3px solid var(--line);color:#444}}
@media (prefers-color-scheme:dark){{blockquote{{color:#bbb}}}}
blockquote .src{{display:block;color:var(--muted);font-size:14px;margin-top:6px}}
.foot{{margin-top:56px;padding-top:18px;border-top:1px solid var(--line);color:var(--muted);font-size:14px}}
</style></head><body><main>
<h1>{h1}</h1>
<div class="meta">{meta}</div>
{body}
</main></body></html>"""


def render_html(p):
    date = p.get("date") or dt.date.today().isoformat()
    title = p.get("issue_title") or "科技日报"
    body = []
    if p.get("intro"):
        body.append(f"<p>{H.escape(p['intro'])}</p>")
    lead = p.get("lead") or {}
    if lead.get("title"):
        body.append(f"<h2>{H.escape(lead['title'])}</h2>")
        for para in lead.get("paragraphs", []):
            body.append(f"<p>{H.escape(para)}</p>")
        if lead.get("url"):
            body.append(f'<p><a href="{H.escape(lead["url"])}">原文链接</a></p>')
    for sec in p.get("sections", []):
        if not sec.get("items"):
            continue
        body.append(f"<h2>{H.escape(sec['name'])}</h2>")
        for it in sec["items"]:
            tag = f'<span class="tag">{H.escape(it["tag"])}</span>' if it.get("tag") else ""
            body.append(
                f'<div class="item"><p class="t"><a href="{H.escape(it["url"])}">{H.escape(it["title"])}</a>{tag}</p>'
                + (f'<p>{H.escape(it["text"])}</p>' if it.get("text") else "") + "</div>")
    if p.get("quotes"):
        body.append("<h2>一句话</h2>")
        for q in p["quotes"]:
            src = q.get("source") or ""
            src_html = f'<a href="{H.escape(q["url"])}">{H.escape(src)}</a>' if q.get("url") else H.escape(src)
            body.append(f'<blockquote>{H.escape(q.get("text",""))}<span class="src">—— {src_html}</span></blockquote>')
    if p.get("footer"):
        body.append(f'<div class="foot">{H.escape(p["footer"])}</div>')
    return HTML_TMPL.format(title=H.escape(title), h1=H.escape(f"{title}（{date}）"),
                            meta=H.escape(p.get("meta") or ""), body="\n".join(body))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--picks", required=True)
    ap.add_argument("--out", default=None, help="输出目录")
    args = ap.parse_args()
    p = json.load(open(args.picks, encoding="utf-8"))
    date = p.get("date") or dt.date.today().isoformat()
    out_dir = args.out or os.path.dirname(os.path.abspath(args.picks))
    os.makedirs(out_dir, exist_ok=True)
    md_path = os.path.join(out_dir, f"{date}-科技日报.md")
    html_path = os.path.join(out_dir, f"{date}-科技日报.html")
    open(md_path, "w", encoding="utf-8").write(render_md(p))
    open(html_path, "w", encoding="utf-8").write(render_html(p))
    print(md_path)
    print(html_path)


if __name__ == "__main__":
    main()
