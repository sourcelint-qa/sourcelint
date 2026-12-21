"""Unit tests for placeholder, trivial-pattern and PRNG detectors."""

from __future__ import annotations

import random
from pathlib import Path

import numpy as np

from sourcelint.detectors.prng import (
    detect_placeholders,
    detect_prng_sequences,
    detect_trivial_patterns,
)
from sourcelint.io_utils import build_sheet
from sourcelint.models import Severity


def _sheet(header: list[str], cols: list[list[object]], sheet_name: str | None = "Sheet1"):
    n = max(len(c) for c in cols)
    grid: list[list[object]] = [header]
    for r in range(n):
        grid.append([c[r] if r < len(c) else None for c in cols])
    return build_sheet("test.xlsx", Path("test.xlsx"), sheet_name, grid)


def test_placeholders_and_errors_and_sheetname() -> None:
    sh = _sheet(
        ["Sample", "Value", "Comment"],
        [
            [1, 2, 3, 4],
            [10.1, "#DIV/0!", 12.3, 13.4],
            ["ok", "TODO fill", "dummy", "test1"],
        ],
        sheet_name="draft_TODO",
    )
    findings = detect_placeholders(sh)
    assert all(f.rule_id == "SL-PRNG-002" for f in findings)
    kinds = {f.details.get("kind") for f in findings}
    assert "SHEET-FORMULA-ERROR" in kinds
    assert "PLACEHOLDER-TEXT" in kinds
    assert "PLACEHOLDER-WEAK" in kinds
    assert "PLACEHOLDER-SHEETNAME" in kinds


def test_trivial_patterns_and_sentinels() -> None:
    sh = _sheet(
        ["ConstCol", "ArithStep1", "Time (min)", "Repeated", "SentinelCol"],
        [
            [5.0] * 8,
            [10, 11, 12, 13, 14, 15, 16, 17],
            [0, 5, 10, 15, 20, 25, 30, 35],
            [1.25, 3.75, 2.50, 1.25, 3.75, 2.50, 1.25, 3.75, 2.50],
            [1.1, 1.3, 1.2, -999.0, 1.4, 1.5, 1.2, 1.3],
        ],
    )
    findings = detect_trivial_patterns(sh)
    assert all(f.rule_id == "SL-PRNG-002" for f in findings)
    by_col = {(f.location.column, f.details.get("kind")): f for f in findings}
    assert ("A (ConstCol)", "PATTERN-CONSTANT") in by_col
    assert ("B (ArithStep1)", "PATTERN-ARITHMETIC") in by_col
    assert by_col[("B (ArithStep1)", "PATTERN-ARITHMETIC")].severity is Severity.WARN
    # Exact progressions in a declared axis column (time, dose, bins) are expected: no note.
    assert ("C (Time (min))", "PATTERN-ARITHMETIC") not in by_col
    assert ("D (Repeated)", "PATTERN-REPEATED-BLOCK") in by_col
    assert by_col[("D (Repeated)", "PATTERN-REPEATED-BLOCK")].severity is Severity.WARN
    assert ("E (SentinelCol)", "PATTERN-SENTINEL") in by_col


def test_prng_numpy_default_rng_exact_and_offset() -> None:
    vals = np.round(np.random.default_rng(42).standard_normal(25)[5:20], 4).tolist()
    sh = _sheet(["Measurement"], [vals])
    findings = detect_prng_sequences(sh)
    assert len(findings) == 1
    f = findings[0]
    assert f.rule_id == "SL-PRNG-001"
    assert f.details["kind"] == "PRNG-EXACT"
    assert f.severity is Severity.HIGH
    assert f.details["seed"] == 42
    assert f.details["draw_offset"] == 5


def test_prng_legacy_numpy_linear_transform() -> None:
    vals = np.round(4.2 * np.random.RandomState(2025).rand(20) - 7.5, 5).tolist()
    sh = _sheet(["Signal"], [vals])
    findings = detect_prng_sequences(sh)
    assert len(findings) == 1
    f = findings[0]
    assert f.rule_id == "SL-PRNG-001"
    assert f.details["kind"] == "PRNG-LINEAR"
    assert f.details["seed"] == 2025
    assert f.details["pearson_r"] >= 0.9999
    assert "a" in f.evidence and "b" in f.evidence


