"""Unit tests for statistical sanity checks (SL-STAT-001 through SL-STAT-004)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from sourcelint.detectors.stats import (
    check_grim_table,
    check_grimmer_table,
    check_repeated_summary_values,
    check_sprite_table,
    check_summary_rows,
    check_terminal_digits,
    continuous_bounds_consistent,
    grim_applicable,
    grim_consistent,
    grimmer_applicable,
    grimmer_consistent,
    sprite_integer_consistent,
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


def test_grimmer_helper_and_table() -> None:
    # Real integer dataset: [1, 2, 2, 3, 3, 3, 4, 4, 5, 5] -> N=10, mean=3.20, sd=1.31656 -> 1.32
    xs = np.array([1, 2, 2, 3, 3, 3, 4, 4, 5, 5], dtype=float)
    real_mean = round(float(xs.mean()), 2)
    real_sd = round(float(xs.std(ddof=1)), 2)
    real_pop_sd = round(float(xs.std(ddof=0)), 2)
    real_sem = round(float(xs.std(ddof=1) / np.sqrt(len(xs))), 2)

    assert grimmer_applicable(real_sd, n=10, mean_decimals=2, sd_decimals=2) is True
    assert grimmer_consistent(real_mean, real_sd, n=10, mean_decimals=2, sd_decimals=2) is True
    assert grimmer_consistent(real_mean, real_pop_sd, n=10, mean_decimals=2, sd_decimals=2) is True
    assert grimmer_consistent(
        real_mean, real_sem, n=10, mean_decimals=2, sd_decimals=2, is_sem=True
    ) is True

    # Impossible SD for N=10, mean=3.20 (sum=32, even -> sum_sq must be even):
    # sum_sq = 118 -> sd = sqrt((118 - 102.4)/9) = 1.3166 (1.32)
    # sum_sq = 116 -> sd = sqrt((116 - 102.4)/9) = 1.2293 (1.23)
    # So sd = 1.27 is strictly between valid even sum_sq values (116 and 118) -> IMPOSSIBLE!
    assert grimmer_consistent(3.20, 1.27, n=10, mean_decimals=2, sd_decimals=2) is False

    # Table check: 3 valid rows + 1 impossible GRIMMER row -> WARN
    grid = [
        ["Group", "N", "Mean", "SD"],
        ["A", 10, "3.20", "1.32"],
        ["B", 10, "3.20", "1.23"],
        ["C", 10, "3.20", "1.27"],  # impossible
        ["D", 10, "3.00", "1.41"],
    ]
    sh = build_sheet("grimmer.csv", Path("grimmer.csv"), None, grid)
    findings = check_grimmer_table(sh)
    assert len(findings) == 1
    assert findings[0].rule_id == "SL-STAT-005"
    assert findings[0].severity is Severity.WARN
    assert findings[0].details["failed"] == 1


def test_sprite_continuous_bounds_and_exact_integer_dp() -> None:
    # 1. Continuous [Min, Max] bounds:
    # Real continuous sample
    rng = np.random.default_rng(123456)
    vals = np.round(rng.normal(50.0, 5.0, 15), 2)
    ok, _, _ = continuous_bounds_consistent(
        round(float(vals.mean()), 2), round(float(vals.std(ddof=1)), 2),
        15, float(vals.min()), float(vals.max()), 2, 2, 2, 2,
    )
    assert ok is True

    # Impossible SD > max possible for [Min=10, Max=20, N=10, Mean=15] (max sample SD ~ 5.27)
    ok_hi, reason_hi, _ = continuous_bounds_consistent(15.00, 7.50, 10, 10.0, 20.0, 2, 2, 1, 1)
    assert ok_hi is False
    assert reason_hi is not None and "maximum" in reason_hi

    # Impossible SD < min possible for attained [Min=0, Max=100, N=10, Mean=50]
    # Min SSE = 50^2 + 50^2 = 5000 -> min pop SD = sqrt(500) = 22.36
    ok_lo, reason_lo, _ = continuous_bounds_consistent(50.00, 10.00, 10, 0.0, 100.0, 2, 2, 1, 1)
    assert ok_lo is False
    assert reason_lo is not None and "minimum" in reason_lo

    # 2. Exact integer SPRITE DP on Likert 1..5:
    # Valid Likert 1..5 sample of N=12
    lik = np.array([1, 2, 2, 3, 3, 3, 4, 4, 4, 5, 5, 5], dtype=float)
    assert sprite_integer_consistent(
        round(float(lik.mean()), 2), round(float(lik.std(ddof=1)), 2),
        12, 1, 5, 2, 2, attained=False,
    ) is True
    # Impossible: N=10 on 1..5 with Mean=4.50 -> max possible sample SD is 1.27; SD=1.80 is impossible
    assert sprite_integer_consistent(4.50, 1.80, 10, 1, 5, 2, 2, attained=False) is False

    # 3. Table test: catches both continuous-bounds impossibility and integer SPRITE impossibility
    grid_bounds = [
        ["Cond", "N", "Mean", "SD", "Min", "Max"],
        ["Ctrl", 10, "15.00", "3.10", "10.0", "20.0"],
        ["Bad", 10, "15.00", "8.50", "10.0", "20.0"],  # impossible for [10, 20]
    ]
    sh_b = build_sheet("bounds.csv", Path("bounds.csv"), None, grid_bounds)
    fb = check_sprite_table(sh_b)
    assert any(
        f.rule_id == "SL-STAT-006" and f.details["kind"] == "SUMMARY-BOUNDS-IMPOSSIBLE"
        and f.severity is Severity.HIGH
        for f in fb
    )

    grid_lik = [
        ["Item", "N", "Mean", "SD"],
        ["Q1", 12, f"{lik.mean():.2f}", f"{lik.std(ddof=1):.2f}"],
        ["Q2", 10, "4.50", "1.80"],  # impossible on 1..5
        ["Q3", 10, "3.00", "1.25"],
    ]
    sh_l = build_sheet("likert.csv", Path("likert.csv"), None, grid_lik)
    fl = check_sprite_table(sh_l, scale_min=1, scale_max=5)
    assert any(
        f.rule_id == "SL-STAT-006" and f.details["kind"] == "SPRITE-IMPOSSIBLE"
        for f in fl
    )
