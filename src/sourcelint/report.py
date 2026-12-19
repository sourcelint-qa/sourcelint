"""Local report generation (Markdown, static HTML, JSON).

Reports feature a compact **Rule Summary Table** at the top (counts by
``Rule ID`` and ``Severity``) followed by findings formatted as::

    [Rule ID] | Severity | File -> Sheet -> Column/Range | Summary | Recommended Action

Raw cell values are redacted by default; they appear only when
``show_values=True`` (CLI: ``--show-values``). Nothing is uploaded anywhere:
reports are plain local files.
"""

from __future__ import annotations

import html
import json
import os
import shutil
import subprocess
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from . import __version__
from .models import Finding, Severity
from .rules import RULES
from .scanner import ScanResult

DISCLAIMER = (
    "Pre-submission QA tool only. Flags indicate statistical or structural anomalies "
    "requiring human review, NOT proof of misconduct or fabrication."
)

AUDIT_FOOTER = (
    "Need an independent second look? Labs that want a confidential, expert human review "
    "of flagged items - delivered as an offline report or via read-only VDI access - can "
    "reach out for a pre-submission audit (see the \"Pre-submission audit\" section of the "
    "SourceLint README)."
)

_SEVERITIES = (Severity.HIGH, Severity.WARN, Severity.INFO)


def _md(text: Any) -> str:
    """Escape text for use inside a Markdown table cell."""
    return str(text).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")


def _fmt_value(v: Any) -> str:
    if isinstance(v, float):
        return f"{v:.6g}"
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_fmt_value(x) for x in v) + "]"
    return str(v)


def _counts(result: ScanResult) -> Counter[Severity]:
    return Counter(f.severity for f in result.findings)


def _rule_summary_rows(result: ScanResult) -> list[tuple[str, str, int, int, int, int]]:
    """Aggregate findings by Rule ID and Severity."""
    by_rule: dict[str, Counter[Severity]] = defaultdict(Counter)
    for f in result.findings:
        by_rule[f.rule_id][f.severity] += 1
    rows: list[tuple[str, str, int, int, int, int]] = []
    for rule_id in sorted(by_rule):
        c = by_rule[rule_id]
        title = RULES[rule_id].title if rule_id in RULES else rule_id
        hi, wn, inf = c[Severity.HIGH], c[Severity.WARN], c[Severity.INFO]
        rows.append((rule_id, title, hi, wn, inf, hi + wn + inf))
    return rows


