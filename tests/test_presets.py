"""Unit tests for v0.5 journal-specific Source Data checklist presets."""

from __future__ import annotations

import json
from pathlib import Path

import openpyxl
import pytest

from sourcelint.cli import main
from sourcelint.presets import PRESET_CHOICES, build_preset_checklist, get_preset
from sourcelint.report import render_html, render_json, render_markdown
from sourcelint.scanner import ScanConfig, scan


def _make_journal_workbook(path: Path) -> Path:
    wb = openpyxl.Workbook()
    # Sheet1 (generic default name!) + summary-only Mean + SD table
    ws1 = wb.active
    ws1.title = "Sheet1"
    ws1.append(["Group", "N", "Mean", "SD"])
    ws1.append(["Ctrl", 8, 12.4, 1.5])
    ws1.append(["Drug", 8, 18.2, 2.1])

    # Properly named figure tab with individual replicates
    ws2 = wb.create_sheet("Fig. 1a")
    ws2.append(["Ctrl_rep1", "Ctrl_rep2", "Drug_rep1"])
    for i in range(6):
        ws2.append([10.0 + i * 0.3, 10.5 + i * 0.2, 16.0 + i * 0.4])

    # Hidden numeric sheet (should elevate SL-EXCEL-002 WARN -> HIGH under presets)
    ws3 = wb.create_sheet("Scratch_Hidden")
    ws3.sheet_state = "hidden"
    ws3.append(["Val"])
    for i in range(5):
        ws3.append([i + 1])

    # Sheet with unlabeled numeric columns
    ws4 = wb.create_sheet("Fig. 2")
    ws4.append(["Sample", None, None, None])
    for i in range(5):
        ws4.append([f"S{i}", 1.1 + i, 2.2 + i, 3.3 + i])

    wb.save(path)
    return path


def test_presets_metadata_and_validation() -> None:
    assert set(PRESET_CHOICES) == {"nature", "science", "cell", "elife"}
    for key in PRESET_CHOICES:
        p = get_preset(key)
        assert p.key == key
        assert p.name
    with pytest.raises(ValueError):
        get_preset("unknown-journal")


def test_nature_and_science_preset_readiness_and_elevation(tmp_path: Path) -> None:
    wb_path = _make_journal_workbook(tmp_path / "source_data.xlsx")

    # Baseline scan (no preset): no SL-PRESET-* rules, hidden sheet stays WARN
    base_res = scan(wb_path)
    assert not any(f.rule_id.startswith("SL-PRESET-") for f in base_res.findings)
    hidden_base = [f for f in base_res.findings if f.rule_id == "SL-EXCEL-002"]
    assert hidden_base and all(f.severity.value == "warn" for f in hidden_base)

    # Nature preset: flags generic Sheet1, summary-only table, elevates SL-EXCEL-002 to HIGH
    nat_res = scan(wb_path, ScanConfig(preset="nature"))
    by_rule = {f.rule_id for f in nat_res.findings}
    assert "SL-PRESET-001" in by_rule
    assert "SL-PRESET-002" in by_rule
    hidden_nat = [f for f in nat_res.findings if f.rule_id == "SL-EXCEL-002"]
    assert hidden_nat and all(f.severity.value == "high" for f in hidden_nat)
    assert all(f.details.get("elevated_by_preset") == "nature" for f in hidden_nat)

    # Checklist generation and rendering across Markdown, HTML, JSON
    preset_obj, items = build_preset_checklist("nature", nat_res.findings)
    assert preset_obj.key == "nature"
    status_by_code = {c.code: c.status for c in items}
    assert status_by_code["CHK-4"] == "FAIL"    # elevated hidden sheet
    assert status_by_code["CHK-6"] == "REVIEW"  # Sheet1 + summary-only

    md = render_markdown(nat_res)
    html = render_html(nat_res)
    payload = json.loads(render_json(nat_res))
    assert "Journal Submission Checklist (Nature Portfolio)" in md
    assert "Journal Submission Checklist (Nature Portfolio)" in html
    assert payload["preset"]["key"] == "nature"
    assert len(payload["preset"]["checklist"]) == 6

    # Science preset warns on unlabeled columns (SL-PRESET-001 with WARN)
    sci_res = scan(wb_path, ScanConfig(preset="science"))
    unlabeled = [
        f for f in sci_res.findings
        if f.rule_id == "SL-PRESET-001" and f.details.get("kind") == "PRESET-UNLABELED-COLS"
    ]
    assert unlabeled and unlabeled[0].severity.value == "warn"


def test_cli_preset_flag_and_pdf(tmp_path: Path) -> None:
    wb_path = _make_journal_workbook(tmp_path / "cell_data.xlsx")
    md_out = tmp_path / "cell.md"
    json_out = tmp_path / "cell.json"
    pdf_out = tmp_path / "cell.pdf"

    rc = main([
        "scan", str(wb_path),
        "--preset", "cell",
        "--out", str(md_out),
        "--json", str(json_out),
        "--pdf", str(pdf_out),
        "--quiet",
    ])
    assert rc == 0
    assert "Cell Press" in md_out.read_text(encoding="utf-8")
    data = json.loads(json_out.read_text(encoding="utf-8"))
    assert data["preset"]["key"] == "cell"
    assert pdf_out.read_bytes().startswith(b"%PDF-")
