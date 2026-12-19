"""Statistical sanity checks: GRIM, summary rows, repeated error values, terminal digits.

* ``SL-STAT-001`` (:func:`check_grim_table`): GRIM test (Brown & Heathers, 2017)
  for means of integer-valued data.
* ``SL-STAT-002`` (:func:`check_summary_rows`): recomputes ``Mean``/``SD``/
  ``SEM``/``Median``/``N``/``Sum``/``Min``/``Max`` rows from raw values above.
* ``SL-STAT-003`` (:func:`check_repeated_summary_values`): flags suspiciously
  identical multi-decimal SD/SEM values or repeated ``(Mean, SD/SEM)`` tuples
  across independent groups/columns.
* ``SL-STAT-004`` (:func:`check_terminal_digits`): informational chi-square
  note on terminal digits (``N >= 50``).
"""

from __future__ import annotations

import math
import re
from collections import defaultdict

import numpy as np
from scipy import stats as sps

from ..io_utils import SheetData, column_letter
from ..models import Finding, Location, Severity
from ..rules import get_rule
from .prng import column_is_trivial, is_id_like, rounding_tolerance

_MEAN_HEADER_RE = re.compile(r"^\s*(mean|average|avg|m)\b", re.IGNORECASE)
_N_HEADER_RE = re.compile(r"^\s*(n|count|sample size)\b", re.IGNORECASE)
_ERR_HEADER_RE = re.compile(
    r"(?:^|\b)(sd|std|stdev|std\.?\s*dev\.?|sem|s\.e\.m\.?|std\.?\s*err(?:or)?|"
    r"standard\s+(?:deviation|error))(?:\b|$)",
    re.IGNORECASE,
)


# --------------------------------------------------------------------------- #
# SL-STAT-001: GRIM
# --------------------------------------------------------------------------- #
def grim_consistent(mean: float, n: int, decimals: int, n_items: int = 1) -> bool:
    """Return True if ``mean`` is achievable as ``integer_sum / (n * n_items)``.

    Args:
        mean: Reported mean, as printed.
        n: Sample size (must be a positive integer).
        decimals: Number of decimals the mean is reported with.
        n_items: Items per participant for multi-item integer scales.

    Raises:
        ValueError: If ``n`` or ``n_items`` is not positive or ``decimals`` < 0.
    """
    if n <= 0 or n_items <= 0:
        raise ValueError("n and n_items must be positive")
    if decimals < 0:
        raise ValueError("decimals must be >= 0")
    units = n * n_items
    tol = 0.5 * 10.0 ** (-decimals) + 1e-9
    centre = mean * units
    for total in range(math.floor(centre) - 1, math.ceil(centre) + 2):
        if abs(total / units - mean) <= tol:
            return True
    return False


def grim_applicable(n: int, decimals: int, n_items: int = 1) -> bool:
    """GRIM is only informative when ``n * n_items < 10 ** decimals``."""
    return decimals >= 1 and n * n_items < 10**decimals


def check_grim_table(sheet: SheetData, n_items: int = 1) -> list[Finding]:
    """Apply GRIM (``SL-STAT-001``) to tables with ``Mean`` and ``N`` columns."""
    n_cols = [c for c in sheet.columns if c.header and _N_HEADER_RE.match(c.header)]
    mean_cols = [c for c in sheet.columns if c.header and _MEAN_HEADER_RE.match(c.header)]
    if not n_cols or not mean_cols:
        return []
    rule_spec = get_rule("SL-STAT-001")
    n_col = n_cols[0]
    findings: list[Finding] = []
    for mcol in mean_cols:
        if mcol is n_col:
            continue
        tested: list[int] = []
        failed: list[int] = []
        for i in range(len(mcol.values)):
            mean, nval = mcol.values[i], n_col.values[i]
            if not (np.isfinite(mean) and np.isfinite(nval)) or nval <= 0 or nval % 1:
                continue
            dec = int(mcol.decimals[i])
            if not grim_applicable(int(nval), dec, n_items):
                continue
            tested.append(i)
            if not grim_consistent(float(mean), int(nval), dec, n_items):
                failed.append(i)
        if not failed:
            continue
        rows = [int(mcol.row_numbers[i]) for i in failed]
        mostly_failing = len(tested) >= 4 and len(failed) / len(tested) > 0.5
        findings.append(
            Finding(
                rule_spec.rule_id,
                rule_spec.title,
                Severity.INFO if mostly_failing else Severity.WARN,
                0.3 if mostly_failing else 0.65,
                mcol.location(failed[0], failed[-1] + 1),
                f"{len(failed)} of {len(tested)} testable means (rows "
                f"{', '.join(map(str, rows[:10]))}) cannot arise from integer data with the "
                f"reported N ('{n_col.name}')"
                + (" - most rows fail, so the data are probably not integer-valued."
                   if mostly_failing else "."),
                rule_spec.recommended_action,
                details={
                    "tested": len(tested),
                    "failed": len(failed),
                    "n_items": n_items,
                    "n_column": n_col.label,
                },
            )
        )
    return findings