def test_prng_python_random_gauss_and_uniform() -> None:
    r1 = random.Random(1234)
    g = [round(r1.gauss(50.0, 8.0), 4) for _ in range(15)]
    r2 = random.Random(2026)
    u = [round(r2.random(), 5) for _ in range(15)]
    sh = _sheet(["PyGauss", "PyUniform"], [g, u])
    findings = detect_prng_sequences(sh)
    by_col = {f.location.column: f for f in findings}
    assert by_col["A (PyGauss)"].rule_id == "SL-PRNG-001"
    assert by_col["A (PyGauss)"].details["kind"] == "PRNG-LINEAR"
    assert by_col["A (PyGauss)"].details["seed"] == 1234
    assert by_col["B (PyUniform)"].rule_id == "SL-PRNG-001"
    assert by_col["B (PyUniform)"].details["kind"] == "PRNG-EXACT"
    assert by_col["B (PyUniform)"].details["seed"] == 2026


def test_prng_unseeded_random_data_no_false_positive() -> None:
    rng = np.random.default_rng(987654321)
    vals = np.round(rng.normal(100.0, 15.0, 40), 3).tolist()
    sh = _sheet(["RealData"], [vals])
    assert detect_prng_sequences(sh) == []


def test_generators_self_check() -> None:
    from sourcelint.generators import self_check

    self_check()


def test_prng_matlab_r_and_java_detection() -> None:
    from sourcelint import generators as G

    # MATLAB rng default (rng(0)) randn at large offset (Hoijman-like draws 1158..1190)
    m_randn = np.round(30.0 * G.matlab_randn(0, 1300)[1158:1190], 4).tolist()
    m_rand = np.round(10.0 * G.matlab_rand(0, 50)[10:30] + 5.0, 5).tolist()
    r_norm = np.round(G.r_rnorm(123, 30)[5:25] * 2.5 + 10.0, 4).tolist()
    r_unif = np.round(G.r_runif(42, 30)[2:22], 5).tolist()
    j_gauss = np.round(G.java_random_gaussian(42, 30)[4:24] * 12.0 + 100.0, 4).tolist()

    sh = _sheet(
        ["MatlabRandn", "MatlabRand", "RRnorm", "RRunif", "JavaGauss"],
        [m_randn, m_rand, r_norm, r_unif, j_gauss],
    )
    findings = detect_prng_sequences(sh)
    by_col = {f.location.column: f for f in findings}
    assert "MATLAB rng(0); randn" in by_col["A (MatlabRandn)"].details["generator"]
    assert by_col["A (MatlabRandn)"].details["draw_offset"] == 1158
    assert "MATLAB rng(0); rand" in by_col["B (MatlabRand)"].details["generator"]
    assert "R set.seed(123); rnorm()" in by_col["C (RRnorm)"].details["generator"]
    assert "R set.seed(42); runif()" in by_col["D (RRunif)"].details["generator"]
    assert "java.util.Random(42).nextGaussian()" in by_col["E (JavaGauss)"].details["generator"]


def test_prng_rescaled_groups_row_wise_and_ties() -> None:
    # 1. One column with two separately rescaled groups from default_rng(42)
    z = np.random.default_rng(42).standard_normal(30)
    g1 = np.round(10.0 + 2.0 * z[:15], 4).tolist()
    g2 = np.round(50.0 + 5.0 * z[15:30], 4).tolist()
    # 2. Column with rounded ties in every length-8 window AND "Time" in header (non-monotonic!)
    tied = np.round(5.0 + 1.0 * np.random.RandomState(42).standard_normal(15), 2).tolist()
    tied[4] = tied[5]  # force ties
    tied[10] = tied[11]
    sh = _sheet(["RescaledGroups", "Time after injury"], [g1 + g2, tied])
    findings = detect_prng_sequences(sh)
    by_col = {f.location.column: f for f in findings}
    assert "A (RescaledGroups)" in by_col
    assert by_col["A (RescaledGroups)"].details["matched_values"] >= 28
    assert "B (Time after injury)" in by_col
    assert by_col["B (Time after injury)"].details["seed"] == 42

    # 3. Row-wise horizontal PRNG sequence across columns
    row_vals = np.round(np.random.default_rng(123).standard_normal(16) * 3.0 + 20.0, 4).tolist()
    grid = [[f"C{i}" for i in range(16)], row_vals, [float(i) for i in range(16)]]
    sh_row = build_sheet("wide.xlsx", Path("wide.xlsx"), "Wide", grid)
    row_findings = detect_prng_sequences(sh_row)
    assert len(row_findings) == 1
    assert row_findings[0].details["seed"] == 123
    assert "row 2" in row_findings[0].location.column


