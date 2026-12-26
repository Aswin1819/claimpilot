"""Build docs/guide/claimpilot-guide.pdf from guide.md.

Steps:
  1. Render diagrams/*.mmd to SVG with mermaid-cli (skipped with --no-diagrams).
  2. Convert guide.md to HTML (python-markdown) with print CSS.
  3. Print the HTML to PDF with headless Chrome. Page numbers come from
     CSS @page margin boxes.
  4. Find the page each heading landed on (pypdf), write those numbers
     into the table of contents, and print again.
  5. Render every page to PNG in preview/ (pypdfium2) for a visual check.

Run with the backend venv (it has markdown, pypdf and pypdfium2):
    ..\\..\\backend\\.venv\\Scripts\\python build.py

Chrome: set CHROME to its path if it is not in the default place.
mermaid-cli: `npm install` in this folder first (PUPPETEER_SKIP_DOWNLOAD=1).
"""

from __future__ import annotations

import argparse
import html
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import markdown
import pypdfium2 as pdfium
from pypdf import PdfReader

HERE = Path(__file__).resolve().parent
SRC = HERE / "guide.md"
HTML_OUT = HERE / "guide.html"
PDF_OUT = HERE / "claimpilot-guide.pdf"
PREVIEW = HERE / "preview"
DIAGRAMS = HERE / "diagrams"

CHROME_CANDIDATES = [
    os.environ.get("CHROME", ""),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
]

CSS = r"""
@page {
  size: A4;
  margin: 20mm 18mm 20mm 18mm;
  @bottom-center { content: counter(page) " / " counter(pages); font: 9pt "Segoe UI", Arial, sans-serif; color: #777; }
  @top-right { content: "ClaimPilot guide"; font: 8.5pt "Segoe UI", Arial, sans-serif; color: #999; }
}
@page :first { @bottom-center { content: none; } @top-right { content: none; } }

html { font-family: "Segoe UI", "Helvetica Neue", Arial, sans-serif; font-size: 10.5pt; line-height: 1.5; color: #1d232b; }
body { margin: 0; }

.cover { height: 245mm; display: flex; flex-direction: column; justify-content: center; page-break-after: always; }
.cover h1.title { font-size: 40pt; margin: 0 0 6mm; color: #0f4c5c; border: none; page-break-before: avoid; }
.cover .subtitle { font-size: 16pt; color: #3a4a57; margin-bottom: 14mm; }
.cover .date { font-size: 11pt; color: #777; margin-top: 10mm; }

.disclaimer { border: 1.5px solid #b44; background: #fdf1f1; padding: 3mm 4mm; border-radius: 2mm; font-size: 10pt; }

nav.toc { page-break-after: always; }
nav.toc h1 { page-break-before: avoid; }
nav.toc ol { list-style: none; padding: 0; margin: 0; }
nav.toc li { display: flex; align-items: baseline; margin: 1.2mm 0; }
nav.toc li.l1 { font-weight: 600; margin-top: 3mm; }
nav.toc li.l2 { padding-left: 7mm; font-size: 9.8pt; }
nav.toc li a { color: inherit; text-decoration: none; }
nav.toc li .dots { flex: 1; border-bottom: 1px dotted #aaa; margin: 0 2mm; transform: translateY(-1mm); }
nav.toc li .pg { min-width: 6mm; text-align: right; }

h1 { font-size: 20pt; color: #0f4c5c; page-break-before: always; margin: 0 0 4mm; padding-bottom: 2mm; border-bottom: 2px solid #0f4c5c; }
h2 { font-size: 13.5pt; color: #183d4a; margin: 7mm 0 2mm; page-break-after: avoid; }
h3 { font-size: 11.5pt; margin: 5mm 0 2mm; page-break-after: avoid; }
p { margin: 0 0 2.6mm; }
ul, ol { margin: 0 0 3mm; padding-left: 6mm; }
li { margin: 0.6mm 0; }
code { font-family: Consolas, "Courier New", monospace; font-size: 9.2pt; background: #f1f3f5; padding: 0 1mm; border-radius: 1mm; }
pre { background: #f4f6f8; border: 1px solid #dde2e6; border-radius: 1.5mm; padding: 2.5mm 3.5mm; font-size: 8.8pt; line-height: 1.4; white-space: pre-wrap; page-break-inside: avoid; }
pre code { background: none; padding: 0; }

table { border-collapse: collapse; width: 100%; margin: 2mm 0 4mm; font-size: 9.3pt; page-break-inside: avoid; }
th, td { border: 1px solid #cfd6dc; padding: 1.4mm 2.2mm; vertical-align: top; text-align: left; }
th { background: #e8eef2; }
tr { page-break-inside: avoid; }

figure { margin: 4mm 0 5mm; text-align: center; page-break-inside: avoid; }
figure img { max-width: 100%; max-height: 205mm; }
figure img.w85 { max-width: 85%; }
figure img.half { max-width: 72%; max-height: 190mm; }
figure img.flow { max-width: 78%; max-height: 105mm; }
figcaption { font-size: 9pt; color: #555; margin-top: 2mm; font-style: italic; }
"""


