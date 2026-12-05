#!/usr/bin/env python3
# ruff: noqa: E501  (the embedded CSS and JS are long lines)
"""Builds deck.html (one self-contained file: open it in a browser, arrows or space to move, P to print) from PLAN.md.

  python3 docs/fsd/build_deck.py            # writes docs/fsd/deck.html

Slides are separated by a line containing only ---. Supported: # / ## titles, paragraphs, - bullets (two spaces per level),
1. lists, | tables |, ``` code ```, **bold**, `code`. Standard library only.
"""
import html
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def inline(text: str) -> str:
  text = html.escape(text)
  text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
  text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
  return text


def render_table(rows: list[str]) -> str:
  cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
  head, body = cells[0], [r for r in cells[2:]] if len(cells) > 1 and set(cells[1][0]) <= set(":- ") else cells[1:]
  out = ["<table><thead><tr>" + "".join(f"<th>{inline(c)}</th>" for c in head) + "</tr></thead><tbody>"]
  for r in body:
    out.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>")
  out.append("</tbody></table>")
  return "".join(out)


def render_slide(block: str) -> str:
  lines = block.strip("\n").split("\n")
  out, i, title = [], 0, ""
  while i < len(lines):
    line = lines[i]
    if line.startswith("```"):
      code = []
      i += 1
      while i < len(lines) and not lines[i].startswith("```"):
        code.append(lines[i])
        i += 1
      out.append("<pre>" + html.escape("\n".join(code)) + "</pre>")
    elif line.startswith(("# ", "## ")):
      level = 1 if line.startswith("# ") else 2
      title = line.lstrip("# ").strip()
      out.append(f"<h{level}>{inline(title)}</h{level}>")
    elif line.lstrip().startswith("|"):
      rows = []
      while i < len(lines) and lines[i].lstrip().startswith("|"):
        rows.append(lines[i])
        i += 1
      out.append(render_table(rows))
      continue
    elif re.match(r"^\s*(- |\d+\. )", line):
      items = []
      while i < len(lines) and re.match(r"^\s*(- |\d+\. )", lines[i]):
        indent = (len(lines[i]) - len(lines[i].lstrip())) // 2
        ordered = bool(re.match(r"^\s*\d+\. ", lines[i]))
        items.append((indent, ordered, re.sub(r"^\s*(- |\d+\. )", "", lines[i])))
        i += 1
      out.append(render_list(items))
      continue
    elif line.strip():
      para = [line]
      while i + 1 < len(lines) and lines[i + 1].strip() and not re.match(r"^(\s*(- |\d+\. )|#|\||```)", lines[i + 1]):
        i += 1
        para.append(lines[i])
      out.append("<p>" + inline(" ".join(para)) + "</p>")
    i += 1
  return f'<section class="slide" data-title="{html.escape(title, quote=True)}">' + "".join(out) + "</section>"


def render_list(items) -> str:
  out, stack = [], []
  for indent, ordered, text in items:
    tag = "ol" if ordered else "ul"
    while len(stack) > indent + 1:
      out.append(f"</li></{stack.pop()}>")
    if len(stack) == indent + 1:
      out.append("</li>")
    while len(stack) < indent + 1:
      out.append(f"<{tag}>")
      stack.append(tag)
    out.append(f"<li>{inline(text)}")
  while stack:
    out.append(f"</li></{stack.pop()}>")
  return "".join(out)


