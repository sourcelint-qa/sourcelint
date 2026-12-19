"""Unit tests for statistical sanity checks (SL-STAT-001 through SL-STAT-004)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from sourcelint.detectors.stats import (
    check_grim_table,
    check_repeated_summary_values,
    check_summary_rows,
    check_terminal_digits,
    grim_applicable,
    grim_consistent,
)
from sourcelint.io_utils import build_sheet
from sourcelint.models import Severity


def test_grim_helper() -> None:
    # 52 / 15 = 3.4666... -> 3.47 is possible; 3.48 is impossible
    assert grim_consistent(3.47, n=15, decimals=2) is True
    assert grim_consistent(3.48, n=15, decimals=2) is False
    assert grim_consistent(3.48, n=15, decimals=2, n_items=2) is False
    assert grim_consistent(3.50, n=15, decimals=2, n_items=2) is True

    assert grim_applicable(n=15, decimals=2) is True
    assert grim_applicable(n=150, decimals=2) is False

    with pytest.raises(ValueError):
        grim_consistent(3.0, n=0, decimals=2)
    with pytest.raises(ValueError):
        grim_consistent(3.0, n=10, decimals=-1)


def test_check_grim_table() -> None:
    grid = [
        ["Group", "N", "Mean score"],
        ["A", 15, "3.47"],
        ["B", 20, "3.55"],
        ["C", 15, "3.48"],  # impossible
        ["D", 12, "3.42"],
    ]
    sh = build_sheet("grim.csv", Path("grim.csv"), None, grid)
    findings = check_grim_table(sh)
    assert len(findings) == 1
    assert findings[0].rule_id == "SL-STAT-001"
    assert findings[0].severity is Severity.WARN
    assert findings[0].details["failed"] == 1


def test_check_summary_rows_match_and_mismatch() -> None:
    grid = [
        ["Sample", "Good", "BadMean", "BadSD"],
        [1, 10.0, 10.0, 10.0],
        [2, 12.0, 12.0, 12.0],
        [3, 14.0, 14.0, 14.0],
        [4, 16.0, 16.0, 16.0],
        [5, 18.0, 18.0, 18.0],
        ["Mean", "14.00", "15.50", "14.00"],
        ["SD", "3.16", "3.16", "1.20"],
    ]
    sh = build_sheet("sum.csv", Path("sum.csv"), None, grid)
    findings = check_summary_rows(sh)
    by_col = {f.location.column: f for f in findings}
    assert "B (Good)" not in by_col
    assert "C (BadMean)" in by_col
    assert by_col["C (BadMean)"].rule_id == "SL-STAT-002"
    assert by_col["C (BadMean)"].severity is Severity.HIGH
    assert by_col["C (BadMean)"].details["kind"] == "mean"
    assert "D (BadSD)" in by_col
    assert by_col["D (BadSD)"].rule_id == "SL-STAT-002"
    assert by_col["D (BadSD)"].severity is Severity.WARN
    assert by_col["D (BadSD)"].details["kind"] == "sd"


def test_check_repeated_summary_sd_and_tuples() -> None:
    # 1. Identical multi-decimal SD across two independent columns in summary row
    grid_sr = [
        ["Sample", "Group A", "Group B", "Group C"],
        [1, 10.1, 20.5, 30.2],
        [2, 12.4, 24.1, 31.8],
        [3, 11.7, 21.9, 34.0],
        ["SD", "1.172", "1.172", "1.914"],
    ]
    sh_sr = build_sheet("sr.csv", Path("sr.csv"), None, grid_sr)
    f_sr = check_repeated_summary_values([sh_sr])
    assert len(f_sr) == 1
    assert f_sr[0].rule_id == "SL-STAT-003"
    assert f_sr[0].severity is Severity.WARN
    assert f_sr[0].details["kind"] == "REPEATED-SD"

    # 2. Repeated (Mean, SEM) tuple in summary table
    grid_tbl = [
        ["Condition", "N", "Mean", "SEM"],
        ["Ctrl", 12, "4.25", "0.314"],
        ["Drug1", 12, "5.10", "0.428"],
        ["Drug2", 12, "4.25", "0.314"],
        ["Drug3", 12, "6.02", "0.519"],
    ]
    sh_tbl = build_sheet("tbl.csv", Path("tbl.csv"), None, grid_tbl)
    f_tbl = check_repeated_summary_values([sh_tbl])
    assert len(f_tbl) == 1
    assert f_tbl[0].rule_id == "SL-STAT-003"
    assert f_tbl[0].details["kind"] == "REPEATED-MEAN-ERR-TUPLE"


def test_check_terminal_digits_only_for_large_n_and_low_severity() -> None:
    rng = np.random.default_rng(424242)
    base = rng.integers(100, 500, size=60) * 10
    grid = [["Value"]] + [[int(x)] for x in base]
    sh = build_sheet("digits.csv", Path("digits.csv"), None, grid)
    findings = check_terminal_digits(sh, min_n=50)
    assert len(findings) == 1
    assert findings[0].rule_id == "SL-STAT-004"
    assert findings[0].severity is Severity.INFO

    sh_small = build_sheet("small.csv", Path("small.csv"), None, grid[:31])
    assert check_terminal_digits(sh_small, min_n=50) == []