# --------------------------------------------------------------------------- #
# Markdown
# --------------------------------------------------------------------------- #
def render_markdown(
    result: ScanResult, show_values: bool = False, include_footer: bool = True
) -> str:
    """Render a standalone Markdown report."""
    counts = _counts(result)
    out: list[str] = [
        "# SourceLint Report",
        "",
        f"> **Disclaimer:** {DISCLAIMER}",
        "",
        f"- **Target:** `{result.target}`",
        f"- **Generated:** {result.started_at} (SourceLint {__version__}, "
        f"{result.duration_s:.2f} s, run fully offline)",
        f"- **Scanned:** {len(result.files)} file(s), {result.n_sheets} sheet(s), "
        f"{result.n_numeric_columns} numeric column(s) of {result.n_columns}",
        "- **Raw values:** "
        + (
            "shown (`--show-values`)"
            if show_values
            else "redacted (rerun with `--show-values` to include them)"
        ),
        "",
        "## Rule Summary",
        "",
        "| Severity | Findings |",
        "|---|---:|",
    ]
    out += [f"| **{s.label}** | {counts.get(s, 0)} |" for s in _SEVERITIES]
    out.append("")

    summary_rows = _rule_summary_rows(result)
    if summary_rows:
        out += [
            "| Rule ID | Rule | HIGH | WARN | INFO | Total |",
            "|---|---|---:|---:|---:|---:|",
        ]
        out += [
            f"| `{rid}` | {_md(title)} | {hi} | {wn} | {inf} | {tot} |"
            for rid, title, hi, wn, inf, tot in summary_rows
        ]
        out.append("")

    out += ["## Findings", ""]
    if not result.findings:
        out += [
            "No anomalies were flagged. This does not certify the data; it only means none "
            "of the implemented checks triggered.",
            "",
        ]
    else:
        out += [
            "| Rule ID | Severity | File -> Sheet -> Column/Range | Summary | Recommended Action |",
            "|---|---|---|---|---|",
        ]
        for f in result.findings:
            summary = _md(f.message)
            for rel in f.related:
                summary += f"<br>**Related:** {_md(rel.describe())}"
            if show_values and f.evidence:
                ev = ", ".join(f"{k}={_fmt_value(v)}" for k, v in f.evidence.items())
                summary += f"<br>**Values:** {_md(ev)}"
            out.append(
                f"| `[{f.rule_id}]` | **{f.severity.label}** | "
                f"{_md(f.location.describe())} | {summary} | {_md(f.recommendation)} |"
            )
        out.append("")

    if result.warnings:
        out += ["## Warnings", ""] + [f"- {_md(w)}" for w in result.warnings] + [""]

    cfg = result.config
    out += [
        "## Scan details",
        "",
        "<details><summary>Files and settings</summary>",
        "",
        *[f"- `{f}`" for f in result.files],
        "",
        f"- PRNG seeds: {', '.join(map(str, cfg.seeds))} "
        f"(stream length {cfg.prng_stream_length}, min run {cfg.prng_min_length}, "
        f"|r| >= {cfg.prng_corr_threshold})",
        f"- Duplicate run length: >= {cfg.min_dup_run} values (near: "
        f"{cfg.near_dup_sig_digits} sig figs); shift/scale run: >= {cfg.min_shift_run} "
        f"(|r| >= {cfg.shift_corr_threshold})",
        f"- Terminal-digit test: N >= {cfg.terminal_digit_min_n}; GRIM items per subject: "
        f"{cfg.grim_items}",
        "",
        "</details>",
        "",
        "**Severity guide:** HIGH = verify before submission; WARN = review recommended; "
        "INFO = informational context only. See `docs/rules.md` for rule definitions.",
        "",
    ]
    if include_footer:
        out += ["---", "", f"<sub>{AUDIT_FOOTER}</sub>", ""]
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# HTML
# --------------------------------------------------------------------------- #
_CSS = """
body{font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;margin:2rem auto;
max-width:1280px;color:#1f2328;padding:0 1rem;line-height:1.45}
.disclaimer{border-left:4px solid #9a6700;background:#fff8c5;padding:.75rem 1rem;margin:1rem 0}
table{border-collapse:collapse;width:100%;margin:.5rem 0 1.5rem;font-size:.9rem}
th,td{border:1px solid #d0d7de;padding:.4rem .5rem;vertical-align:top;text-align:left}
th{background:#f6f8fa}.num{text-align:right}
.sev{font-weight:700;padding:.1rem .4rem;border-radius:4px;color:#fff;font-size:.8rem}
.high{background:#cf222e}.warn{background:#bc4c00}.info{background:#6e7781}
code{background:#f6f8fa;padding:0 .25rem;border-radius:3px}
details.sev-group{margin:1rem 0;border:1px solid #d0d7de;border-radius:6px;padding:.5rem .85rem;background:#fbfcfd}
details.sev-group>summary{cursor:pointer;font-weight:600;padding:.25rem 0;list-style-position:inside}
details.more-findings{margin:-.75rem 0 1.25rem}
details.more-findings>summary{cursor:pointer;font-weight:600;color:#0969da;padding:.35rem 0}
footer{margin-top:3rem;color:#6e7781;font-size:.8rem;border-top:1px solid #d0d7de;padding-top:.75rem}
@media print{
@page{size:A4 landscape;margin:12mm}
body{margin:0;max-width:none;padding:0;font-size:10pt;-webkit-print-color-adjust:exact;print-color-adjust:exact}
table{font-size:8.5pt}thead{display:table-header-group}tr{break-inside:avoid}
}
"""


_HIGH_PAGE_SIZE = 50
_COLLAPSE_THRESHOLD = 30


