"""End-to-end tests for fixture scanning, rule registry, report generation and CLI."""

from __future__ import annotations

import json
from pathlib import Path

from sourcelint.cli import main
from sourcelint.models import Severity
from sourcelint.report import AUDIT_FOOTER, DISCLAIMER
from sourcelint.rules import RULES
from sourcelint.scanner import scan

from generate_fixtures import generate_fixtures


def test_rules_registry_complete() -> None:
    expected = {
        "SL-PRNG-001",
        "SL-PRNG-002",
        "SL-PRNG-003",
        "SL-DUP-001",
        "SL-DUP-002",
        "SL-STAT-001",
        "SL-STAT-002",
        "SL-STAT-003",
        "SL-STAT-004",
        "SL-STAT-005",
        "SL-STAT-006",
        "SL-STAT-007",
        "SL-EXCEL-001",
        "SL-EXCEL-002",
        "SL-PRESET-001",
        "SL-PRESET-002",
    }
    assert set(RULES.keys()) == expected
    for rid, spec in RULES.items():
        assert spec.rule_id == rid
        assert spec.default_severity in (Severity.HIGH, Severity.WARN, Severity.INFO)
        assert spec.title and spec.rationale and spec.recommended_action


def test_end_to_end_fixtures_catch_all_planted_anomalies(tmp_path: Path) -> None:
    fixtures_dir = tmp_path / "fixtures"
    generate_fixtures(fixtures_dir)

    result = scan(fixtures_dir)
    # Corrupt workbook recorded as warning, zero crashes
    assert any("corrupt.xlsx" in w for w in result.warnings)
    assert "experiment_A.xlsx" in result.files
    assert "experiment_B.csv" in result.files
    assert "clean.csv" in result.files

    rules = {f.rule_id for f in result.findings}
    expected_rules = {
        "SL-PRNG-001",
        "SL-PRNG-002",
        "SL-DUP-001",
        "SL-DUP-002",
        "SL-STAT-001",
        "SL-STAT-002",
        "SL-STAT-003",
        "SL-EXCEL-001",
        "SL-EXCEL-002",
    }
    assert expected_rules.issubset(rules)

    # Every emitted rule ID must exist in the centralized RULES registry
    assert rules.issubset(RULES.keys())

    # Verify clean.csv produces zero HIGH/WARN findings
    clean_serious = [
        f for f in result.findings
        if f.location.file == "clean.csv" and f.severity is not Severity.INFO
    ]
    assert clean_serious == []


def test_cli_reports_redaction_and_exit_codes(tmp_path: Path) -> None:
    fixtures_dir = tmp_path / "fixtures"
    generate_fixtures(fixtures_dir)

    md_path = tmp_path / "report.md"
    html_path = tmp_path / "report.html"
    json_path = tmp_path / "report.json"

    rc = main([
        "scan",
        str(fixtures_dir),
        "--out", str(md_path),
        "--html", str(html_path),
        "--json", str(json_path),
        "--quiet",
    ])
    assert rc == 0

    md_text = md_path.read_text(encoding="utf-8")
    html_text = html_path.read_text(encoding="utf-8")
    data = json.loads(json_path.read_text(encoding="utf-8"))

    # Disclaimer, Rule Summary table, standardized columns, and subtle footer present
    assert DISCLAIMER in md_text
    assert "## Rule Summary" in md_text
    assert "| Rule ID | Rule | HIGH | WARN | INFO | Total |" in md_text
    assert "| Rule ID | Severity | File -> Sheet -> Column/Range | Summary | Recommended Action |" in md_text
    assert "`[SL-EXCEL-001]`" in md_text
    assert "`[SL-DUP-002]`" in md_text
    assert AUDIT_FOOTER in md_text

    assert DISCLAIMER in html_text
    assert "<h2>Rule Summary</h2>" in html_text
    assert "<footer>" in html_text

    # Redacted by default: raw evidence omitted from Markdown, marked redacted in JSON
    assert "redacted" in md_text.lower()
    assert "**Values:**" not in md_text
    summary_finding = next(f for f in data["findings"] if f["rule_id"] == "SL-STAT-002")
    assert isinstance(summary_finding["evidence"], str) and "redacted" in summary_finding["evidence"]
    assert "SL-DUP-002" in data["rule_summary"]

    # Opt-in --show-values reveals evidence and --no-footer omits footer
    md_shown = tmp_path / "shown.md"
    rc_fail = main([
        "scan",
        str(fixtures_dir),
        "--out", str(md_shown),
        "--show-values",
        "--no-footer",
        "--fail-on", "high",
        "--quiet",
    ])
    assert rc_fail == 1
    shown_text = md_shown.read_text(encoding="utf-8")
    assert "**Values:**" in shown_text
    assert AUDIT_FOOTER not in shown_text


def test_cli_pdf_export_and_fallback(tmp_path: Path) -> None:
    from sourcelint.report import _minimal_pdf_bytes, _plain_lines_for_pdf

    fixtures_dir = tmp_path / "fixtures"
    generate_fixtures(fixtures_dir)
    pdf_path = tmp_path / "report.pdf"

    rc = main([
        "scan",
        str(fixtures_dir),
        "--out", str(tmp_path / "report.md"),
        "--pdf", str(pdf_path),
        "--quiet",
    ])
    assert rc == 0
    pdf_bytes = pdf_path.read_bytes()
    assert pdf_bytes.startswith(b"%PDF-")
    assert b"%%EOF" in pdf_bytes

    # Also verify pure-Python fallback produces valid PDF 1.4
    result = scan(fixtures_dir)
    fallback = _minimal_pdf_bytes(_plain_lines_for_pdf(result))
    assert fallback.startswith(b"%PDF-1.4")
    assert b"%%EOF" in fallback