def find_chrome() -> str:
    for c in CHROME_CANDIDATES:
        if c and Path(c).exists():
            return c
    for name in ("google-chrome", "chromium", "chrome", "msedge"):
        if shutil.which(name):
            return shutil.which(name)  # type: ignore[return-value]
    sys.exit("Chrome not found. Set CHROME to its path.")


def render_diagrams() -> None:
    # MMDC can point at a mermaid-cli installed elsewhere (e.g. on another drive).
    mmdc = (
        Path(os.environ["MMDC"])
        if os.environ.get("MMDC")
        else HERE / "node_modules" / ".bin" / ("mmdc.cmd" if os.name == "nt" else "mmdc")
    )
    if not mmdc.exists():
        sys.exit("mermaid-cli missing: run `npm install` in docs/guide (set PUPPETEER_SKIP_DOWNLOAD=1).")
    for mmd in sorted(DIAGRAMS.glob("*.mmd")):
        svg = mmd.with_suffix(".svg")
        print(f"  diagram {mmd.name}")
        subprocess.run(
            [str(mmdc), "-p", "puppeteer-config.json", "-i", str(mmd), "-o", str(svg), "-b", "white", "-q"],
            cwd=HERE,
            check=True,
            shell=(os.name == "nt"),
        )


def split_front_matter(text: str) -> tuple[dict, str]:
    meta: dict[str, str] = {}
    if text.startswith("---"):
        _, fm, body = text.split("---", 2)
        for line in fm.strip().splitlines():
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip()
        return meta, body
    return meta, text


def slug(text: str, used: set[str]) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "s"
    base, n = s, 2
    while s in used:
        s, n = f"{base}-{n}", n + 1
    used.add(s)
    return s