def _html_findings_table(items: list[Finding], show_values: bool) -> str:
    e = html.escape
    rows = [
        "<table><thead><tr><th>Rule ID</th><th>Severity</th>"
        "<th>File -&gt; Sheet -&gt; Column/Range</th>"
        "<th>Summary</th><th>Recommended Action</th></tr></thead><tbody>"
    ]
    for f in items:
        msg = e(f.message)
        for rel in f.related[:5]:
            msg += f"<br><strong>Related:</strong> {e(rel.describe())}"
        if len(f.related) > 5:
            msg += f"<br><em>(+{len(f.related) - 5} more related locations)</em>"
        if show_values and f.evidence:
            ev = ", ".join(f"{k}={_fmt_value(v)}" for k, v in f.evidence.items())
            msg += f"<br><strong>Values:</strong> {e(ev)}"
        rows.append(
            f"<tr><td><code>[{e(f.rule_id)}]</code></td>"
            f"<td><span class='sev {f.severity.value}'>{f.severity.label}</span></td>"
            f"<td>{e(f.location.describe())}</td>"
            f"<td>{msg}</td><td>{e(f.recommendation)}</td></tr>"
        )
    rows.append("</tbody></table>")
    return "\n".join(rows)


def render_html(
    result: ScanResult, show_values: bool = False, include_footer: bool = True
) -> str:
    """Render a minimal standalone HTML report (no external CSS/JS/fonts)."""
    e = html.escape
    counts = _counts(result)
    parts = [
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        f"<title>SourceLint Report</title><style>{_CSS}</style></head><body>",
        "<h1>SourceLint Report</h1>",
        f"<div class='disclaimer'><strong>Disclaimer:</strong> {e(DISCLAIMER)}</div>",
        "<ul>",
        f"<li><strong>Target:</strong> <code>{e(result.target)}</code></li>",
        f"<li><strong>Generated:</strong> {e(result.started_at)} (SourceLint {e(__version__)}, "
        f"{result.duration_s:.2f} s, run fully offline)</li>",
        f"<li><strong>Scanned:</strong> {len(result.files)} file(s), {result.n_sheets} sheet(s), "
        f"{result.n_numeric_columns} numeric column(s)</li>",
        "<li><strong>Raw values:</strong> "
        + ("shown" if show_values else "redacted (rerun with <code>--show-values</code>)")
        + "</li>",
        "</ul><h2>Rule Summary</h2><table><tr><th>Severity</th><th class='num'>Findings</th></tr>",
    ]
    parts += [
        f"<tr><td><span class='sev {s.value}'>{s.label}</span></td>"
        f"<td class='num'>{counts.get(s, 0)}</td></tr>"
        for s in _SEVERITIES
    ]
    parts.append("</table>")

    summary_rows = _rule_summary_rows(result)
    if summary_rows:
        parts.append(
            "<table><tr><th>Rule ID</th><th>Rule</th><th class='num'>HIGH</th>"
            "<th class='num'>WARN</th><th class='num'>INFO</th><th class='num'>Total</th></tr>"
        )
        for rid, title, hi, wn, inf, tot in summary_rows:
            parts.append(
                f"<tr><td><code>{e(rid)}</code></td><td>{e(title)}</td>"
                f"<td class='num'>{hi}</td><td class='num'>{wn}</td>"
                f"<td class='num'>{inf}</td><td class='num'>{tot}</td></tr>"
            )
        parts.append("</table>")

    total = len(result.findings)
    if not total:
        parts.append("<h2>Findings</h2><p>No anomalies were flagged.</p>")
    else:
        high_items = [f for f in result.findings if f.severity is Severity.HIGH]
        warn_items = [f for f in result.findings if f.severity is Severity.WARN]
        info_items = [f for f in result.findings if f.severity is Severity.INFO]
        open_attr = "" if total > _COLLAPSE_THRESHOLD else " open"

        parts.append(f"<h2>Top Priority Review (HIGH &mdash; {len(high_items)})</h2>")
        if not high_items:
            parts.append("<p>No HIGH-priority anomalies were flagged.</p>")
        elif len(high_items) <= _HIGH_PAGE_SIZE:
            parts.append(_html_findings_table(high_items, show_values))
        else:
            parts.append(_html_findings_table(high_items[:_HIGH_PAGE_SIZE], show_values))
            remaining = len(high_items) - _HIGH_PAGE_SIZE
            parts.append(
                f"<details class='more-findings'><summary>Show all {len(high_items)} HIGH findings "
                f"(+{remaining} more)</summary>"
                + _html_findings_table(high_items[_HIGH_PAGE_SIZE:], show_values)
                + "</details>"
            )

        if warn_items:
            parts.append(
                f"<details class='sev-group'{open_attr}>"
                f"<summary>Warnings (WARN &mdash; {len(warn_items)})</summary>"
                + _html_findings_table(warn_items, show_values)
                + "</details>"
            )
        if info_items:
            parts.append(
                f"<details class='sev-group'{open_attr}>"
                f"<summary>Informational Notes (INFO &mdash; {len(info_items)})</summary>"
                + _html_findings_table(info_items, show_values)
                + "</details>"
            )

    if result.warnings:
        parts.append(
            "<h2>Warnings</h2><ul>"
            + "".join(f"<li>{e(w)}</li>" for w in result.warnings)
            + "</ul>"
        )
    if include_footer:
        parts.append(f"<footer>{e(AUDIT_FOOTER)}</footer>")
    parts.append("</body></html>")
    return "\n".join(parts)


