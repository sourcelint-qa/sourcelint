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


def test_axis_headers_and_arithmetic_progressions_excluded() -> None:
    # Shared histogram bin centers and t (ms) axes across sheets must not trigger SL-DUP-001/002
    bins = [0.05 + 0.1 * i for i in range(25)]
    times = [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5]
    # Non-uniform custom axis with axis header
    wavelengths = [400.0, 415.0, 440.0, 475.0, 510.0, 555.0, 610.0, 670.0, 740.0, 820.0]
    sh1 = _sheet("nat.xlsx", "FigS5", ["Histogram bin center", "t (ms)", "Wavelength (nm)"], [bins, times, wavelengths])
    sh2 = _sheet("nat.xlsx", "FigS6", ["Histogram bin center", "t (ms)", "Wavelength (nm)"], [bins, [t + 10.0 for t in times], wavelengths])

    assert detect_duplication([sh1, sh2], min_run=8, min_shift_run=6) == []

    # Even with a generic header, an arithmetic progression with a non-linear outlier tail
    # must not produce a HIGH duplication/linear-transform on the arithmetic prefix.
    ap_plus_tail_a = [10.0 + 2.5 * i for i in range(12)] + [99.1, 42.3]
    ap_plus_tail_b = [20.0 + 5.0 * i for i in range(12)] + [12.4, 88.7]
    sh3 = _sheet("ap.xlsx", "S1", ["SignalA"], [ap_plus_tail_a])
    sh4 = _sheet("ap.xlsx", "S2", ["SignalB"], [ap_plus_tail_b])
    high_hits = [f for f in detect_duplication([sh3, sh4]) if f.severity is Severity.HIGH]
    assert high_hits == []


def test_union_find_collapses_four_identical_columns_into_one_finding() -> None:
    rng = np.random.default_rng(77777)
    vals = np.round(rng.normal(12.0, 3.0, 20), 4).tolist()
    sheets = [
        _sheet("wb.xlsx", f"FigS{i}", [f"Trace_{i}"], [vals])
        for i in range(5, 9)
    ]
    findings = detect_duplication(sheets, min_run=8)
    dup1 = [f for f in findings if f.rule_id == "SL-DUP-001" and f.details["kind"] == "DUP-COLUMN"]
    # 4 identical columns -> 1 grouped cluster finding (NOT 6 pairwise rows)
    assert len(dup1) == 1
    assert dup1[0].severity is Severity.HIGH
    assert dup1[0].details["cluster_size"] == 4
    assert len(dup1[0].related) == 3


def test_adaptive_subsequence_filtering_on_long_discrete_columns() -> None:
    rng = np.random.default_rng(88888)
    n = 1500
    # Two long discrete/low-entropy traces sharing a 12-value identical snippet by chance
    a = rng.integers(0, 6, size=n).astype(float)
    b = rng.integers(0, 6, size=n).astype(float)
    snippet = np.array([1.0, 4.0, 2.0, 5.0, 0.0, 3.0, 2.0, 4.0, 1.0, 5.0, 0.0, 3.0])
    a[200 : 200 + len(snippet)] = snippet
    b[700 : 700 + len(snippet)] = snippet

    sh1 = _sheet("long.xlsx", "Trace1", ["CountsA"], [a.tolist()])
    sh2 = _sheet("long.xlsx", "Trace2", ["CountsB"], [b.tolist()])
    assert detect_duplication([sh1, sh2], min_run=8) == []

    # By contrast, a 25-value high-uniqueness continuous block injected into two long traces IS caught
    c = np.round(rng.normal(50.0, 10.0, size=n), 4)
    d = np.round(rng.normal(50.0, 10.0, size=n), 4)
    injected = np.round(rng.normal(100.0, 15.0, size=25), 4)
    c[300:325] = injected
    d[900:925] = injected
    sh3 = _sheet("long2.xlsx", "T1", ["FluorescenceA"], [c.tolist()])
    sh4 = _sheet("long2.xlsx", "T2", ["FluorescenceB"], [d.tolist()])
    findings = detect_duplication([sh3, sh4], min_run=8)
    assert any(f.rule_id == "SL-DUP-001" and f.severity is Severity.HIGH for f in findings)


def test_whole_sheet_dup_suppresses_redundant_col_dups_and_near_uses_reps() -> None:
    rng = np.random.default_rng(99999)
    raw = rng.normal(50.0, 10.0, 20)
    a = np.round(raw, 6).tolist()
    b = np.round(raw, 2).tolist()  # near-duplicate of a (4 sig figs)
    # Two identical sheets -> DUP-SHEET should suppress redundant cross-sheet DUP-COLUMN
    sh1 = _sheet("wb.xlsx", "S1", ["A", "B"], [a, b])
    sh2 = _sheet("wb.xlsx", "S2", ["A", "B"], [a, b])
    findings = detect_duplication([sh1, sh2], min_run=8, near_sig_digits=4)
    kinds = [f.details.get("kind") for f in findings if f.rule_id == "SL-DUP-001"]
    assert "DUP-SHEET" in kinds
    assert "DUP-COLUMN" not in kinds
    near = [f for f in findings if f.details.get("kind") == "DUP-NEAR"]
    # Near-duplicate compares only 1 representative per exact cluster (2 sequences, not 4)
    assert len(near) == 1
    assert near[0].details["cluster_size"] == 2
