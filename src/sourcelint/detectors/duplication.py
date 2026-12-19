"""Duplicated numeric data across columns, sheets and files (v0.3).

Implements two standardized rules with anti-false-positive guards and
Union-Find clustering:

* ``SL-DUP-001`` - Exact or near-identical numeric columns, subsequences, or
  whole sheets (within a sheet, across sheets, or across files), using
  vectorised 64-bit polynomial rolling hashes and Union-Find clustering.
* ``SL-DUP-002`` - Shift/Scale Duplication (Copy-Shift): pairs or clusters of
  columns/subsequences (length >= 6) where ``y = x + b`` (constant offset) or
  ``y = a * x + b`` (linear transform, ``|r| >= 0.9999``), excluding pairs
  already flagged under ``SL-DUP-001``.

Anti-false-positive guards (v0.3):
* Independent axis / metadata columns (e.g., ``Histogram bin center``,
  ``t (ms)``, ``Wavelength``, ``pH``, ``Conc``, ``Pixel``, ``Frame``) are
  excluded from duplication checks.
* Strict arithmetic progressions (at column or subsequence level) are never
  emitted as ``HIGH`` duplication or linear-transform findings.
* Long columns (``N > 1000``) require longer partial subsequence matches
  (``>= 20`` values) with sufficient uniqueness (``>= 50%`` distinct values).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Hashable, TypeVar

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from ..io_utils import ColumnData, SheetData
from ..models import Finding, Location, Severity
from ..rules import get_rule
from .prng import (
    column_is_trivial,
    find_period,
    is_arithmetic_sequence,
    is_axis_or_metadata_header,
    rounding_tolerance,
)

_MAX_GROUP = 50  # cap on identical-window group size (avoids quadratic blow-up)
_MAX_PAIRWISE_COLS = 250
_LONG_COL_THRESHOLD = 1000
_LONG_COL_MIN_RUN = 20

_T = TypeVar("_T", bound=Hashable)


class _UnionFind:
    """Disjoint-set structure for clustering connected duplicate components."""

    def __init__(self) -> None:
        self._parent: dict[Hashable, Hashable] = {}

    def find(self, x: _T) -> _T:
        if x not in self._parent:
            self._parent[x] = x
            return x
        root = x
        while self._parent[root] != root:
            root = self._parent[root]  # type: ignore[assignment]
        cur = x
        while self._parent[cur] != root:
            nxt = self._parent[cur]
            self._parent[cur] = root
            cur = nxt  # type: ignore[assignment]
        return root

    def union(self, a: _T, b: _T) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self._parent[rb] = ra

    def components(self) -> list[list[Hashable]]:
        groups: dict[Hashable, list[Hashable]] = defaultdict(list)
        for node in self._parent:
            groups[self.find(node)].append(node)
        return list(groups.values())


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


def _is_high_overlap(ca: ColumnData, cb: ColumnData, length: int) -> bool:
    min_n = min(ca.n_numeric, cb.n_numeric)
    return min_n > 0 and length >= 0.8 * min_n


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


def _cluster_scope(cols: list[ColumnData]) -> str:
    files = {c.file for c in cols}
    if len(files) > 1:
        return "across different files"
    sheets = {_sheet_key(c) for c in cols}
    if len(sheets) > 1:
        return "across sheets of the same workbook"
    if len({id(c) for c in cols}) == 1:
        return "within the same column"
    return "within the same sheet"


def _subsequence_passes_guards(
    ca: ColumnData,
    start_a: int,
    cb: ColumnData,
    start_b: int,
    length: int,
    long_col_threshold: int = _LONG_COL_THRESHOLD,
    long_col_min_run: int = _LONG_COL_MIN_RUN,
) -> bool:
    """Return True if a matched run passes arithmetic and long-column entropy guards."""
    vals_a = ca.values[start_a : start_a + length]
    vals_b = cb.values[start_b : start_b + length]
    if is_arithmetic_sequence(vals_a) or is_arithmetic_sequence(vals_b):
        return False

    # Whole-column or >=80% overlap matches always pass (unless arithmetic above)
    if _is_high_overlap(ca, cb, length):
        return True

    # Adaptive guard for partial subsequences inside long columns (N > 1000)
    if max(ca.n_numeric, cb.n_numeric) > long_col_threshold:
        if length < long_col_min_run:
            return False
        distinct_ratio = len(np.unique(vals_a)) / max(len(vals_a), 1)
        if distinct_ratio < 0.5:
            return False
        max_dec = int(ca.decimals[start_a : start_a + length].max(initial=0))
        if max_dec == 0 and float(np.ptp(vals_a)) <= 20.0:
            return False
    return True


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
    if is_arithmetic_sequence(xa) or is_arithmetic_sequence(yb):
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
    long_col_threshold: int = _LONG_COL_THRESHOLD,
    long_col_min_run: int = _LONG_COL_MIN_RUN,
) -> list[Finding]:
    """Detect ``SL-DUP-002`` shift/scale duplications with Union-Find clustering."""
    rule_spec = get_rule("SL-DUP-002")
    seen_pairs: set[tuple[int, int]] = set(excluded_pairs)

    # Full/high-overlap matches are clustered by column via Union-Find;
    # partial subsequence matches are clustered by (col, start, length).
    full_uf = _UnionFind()
    full_edges: list[tuple[int, int, int, int, int, str, float, float, float]] = []
    partial_edges: list[tuple[int, int, int, int, int, str, float, float, float]] = []

    def _add_match(
        ia: int, sa: int, ib: int, sb: int, length: int,
        kind: str, a: float, b: float, abs_r: float,
    ) -> None:
        pair = (min(ia, ib), max(ia, ib))
        if pair in seen_pairs:
            return
        if not _subsequence_passes_guards(
            columns[ia], sa, columns[ib], sb, length, long_col_threshold, long_col_min_run
        ):
            return
        seen_pairs.add(pair)
        edge = (ia, sa, ib, sb, length, kind, a, b, abs_r)
        if _is_high_overlap(columns[ia], columns[ib], length):
            full_uf.union(ia, ib)
            full_edges.append(edge)
        else:
            partial_edges.append(edge)

    # Pass 1: Fast O(N) rolling hash on first differences -> constant shifts at any row offset
    if min_shift_run >= 5:
        diffs = [np.diff(c.values) if len(c.values) >= 2 else np.empty(0) for c in columns]
        for run in _find_runs_in_arrays(diffs, min_run=min_shift_run - 1, sig_digits=4):
            if run.col_a == run.col_b:
                continue
            pair = (min(run.col_a, run.col_b), max(run.col_a, run.col_b))
            if pair in seen_pairs:
                continue
            length = run.length + 1
            res = _evaluate_shift_scale(
                columns[run.col_a], run.start_a, columns[run.col_b], run.start_b,
                length, corr_threshold,
            )
            if res is not None:
                kind, a, b, abs_r = res
                _add_match(run.col_a, run.start_a, run.col_b, run.start_b, length, kind, a, b, abs_r)

    # Pass 2: Pairwise aligned-run check for linear transforms y = a * x + b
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
            if not runs_b or (ia, ib) in seen_pairs:
                continue
            sb0, eb0 = runs_b[0]
            lb = eb0 - sb0
            L = min(la, lb)
            if L < min_shift_run:
                continue
            res = _evaluate_shift_scale(columns[ia], sa0, columns[ib], sb0, L, corr_threshold)
            if res is not None:
                kind, a, b, abs_r = res
                _add_match(ia, sa0, ib, sb0, L, kind, a, b, abs_r)

    findings: list[Finding] = []

    # Emit one grouped finding per full-column shift/scale cluster
    for comp in full_uf.components():
        members = sorted(int(c) for c in comp)
        if len(members) < 2:
            continue
        comp_set = set(members)
        comp_edges = [e for e in full_edges if e[0] in comp_set and e[2] in comp_set]
        if not comp_edges:
            continue
        rep = comp_edges[0]
        _, sa, _, sb, length, kind, a, b, abs_r = rep
        cols = [columns[m] for m in members]
        locs = [c.location() for c in cols]
        scope = _cluster_scope(cols)
        if len(members) == 2:
            if kind == "shift":
                title = "Copy-shifted numeric values (y = x + b)"
                msg = (
                    f"{length} consecutive values differ from {locs[1].describe()} by a constant "
                    f"offset ({scope})."
                )
            else:
                title = "Linearly rescaled duplicate values (y = a*x + b)"
                msg = (
                    f"{length} consecutive values are a linear transform of {locs[1].describe()} "
                    f"(Pearson |r| = {abs_r:.7f}, {scope})."
                )
        else:
            shown = ", ".join(loc.describe() for loc in locs[:5])
            extra = f" (+{len(locs) - 5} more)" if len(locs) > 5 else ""
            title = (
                "Cluster of copy-shifted columns (y = x + b)"
                if kind == "shift"
                else "Cluster of linearly related columns (y = a*x + b)"
            )
            msg = (
                f"Cluster of {len(members)} columns related by "
                + ("constant offset" if kind == "shift" else f"linear transform (|r| >= {corr_threshold})")
                + f" ({length} values, {scope}): {shown}{extra}."
            )
        findings.append(
            Finding(
                rule_spec.rule_id,
                title,
                Severity.HIGH if length >= 8 else Severity.WARN,
                0.96 if kind == "shift" and length >= 10 else 0.88,
                locs[0],
                msg,
                rule_spec.recommended_action,
                related=locs[1:],
                details={
                    "kind": f"DUP-{kind.upper()}",
                    "transform": kind,
                    "cluster_size": len(members),
                    "length": length,
                    "pearson_r": round(abs_r, 8),
                    "scope": scope,
                },
                evidence={"a": a, "b": b},
            )
        )

    # Emit partial subsequence shift/scale matches (clustered by segment)
    part_uf = _UnionFind()
    for ia, sa, ib, sb, length, *_ in partial_edges:
        part_uf.union((ia, sa, length), (ib, sb, length))
    for comp in part_uf.components():
        segs = sorted(comp)  # type: ignore[type-var]
        if len(segs) < 2:
            continue
        seg_set = set(segs)
        comp_edges = [
            e for e in partial_edges
            if (e[0], e[1], e[4]) in seg_set and (e[2], e[3], e[4]) in seg_set
        ]
        if not comp_edges:
            continue
        _, _, _, _, length, kind, a, b, abs_r = comp_edges[0]
        locs = [columns[c].location(s, s + ln) for c, s, ln in segs]
        scope = _cluster_scope([columns[c] for c, _, _ in segs])
        if len(segs) == 2:
            title = (
                "Copy-shifted numeric values (y = x + b)"
                if kind == "shift"
                else "Linearly rescaled duplicate values (y = a*x + b)"
            )
            msg = (
                f"{length} consecutive values differ from {locs[1].describe()} by a constant "
                f"offset ({scope})."
                if kind == "shift"
                else f"{length} consecutive values are a linear transform of {locs[1].describe()} "
                f"(Pearson |r| = {abs_r:.7f}, {scope})."
            )
        else:
            shown = ", ".join(loc.describe() for loc in locs[:5])
            extra = f" (+{len(locs) - 5} more)" if len(locs) > 5 else ""
            title = "Cluster of copy-shifted subsequences"
            msg = (
                f"Cluster of {len(segs)} subsequences ({length} values each, {scope}): "
                f"{shown}{extra}."
            )
        findings.append(
            Finding(
                rule_spec.rule_id,
                title,
                Severity.HIGH if length >= 8 else Severity.WARN,
                0.92 if length >= 10 else 0.82,
                locs[0],
                msg,
                rule_spec.recommended_action,
                related=locs[1:],
                details={
                    "kind": f"DUP-{kind.upper()}",
                    "transform": kind,
                    "cluster_size": len(segs),
                    "length": length,
                    "pearson_r": round(abs_r, 8),
                    "scope": scope,
                },
                evidence={"a": a, "b": b},
            )
        )

    return findings


def detect_duplication(
    sheets: list[SheetData],
    min_run: int = 8,
    near_sig_digits: int = 4,
    min_shift_run: int = 6,
    shift_corr_threshold: float = 0.9999,
    long_col_threshold: int = _LONG_COL_THRESHOLD,
    long_col_min_run: int = _LONG_COL_MIN_RUN,
) -> list[Finding]:
    """Detect exact/near duplicates (``SL-DUP-001``) and shift/scale duplicates (``SL-DUP-002``).

    Axis/metadata columns and strict arithmetic progressions are excluded.
    Connected duplicate components are collapsed via Union-Find so each
    cluster emits a single grouped finding.
    """
    columns = [
        c
        for s in sheets
        for c in s.numeric_columns()
        if not column_is_trivial(c)
        and not is_axis_or_metadata_header(c.header)
        and not is_arithmetic_sequence(c.numeric_values())
    ]
    periodic = [find_period(c.numeric_values()) is not None for c in columns]
    rule_dup = get_rule("SL-DUP-001")
    findings: list[Finding] = []
    dup_pairs: set[tuple[int, int]] = set()
    full_pairs: dict[tuple[tuple[str, str | None], tuple[str, str | None]], set[int]] = defaultdict(
        set
    )

    # Union-Find structures for exact full-column, exact block, and near-duplicate clusters
    col_uf = _UnionFind()
    col_lengths: dict[int, int] = {}
    block_uf = _UnionFind()
    near_uf = _UnionFind()

    for pass_name, digits in (("exact", 10), ("near", near_sig_digits)):
        for run in find_duplicate_runs(columns, min_run=min_run, sig_digits=digits):
            pair = (min(run.col_a, run.col_b), max(run.col_a, run.col_b))
            if pass_name == "near" and pair in dup_pairs:
                continue
            if run.col_a == run.col_b and periodic[run.col_a]:
                continue  # periodic column: reported by the pattern detector instead
            ca, cb = columns[run.col_a], columns[run.col_b]
            if not _subsequence_passes_guards(
                ca, run.start_a, cb, run.start_b, run.length, long_col_threshold, long_col_min_run
            ):
                continue

            dup_pairs.add(pair)
            full = _is_full_column(ca, run.start_a, run.length) and _is_full_column(
                cb, run.start_b, run.length
            )
            if pass_name == "exact":
                if full:
                    col_uf.union(run.col_a, run.col_b)
                    col_lengths[run.col_a] = run.length
                    col_lengths[run.col_b] = run.length
                    full_pairs[(_sheet_key(ca), _sheet_key(cb))].add(run.col_a)
                    full_pairs[(_sheet_key(cb), _sheet_key(ca))].add(run.col_b)
                else:
                    block_uf.union(
                        (run.col_a, run.start_a, run.length),
                        (run.col_b, run.start_b, run.length),
                    )
            else:
                near_uf.union(
                    (run.col_a, run.start_a, run.length),
                    (run.col_b, run.start_b, run.length),
                )

    # Emit one grouped finding per exact full-column cluster
    for comp in col_uf.components():
        members = sorted(int(ci) for ci in comp)
        if len(members) < 2:
            continue
        cols = [columns[ci] for ci in members]
        locs = [c.location() for c in cols]
        length = col_lengths.get(members[0], cols[0].n_numeric)
        scope = _cluster_scope(cols)
        if len(members) == 2:
            title = "Identical numeric columns"
            msg = f"All {length} numeric values are identical to {locs[1].describe()} ({scope})."
        else:
            shown = ", ".join(loc.describe() for loc in locs[:5])
            extra = f" (+{len(locs) - 5} more)" if len(locs) > 5 else ""
            title = f"Cluster of {len(members)} identical numeric columns"
            msg = (
                f"{len(members)} columns share all {length} identical numeric values "
                f"({scope}): {shown}{extra}."
            )
        findings.append(
            Finding(
                rule_dup.rule_id,
                title,
                Severity.HIGH,
                0.95,
                locs[0],
                msg,
                rule_dup.recommended_action,
                related=locs[1:],
                details={
                    "kind": "DUP-COLUMN",
                    "cluster_size": len(members),
                    "length": length,
                    "scope": scope,
                    "pass": "exact",
                },
            )
        )

    # Emit one grouped finding per exact subsequence block cluster
    for comp in block_uf.components():
        segs = sorted(comp)  # type: ignore[type-var]
        if len(segs) < 2:
            continue
        cols = [columns[c] for c, _, _ in segs]
        locs = [columns[c].location(s, s + ln) for c, s, ln in segs]
        length = segs[0][2]
        scope = _cluster_scope(cols)
        high_overlap = any(
            _is_high_overlap(columns[segs[0][0]], columns[c], ln) for c, _, ln in segs[1:]
        )
        sev = Severity.HIGH if (high_overlap or length >= 10) else Severity.WARN
        conf = min(0.95, 0.6 + 0.025 * length)
        if len(segs) == 2:
            title = "Duplicated block of values"
            msg = f"{length} consecutive values are identical to {locs[1].describe()} ({scope})."
        else:
            shown = ", ".join(loc.describe() for loc in locs[:5])
            extra = f" (+{len(locs) - 5} more)" if len(locs) > 5 else ""
            title = f"Cluster of {len(segs)} duplicated blocks"
            msg = (
                f"{len(segs)} blocks share {length} identical consecutive values "
                f"({scope}): {shown}{extra}."
            )
        findings.append(
            Finding(
                rule_dup.rule_id,
                title,
                sev,
                conf,
                locs[0],
                msg,
                rule_dup.recommended_action,
                related=locs[1:],
                details={
                    "kind": "DUP-BLOCK",
                    "cluster_size": len(segs),
                    "length": length,
                    "scope": scope,
                    "pass": "exact",
                },
            )
        )

    # Emit one grouped finding per near-identical cluster
    for comp in near_uf.components():
        segs = sorted(comp)  # type: ignore[type-var]
        if len(segs) < 2:
            continue
        cols = [columns[c] for c, _, _ in segs]
        locs = [columns[c].location(s, s + ln) for c, s, ln in segs]
        length = segs[0][2]
        scope = _cluster_scope(cols)
        conf = min(0.85, 0.5 + 0.02 * length)
        if len(segs) == 2:
            title = "Near-identical values"
            msg = (
                f"{length} consecutive values match {locs[1].describe()} after rounding "
                f"to {near_sig_digits} significant digits ({scope})."
            )
        else:
            shown = ", ".join(loc.describe() for loc in locs[:5])
            extra = f" (+{len(locs) - 5} more)" if len(locs) > 5 else ""
            title = f"Cluster of {len(segs)} near-identical sequences"
            msg = (
                f"{len(segs)} sequences ({length} values each) match to {near_sig_digits} "
                f"significant digits ({scope}): {shown}{extra}."
            )
        findings.append(
            Finding(
                rule_dup.rule_id,
                title,
                Severity.WARN,
                conf,
                locs[0],
                msg,
                rule_dup.recommended_action,
                related=locs[1:],
                details={
                    "kind": "DUP-NEAR",
                    "cluster_size": len(segs),
                    "length": length,
                    "scope": scope,
                    "pass": "near",
                },
            )
        )

    # Whole-sheet duplication: every numeric column of sheet A has an identical twin in sheet B.
    numeric_by_sheet: dict[tuple[str, str | None], set[int]] = defaultdict(set)
    for i, c in enumerate(columns):
        numeric_by_sheet[_sheet_key(c)].add(i)
    sheet_uf = _UnionFind()
    for (sa, sb), dup_cols in full_pairs.items():
        if str(sa) >= str(sb):
            continue
        all_a = numeric_by_sheet[sa]
        twin = full_pairs.get((sb, sa), set())
        if len(all_a) >= 2 and dup_cols >= all_a and twin >= numeric_by_sheet[sb]:
            sheet_uf.union(sa, sb)
    for comp in sheet_uf.components():
        sh_keys = sorted(comp, key=str)  # type: ignore[arg-type]
        if len(sh_keys) < 2:
            continue
        locs = [Location(f, sh) for f, sh in sh_keys]
        n_cols = len(numeric_by_sheet[sh_keys[0]])
        msg = (
            f"Every non-index numeric column ({n_cols}) duplicates a column in "
            f"{locs[1].describe()}."
            if len(sh_keys) == 2
            else f"Cluster of {len(sh_keys)} sheets sharing all {n_cols} non-index numeric columns: "
            + ", ".join(loc.describe() for loc in locs[:5])
            + (f" (+{len(locs) - 5} more)." if len(locs) > 5 else ".")
        )
        findings.append(
            Finding(
                rule_dup.rule_id,
                "Duplicated sheet data",
                Severity.HIGH,
                0.95,
                locs[0],
                msg,
                "Confirm these sheets are meant to contain the same dataset; if they "
                "represent different experiments, one sheet was likely overwritten.",
                related=locs[1:],
                details={"kind": "DUP-SHEET", "cluster_size": len(sh_keys), "columns": n_cols},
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
            long_col_threshold=long_col_threshold,
            long_col_min_run=long_col_min_run,
        )
    )
    return findings