CSS = """
:root{color-scheme:light dark;--bg:light-dark(#f4f1ea,#15171a);--fg:light-dark(#1b1b1b,#ececec);--mute:light-dark(#5d5a52,#a3a39c);
--rule:light-dark(#d7d1c4,#2c2f33);--panel:light-dark(#fff,#1d2024);--accent:light-dark(#b8431f,#ff8a5c);--code:light-dark(#efe9db,#23272c)}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:18px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
.deck{max-width:1100px;margin:0 auto;padding:0 20px}
.slide{display:none;min-height:100vh;padding:40px 0 70px}.slide.on{display:block}
h1{font-size:clamp(30px,5vw,52px);line-height:1.1;margin:0 0 20px;letter-spacing:-.02em}
h2{font-size:clamp(24px,3.4vw,36px);line-height:1.15;margin:0 0 20px;border-bottom:3px solid var(--accent);padding-bottom:8px;letter-spacing:-.01em}
p{margin:0 0 14px}ul,ol{padding-left:24px;margin:0 0 14px}li{margin:6px 0}li>ul,li>ol{margin:4px 0}
code{font:0.88em ui-monospace,Consolas,monospace;background:var(--code);padding:1px 5px;border-radius:4px;overflow-wrap:anywhere}
pre{background:var(--code);padding:14px 16px;border-radius:8px;overflow-x:auto;font:14px/1.4 ui-monospace,Consolas,monospace}
table{border-collapse:collapse;width:100%;margin:6px 0 16px;font-size:16px}th,td{border:1px solid var(--rule);padding:8px 10px;text-align:left;vertical-align:top}
th{background:var(--panel);color:var(--mute);font-weight:600}
.bar{position:fixed;left:0;right:0;bottom:0;display:flex;justify-content:space-between;align-items:center;gap:10px;padding:10px 20px;background:var(--panel);border-top:1px solid var(--rule);font-size:14px;color:var(--mute)}
.bar button{background:none;border:1px solid var(--rule);color:var(--fg);padding:6px 12px;border-radius:6px;font:inherit;cursor:pointer}
@media print{.bar{display:none}.slide{display:block!important;min-height:0;page-break-after:always;padding:20px 0}body{background:#fff;color:#000}}
@media(max-width:600px){body{font-size:16px}table{font-size:14px}th,td{padding:6px}}
"""

JS = """
const s=[...document.querySelectorAll('.slide')];let i=Math.max(0,Math.min(s.length-1,(+location.hash.slice(1)||1)-1));
const ct=document.getElementById('count'),tt=document.getElementById('ttl');
function show(n){i=Math.max(0,Math.min(s.length-1,n));s.forEach((e,k)=>e.classList.toggle('on',k===i));ct.textContent=(i+1)+' / '+s.length;tt.textContent=s[i].dataset.title;
history.replaceState(null,'','#'+(i+1));window.scrollTo(0,0)}
document.getElementById('prev').onclick=()=>show(i-1);document.getElementById('next').onclick=()=>show(i+1);
addEventListener('keydown',e=>{if(['ArrowRight','PageDown',' '].includes(e.key)){e.preventDefault();show(i+1)}
else if(['ArrowLeft','PageUp'].includes(e.key)){e.preventDefault();show(i-1)}else if(e.key==='Home')show(0);else if(e.key==='End')show(s.length-1);
else if(e.key==='p'||e.key==='P')print()});addEventListener('hashchange',()=>show((+location.hash.slice(1)||1)-1));show(i);
"""


def main() -> int:
  source = (HERE / "PLAN.md").read_text(encoding="utf-8")
  blocks = list(filter(str.strip, re.split(r"^---\s*$", source, flags=re.M)))
  slides = "\n".join(render_slide(b) for b in blocks)
  head = "<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
  bar = "<div class=bar><button id=prev>&larr; Prev</button><span id=ttl></span><span id=count></span><button id=next>Next &rarr;</button></div>"
  page = (head + "<title>C3XL route-driven driving plan</title><style>" + CSS + "</style></head><body><div class=deck>" + slides + "</div>"
          + bar + "<script>" + JS + "</script></body></html>")
  (HERE / "deck.html").write_text(page, encoding="utf-8")
  print(f"deck.html: {len(blocks)} slides, {len(page) // 1024} KB")
  return 0


if __name__ == "__main__":
  sys.exit(main())