# --------------------------------------------------------------------------- #
# JSON
# --------------------------------------------------------------------------- #
def render_json(result: ScanResult, show_values: bool = False) -> str:
    """Render machine-readable JSON (for CI pipelines or lab dashboards)."""
    counts = _counts(result)
    by_rule = {
        rid: {"high": hi, "warn": wn, "info": inf, "total": tot}
        for rid, _title, hi, wn, inf, tot in _rule_summary_rows(result)
    }
    payload = {
        "tool": "sourcelint",
        "version": __version__,
        "disclaimer": DISCLAIMER,
        "target": result.target,
        "generated": result.started_at,
        "duration_s": round(result.duration_s, 3),
        "files": result.files,
        "summary": {s.value: counts.get(s, 0) for s in _SEVERITIES},
        "rule_summary": by_rule,
        "findings": [f.to_dict(include_evidence=show_values) for f in result.findings],
        "warnings": result.warnings,
    }
    return json.dumps(payload, indent=2, default=str)


# --------------------------------------------------------------------------- #
# PDF (100% offline: WeasyPrint -> local Chromium/Edge headless -> pure Python)
# --------------------------------------------------------------------------- #
def _find_local_browser() -> str | None:
    """Locate a local Chromium/Chrome/Edge executable for offline HTML->PDF."""
    candidates = [
        "msedge",
        "chrome",
        "google-chrome",
        "chromium",
        "chromium-browser",
    ]
    for name in candidates:
        found = shutil.which(name)
        if found:
            return found
    win_paths = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    mac_paths = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ]
    for path in win_paths + mac_paths:
        if os.path.isfile(path):
            return path
    return None