def test_prng_noise_curve_residual_and_ratio_and_no_fp() -> None:
    from sourcelint.detectors.prng import detect_prng_noise
    from sourcelint import generators as G

    # 1. Smooth decay curve + MATLAB rng default randn noise
    t = np.linspace(0.0, 3.0, 60)
    curve_noise = np.round(100.0 * np.exp(-t) + 0.5 * G.matlab_randn(0, 60), 5).tolist()
    # 2. Smooth curve + unknown-seed random noise -> MUST NOT flag
    rng_unknown = np.random.default_rng(987654321)
    curve_clean = np.round(100.0 * np.exp(-t) + 0.5 * rng_unknown.standard_normal(60), 5).tolist()
    # 3. Correlated column + seeded residual noise (y2 = 0.8*y1 + 2.0 + 0.5*RandomState(42).randn)
    base_col = np.round(rng_unknown.normal(50.0, 10.0, 60), 3)
    resid_col = np.round(0.8 * base_col + 2.0 + 0.5 * np.random.RandomState(42).standard_normal(60), 4)

    sh = _sheet(
        ["DecayNoise", "DecayClean", "BaseSignal", "DerivedNoise"],
        [curve_noise, curve_clean, base_col.tolist(), resid_col.tolist()],
    )
    findings = detect_prng_noise(sh)
    by_col = {f.location.column: f for f in findings}
    assert "A (DecayNoise)" in by_col
    assert by_col["A (DecayNoise)"].rule_id == "SL-PRNG-003"
    assert by_col["A (DecayNoise)"].details["kind"] == "PRNG-NOISE-CURVE"
    assert "B (DecayClean)" not in by_col
    assert "D (DerivedNoise)" in by_col
    assert by_col["D (DerivedNoise)"].rule_id == "SL-PRNG-003"
    assert by_col["D (DerivedNoise)"].details["kind"] == "PRNG-NOISE-RESIDUAL"

    # 4. Wide table: copied row with 5% multiplicative PRNG jitter
    base_row = np.round(rng_unknown.uniform(10.0, 100.0, 30), 4)
    jit_row = np.round(base_row * (1.0 + 0.05 * np.random.RandomState(42).standard_normal(30)), 5)
    grid = [[f"M{i}" for i in range(30)], base_row.tolist(), jit_row.tolist()]
    sh_wide = build_sheet("wide.xlsx", Path("wide.xlsx"), "Samples", grid)
    wide_findings = detect_prng_noise(sh_wide)
    assert any(
        f.rule_id == "SL-PRNG-003" and f.details["kind"] == "PRNG-NOISE-ROW-RATIO"
        for f in wide_findings
    )

    # 5. Correlated integer Likert 1..5 columns (low resolution) -> MUST NOT false-positive
    latent = rng_unknown.normal(3.0, 1.0, 200)
    lik1 = np.clip(np.round(latent + rng_unknown.normal(0, 0.4, 200)), 1, 5).tolist()
    lik2 = np.clip(np.round(latent + rng_unknown.normal(0, 0.4, 200)), 1, 5).tolist()
    sh_likert = _sheet(["Item1", "Item2"], [lik1, lik2])
    assert detect_prng_noise(sh_likert) == []


def test_prng_mixed_precision_stacked_segments() -> None:
    """A 5-decimal PRNG segment stacked below 7-decimal data must still match SL-PRNG-001."""
    from sourcelint.generators import r_rnorm

    rng_unknown = np.random.default_rng(777777)
    top_7dec = np.round(rng_unknown.normal(300.0, 50.0, 180), 7).tolist()
    bot_5dec = np.round(250.0 + 40.0 * r_rnorm(123, 80), 5).tolist()
    sh = _sheet(["Measurement"], [top_7dec + bot_5dec])
    findings = detect_prng_sequences(sh, seeds=(123,))
    assert any(
        f.rule_id == "SL-PRNG-001" and "R set.seed(123); rnorm()" in f.details["generator"]
        for f in findings
    )


def test_date_seeds_expansion_and_detection() -> None:
    from sourcelint.detectors.prng import expand_date_seeds

    d_range = expand_date_seeds("20250920-20250925")
    assert d_range == (20250920, 20250921, 20250922, 20250923, 20250924, 20250925)
    assert len(expand_date_seeds("2024")) == 366  # leap year

    vals = np.round(10.0 + 2.5 * np.random.default_rng(20250923).standard_normal(24), 4).tolist()
    sh = _sheet(["Sample"], [vals])
    # Default seeds do not include 20250923
    assert detect_prng_sequences(sh, seeds=(42,)) == []
    # Passing date_seeds catches it
    hits = detect_prng_sequences(sh, seeds=(42,), date_seeds=d_range)
    assert any(
        f.rule_id == "SL-PRNG-001" and f.details["seed"] == 20250923
        for f in hits
    )

