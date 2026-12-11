"""Build the submission PDF from docs/report-draft.md.

    python docs/build_report_pdf.py            # -> docs/VeriClaim-report.pdf

Markdown -> HTML with markdown-it (installed with the `app` extra), the mermaid diagram
rendered by mermaid.js, then printed to PDF by headless Microsoft Edge or Chrome. Edit the
Markdown (team table, text) and re-run: the PDF is always rebuilt from the same source.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from markdown_it import MarkdownIt

DOCS = Path(__file__).resolve().parent
SOURCE = DOCS / "report-draft.md"
HTML = DOCS / "_report.html"  # temporary, next to the Markdown so relative images resolve
PDF = DOCS / "VeriClaim-report.pdf"
BROWSERS = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "msedge",
    "google-chrome",
    "chromium",
)
STYLE = """
@page { size: A4; margin: 16mm 14mm; }
body { font-family: "Segoe UI", Arial, sans-serif; font-size: 10.5pt; line-height: 1.45;
       color: #1f2933; max-width: 100%; }
h1 { font-size: 20pt; border-bottom: 3px solid #b91c1c; padding-bottom: 6px; }
h2 { font-size: 14pt; color: #b91c1c; margin-top: 22px; page-break-after: avoid; }
h3 { font-size: 11.5pt; page-break-after: avoid; }
table { border-collapse: collapse; margin: 8px 0; font-size: 9pt; width: 100%;
        page-break-inside: avoid; }
th, td { border: 1px solid #cbd2d9; padding: 4px 6px; text-align: left; vertical-align: top; }
th { background: #f1f5f9; }
code { font-family: Consolas, monospace; font-size: 8.8pt; background: #f1f5f9;
       padding: 0 2px; }
pre { background: #f8fafc; border: 1px solid #e2e8f0; padding: 8px; font-size: 8.5pt;
      white-space: pre-wrap; page-break-inside: avoid; }
img { max-width: 100%; border: 1px solid #e2e8f0; margin: 4px 0 12px; page-break-inside: avoid; }
.mermaid { text-align: center; page-break-inside: avoid; }
.mermaid svg { max-height: 150mm; }
"""
MERMAID = (
    '<script src="https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.min.js"></script>'
    "<script>mermaid.initialize({startOnLoad: true, theme: 'neutral'});</script>"
)


def render_html(markdown: str) -> str:
    body = MarkdownIt("commonmark").enable("table").render(markdown)
    body = body.replace('<pre><code class="language-mermaid">', '<div class="mermaid">')
    body = _close_mermaid(body)
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        f"<title>VeriClaim report</title><style>{STYLE}</style></head>"
        f"<body>{body}{MERMAID}</body></html>"
    )


def _close_mermaid(body: str) -> str:
    """Each opened mermaid div ends at the next </code></pre>."""
    parts = body.split('<div class="mermaid">')
    out = [parts[0]]
    for part in parts[1:]:
        diagram, _, rest = part.partition("</code></pre>")
        out.append(f'<div class="mermaid">{diagram}</div>{rest}')
    return "".join(out)


def find_browser() -> str:
    for candidate in BROWSERS:
        found = shutil.which(candidate) or (candidate if Path(candidate).is_file() else None)
        if found:
            return found
    raise SystemExit("no Edge or Chrome found to print the PDF")


def main() -> int:
    HTML.write_text(render_html(SOURCE.read_text(encoding="utf-8")), encoding="utf-8")
    command = [
        find_browser(),
        "--headless=new",
        "--disable-gpu",
        "--no-pdf-header-footer",
        "--virtual-time-budget=20000",  # let mermaid.js render before printing
        f"--print-to-pdf={PDF}",
        HTML.as_uri(),
    ]
    try:
        subprocess.run(command, check=True, capture_output=True, timeout=180)
    finally:
        HTML.unlink(missing_ok=True)
    print(f"written {PDF} ({PDF.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
