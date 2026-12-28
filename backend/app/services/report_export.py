"""Report export to HTML, PDF and Markdown (G41-G44, docs/contract/phase6.md)."""

from __future__ import annotations

import logging
import re
import threading
from datetime import UTC, datetime
from html import escape
from typing import Any

from ..core.errors import AppError
from ..schemas.report import ReportItemOut, ReportOut
from .svg_charts import render_chart

logger = logging.getLogger("app.services.report_export")

MAX_TABLE_ROWS = 50
PDF_TIMEOUT_MS = 30_000

_CSS = """
@page { size: A4; margin: 18mm 16mm 20mm; }
* { box-sizing: border-box; }
body { font: 10.5pt/1.45 system-ui, "Segoe UI", Arial, sans-serif; color: #191919; margin: 0; }
h1 { font-size: 20pt; line-height: 1.2; margin: 0 0 4pt; overflow-wrap: anywhere; }
h2 { font-size: 13pt; line-height: 1.3; margin: 0 0 4pt; overflow-wrap: anywhere; }
section { margin-top: 20pt; padding-top: 12pt; border-top: 1px solid #c2c2c2; }
h2, .lead { break-after: avoid; }
p { margin: 0 0 6pt; overflow-wrap: anywhere; }
svg { display: block; width: 100%; height: auto; margin: 6pt 0; break-inside: avoid; }
.small { color: #666666; font-size: 9pt; }
.note { border-left: 3px solid #257de0; padding-left: 8pt; white-space: pre-wrap; }
table { border-collapse: collapse; width: 100%; font-size: 8.5pt; margin: 6pt 0; }
thead { display: table-header-group; }
tr { break-inside: avoid; }
th, td { border-bottom: 1px solid #e7e7e7; padding: 3pt 6pt; text-align: left;
  vertical-align: top; overflow-wrap: anywhere; }
td.n, th.n { text-align: right; font-variant-numeric: tabular-nums; }
pre { background: #f5f5f5; padding: 6pt; font-size: 8pt; white-space: pre-wrap;
  overflow-wrap: anywhere; }
"""


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6f}".rstrip("0").rstrip(".")
    return str(value)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _row_notes(item: ReportItemOut) -> list[str]:
    notes = []
    if item.kind != "chart" and len(item.rows) > MAX_TABLE_ROWS:
        notes.append(f"The table shows the first {MAX_TABLE_ROWS} of {len(item.rows):,} rows.")
    if item.truncated:
        notes.append(f"The query matched more rows than the limit of {item.row_count:,}.")
    return notes


# --------------------------------------------------------------------------- HTML and PDF


def _item_html(item: ReportItemOut) -> str:
    names = [c.name for c in item.columns]
    parts = [f"<section><h2>{escape(item.title)}</h2>"]
    if item.text:
        parts.append(f'<p class="lead">{escape(item.text)}</p>')
    if item.note:
        parts.append(f'<p class="note">{escape(item.note)}</p>')
    parts.append(render_chart(item.chart_spec, names, item.rows) or "")
    if item.kind != "chart":
        numeric = [
            any(_is_number(r[i]) for r in item.rows)
            and all(r[i] is None or _is_number(r[i]) for r in item.rows)
            for i in range(len(names))
        ]
        css = [' class="n"' if n else "" for n in numeric]
        head = "".join(f"<th{c}>{escape(n)}</th>" for n, c in zip(names, css, strict=True))
        body = "".join(
            "<tr>"
            + "".join(f"<td{c}>{escape(_cell(v))}</td>" for v, c in zip(row, css, strict=True))
            + "</tr>"
            for row in item.rows[:MAX_TABLE_ROWS]
        )
        parts.append(f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>")
        if not item.rows:
            parts.append("<p>The query matched no rows.</p>")
    for line in [*_row_notes(item), *item.caveats]:
        parts.append(f'<p class="small">{escape(line)}</p>')
    if item.sql:
        parts.append(f"<pre>{escape(item.sql)}</pre>")
    parts.append(f'<p class="small">{escape(item.source)}.</p></section>')
    return "".join(parts)


def _made_on() -> str:
    return f"Made with Auto-BI Copilot on {datetime.now(UTC).date().isoformat()}."


def to_html(report: ReportOut) -> str:
    items = "".join(_item_html(i) for i in report.items)
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'\">"
        f"<title>{escape(report.title)}</title><style>{_CSS}</style></head><body>"
        f'<h1>{escape(report.title)}</h1><p class="small">{_made_on()} Detected personal data is '
        f"masked.</p>{items}</body></html>"
    )


