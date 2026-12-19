"""Duplicated numeric data across columns, sheets and files.

Implements two standardized rules:

* ``SL-DUP-001`` - Exact or near-identical numeric columns, subsequences, or
  whole sheets (within a sheet, across sheets, or across files), using
  vectorised 64-bit polynomial rolling hashes.
* ``SL-DUP-002`` - Shift/Scale Duplication (Copy-Shift): pairs of columns or
  subsequences (length >= 6) where ``y = x + b`` (constant offset) or
  ``y = a * x + b`` (linear transform, ``|r| >= 0.9999``), excluding pairs
  already flagged under ``SL-DUP-001``.

Every finding reports both locations with exact file/sheet/column/row ranges.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from ..io_utils import ColumnData, SheetData
from ..models import Finding, Location, Severity
from ..rules import get_rule
from .prng import column_is_trivial, find_period, rounding_tolerance

_MAX_GROUP = 50  # cap on identical-window group size (avoids quadratic blow-up)
_MAX_PAIRWISE_COLS = 250


def round_significant(values: np.ndarray, digits: int) -> np.ndarray:
    """Round each value to ``digits`` significant digits (NaN/0 preserved)."""
    out = np.array(values, dtype=np.float64, copy=True)
    finite = np.isfinite(out) & (out != 0)
    mags = np.floor(np.log10(np.abs(out[finite])))
    scale = 10.0 ** (digits - 1 - mags)
    out[finite] = np.round(out[finite] * scale) / scale
    return out


@dataclass
class DuplicateRun:
    """A maximal run of identical (quantised) values shared by two columns."""

    col_a: int
    start_a: int
    col_b: int
    start_b: int
    length: int


def _window_hashes(ids: np.ndarray, vals: np.ndarray, w: int) -> tuple[np.ndarray, np.ndarray]:
    """Return ``(hashes, valid_mask)`` for all windows of length ``w`` of one column."""
    if len(ids) < w:
        return np.empty(0, dtype=np.uint64), np.empty(0, dtype=bool)
    win_ids = sliding_window_view(ids, w)
    win_vals = sliding_window_view(vals, w)
    valid = np.all(win_ids >= 0, axis=1)
    sorted_ids = np.sort(win_ids, axis=1)
    distinct = 1 + np.count_nonzero(np.diff(sorted_ids, axis=1), axis=1)
    valid &= distinct >= min(4, w)
    with np.errstate(invalid="ignore"):
        d = np.diff(win_vals, axis=1)
        scale = np.maximum(np.abs(d[:, :1]), 1e-12)
        is_ap = np.all(np.abs(d - d[:, :1]) <= 1e-9 * scale + 1e-12, axis=1)
    valid &= ~is_ap
    powers = np.array([pow(1_000_003, w - 1 - j, 2**64) for j in range(w)], dtype=np.uint64)
    hashes = (win_ids.astype(np.uint64) * powers).sum(axis=1, dtype=np.uint64)
    return hashes, valid


def _find_runs_in_arrays(
    arrays: list[np.ndarray], min_run: int, sig_digits: int
) -> list[DuplicateRun]:
    """Find maximal shared runs (length >= ``min_run``) across float arrays."""
    if not arrays:
        return []
    quantised = [round_significant(a, sig_digits) for a in arrays]
    finite_parts = [q[np.isfinite(q)] for q in quantised if np.any(np.isfinite(q))]
    if not finite_parts:
        return []
    uniq = np.unique(np.concatenate(finite_parts))
    id_arrays: list[np.ndarray] = []
    for q in quantised:
        ids = np.full(len(q), -1, dtype=np.int64)
        fin = np.isfinite(q)
        ids[fin] = np.searchsorted(uniq, q[fin])
        id_arrays.append(ids)

    hash_list, col_list, pos_list = [], [], []
    for ci, (ids, q) in enumerate(zip(id_arrays, quantised)):
        h, valid = _window_hashes(ids, q, min_run)
        idx = np.flatnonzero(valid)
        if len(idx):
            hash_list.append(h[idx])
            col_list.append(np.full(len(idx), ci, dtype=np.int64))
            pos_list.append(idx.astype(np.int64))
    if not hash_list:
        return []
    hashes = np.concatenate(hash_list)
    cols = np.concatenate(col_list)
    poss = np.concatenate(pos_list)
    order = np.argsort(hashes, kind="stable")
    hashes, cols, poss = hashes[order], cols[order], poss[order]
    boundaries = np.flatnonzero(np.diff(hashes)) + 1
    starts = np.concatenate([[0], boundaries])
    ends = np.concatenate([boundaries, [len(hashes)]])

    diagonals: dict[tuple[int, int, int], set[int]] = defaultdict(set)
    for s, e in zip(starts, ends):
        if e - s < 2:
            continue
        members = list(zip(cols[s:e][:_MAX_GROUP].tolist(), poss[s:e][:_MAX_GROUP].tolist()))
        for i in range(len(members)):
            ca, pa = members[i]
            for j in range(i + 1, len(members)):
                cb, pb = members[j]
                if (ca, pa) > (cb, pb):
                    a_c, a_p, b_c, b_p = cb, pb, ca, pa
                else:
                    a_c, a_p, b_c, b_p = ca, pa, cb, pb
                if a_c == b_c and a_p == b_p:
                    continue
                if not np.array_equal(
                    id_arrays[a_c][a_p : a_p + min_run], id_arrays[b_c][b_p : b_p + min_run]
                ):
                    continue  # hash collision
                diagonals[(a_c, b_c, a_p - b_p)].add(a_p)

    runs: list[DuplicateRun] = []
    for (a_c, b_c, delta), positions in diagonals.items():
        ordered = sorted(positions)
        run_start = prev = ordered[0]
        for p in ordered[1:] + [None]:  # type: ignore[list-item]
            if p is not None and p == prev + 1:
                prev = p
                continue
            length = prev - run_start + min_run
            run = DuplicateRun(a_c, run_start, b_c, run_start - delta, length)
            if not (a_c == b_c and abs(delta) < length):
                runs.append(run)
            if p is not None:
                run_start = prev = p
    return runs


def find_duplicate_runs(
    columns: list[ColumnData], min_run: int = 8, sig_digits: int = 10
) -> list[DuplicateRun]:
    """Find maximal shared runs (length >= ``min_run``) between all column pairs."""
    return _find_runs_in_arrays([c.values for c in columns], min_run=min_run, sig_digits=sig_digits)


def _is_full_column(col: ColumnData, start: int, length: int) -> bool:
    idx = np.flatnonzero(col.numeric_mask)
    return len(idx) == length and idx[0] == start and idx[-1] == start + length - 1


def _sheet_key(col: ColumnData) -> tuple[str, str | None]:
    return col.file, col.sheet


def _scope_label(ca: ColumnData, cb: ColumnData, same_col: bool) -> str:
    if same_col:
        return "within the same column"
    if _sheet_key(ca) == _sheet_key(cb):
        return "within the same sheet"
    if ca.file == cb.file:
        return "across sheets of the same workbook"
    return "across different files"


def _evaluate_shift_scale(
    ca: ColumnData,
    sa: int,
    cb: ColumnData,
    sb: int,
    length: int,
    corr_threshold: float,
) -> tuple[str, float, float, float] | None:
    """Check whether ``cb[sb:sb+length]`` is a shift or linear transform of ``ca[sa:sa+length]``.

    Returns ``(transform_kind, a, b, abs_r)`` or ``None``.
    """
    xa = ca.values[sa : sa + length]
    yb = cb.values[sb : sb + length]
    if not (np.all(np.isfinite(xa)) and np.all(np.isfinite(yb))):
        return None
    if len(np.unique(xa)) < 5 or len(np.unique(yb)) < 5:
        return None

    dec_a = int(ca.decimals[sa : sa + length].max(initial=0))
    dec_b = int(cb.decimals[sb : sb + length].max(initial=0))
    tol = 2 * max(
        rounding_tolerance(dec_a, float(np.max(np.abs(xa)))),
        rounding_tolerance(dec_b, float(np.max(np.abs(yb)))),
    )

    # 1. Constant shift: y = x + b
    diff = yb - xa
    b_med = float(np.median(diff))
    shift_tol = max(tol, 1e-6 * max(float(np.ptp(xa)), 1.0))
    if abs(b_med) > tol and float(np.max(np.abs(diff - b_med))) <= shift_tol:
        return "shift", 1.0, b_med, 1.0

    # 2. Linear transform: y = a * x + b
    xc = xa - xa.mean()
    yc = yb - yb.mean()
    denom = float(np.sqrt(np.dot(xc, xc) * np.dot(yc, yc)))
    if denom <= 0:
        return None
    r = float(np.dot(xc, yc) / denom)
    if abs(r) < corr_threshold:
        return None
    a, b = (float(c) for c in np.polyfit(xa, yb, 1))
    if abs(a) < 1e-9:
        return None
    if abs(a - 1.0) <= 1e-4 and abs(b) <= tol:
        return None  # exact duplicate, handled by SL-DUP-001
    return "linear", a, b, abs(r)


def _detect_shift_scale(
    columns: list[ColumnData],
    excluded_pairs: set[tuple[int, int]],
    min_shift_run: int = 6,
    corr_threshold: float = 0.9999,
) -> list[Finding]:
    """Detect ``SL-DUP-002`` shift/scale duplications between distinct columns."""
    rule_spec = get_rule("SL-DUP-002")
    findings: list[Finding] = []
    reported_pairs: set[tuple[int, int]] = set(excluded_pairs)

    def _record(
        ia: int,
        sa: int,
        ib: int,
        sb: int,
        length: int,
        kind: str,
        a: float,
        b: float,
        abs_r: float,
    ) -> None:
        pair = (min(ia, ib), max(ia, ib))
        if pair in reported_pairs:
            return
        reported_pairs.add(pair)
        ca, cb = columns[ia], columns[ib]
        loc_a = ca.location(sa, sa + length)
        loc_b = cb.location(sb, sb + length)
        scope = _scope_label(ca, cb, same_col=False)
        if kind == "shift":
            title = "Copy-shifted numeric values (y = x + b)"
            msg = (
                f"{length} consecutive values differ from {loc_b.describe()} by a constant "
                f"offset ({scope})."
            )
            conf = 0.96 if length >= 10 else 0.88
        else:
            title = "Linearly rescaled duplicate values (y = a*x + b)"
            msg = (
                f"{length} consecutive values are a linear transform of {loc_b.describe()} "
                f"(Pearson |r| = {abs_r:.7f}, {scope})."
            )
            conf = 0.94 if length >= 10 else 0.82
        findings.append(
            Finding(
                rule_spec.rule_id,
                title,
                Severity.HIGH if length >= 8 else Severity.WARN,
                conf,
                loc_a,
                msg,
                rule_spec.recommended_action,
                related=[loc_b],
                details={
                    "kind": f"DUP-{kind.upper()}",
                    "transform": kind,
                    "length": length,
                    "pearson_r": round(abs_r, 8),
                    "scope": scope,
                },
                evidence={"a": a, "b": b},
            )
        )

    # Pass 1: Fast O(N) rolling hash on first differences -> catches constant shifts
    # (y = x + b) at any row offset.
    if min_shift_run >= 5:
        diffs = [np.diff(c.values) if len(c.values) >= 2 else np.empty(0) for c in columns]
        for run in _find_runs_in_arrays(diffs, min_run=min_shift_run - 1, sig_digits=4):
            if run.col_a == run.col_b:
                continue
            pair = (min(run.col_a, run.col_b), max(run.col_a, run.col_b))
            if pair in reported_pairs:
                continue
            length = run.length + 1
            res = _evaluate_shift_scale(
                columns[run.col_a],
                run.start_a,
                columns[run.col_b],
                run.start_b,
                length,
                corr_threshold,
            )
            if res is not None:
                kind, a, b, abs_r = res
                _record(run.col_a, run.start_a, run.col_b, run.start_b, length, kind, a, b, abs_r)

    # Pass 2: Pairwise aligned-run check for linear transforms y = a * x + b (and shifts
    # missed by rounding in diffs).
    eligible = [
        (i, c.numeric_runs(min_shift_run))
        for i, c in enumerate(columns)
        if c.n_numeric >= min_shift_run and len(np.unique(c.numeric_values())) >= 5
    ]
    if len(eligible) > _MAX_PAIRWISE_COLS:
        eligible = eligible[:_MAX_PAIRWISE_COLS]

    for idx_a in range(len(eligible)):
        ia, runs_a = eligible[idx_a]
        if not runs_a:
            continue
        sa0, ea0 = runs_a[0]
        la = ea0 - sa0
        for idx_b in range(idx_a + 1, len(eligible)):
            ib, runs_b = eligible[idx_b]
            if not runs_b or (ia, ib) in reported_pairs:
                continue
            sb0, eb0 = runs_b[0]
            lb = eb0 - sb0
            L = min(la, lb)
            if L < min_shift_run:
                continue
            res = _evaluate_shift_scale(columns[ia], sa0, columns[ib], sb0, L, corr_threshold)
            if res is not None:
                kind, a, b, abs_r = res
                _record(ia, sa0, ib, sb0, L, kind, a, b, abs_r)

    return findings


def detect_duplication(
    sheets: list[SheetData],
    min_run: int = 8,
    near_sig_digits: int = 4,
    min_shift_run: int = 6,
    shift_corr_threshold: float = 0.9999,
) -> list[Finding]:
    """Detect exact/near duplicates (``SL-DUP-001``) and shift/scale duplicates (``SL-DUP-002``).

    Covers duplicates within a sheet, across sheets of a workbook and across
    files in the scanned folder. Index-like columns (IDs, time, dose) and
    exact arithmetic progressions are excluded to avoid trivial matches.
    """
    columns = [c for s in sheets for c in s.numeric_columns() if not column_is_trivial(c)]
    periodic = [find_period(c.numeric_values()) is not None for c in columns]
    rule_dup = get_rule("SL-DUP-001")
    findings: list[Finding] = []
    dup_pairs: set[tuple[int, int]] = set()
    full_pairs: dict[tuple[tuple[str, str | None], tuple[str, str | None]], set[int]] = defaultdict(set)

    for pass_name, digits in (("exact", 10), ("near", near_sig_digits)):
        for run in find_duplicate_runs(columns, min_run=min_run, sig_digits=digits):
            pair = (min(run.col_a, run.col_b), max(run.col_a, run.col_b))
            if pass_name == "near" and pair in dup_pairs:
                continue
            if run.col_a == run.col_b and periodic[run.col_a]:
                continue  # periodic column: reported by the pattern detector instead
            ca, cb = columns[run.col_a], columns[run.col_b]
            loc_a = ca.location(run.start_a, run.start_a + run.length)
            loc_b = cb.location(run.start_b, run.start_b + run.length)
            full = _is_full_column(ca, run.start_a, run.length) and _is_full_column(
                cb, run.start_b, run.length
            )
            same_col = run.col_a == run.col_b
            scope = _scope_label(ca, cb, same_col)
            dup_pairs.add(pair)
            if pass_name == "exact":
                if full:
                    subkind, title, sev, conf = (
                        "DUP-COLUMN",
                        "Identical numeric columns",
                        Severity.HIGH,
                        0.95,
                    )
                    msg = f"All {run.length} numeric values are identical to {loc_b.describe()} ({scope})."
                    full_pairs[(_sheet_key(ca), _sheet_key(cb))].add(run.col_a)
                    full_pairs[(_sheet_key(cb), _sheet_key(ca))].add(run.col_b)
                else:
                    subkind, title = "DUP-BLOCK", "Duplicated block of values"
                    sev = Severity.HIGH if run.length >= 10 else Severity.WARN
                    conf = min(0.95, 0.6 + 0.025 * run.length)
                    msg = (
                        f"{run.length} consecutive values are identical to "
                        f"{loc_b.describe()} ({scope})."
                    )
            else:
                subkind, title, sev = "DUP-NEAR", "Near-identical values", Severity.WARN
                conf = min(0.85, 0.5 + 0.02 * run.length)
                msg = (
                    f"{run.length} consecutive values match {loc_b.describe()} after rounding "
                    f"to {digits} significant digits ({scope})."
                )
            findings.append(
                Finding(
                    rule_dup.rule_id,
                    title,
                    sev,
                    conf,
                    loc_a,
                    msg,
                    rule_dup.recommended_action,
                    related=[loc_b],
                    details={
                        "kind": subkind,
                        "length": run.length,
                        "scope": scope,
                        "pass": pass_name,
                    },
                )
            )

    # Whole-sheet duplication: every numeric column of sheet A has an identical twin in sheet B.
    numeric_by_sheet: dict[tuple[str, str | None], set[int]] = defaultdict(set)
    for i, c in enumerate(columns):
        numeric_by_sheet[_sheet_key(c)].add(i)
    for (sa, sb), dup_cols in full_pairs.items():
        if str(sa) >= str(sb):
            continue
        all_a = numeric_by_sheet[sa]
        twin = full_pairs.get((sb, sa), set())
        if len(all_a) >= 2 and dup_cols >= all_a and twin >= numeric_by_sheet[sb]:
            findings.append(
                Finding(
                    rule_dup.rule_id,
                    "Duplicated sheet data",
                    Severity.HIGH,
                    0.95,
                    Location(sa[0], sa[1]),
                    f"Every non-index numeric column ({len(all_a)}) duplicates a column in "
                    f"{Location(sb[0], sb[1]).describe()}.",
                    "Confirm both sheets are meant to contain the same dataset; if they "
                    "represent different experiments, one sheet was likely overwritten.",
                    related=[Location(sb[0], sb[1])],
                    details={"kind": "DUP-SHEET", "columns": len(all_a)},
                )
            )

    # SL-DUP-002: Shift/Scale duplication (excluding pairs already flagged as SL-DUP-001)
    non_periodic_cols = [c for c, is_p in zip(columns, periodic) if not is_p]
    idx_map = [i for i, is_p in enumerate(periodic) if not is_p]
    rev_map = {old: new for new, old in enumerate(idx_map)}
    remapped_excluded = {
        (min(rev_map[a], rev_map[b]), max(rev_map[a], rev_map[b]))
        for a, b in dup_pairs
        if a in rev_map and b in rev_map
    }
    findings.extend(
        _detect_shift_scale(
            non_periodic_cols,
            remapped_excluded,
            min_shift_run=min_shift_run,
            corr_threshold=shift_corr_threshold,
        )
    )
    return findings