def test_html_report_pagination_and_collapsible_groups() -> None:
    from sourcelint.models import Finding, Location
    from sourcelint.report import render_html
    from sourcelint.scanner import ScanConfig, ScanResult

    findings = [
        Finding(
            "SL-DUP-001", "Identical columns", Severity.HIGH, 0.95,
            Location("big.xlsx", f"S{i}", "B (Val)", 2, 20),
            f"Finding {i}", "Review.",
        )
        for i in range(55)
    ] + [
        Finding(
            "SL-PRNG-002", "Placeholder", Severity.WARN, 0.8,
            Location("big.xlsx", "S0", "C (Note)", 2, 2),
            "Placeholder", "Fix.",
        ),
        Finding(
            "SL-STAT-004", "Digits", Severity.INFO, 0.3,
            Location("big.xlsx", "S0", "D (Raw)", 2, 60),
            "Digit note", "Context only.",
        ),
    ]
    res = ScanResult(
        target="big.xlsx", files=["big.xlsx"], n_sheets=55, n_columns=60,
        n_numeric_columns=55, findings=findings, warnings=[], config=ScanConfig(),
        started_at="2026-12-18T00:00:00Z", duration_s=0.5,
    )
    html_out = render_html(res)
    assert "Top Priority Review (HIGH &mdash; 55)" in html_out
    assert "Show all 55 HIGH findings (+5 more)" in html_out
    # Total > 30 -> WARN and INFO <details> must be collapsed (no `open` attribute)
    assert "<details class='sev-group'><summary>Warnings (WARN &mdash; 1)</summary>" in html_out
    assert "<details class='sev-group'><summary>Informational Notes (INFO &mdash; 1)</summary>" in html_out


def test_cli_missing_path_returns_2(tmp_path: Path) -> None:
    rc = main(["scan", str(tmp_path / "nope"), "--quiet"])
    assert rc == 2


def test_scan_progress_callback_is_monotonic_and_robust(tmp_path: Path) -> None:
    fixtures_dir = tmp_path / "fixtures"
    generate_fixtures(fixtures_dir)
    events: list[tuple[float, str, dict]] = []
    result = scan(fixtures_dir, progress=lambda f, s, i: events.append((f, s, dict(i))))
    fracs = [e[0] for e in events]
    stages = [e[1] for e in events]
    assert stages[0] == "load" and stages[-1] == "done"
    assert fracs == sorted(fracs) and fracs[-1] == 1.0
    assert all(0.0 <= f <= 1.0 for f in fracs)
    sheet_events = [e for e in events if e[1] == "sheet"]
    assert len(sheet_events) == result.n_sheets
    assert sheet_events[-1][2]["current"] == sheet_events[-1][2]["total"] == result.n_sheets
    assert {"dup", "excel"} <= set(stages)

    # A failing callback must never break the scan
    def boom(_f: float, _s: str, _i: dict) -> None:
        raise RuntimeError("ui crashed")

    again = scan(fixtures_dir, progress=boom)
    assert len(again.findings) == len(result.findings)


def test_html_web_mode_and_diagnostics_heading() -> None:
    from sourcelint.report import render_html
    from sourcelint.scanner import ScanConfig, ScanResult

    res = ScanResult(
        target="study.xlsx", files=["study.xlsx"], n_sheets=1, n_columns=2,
        n_numeric_columns=2, findings=[], warnings=["detector 'digits' failed"],
        config=ScanConfig(), started_at="2026-12-18T00:00:00Z", duration_s=0.1,
    )
    html_out = render_html(res, show_values=False, web=True)
    assert "--show-values" not in html_out
    assert "Scanner Diagnostics &amp; Errors" in html_out
    assert "<code>study.xlsx</code>" in html_out


def test_cli_date_seeds_and_sprite_scale(tmp_path: Path) -> None:
    import numpy as np

    csv_path = tmp_path / "summary.csv"
    vals = np.round(np.random.default_rng(20250923).standard_normal(16), 4)
    lines = ["Item,N,Mean,SD,Signal"]
    for i, v in enumerate(vals):
        if i == 0:
            lines.append(f"Q1,10,4.50,1.80,{v:.4f}")  # impossible on 1..5
        elif i == 1:
            lines.append(f"Q2,10,3.20,1.27,{v:.4f}")  # GRIMMER impossible
        else:
            lines.append(f"Q{i + 1},10,3.20,1.32,{v:.4f}")
    csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    json_out = tmp_path / "out.json"
    rc = main([
        "scan", str(csv_path),
        "--out", str(tmp_path / "out.md"),
        "--json", str(json_out),
        "--date-seeds", "20250920-20250925",
        "--scale-min", "1",
        "--scale-max", "5",
        "--quiet",
    ])
    assert rc == 0
    data = json.loads(json_out.read_text(encoding="utf-8"))
    rules_hit = {f["rule_id"] for f in data["findings"]}
    assert "SL-PRNG-001" in rules_hit
    assert "SL-STAT-005" in rules_hit
    assert "SL-STAT-006" in rules_hit

    # Invalid scale args return exit code 2
    assert main(["scan", str(csv_path), "--scale-min", "1", "--quiet"]) == 2
    assert main(["scan", str(csv_path), "--scale-min", "5", "--scale-max", "1", "--quiet"]) == 2
