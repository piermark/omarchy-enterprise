#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build Omarchy-Enterprise-User-Guide.pdf from docs/ (English) with WeasyPrint.

Usage: build.py OUTPUT.pdf     (normally run through tools/build-user-guide.sh)

The chapter list is docs/guide/chapters.txt. The output is byte-reproducible: the PDF dates are fixed.
"""
import html
import os
import re
import sys
from pathlib import Path, PurePosixPath

from markdown_it import MarkdownIt
from weasyprint import HTML

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "docs" / "guide"
REPO_URL = "https://github.com/piermark/omarchy-enterprise"
PDF_DATE = "2026-12-09T00:00:00+00:00"
# fontTools stamps embedded font subsets with the current time unless this is set (byte-identical rebuilds).
os.environ["SOURCE_DATE_EPOCH"] = "1796774400"


def version():
    match = re.search(r'^__version__ = "([^"]+)"', (ROOT / "oe" / "__init__.py").read_text(), re.M)
    return match.group(1)


def read_chapters():
    chapters = []
    for line in (GUIDE / "chapters.txt").read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        kind, _, rest = line.partition(" ")
        if kind == "chapter":
            parts = rest.split()
            chapters.append({"path": parts[0], "nobreak": "nobreak" in parts[1:], "figures": []})
        elif kind == "figure":
            path, _, caption = rest.partition("|")
            chapters[-1]["figures"].append((path.strip(), caption.strip()))
        else:
            raise SystemExit(f"chapters.txt: unknown directive: {line}")
    for number, chapter in enumerate(chapters, 1):
        chapter["slug"] = "ch%02d" % number
    return chapters


def link_rewriter(chapter, by_path):
    base = PurePosixPath(chapter["path"]).parent

    def rewrite(match):
        href = html.unescape(match.group(1))
        if re.match(r"[a-z][a-z0-9+.-]*:", href):
            return match.group(0)
        if href.startswith("#"):
            return f'href="#{chapter["slug"]}--{href[1:]}"'
        path, _, fragment = href.partition("#")
        parts = []
        for part in (base / path).parts:
            if part == "..":
                parts.pop()
            elif part != ".":
                parts.append(part)
        target = "/".join(parts)
        if target in by_path:
            slug = by_path[target]["slug"]
            return f'href="#{slug}--{fragment}"' if fragment else f'href="#{slug}"'
        return f'href="{REPO_URL}/blob/main/{target}"'

    return rewrite


def slugify(text):
    text = re.sub(r"[^\w\- ]", "", text.strip().lower())
    return text.replace(" ", "-")


def render_markdown(source, prefix):
    """CommonMark with tables; headings get ids prefixed with the chapter slug."""
    parser = MarkdownIt("commonmark").enable("table")
    tokens = parser.parse(source)
    seen = {}
    for index, token in enumerate(tokens):
        if token.type == "heading_open":
            text = "".join(child.content for child in tokens[index + 1].children if child.type in ("text", "code_inline"))
            slug = slugify(text)
            count = seen.get(slug, 0)
            seen[slug] = count + 1
            token.attrSet("id", prefix + slug + (f"-{count}" if count else ""))
    return parser.renderer.render(tokens, parser.options, {})


def render_chapter(chapter, by_path):
    source = (ROOT / chapter["path"]).read_text(encoding="utf-8")
    body = render_markdown(source, chapter["slug"] + "--")
    body = re.sub(r'href="([^"]*)"', link_rewriter(chapter, by_path), body)
    body = re.sub(r"<table>(?=\s*<thead>\s*<tr>\s*<th>(Status|Workflow)<)",
                  lambda m: f'<table class="{m.group(1).lower()}">', body)
    title = re.search(r"^# (.+)$", source, re.M).group(1)
    figures = "".join(
        f'<figure><img src="{path}" alt="{html.escape(caption)}"><figcaption>{html.escape(caption)}</figcaption></figure>'
        for path, caption in chapter["figures"])
    classes = "chapter nobreak" if chapter["nobreak"] else "chapter"
    return (f'<section class="{classes}" id="{chapter["slug"]}">'
            f"{body}{figures}</section>"), title


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    ver = version()
    chapters = read_chapters()
    by_path = {c["path"]: c for c in chapters}
    sections, toc = [], []
    for chapter in chapters:
        markup, title = render_chapter(chapter, by_path)
        sections.append(markup)
        toc.append(f'<li><a href="#{chapter["slug"]}">{html.escape(title)}</a></li>')
    cover = f"""
<section class="cover">
  <img class="logo" src="assets/logo.svg" alt="">
  <p class="kicker">{ver} / FOR OMARCHY LINUX</p>
  <p class="title">Omarchy<br>Enterprise</p>
  <p class="subtitle">User Guide</p>
  <p class="tagline">Bringing enterprise workstation capabilities to Omarchy Linux.</p>
  <p class="legal">Unofficial, independent project. Not affiliated with or endorsed by Omarchy.
  MIT License. Copyright (c) 2026 Marco Porro.</p>
</section>
<section class="contents"><h1 class="toc-title">Contents</h1><ol>{''.join(toc)}</ol></section>"""
    document = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Omarchy Enterprise User Guide</title>
<meta name="author" content="Marco Porro">
<meta name="description" content="Omarchy Enterprise {ver} user guide">
<meta name="keywords" content="Omarchy Enterprise, {ver}, Active Directory, Omarchy">
<meta name="generator" content="docs/guide/build.py">
<meta name="dcterms.created" content="{PDF_DATE}">
<meta name="dcterms.modified" content="{PDF_DATE}">
<style>@page cover {{ @bottom-left {{ content: "v{ver} / 01"; }} }}</style>
<link rel="stylesheet" href="docs/guide/guide.css">
</head><body>{cover}{''.join(sections)}</body></html>"""
    HTML(string=document, base_url=str(ROOT) + "/").write_pdf(sys.argv[1], uncompressed_pdf=False)


if __name__ == "__main__":
    main()
