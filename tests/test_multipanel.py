"""Regression tests for multi-panel Source Data layouts (stacked blocks, side-by-side panels).

Modelled on real Nature-family Source Data workbooks, where one sheet holds several
figure panels, each with its own title row, header row and shared x-axis column.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from sourcelint.detectors.duplication import detect_duplication
from sourcelint.detectors.prng import detect_trivial_patterns, is_axis_column
from sourcelint.detectors.stats import check_terminal_digits
from sourcelint.io_utils import build_sheet
from sourcelint.models import Severity


def _grid_sheet(name: str, grid: list[list[object]], file: str = "sd.xlsx"):
    return build_sheet(file, Path(file), name, grid)


def _stacked_grid(rng: np.random.Generator) -> list[list[object]]:
    """Two stacked panels: 'Figure 1a' (rows 1-7) and 'Figure 1b' (rows 9-16)."""
    a = np.round(rng.normal(50, 10, (5, 2)), 1)
    b = np.round(rng.normal(20, 5, (6, 3)), 1)
    grid: list[list[object]] = [
        [None, "Figure 1a", None, None],
        [None, "Dose", "pH 4.0", None],
    ]
    for i, dose in enumerate([1, 2, 5, 10, 20]):
        grid.append([None, dose, *a[i].tolist()])
    grid.append([None, None, None, None])
    grid.append([None, "Figure 1b", None, None])
    grid.append([None, "N", "Ref. A", "B"])
    for i in range(6):
        grid.append([None, i + 1, *b[i].tolist()])
    return grid


def test_stacked_blocks_get_their_own_headers_and_context() -> None:
    sh = _grid_sheet("Fig.1", _stacked_grid(np.random.default_rng(1)))
    cols = {(c.block, c.letter): c for c in sh.columns}
    # Block 0 (Figure 1a): replicate column D inherits the merged group label.
    assert cols[(0, "C")].header == "pH 4.0"
    assert cols[(0, "D")].header == "pH 4.0"
    assert cols[(0, "C")].context == "Figure 1a"
    # Block 1 (Figure 1b) has its own header row, not the sheet's first header.
    assert cols[(1, "C")].header == "Ref. A"
    assert cols[(1, "C")].context == "Figure 1b"
    assert cols[(1, "C")].label == "C (Figure 1b \u203a Ref. A)"
    # Header/title rows of block 1 are not data: column C of block 1 is purely numeric.
    assert cols[(1, "C")].n_numeric == 6 and cols[(1, "C")].is_numeric
    assert cols[(1, "C")].location().rows() == "11-16"
    # Columns are split by block: block 0's column C has only its 5 values.
    assert cols[(0, "C")].n_numeric == 5
    # Left-most monotonic column of each panel is recognised as the x-axis.
    assert is_axis_column(cols[(0, "B")]) and is_axis_column(cols[(1, "B")])
    # ...and is not reported as an arithmetic-progression note.
    kinds = {(f.location.column, f.details.get("kind")) for f in detect_trivial_patterns(sh)}
    assert not any(k == "PATTERN-ARITHMETIC" for _, k in kinds)


def test_shared_axis_columns_are_not_duplicates() -> None:
    """Side-by-side histogram panels sharing log-spaced bins must not be flagged."""
    rng = np.random.default_rng(7)
    bins = (1.149757 ** np.arange(40)).tolist()
    header = [None, "TMR", "Cond A", "Cond B", None, "TMR", "Cond A", "Cond B"]
    grid: list[list[object]] = [[None, "Figure S5a", None, None, None, "Figure S5b"], header]
    for i, x in enumerate(bins):
        vals = np.round(rng.random(4), 6).tolist()
        grid.append([None, x, vals[0], vals[1], None, x, vals[2], vals[3]])
    sheets = [_grid_sheet("Fig.S5", grid), _grid_sheet("Fig.S6", grid[:2] + [
        [None, r[1], *np.round(rng.random(2), 6).tolist(), None, r[5],
         *np.round(rng.random(2), 6).tolist()] for r in grid[2:]
    ])]
    findings = detect_duplication(sheets)
    assert findings == []


def test_reference_labelled_copy_is_downgraded_but_unlabelled_copy_is_high() -> None:
    rng = np.random.default_rng(3)
    series = np.round(rng.normal(30, 8, 12), 1).tolist()
    other = np.round(rng.normal(30, 8, 12), 1).tolist()

    def sheet(name: str, headers: list[str], cols: list[list[float]]):
        grid: list[list[object]] = [[None, f"Figure {name}"], [None, "N", *headers]]
        for i in range(12):
            grid.append([None, i + 1, *[c[i] for c in cols]])
        return _grid_sheet(name, grid)

    ref = detect_duplication([sheet("3b", ["0.5%"], [series]), sheet("7f", ["Ref. 0.5%"], [series])])
    assert len(ref) == 1
    assert ref[0].severity is Severity.WARN
    assert ref[0].details.get("reference_labelled") is True

    plain = detect_duplication([sheet("3b", ["0.5%"], [series]), sheet("5c", ["N/P=6"], [series])])
    assert len(plain) == 1 and plain[0].severity is Severity.HIGH

    # Generic group names such as "Control" are NOT treated as disclosed reuse.
    ctrl = detect_duplication([sheet("1", ["Control"], [series]), sheet("2", ["Control"], [series])])
    assert ctrl[0].severity is Severity.HIGH
    del other


def test_before_after_processing_pair_is_downgraded() -> None:
    rng = np.random.default_rng(5)
    yoyo = np.round(rng.normal(1000, 300, 30), 3).tolist()
    tmr_before = np.round(rng.normal(200, 50, 30), 3).tolist()
    tmr_after = np.round(np.array(tmr_before) - 0.1 * np.array(yoyo), 3).tolist()
    grid: list[list[object]] = [
        [None, "Figure S2h", None, None, None],
        [None, "Before compensation", None, "After compensation", None],
        [None, "TMR", "YOYO", "TMR", "YOYO"],
    ]
    for i in range(30):
        grid.append([None, tmr_before[i], yoyo[i], tmr_after[i], yoyo[i]])
    findings = detect_duplication([_grid_sheet("Fig.S2", grid)])
    dup = [f for f in findings if f.details.get("kind") == "DUP-COLUMN"]
    assert len(dup) == 1
    assert dup[0].severity is Severity.WARN
    assert dup[0].details.get("processing_step_pair") is True


def test_rerounded_full_column_copy_is_one_finding() -> None:
    """A column re-rounded to 7 significant digits is one whole-column near duplicate."""
    rng = np.random.default_rng(9)
    raw = rng.lognormal(5, 2, 200)
    rounded = [float(f"{v:.7g}") for v in raw]
    grid: list[list[object]] = [[None, "Left", None, "Right"]]
    grid.append([None, "TMR", None, "TMR"])
    for i in range(200):
        grid.append([None, rounded[i], None, float(raw[i])])
    findings = detect_duplication([_grid_sheet("Fig.S2", grid)])
    assert len(findings) == 1
    f = findings[0]
    assert f.details["kind"] == "DUP-NEAR" and f.details["length"] == 200
    assert "re-rounded copy" in f.message


def test_terminal_digits_skip_significant_figure_rounding() -> None:
    rng = np.random.default_rng(11)
    vals = [float(f"{v:.5g}") for v in rng.lognormal(3, 2, 500)]
    grid: list[list[object]] = [["Signal"], *[[v] for v in vals]]
    assert check_terminal_digits(_grid_sheet("S", grid)) == []
