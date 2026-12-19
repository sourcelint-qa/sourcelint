"""Unit tests for exact/near (SL-DUP-001) and shift/scale (SL-DUP-002) duplication."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from sourcelint.detectors.duplication import detect_duplication
from sourcelint.io_utils import build_sheet
from sourcelint.models import Severity


def _sheet(file: str, sheet: str | None, header: list[str], cols: list[list[float]]):
    n = max(len(c) for c in cols)
    grid: list[list[object]] = [header]
    for r in range(n):
        grid.append([c[r] if r < len(c) else None for c in cols])
    return build_sheet(file, Path(file), sheet, grid)


def test_cross_sheet_and_cross_file_duplicates() -> None:
    rng = np.random.default_rng(11111)
    a = np.round(rng.normal(10.0, 2.5, 20), 4).tolist()
    b = np.round(rng.normal(20.0, 3.0, 20), 4).tolist()
    c = a[3:15] + np.round(rng.normal(5.0, 1.0, 8), 4).tolist()

    sh1 = _sheet("study.xlsx", "Fig1", ["Ctrl", "Treat"], [a, b])
    sh2 = _sheet(
        "study.xlsx", "Fig2", ["CtrlCopy", "Other"], [a, np.round(rng.normal(0, 1, 20), 4).tolist()]
    )
    sh3 = _sheet("extra.csv", None, ["Partial"], [c])

    findings = detect_duplication([sh1, sh2, sh3], min_run=8)
    dup1 = [f for f in findings if f.rule_id == "SL-DUP-001"]
    kinds = {f.details.get("kind") for f in dup1}
    assert "DUP-COLUMN" in kinds
    assert "DUP-BLOCK" in kinds

    col_dup = [f for f in dup1 if f.details.get("kind") == "DUP-COLUMN"][0]
    assert col_dup.severity is Severity.HIGH
    assert col_dup.details["scope"] == "across sheets of the same workbook"
    assert col_dup.related[0].sheet == "Fig2"

    block_dups = [f for f in dup1 if f.details.get("kind") == "DUP-BLOCK"]
    assert any(f.details["scope"] == "across different files" for f in block_dups)

    # Exact duplicates must NOT also be double-reported as SL-DUP-002
    assert not any(f.rule_id == "SL-DUP-002" for f in findings)


def test_near_duplicate_rerounded_values() -> None:
    rng = np.random.default_rng(22222)
    raw = rng.normal(50.0, 10.0, 16)
    v1 = np.round(raw, 6).tolist()
    v2 = np.round(raw, 2).tolist()  # matches to 4 significant digits, not 10
    sh1 = _sheet("a.csv", None, ["Exact"], [v1])
    sh2 = _sheet("b.csv", None, ["Rounded"], [v2])

    findings = detect_duplication([sh1, sh2], min_run=8, near_sig_digits=4)
    assert len(findings) == 1
    assert findings[0].rule_id == "SL-DUP-001"
    assert findings[0].details["kind"] == "DUP-NEAR"
    assert findings[0].severity is Severity.WARN


def test_whole_sheet_duplication() -> None:
    rng = np.random.default_rng(33333)
    x = np.round(rng.normal(1.0, 0.2, 15), 4).tolist()
    y = np.round(rng.normal(5.0, 1.0, 15), 4).tolist()
    sh1 = _sheet("wb.xlsx", "PanelA", ["X", "Y"], [x, y])
    sh2 = _sheet("wb.xlsx", "PanelB", ["X", "Y"], [x, y])

    findings = detect_duplication([sh1, sh2], min_run=8)
    assert any(f.rule_id == "SL-DUP-001" and f.details.get("kind") == "DUP-SHEET" for f in findings)


def test_trivial_columns_not_flagged_as_duplicates() -> None:
    idx = list(range(1, 21))
    sh1 = _sheet("a.csv", None, ["ID"], [idx])
    sh2 = _sheet("b.csv", None, ["ID"], [idx])
    assert detect_duplication([sh1, sh2], min_run=8) == []


def test_shift_duplication_across_sheets_and_offset_subsequence() -> None:
    rng = np.random.default_rng(44444)
    base = np.round(rng.normal(15.0, 3.0, 20), 4)
    shifted_full = np.round(base + 1.5, 4)
    shifted_sub = np.concatenate(
        [np.round(rng.normal(0.0, 1.0, 4), 4), np.round(base[2:12] - 2.75, 4)]
    )

    sh1 = _sheet("exp.xlsx", "SheetA", ["Group1"], [base.tolist()])
    sh2 = _sheet("exp.xlsx", "SheetB", ["Group2"], [shifted_full.tolist()])
    sh3 = _sheet("other.csv", None, ["SubShifted"], [shifted_sub.tolist()])

    findings = detect_duplication([sh1, sh2, sh3], min_run=8, min_shift_run=6)
    dup2 = [f for f in findings if f.rule_id == "SL-DUP-002"]
    assert len(dup2) >= 2
    assert any(
        f.details["transform"] == "shift"
        and f.details["scope"] == "across sheets of the same workbook"
        for f in dup2
    )
    assert any(
        f.details["transform"] == "shift" and f.details["scope"] == "across different files"
        for f in dup2
    )


def test_linear_scale_duplication() -> None:
    rng = np.random.default_rng(55555)
    x = np.round(rng.normal(20.0, 4.0, 18), 4)
    y = np.round(2.5 * x - 3.2, 4)
    sh1 = _sheet("a.csv", None, ["Raw"], [x.tolist()])
    sh2 = _sheet("b.csv", None, ["Rescaled"], [y.tolist()])

    findings = detect_duplication([sh1, sh2], min_run=8, min_shift_run=6)
    dup2 = [f for f in findings if f.rule_id == "SL-DUP-002"]
    assert len(dup2) == 1
    assert dup2[0].details["transform"] == "linear"
    assert dup2[0].details["pearson_r"] >= 0.9999
    assert dup2[0].severity is Severity.HIGH