# --------------------------------------------------------------------------- #
# SL-STAT-002: Summary rows
# --------------------------------------------------------------------------- #
def _candidates(kind: str, raw: np.ndarray) -> list[float]:
    """Acceptable recomputed values for a summary kind (several SD conventions)."""
    n = len(raw)
    if kind == "mean":
        return [float(np.mean(raw))]
    if kind == "median":
        return [float(np.median(raw))]
    if kind == "sum":
        return [float(np.sum(raw))]
    if kind == "n":
        return [float(n)]
    if kind == "min":
        return [float(np.min(raw))]
    if kind == "max":
        return [float(np.max(raw))]
    if kind == "sd":
        return [float(np.std(raw, ddof=1)), float(np.std(raw, ddof=0))]
    if kind == "sem":
        return [
            float(np.std(raw, ddof=1) / math.sqrt(n)),
            float(np.std(raw, ddof=0) / math.sqrt(n)),
        ]
    return []


_KIND_NAMES = {
    "mean": "mean",
    "sd": "SD",
    "sem": "SEM",
    "median": "median",
    "n": "N",
    "sum": "sum",
    "min": "minimum",
    "max": "maximum",
}


def check_summary_rows(sheet: SheetData) -> list[Finding]:
    """Verify summary rows (``SL-STAT-002``) against the raw values above them."""
    if not sheet.summary_rows or not sheet.columns:
        return []
    rule_spec = get_rule("SL-STAT-002")
    row_numbers = sheet.columns[0].row_numbers
    findings: list[Finding] = []
    boundary, prev = 0, 0
    for sr in sorted(sheet.summary_rows, key=lambda s: s.row_number):
        if np.any((row_numbers > prev) & (row_numbers < sr.row_number)):
            boundary = prev
        prev = sr.row_number
        block = (row_numbers > boundary) & (row_numbers < sr.row_number)
        for ci, reported in sorted(sr.values.items()):
            col = sheet.column_by_index(ci)
            if col is None:
                continue
            mask = block & col.numeric_mask
            raw = col.values[mask]
            if len(raw) < (1 if sr.kind == "n" else 2):
                continue
            cands = _candidates(sr.kind, raw)
            if not cands:
                continue
            dec = sr.decimals.get(ci, 0)
            tol = max(rounding_tolerance(dec, reported), 1e-9 * abs(reported))
            if any(abs(reported - c) <= tol for c in cands):
                continue
            idx = np.flatnonzero(mask)
            ref = cands[0]
            rel = abs(reported - ref) / abs(ref) * 100 if ref != 0 else float("inf")
            high = sr.kind in ("mean", "sum", "n")
            name = _KIND_NAMES.get(sr.kind, sr.kind)
            loc = col.location(int(idx[0]), int(idx[-1]) + 1)
            findings.append(
                Finding(
                    rule_spec.rule_id,
                    f"Summary row ({name}) does not match raw data",
                    Severity.HIGH if high else Severity.WARN,
                    0.9 if high else 0.8,
                    loc,
                    f"Reported {name} in row {sr.row_number} (label '{sr.label}') does not match "
                    f"the {name} of the {len(raw)} values in rows {loc.rows()}"
                    + (f" (relative difference {rel:.2g}%)." if math.isfinite(rel) else "."),
                    rule_spec.recommended_action,
                    details={
                        "summary_row": sr.row_number,
                        "kind": sr.kind,
                        "n_raw": len(raw),
                        "relative_difference_pct": round(rel, 4) if math.isfinite(rel) else None,
                    },
                    evidence={"reported": reported, "recomputed": cands},
                )
            )
    return findings


# --------------------------------------------------------------------------- #
# SL-STAT-003: Repeated summary / error values
# --------------------------------------------------------------------------- #
def _is_multi_decimal_non_trivial(value: float, decimals: int) -> bool:
    """True for positive values with >= 2 decimals and >= 3 significant digits."""
    if not math.isfinite(value) or value <= 0 or decimals < 2:
        return False
    scaled = round(abs(value) * (10**decimals))
    return scaled >= 100 and (scaled % 10 != 0 or decimals >= 3)