def strip_tags(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def build_html(pages: dict[str, int] | None) -> tuple[str, list[tuple[int, str, str]]]:
    meta, body = split_front_matter(SRC.read_text(encoding="utf-8"))
    body_html = markdown.markdown(body, extensions=["tables", "fenced_code", "md_in_html", "sane_lists"])

    headings: list[tuple[int, str, str]] = []
    used: set[str] = set()

    def add_id(m: re.Match) -> str:
        level, inner = int(m.group(1)), m.group(2)
        text = strip_tags(inner)
        hid = slug(text, used)
        if level <= 2:
            headings.append((level, text, hid))
        return f'<h{level} id="{hid}">{inner}</h{level}>'

    body_html = re.sub(r"<h([1-3])>(.*?)</h\1>", add_id, body_html, flags=re.S)

    items = []
    for level, text, hid in headings:
        pg = str(pages.get(hid, "")) if pages else "00"
        items.append(
            f'<li class="l{level}"><a href="#{hid}">{html.escape(text)}</a>'
            f'<span class="dots"></span><span class="pg">{pg}</span></li>'
        )
    toc = '<nav class="toc"><h1 id="contents">Contents</h1><ol>' + "".join(items) + "</ol></nav>"
    body_html = body_html.replace("<p>[[TOC]]</p>", toc)

    cover = (
        '<section class="cover">'
        f'<h1 class="title">{html.escape(meta.get("title", "Guide"))}</h1>'
        f'<div class="subtitle">{html.escape(meta.get("subtitle", ""))}</div>'
    )
    # The disclaimer block sits on the cover page.
    m = re.search(r'<div class="disclaimer">.*?</div>', body_html, flags=re.S)
    if m:
        cover += m.group(0)
        body_html = body_html.replace(m.group(0), "", 1)
    cover += f'<div class="date">{html.escape(meta.get("date", ""))}</div></section>'

    doc = (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>{html.escape(meta.get('title', 'Guide'))} guide</title>"
        f"<style>{CSS}</style></head><body>{cover}{body_html}</body></html>"
    )
    return doc, headings


def print_pdf(chrome: str) -> None:
    url = HTML_OUT.as_uri()
    tmp_profile = HERE / ".chrome-profile"
    cmd = [
        chrome,
        "--headless=new",
        "--disable-gpu",
        "--no-sandbox",
        f"--user-data-dir={tmp_profile}",
        "--no-pdf-header-footer",
        "--print-to-pdf-no-header",
        "--virtual-time-budget=8000",
        f"--print-to-pdf={PDF_OUT}",
        url,
    ]
    if PDF_OUT.exists():
        PDF_OUT.unlink()
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)
    shutil.rmtree(tmp_profile, ignore_errors=True)
    if not PDF_OUT.exists():
        sys.exit("Chrome did not write the PDF.")


def norm(s: str) -> str:
    # Compare letters and digits only: PDF text extraction adds spaces
    # around inline code and at line breaks.
    return re.sub(r"[^a-z0-9]+", "", s.lower())


def heading_pages(headings: list[tuple[int, str, str]]) -> dict[str, int]:
    reader = PdfReader(str(PDF_OUT))
    texts = [norm(p.extract_text() or "") for p in reader.pages]
    # Skip the cover and the contents pages: start after the last page
    # that contains "contents".
    start = max(i for i, t in enumerate(texts) if t.startswith("contents") or "contents" in t[:40]) + 1
    found: dict[str, int] = {}
    cursor = start
    for _, text, hid in headings:
        key = norm(text)
        for i in range(cursor, len(texts)):
            if key in texts[i]:
                found[hid] = i + 1
                cursor = i
                break
        else:
            print(f"  WARNING: heading not found in PDF text: {text!r}")
    return found


def render_previews(scale: float = 1.3) -> int:
    shutil.rmtree(PREVIEW, ignore_errors=True)
    PREVIEW.mkdir()
    pdf = pdfium.PdfDocument(str(PDF_OUT))
    for i in range(len(pdf)):
        pdf[i].render(scale=scale).to_pil().save(PREVIEW / f"page-{i + 1:02d}.png")
    return len(pdf)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-diagrams", action="store_true", help="use the SVGs already in diagrams/")
    ap.add_argument("--no-preview", action="store_true")
    args = ap.parse_args()

    chrome = find_chrome()
    if not args.no_diagrams:
        print("1. rendering diagrams")
        render_diagrams()

    print("2-3. first pass (placeholder page numbers)")
    doc, headings = build_html(None)
    HTML_OUT.write_text(doc, encoding="utf-8")
    print_pdf(chrome)

    print("4. second pass (real page numbers in contents)")
    pages = heading_pages(headings)
    doc, _ = build_html(pages)
    HTML_OUT.write_text(doc, encoding="utf-8")
    print_pdf(chrome)
    # Check the numbers did not move between passes.
    again = heading_pages(headings)
    moved = {k for k in pages if again.get(k) != pages[k]}
    if moved:
        print(f"  page numbers moved for {sorted(moved)}; third pass")
        doc, _ = build_html(again)
        HTML_OUT.write_text(doc, encoding="utf-8")
        print_pdf(chrome)

    n = len(PdfReader(str(PDF_OUT)).pages)
    if not args.no_preview:
        print("5. rendering page previews")
        render_previews()
    print(f"done: {PDF_OUT} ({n} pages)")


if __name__ == "__main__":
    main()