_render_lock = threading.Lock()  # one browser at a time


def html_to_pdf(html: str) -> bytes:
    """Render in headless Chromium with JavaScript off and every request blocked (G44).

    Blocking: call from a worker thread, never from the event loop.
    """
    try:
        from playwright.sync_api import sync_playwright

        with _render_lock, sync_playwright() as p:
            browser = p.chromium.launch(headless=True, timeout=PDF_TIMEOUT_MS)
            try:
                context = browser.new_context(java_script_enabled=False, offline=True)
                context.route("**/*", lambda route: route.abort())
                page = context.new_page()
                page.set_default_timeout(PDF_TIMEOUT_MS)
                page.set_content(html, wait_until="load")
                return page.pdf(
                    prefer_css_page_size=True,
                    print_background=True,
                    display_header_footer=True,
                    header_template="<span></span>",
                    footer_template=(
                        '<div style="font-size:8px;color:#666;width:100%;text-align:center">'
                        '<span class="pageNumber"></span> / <span class="totalPages"></span></div>'
                    ),
                    tagged=True,
                )
            finally:
                browser.close()
    except Exception as exc:
        # The message can hold paths: log the type only.
        logger.error("pdf rendering failed (%s)", type(exc).__name__)
        raise AppError(
            "pdf_unavailable",
            "The PDF could not be made. Run 'python -m playwright install chromium' in the "
            "backend environment, then try again.",
            status_code=503,
        ) from None


# --------------------------------------------------------------------------- Markdown

_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|~$^=:@])")


def md_escape(value: Any) -> str:
    """One line of literal text: no markup, HTML, links or table breaks."""
    text = " ".join(_cell(value).split())
    text = _MD_SPECIAL.sub(r"\\\1", text)
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _md_code(sql: str) -> str:
    longest = max((len(run) for run in re.findall(r"`+", sql)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}sql\n{sql}\n{fence}"


def _item_md(item: ReportItemOut) -> str:
    names = [c.name for c in item.columns]
    blocks = [f"## {md_escape(item.title)}"]
    if item.text:
        blocks.append(md_escape(item.text))
    if item.note:
        lines = [md_escape(line) for line in item.note.splitlines() if line.strip()]
        blocks.append("> " + "  \n> ".join(lines))
    if item.chart_spec and item.chart_spec["type"] != "table":
        spec = item.chart_spec
        what = f"{spec['y']} by {spec['x']}" if "y" in spec else spec["x"]
        blocks.append(f"Chart in the PDF version: {spec['type']}, {md_escape(what)}")
    head = "| " + " | ".join(md_escape(n) or " " for n in names) + " |"
    rule = "|" + " --- |" * len(names)
    rows = ["| " + " | ".join(md_escape(v) for v in r) + " |" for r in item.rows[:MAX_TABLE_ROWS]]
    blocks.append("\n".join([head, rule, *rows]))
    if len(item.rows) > MAX_TABLE_ROWS:
        blocks.append(f"The table shows the first {MAX_TABLE_ROWS} of {len(item.rows):,} rows.")
    if item.truncated:
        blocks.append(f"The query matched more rows than the limit of {item.row_count:,}.")
    if item.caveats:
        blocks.append("\n".join(f"- {md_escape(c)}" for c in item.caveats))
    if item.sql:
        blocks.append(_md_code(item.sql))
    blocks.append(md_escape(item.source) + ".")
    return "\n\n".join(blocks)


def to_markdown(report: ReportOut) -> str:
    head = f"# {md_escape(report.title)}\n\n{_made_on()} Detected personal data is masked."
    return "\n\n".join([head, *(_item_md(i) for i in report.items)]) + "\n"