def check_repeated_summary_values(sheets: list[SheetData]) -> list[Finding]:
    """Flag repeated multi-decimal SD/SEM summary values or (Mean, SD/SEM) tuples (``SL-STAT-003``).

    Covers two common patterns in Source Data:
    1. Identical multi-decimal SD or SEM values appearing in summary rows
       across independent columns/sheets.
    2. Identical multi-decimal SD/SEM values or ``(Mean, SD/SEM)`` tuples
       appearing in multiple rows of a summary table (columns titled ``SD``/``SEM``).
    """
    rule_spec = get_rule("SL-STAT-003")
    findings: list[Finding] = []

    # 1. Summary rows (kind in {"sd", "sem"}) across all sheets/columns
    # Map (kind, value_key) -> list of (Location, raw_signature_or_None, value, decimals)
    sr_buckets: dict[tuple[str, str], list[tuple[Location, bytes | None, float, int]]] = defaultdict(
        list
    )
    for sh in sheets:
        for sr in sh.summary_rows:
            if sr.kind not in ("sd", "sem"):
                continue
            for ci, val in sorted(sr.values.items()):
                dec = sr.decimals.get(ci, 0)
                if not _is_multi_decimal_non_trivial(val, dec):
                    continue
                col = sh.column_by_index(ci)
                col_label = col.label if col is not None else column_letter(ci)
                raw_sig: bytes | None = None
                if col is not None and col.n_numeric >= 2:
                    raw_sig = np.round(col.numeric_values(), 6).tobytes()
                loc = Location(sh.file, sh.sheet, col_label, sr.row_number, sr.row_number)
                key = f"{val:.6f}".rstrip("0").rstrip(".")
                sr_buckets[(sr.kind, key)].append((loc, raw_sig, val, dec))

    for (kind, _key), entries in sorted(sr_buckets.items()):
        if len(entries) < 2:
            continue
        # Deduplicate entries whose underlying raw columns are byte-identical (already SL-DUP-001)
        unique_groups: list[tuple[Location, float, int]] = []
        seen_sigs: set[bytes] = set()
        for loc, raw_sig, val, dec in entries:
            if raw_sig is not None:
                if raw_sig in seen_sigs:
                    continue
                seen_sigs.add(raw_sig)
            unique_groups.append((loc, val, dec))
        if len(unique_groups) < 2:
            continue
        first_loc, sample_val, dec = unique_groups[0]
        others = [loc for loc, _, _ in unique_groups[1:]]
        name = _KIND_NAMES.get(kind, kind.upper())
        findings.append(
            Finding(
                rule_spec.rule_id,
                f"Repeated {name} summary value across independent groups",
                Severity.WARN,
                0.85 if dec >= 3 or len(unique_groups) >= 3 else 0.72,
                first_loc,
                f"Identical multi-decimal {name} value ({dec} decimals) appears in "
                f"{len(unique_groups)} independent group(s): "
                f"{', '.join(loc.describe() for loc in [first_loc, *others[:4]])}.",
                rule_spec.recommended_action,
                related=others,
                details={
                    "kind": f"REPEATED-{kind.upper()}",
                    "count": len(unique_groups),
                    "decimals": dec,
                },
                evidence={"value": sample_val},
            )
        )

    # 2. Summary-table columns (e.g. Group | N | Mean | SD/SEM)
    for sh in sheets:
        err_cols = [
            c for c in sh.numeric_columns() if c.header and _ERR_HEADER_RE.search(c.header)
        ]
        mean_cols = [
            c for c in sh.numeric_columns() if c.header and _MEAN_HEADER_RE.match(c.header)
        ]
        for ecol in err_cols:
            if column_is_trivial(ecol):
                continue
            val_rows: dict[str, list[tuple[int, float, int]]] = defaultdict(list)
            for i in np.flatnonzero(ecol.numeric_mask):
                val = float(ecol.values[i])
                dec = int(ecol.decimals[i])
                if not _is_multi_decimal_non_trivial(val, dec):
                    continue
                key = f"{val:.6f}".rstrip("0").rstrip(".")
                val_rows[key].append((int(ecol.row_numbers[i]), val, dec))

            # Check repeated (Mean, SD/SEM) tuples first if a Mean column exists
            tuple_flagged_rows: set[int] = set()
            if mean_cols:
                mcol = mean_cols[0]
                tup_rows: dict[tuple[str, str], list[tuple[int, float, float]]] = defaultdict(list)
                for i in np.flatnonzero(ecol.numeric_mask & mcol.numeric_mask):
                    mv, ev = float(mcol.values[i]), float(ecol.values[i])
                    mdec, edec = int(mcol.decimals[i]), int(ecol.decimals[i])
                    if mdec >= 2 and edec >= 2 and ev > 0:
                        mkey = f"{mv:.6f}".rstrip("0").rstrip(".")
                        ekey = f"{ev:.6f}".rstrip("0").rstrip(".")
                        tup_rows[(mkey, ekey)].append((int(ecol.row_numbers[i]), mv, ev))
                for _tkey, hits in sorted(tup_rows.items()):
                    if len(hits) < 2:
                        continue
                    rows = [h[0] for h in hits]
                    tuple_flagged_rows.update(rows)
                    loc = Location(sh.file, sh.sheet, ecol.label, rows[0], rows[-1])
                    findings.append(
                        Finding(
                            rule_spec.rule_id,
                            "Repeated (Mean, SD/SEM) summary tuple",
                            Severity.WARN,
                            0.9,
                            loc,
                            f"Identical multi-decimal ({mcol.name}, {ecol.name}) pair repeats "
                            f"across {len(rows)} rows ({', '.join(map(str, rows[:10]))}).",
                            rule_spec.recommended_action,
                            details={
                                "kind": "REPEATED-MEAN-ERR-TUPLE",
                                "count": len(rows),
                                "rows": rows[:10],
                                "mean_column": mcol.label,
                            },
                            evidence={"mean": hits[0][1], "error": hits[0][2]},
                        )
                    )

            for _key, hits in sorted(val_rows.items()):
                unflagged = [h for h in hits if h[0] not in tuple_flagged_rows]
                if len(unflagged) < 2:
                    continue
                rows = [h[0] for h in unflagged]
                dec = max(h[2] for h in unflagged)
                # Require >= 3 decimals or >= 3 repeats in a single error column to reduce noise
                if dec < 3 and len(rows) < 3:
                    continue
                loc = Location(sh.file, sh.sheet, ecol.label, rows[0], rows[-1])
                findings.append(
                    Finding(
                        rule_spec.rule_id,
                        "Repeated multi-decimal SD/SEM value",
                        Severity.WARN,
                        0.8 if len(rows) >= 3 else 0.7,
                        loc,
                        f"Identical {dec}-decimal error value in '{ecol.name}' repeats across "
                        f"{len(rows)} rows ({', '.join(map(str, rows[:10]))}).",
                        rule_spec.recommended_action,
                        details={
                            "kind": "REPEATED-ERR-COL",
                            "count": len(rows),
                            "rows": rows[:10],
                            "decimals": dec,
                        },
                        evidence={"value": unflagged[0][1]},
                    )
                )

    return findings