def _pdf_escape(text: str) -> str:
    safe = text.encode("latin-1", errors="replace").decode("latin-1")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _minimal_pdf_bytes(lines: list[str]) -> bytes:
    """Zero-dependency pure-Python PDF 1.4 fallback for air-gapped environments."""
    # A4 portrait (595 x 842 pt), 10pt Courier/Helvetica, ~56 lines per page
    lines_per_page = 54
    wrapped: list[str] = []
    for raw in lines:
        line = raw.replace("\t", "    ")
        if not line:
            wrapped.append("")
            continue
        while len(line) > 92:
            wrapped.append(line[:92])
            line = "  " + line[92:]
        wrapped.append(line)

    pages = [
        wrapped[i : i + lines_per_page]
        for i in range(0, max(len(wrapped), 1), lines_per_page)
    ]

    objects: list[bytes] = []
    # 1: Catalog, 2: Pages, 3: Font (Helvetica)
    page_ids = [4 + 2 * i for i in range(len(pages))]
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode("ascii"))
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    for i, page_lines in enumerate(pages):
        content_id = 4 + 2 * i + 1
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>".encode("ascii")
        )
        stream_cmds = ["BT", "/F1 9 Tf", "40 800 Td", "13 TL"]
        for ln in page_lines:
            stream_cmds.append(f"({_pdf_escape(ln)}) Tj T*")
        stream_cmds.append("ET")
        stream_bytes = ("\n".join(stream_cmds) + "\n").encode("latin-1")
        objects.append(
            f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"endstream"
        )

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0]
    for idx, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii"))
        out.extend(obj)
        out.extend(b"\nendobj\n")
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def _plain_lines_for_pdf(
    result: ScanResult, show_values: bool = False, include_footer: bool = True
) -> list[str]:
    counts = _counts(result)
    lines = [
        f"SourceLint Report (v{__version__})",
        "=" * 78,
        f"Disclaimer: {DISCLAIMER}",
        "",
        f"Target    : {result.target}",
        f"Generated : {result.started_at} ({result.duration_s:.2f} s, 100% offline)",
        f"Scanned   : {len(result.files)} file(s), {result.n_sheets} sheet(s), "
        f"{result.n_numeric_columns} numeric column(s)",
        f"Summary   : HIGH {counts.get(Severity.HIGH, 0)}, WARN {counts.get(Severity.WARN, 0)}, "
        f"INFO {counts.get(Severity.INFO, 0)}",
        f"Raw values: {'shown' if show_values else 'redacted (rerun with --show-values)'}",
        "",
        "Findings",
        "-" * 78,
    ]
    if not result.findings:
        lines.append("No anomalies were flagged.")
    else:
        for idx, f in enumerate(result.findings, start=1):
            lines.append(
                f"{idx}. [{f.rule_id}] {f.severity.label} | {f.location.describe()}"
            )
            lines.append(f"   Summary: {f.message}")
            for rel in f.related:
                lines.append(f"   Related: {rel.describe()}")
            if show_values and f.evidence:
                ev = ", ".join(f"{k}={_fmt_value(v)}" for k, v in f.evidence.items())
                lines.append(f"   Values : {ev}")
            lines.append(f"   Action : {f.recommendation}")
            lines.append("")
    if result.warnings:
        lines += ["Warnings", "-" * 78] + [f"- {w}" for w in result.warnings] + [""]
    if include_footer:
        lines += ["-" * 78, AUDIT_FOOTER]
    return lines


def render_pdf(
    result: ScanResult, show_values: bool = False, include_footer: bool = True
) -> bytes:
    """Render a standalone offline PDF report as bytes.

    Uses WeasyPrint if installed, else a local headless Chromium/Edge browser
    to preserve full HTML styling, else a built-in pure-Python PDF 1.4 writer.
    """
    html_text = render_html(result, show_values, include_footer)

    # 1. Optional WeasyPrint
    try:
        import weasyprint  # type: ignore[import-not-found]

        return bytes(weasyprint.HTML(string=html_text).write_pdf())
    except Exception:  # noqa: BLE001
        pass

    # 2. Local headless Edge/Chrome (100% offline, file:// only)
    browser = _find_local_browser()
    if browser:
        try:
            with tempfile.TemporaryDirectory(prefix="sourcelint_pdf_") as tmp:
                tmp_path = Path(tmp)
                html_file = tmp_path / "report.html"
                pdf_file = tmp_path / "report.pdf"
                html_file.write_text(html_text, encoding="utf-8")
                cmd = [
                    browser,
                    "--headless",
                    "--disable-gpu",
                    "--no-pdf-header-footer",
                    f"--print-to-pdf={pdf_file}",
                    html_file.as_uri(),
                ]
                subprocess.run(
                    cmd,
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=30,
                )
                if pdf_file.is_file() and pdf_file.stat().st_size > 0:
                    return pdf_file.read_bytes()
        except Exception:  # noqa: BLE001
            pass

    # 3. Pure-Python PDF 1.4 fallback
    return _minimal_pdf_bytes(_plain_lines_for_pdf(result, show_values, include_footer))


def write_report(
    result: ScanResult,
    path: str | Path,
    fmt: str | None = None,
    show_values: bool = False,
    include_footer: bool = True,
) -> Path:
    """Write a report to ``path``; format inferred from the suffix unless ``fmt`` is given."""
    p = Path(path)
    kind = (fmt or p.suffix.lstrip(".") or "md").lower()
    p.parent.mkdir(parents=True, exist_ok=True)
    if kind == "pdf":
        p.write_bytes(render_pdf(result, show_values, include_footer))
        return p
    if kind in ("html", "htm"):
        text = render_html(result, show_values, include_footer)
    elif kind == "json":
        text = render_json(result, show_values)
    else:
        text = render_markdown(result, show_values, include_footer)
    p.write_text(text, encoding="utf-8")
    return p
