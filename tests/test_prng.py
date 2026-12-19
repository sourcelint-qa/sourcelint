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
    assert ("C (Time (min))", "PATTERN-ARITHMETIC") in by_col
    assert by_col[("C (Time (min))", "PATTERN-ARITHMETIC")].severity is Severity.INFO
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