# --------------------------------------------------------------------------- #
# SL-STAT-004: Terminal digits
# --------------------------------------------------------------------------- #
def terminal_digit_test(values: np.ndarray, decimals: int) -> tuple[int, float, float] | None:
    """Chi-square test of terminal-digit uniformity.

    Returns ``(n_used, p_nonuniform, p_too_uniform)`` or ``None``.
    """
    if decimals < 0 or decimals > 6:
        return None
    ints = np.round(np.abs(values) * 10.0**decimals).astype(np.int64)
    ints = ints[ints >= 100]
    if len(ints) == 0:
        return None
    counts = np.bincount(ints % 10, minlength=10)
    res = sps.chisquare(counts)
    p_low = float(sps.chi2.cdf(res.statistic, df=9))
    return int(len(ints)), float(res.pvalue), p_low


def check_terminal_digits(
    sheet: SheetData, min_n: int = 50, alpha: float = 1e-4
) -> list[Finding]:
    """Informational note (``SL-STAT-004``) when terminal digits are strongly (non-)uniform."""
    rule_spec = get_rule("SL-STAT-004")
    findings: list[Finding] = []
    for col in sheet.numeric_columns():
        if col.n_numeric < min_n or is_id_like(col.header) or column_is_trivial(col):
            continue
        v = col.numeric_values()
        dec = int(col.decimals[col.numeric_mask].max(initial=0))
        res = terminal_digit_test(v, dec)
        if res is None or res[0] < min_n:
            continue
        n_used, p_dev, p_uniform = res
        if p_dev < alpha:
            msg = (
                f"Terminal digits of {n_used} values deviate from uniform "
                f"(chi-square p = {p_dev:.1e})."
            )
        elif p_uniform < alpha:
            msg = (
                f"Terminal digits of {n_used} values are unusually uniform "
                f"(lower-tail chi-square p = {p_uniform:.1e})."
            )
        else:
            continue
        findings.append(
            Finding(
                rule_spec.rule_id,
                rule_spec.title,
                Severity.INFO,
                0.3,
                col.location(),
                msg,
                rule_spec.recommended_action,
                details={
                    "n": n_used,
                    "p_nonuniform": p_dev,
                    "p_too_uniform": p_uniform,
                    "decimals": dec,
                },
            )
        )
    return findings
