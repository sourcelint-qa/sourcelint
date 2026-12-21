"""Statistical sanity checks: GRIM, GRIMMER, SPRITE, summary rows, repeated error values, terminal digits.

* ``SL-STAT-001`` (:func:`check_grim_table`): GRIM test (Brown & Heathers, 2017)
  for means of integer-valued data.
* ``SL-STAT-002`` (:func:`check_summary_rows`): recomputes ``Mean``/``SD``/
  ``SEM``/``Median``/``N``/``Sum``/``Min``/``Max`` rows from raw values above.
* ``SL-STAT-003`` (:func:`check_repeated_summary_values`): flags suspiciously
  identical multi-decimal SD/SEM values or repeated ``(Mean, SD/SEM)`` tuples
  across independent groups/columns.
* ``SL-STAT-004`` (:func:`check_terminal_digits`): informational chi-square
  note on terminal digits (``N >= 50``).
* ``SL-STAT-005`` (:func:`check_grimmer_table`): GRIMMER test (Anaya 2016;
  Allard 2018) for SD/SEM granularity and parity on integer-valued data.
* ``SL-STAT-006`` (:func:`check_sprite_table`): continuous ``[Min, Max]``
  variance-bounds impossibility test and exact integer SPRITE feasibility
  check (Heathers et al., 2018).
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any

import numpy as np
from scipy import stats as sps

from ..io_utils import SheetData, column_letter
from ..models import Finding, Location, Severity
from ..rules import get_rule
from .prng import column_is_trivial, is_axis_column, is_id_like, rounding_tolerance

#: Above this many displayed decimals, values are treated as computed (float noise).
_MAX_TERMINAL_DECIMALS = 6

_MEAN_HEADER_RE = re.compile(r"^\s*(mean|average|avg|m)\b", re.IGNORECASE)
_N_HEADER_RE = re.compile(r"^\s*(n|count|sample size)\b", re.IGNORECASE)
_ERR_HEADER_RE = re.compile(
    r"(?:^|\b)(sd|std|stdev|std\.?\s*dev\.?|sem|s\.e\.m\.?|std\.?\s*err(?:or)?|"
    r"standard\s+(?:deviation|error))(?:\b|$)",
    re.IGNORECASE,
)
_SEM_HEADER_RE = re.compile(
    r"(?:^|\b)(sem|s\.e\.m\.?|std\.?\s*err(?:or)?|standard\s+error)(?:\b|$)",
    re.IGNORECASE,
)
_MIN_HEADER_RE = re.compile(r"^\s*(min|minimum)\b", re.IGNORECASE)
_MAX_HEADER_RE = re.compile(r"^\s*(max|maximum)\b", re.IGNORECASE)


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
            col = sheet.column_by_index(ci, sr.row_number)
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
                col = sh.column_by_index(ci, sr.row_number)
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
    scaled = np.round(np.abs(values) * 10.0**decimals)
    scaled = scaled[np.isfinite(scaled) & (scaled >= 100) & (scaled < 9.2e18)]
    if len(scaled) == 0:
        return None
    digits = (scaled.astype(np.int64) % 10).astype(np.intp)
    counts = np.bincount(digits, minlength=10)
    res = sps.chisquare(counts)
    p_low = float(sps.chi2.cdf(res.statistic, df=9))
    return int(len(digits)), float(res.pvalue), p_low


def check_terminal_digits(
    sheet: SheetData, min_n: int = 50, alpha: float = 1e-4
) -> list[Finding]:
    """Informational note (``SL-STAT-004``) when terminal digits are strongly (non-)uniform."""
    rule_spec = get_rule("SL-STAT-004")
    findings: list[Finding] = []
    for col in sheet.numeric_columns():
        if col.n_numeric < min_n or is_id_like(col.header) or column_is_trivial(col):
            continue
        if is_axis_column(col):
            continue
        v = col.numeric_values()
        decs = col.decimals[col.numeric_mask]
        # Use the modal display precision; values carrying many more decimals are
        # computed quantities (ratios, normalisations) whose last digit is float noise.
        dec_vals, dec_counts = np.unique(decs, return_counts=True)
        dec = int(dec_vals[np.argmax(dec_counts)])
        if dec > _MAX_TERMINAL_DECIMALS:
            continue
        # Fixed-decimal data lose only trailing zeros (~10% of values one decimal short).
        # If far fewer values sit at the modal precision, the column was rounded to
        # significant figures (precision varies with magnitude) and the last displayed
        # digit position is not comparable across values.
        if dec > 0 and dec_counts.max() / len(decs) < 0.8:
            continue
        v = v[decs <= dec]
        # Quantised data (photon counts scaled by a constant, binned values) take only a
        # handful of distinct levels; terminal digits then carry no information.
        if len(np.unique(v)) < max(20, 0.1 * len(v)):
            continue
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


# --------------------------------------------------------------------------- #
# SL-STAT-005: GRIMMER (SD / SEM granularity & parity test)
# --------------------------------------------------------------------------- #
def _grim_valid_sums(mean: float, n: int, mean_decimals: int, n_items: int = 1) -> list[int]:
    """Return all integer scaled sums ``Y = sum(k * x_i)`` consistent with ``mean``."""
    units = n * n_items
    tol = 0.5 * 10.0 ** (-mean_decimals) + 1e-9
    centre = mean * units
    out: list[int] = []
    for total in range(math.floor(centre) - 1, math.ceil(centre) + 2):
        if abs(total / units - mean) <= tol:
            out.append(total)
    return out


def _min_int_sum_squares(n: int, total: int) -> int:
    """Minimum possible ``sum(y_i^2)`` over ``n`` integers summing to ``total``."""
    q, r = divmod(total, n)
    return (n - r) * q * q + r * (q + 1) * (q + 1)


def grimmer_applicable(
    sd: float,
    n: int,
    mean_decimals: int,
    sd_decimals: int,
    n_items: int = 1,
    *,
    is_sem: bool = False,
) -> bool:
    """True when GRIMMER has real granularity power for ``(sd, n, decimals)``.

    Requires ``n >= 2``, GRIM applicability on the mean, ``sd >= 0``, and an
    error tolerance narrow enough that fewer than 2 integer sum-of-squares
    values (i.e. < 1 parity-matched candidate on average) fall inside the
    rounding interval.
    """
    if n < 2 or n_items <= 0 or sd_decimals < 1 or not math.isfinite(sd) or sd < 0:
        return False
    if not grim_applicable(n, mean_decimals, n_items):
        return False
    tol = 0.5 * 10.0 ** (-sd_decimals) + 1e-9
    scale = math.sqrt(n) if is_sem else 1.0
    lo_sd = max(0.0, (sd - tol) * scale)
    hi_sd = (sd + tol) * scale
    span_q = (n_items * n_items) * (n - 1) * (hi_sd * hi_sd - lo_sd * lo_sd)
    return span_q < 2.0


def grimmer_consistent(
    mean: float,
    sd: float,
    n: int,
    mean_decimals: int,
    sd_decimals: int,
    n_items: int = 1,
    *,
    is_sem: bool = False,
) -> bool:
    """Return True if ``(mean, sd)`` can arise from ``n`` integer-valued scores.

    Implements the Anaya (2016) / Allard (2018) GRIMMER granularity and parity
    tests for both sample SD (``ddof=1``) and population SD (``ddof=0``), as
    well as multi-item integer scales (``n_items > 1``) and reported SEMs
    (``is_sem=True``).
    """
    if n < 2 or n_items <= 0:
        raise ValueError("n must be >= 2 and n_items must be positive")
    if mean_decimals < 0 or sd_decimals < 0:
        raise ValueError("decimals must be >= 0")
    if sd < 0 or not (math.isfinite(mean) and math.isfinite(sd)):
        return False

    sums = _grim_valid_sums(mean, n, mean_decimals, n_items)
    if not sums:
        return False

    tol_e = 0.5 * 10.0 ** (-sd_decimals) + 1e-9
    scale = math.sqrt(n) if is_sem else 1.0
    lo_sd = max(0.0, (sd - tol_e) * scale)
    hi_sd = (sd + tol_e) * scale
    k2 = n_items * n_items

    for total in sums:
        q_min = _min_int_sum_squares(n, total)
        parity = total & 1
        mean_term = (total * total) / n
        for denom in (n - 1, n):
            q_lo = max(q_min, math.ceil(k2 * denom * lo_sd * lo_sd + mean_term - 1e-9))
            q_hi = math.floor(k2 * denom * hi_sd * hi_sd + mean_term + 1e-9)
            if q_lo > q_hi:
                continue
            q_start = q_lo + ((q_lo & 1) ^ parity)
            if q_start > q_hi:
                continue
            # Check the closest parity-valid candidates around the target Q
            q_target = k2 * denom * (sd * scale) ** 2 + mean_term
            q_mid = int(round(q_target))
            q_mid = max(q_start, min(q_hi, q_mid))
            if (q_mid & 1) != parity:
                cands = [q for q in (q_mid - 1, q_mid + 1) if q_start <= q <= q_hi]
            else:
                cands = [q for q in (q_mid - 2, q_mid, q_mid + 2) if q_start <= q <= q_hi]
            if not cands:
                cands = [q_start]
            for q_val in cands:
                if n == 2:
                    # For N=2: 2*(y1^2 + y2^2) - (y1 + y2)^2 = (y1 - y2)^2 must be a square
                    disc = 2 * q_val - total * total
                    if disc < 0 or math.isqrt(disc) ** 2 != disc:
                        continue
                var = max(0.0, (q_val - mean_term) / (k2 * denom))
                cand_err = math.sqrt(var) / scale
                if abs(cand_err - sd) <= tol_e:
                    return True
    return False


def _match_summary_columns(
    sheet: SheetData,
) -> tuple[list, list, list, list, list]:
    """Identify ``N``, ``Mean``, ``SD/SEM``, ``Min``, and ``Max`` columns on a sheet."""
    n_cols = [c for c in sheet.columns if c.header and _N_HEADER_RE.match(c.header)]
    mean_cols = [c for c in sheet.columns if c.header and _MEAN_HEADER_RE.match(c.header)]
    err_cols = [c for c in sheet.columns if c.header and _ERR_HEADER_RE.search(c.header)]
    min_cols = [c for c in sheet.columns if c.header and _MIN_HEADER_RE.match(c.header)]
    max_cols = [c for c in sheet.columns if c.header and _MAX_HEADER_RE.match(c.header)]
    return n_cols, mean_cols, err_cols, min_cols, max_cols


def _pair_column(target, candidates: list):
    """Pick the nearest candidate column in the same block (preferring left/closest)."""
    same = [c for c in candidates if c is not target and c.block == target.block]
    pool = same if same else [c for c in candidates if c is not target]
    if not pool:
        return None
    return min(pool, key=lambda c: (abs(c.index - target.index), c.index))


def check_grimmer_table(sheet: SheetData, n_items: int = 1) -> list[Finding]:
    """Apply GRIMMER (``SL-STAT-005``) to summary tables with ``N``, ``Mean``, and ``SD``/``SEM``."""
    n_cols, mean_cols, err_cols, _, _ = _match_summary_columns(sheet)
    if not n_cols or not mean_cols or not err_cols:
        return []
    rule_spec = get_rule("SL-STAT-005")
    findings: list[Finding] = []

    for ecol in err_cols:
        mcol = _pair_column(ecol, mean_cols)
        ncol = _pair_column(ecol, n_cols)
        if mcol is None or ncol is None or mcol is ncol:
            continue
        is_sem = bool(ecol.header and _SEM_HEADER_RE.search(ecol.header))
        tested: list[int] = []
        failed: list[int] = []
        for i in range(min(len(ecol.values), len(mcol.values), len(ncol.values))):
            mean, err, nval = mcol.values[i], ecol.values[i], ncol.values[i]
            if not (np.isfinite(mean) and np.isfinite(err) and np.isfinite(nval)):
                continue
            if nval < 2 or nval % 1 or err < 0:
                continue
            n_int = int(nval)
            mdec = int(mcol.decimals[i])
            edec = int(ecol.decimals[i])
            if not grimmer_applicable(float(err), n_int, mdec, edec, n_items, is_sem=is_sem):
                continue
            # Skip rows that already fail GRIM (reported by SL-STAT-001)
            if not grim_consistent(float(mean), n_int, mdec, n_items):
                continue
            tested.append(i)
            if not grimmer_consistent(
                float(mean), float(err), n_int, mdec, edec, n_items, is_sem=is_sem
            ):
                failed.append(i)
        if not failed:
            continue
        rows = [int(ecol.row_numbers[i]) for i in failed]
        mostly_failing = len(tested) >= 4 and len(failed) / len(tested) > 0.5
        kind_lbl = "SEM" if is_sem else "SD"
        findings.append(
            Finding(
                rule_spec.rule_id,
                rule_spec.title,
                Severity.INFO if mostly_failing else Severity.WARN,
                0.3 if mostly_failing else 0.72,
                ecol.location(failed[0], failed[-1] + 1),
                f"{len(failed)} of {len(tested)} testable {kind_lbl} value(s) (rows "
                f"{', '.join(map(str, rows[:10]))}) cannot arise from integer data matching "
                f"'{mcol.name}' and '{ncol.name}'"
                + (" - most rows fail, so the data are probably not integer-valued."
                   if mostly_failing else "."),
                rule_spec.recommended_action,
                related=[mcol.location(failed[0], failed[-1] + 1)],
                details={
                    "tested": len(tested),
                    "failed": len(failed),
                    "error_type": kind_lbl,
                    "n_items": n_items,
                    "mean_column": mcol.label,
                    "n_column": ncol.label,
                },
            )
        )
    return findings


# --------------------------------------------------------------------------- #
# SL-STAT-006: SPRITE & continuous summary-bounds plausibility
# --------------------------------------------------------------------------- #
def _continuous_sse_max(n: int, mean: float, lo: float, hi: float) -> float:
    """Exact maximum ``sum((x_i - mean)^2)`` for ``n`` reals in ``[lo, hi]`` with mean ``mean``."""
    span = hi - lo
    if span <= 0:
        return 0.0
    total_above = n * (mean - lo)
    k = max(0, min(n, int(math.floor(total_above / span))))
    rem_above = total_above - k * span
    if k == n:
        return n * (hi - mean) ** 2
    n_lo = n - 1 - k
    x_rem = lo + rem_above
    return k * (hi - mean) ** 2 + n_lo * (lo - mean) ** 2 + (x_rem - mean) ** 2


def _continuous_sse_min_attained(n: int, mean: float, lo: float, hi: float) -> float:
    """Exact minimum ``sum((x_i - mean)^2)`` for ``n`` reals in ``[lo, hi]`` attaining ``lo`` and ``hi``."""
    if n < 2 or hi <= lo:
        return 0.0
    if n == 2:
        return 0.5 * (hi - lo) ** 2
    return (lo - mean) ** 2 + (hi - mean) ** 2 + ((lo + hi - 2.0 * mean) ** 2) / (n - 2)


def continuous_bounds_consistent(
    mean: float,
    err: float,
    n: int,
    lo: float,
    hi: float,
    mean_decimals: int,
    err_decimals: int,
    lo_decimals: int = 0,
    hi_decimals: int = 0,
    *,
    is_sem: bool = False,
    attained: bool = True,
) -> tuple[bool, str | None, tuple[float, float]]:
    """Verify whether ``(mean, err)`` is mathematically feasible for ANY real data in ``[lo, hi]``.

    Returns ``(ok, reason, (min_possible_err, max_possible_err))``.
    Holds for both continuous and integer data; checks both sample (``ddof=1``)
    and population (``ddof=0``) conventions so neither can false-positive.
    """
    if n < 2 or err < 0 or not all(math.isfinite(x) for x in (mean, err, lo, hi)):
        return False, "invalid parameter", (0.0, 0.0)
    tol_m = 0.5 * 10.0 ** (-max(mean_decimals, 0)) + 1e-9
    tol_e = 0.5 * 10.0 ** (-max(err_decimals, 0)) + 1e-9
    tol_lo = (0.5 * 10.0 ** (-max(lo_decimals, 0)) + 1e-9) if attained else 1e-12
    tol_hi = (0.5 * 10.0 ** (-max(hi_decimals, 0)) + 1e-9) if attained else 1e-12

    lo_wide = lo - tol_lo
    hi_wide = hi + tol_hi
    if lo_wide > hi_wide + 1e-9:
        return False, "Min exceeds Max", (0.0, 0.0)

    if attained:
        m_min_feas = ((n - 1) * lo_wide + hi_wide) / n
        m_max_feas = (lo_wide + (n - 1) * hi_wide) / n
    else:
        m_min_feas, m_max_feas = lo_wide, hi_wide

    m_lo = max(mean - tol_m, m_min_feas)
    m_hi = min(mean + tol_m, m_max_feas)
    if m_lo > m_hi + 1e-9:
        return False, "Mean outside feasible [Min, Max] range", (0.0, 0.0)

    scale = math.sqrt(n) if is_sem else 1.0
    # Maximum possible error (use widest [lo_wide, hi_wide] and ddof=1 for upper bound)
    mid_wide = max(m_lo, min(m_hi, 0.5 * (lo_wide + hi_wide)))
    sse_max = max(
        _continuous_sse_max(n, m, lo_wide, hi_wide) for m in (m_lo, m_hi, mid_wide)
    )
    max_err = math.sqrt(max(0.0, sse_max / (n - 1))) / scale

    # Minimum possible error (use narrowest [lo_tight, hi_tight] and ddof=0 for lower bound)
    if attained:
        lo_tight = lo + tol_lo
        hi_tight = hi - tol_hi
        if lo_tight >= hi_tight:
            min_err = 0.0
        else:
            m_lo_t = max(mean - tol_m, ((n - 1) * lo_tight + hi_tight) / n)
            m_hi_t = min(mean + tol_m, (lo_tight + (n - 1) * hi_tight) / n)
            if m_lo_t > m_hi_t:
                min_err = 0.0
            else:
                mid_t = max(m_lo_t, min(m_hi_t, 0.5 * (lo_tight + hi_tight)))
                sse_min = min(
                    _continuous_sse_min_attained(n, m, lo_tight, hi_tight)
                    for m in (m_lo_t, m_hi_t, mid_t)
                )
                min_err = math.sqrt(max(0.0, sse_min / n)) / scale
    else:
        min_err = 0.0

    if err - tol_e > max_err + 1e-9:
        return False, "SD/SEM exceeds mathematical maximum for [Min, Max]", (min_err, max_err)
    if err + tol_e < min_err - 1e-9:
        return False, "SD/SEM is below mathematical minimum for attained [Min, Max]", (min_err, max_err)
    return True, None, (min_err, max_err)


def _exact_int_sprite_dp(
    n: int, total_shifted: int, r: int, qd_lo: int, qd_hi: int, attained: bool
) -> bool:
    """Exact bitmask DP proving whether ``n`` integers in ``[0, r]`` hit sum & sum-of-squares."""
    if attained:
        if n < 2:
            return False
        rem_n = n - 2
        rem_sum = total_shifted - r
        if rem_sum < 0 or rem_sum > rem_n * r:
            return False
        dp: dict[int, int] = {r: 1 << (r * r)}
    else:
        rem_n = n
        if total_shifted < 0 or total_shifted > n * r:
            return False
        dp = {0: 1}

    sq = [v * v for v in range(r + 1)]
    for step in range(rem_n):
        left = rem_n - 1 - step
        s_min_need = max(0, total_shifted - left * r)
        s_max_need = min(total_shifted, total_shifted)
        nxt: dict[int, int] = {}
        for s, mask in dp.items():
            for v in range(r + 1):
                ns = s + v
                if ns < s_min_need or ns > s_max_need:
                    continue
                shifted = mask << sq[v]
                prev = nxt.get(ns)
                nxt[ns] = shifted if prev is None else (prev | shifted)
        dp = nxt
        if not dp:
            return False

    final_mask = dp.get(total_shifted, 0)
    if not final_mask:
        return False
    lo_bit = max(0, qd_lo)
    if lo_bit > qd_hi:
        return False
    window = (1 << (qd_hi - lo_bit + 1)) - 1
    return bool((final_mask >> lo_bit) & window)


def sprite_integer_consistent(
    mean: float,
    err: float,
    n: int,
    lo: int,
    hi: int,
    mean_decimals: int,
    err_decimals: int,
    *,
    is_sem: bool = False,
    attained: bool = False,
) -> bool:
    """Exact integer SPRITE check for ``n`` integers in ``[lo, hi]``.

    Verifies GRIM, GRIMMER, exact bounded integer variance limits, and—for
    moderate scale ranges (``n <= 40`` and ``hi - lo <= 10``)—runs an exact
    bitmask dynamic program over all integer multisets in ``[lo, hi]^n``
    (deterministic, zero false positives).
    """
    if n < 2 or hi < lo or err < 0:
        return False
    if lo == hi:
        tol_m = 0.5 * 10.0 ** (-max(mean_decimals, 0)) + 1e-9
        tol_e = 0.5 * 10.0 ** (-max(err_decimals, 0)) + 1e-9
        return abs(mean - lo) <= tol_m and abs(err) <= tol_e

    sums = _grim_valid_sums(mean, n, mean_decimals, n_items=1)
    if not sums:
        return False

    tol_e = 0.5 * 10.0 ** (-max(err_decimals, 0)) + 1e-9
    scale = math.sqrt(n) if is_sem else 1.0
    lo_sd = max(0.0, (err - tol_e) * scale)
    hi_sd = (err + tol_e) * scale
    r = hi - lo

    for total in sums:
        s_d = total - n * lo
        min_sd_sum = r if attained else 0
        max_sd_sum = (n - 1) * r if attained else n * r
        if s_d < min_sd_sum or s_d > max_sd_sum:
            continue

        # Exact min/max shifted sum of squares for n integers in [0, r] summing to s_d
        if attained:
            if n == 2:
                qd_min_poss = qd_max_poss = r * r
            else:
                q_rem, rem_rem = divmod(s_d - r, n - 2)
                qd_min_poss = r * r + (n - 2 - rem_rem) * q_rem * q_rem + rem_rem * (q_rem + 1) ** 2
                k_hi = (s_d - r) // r
                rem_hi = (s_d - r) - k_hi * r
                qd_max_poss = (k_hi + 1) * r * r + rem_hi * rem_hi
        else:
            q_all, rem_all = divmod(s_d, n)
            qd_min_poss = (n - rem_all) * q_all * q_all + rem_all * (q_all + 1) ** 2
            k_hi = s_d // r
            rem_hi = s_d - k_hi * r
            qd_max_poss = k_hi * r * r + rem_hi * rem_hi

        parity = s_d & 1
        mean_term = (s_d * s_d) / n
        for denom in (n - 1, n):
            qd_lo = max(qd_min_poss, math.ceil(denom * lo_sd * lo_sd + mean_term - 1e-9))
            qd_hi = min(qd_max_poss, math.floor(denom * hi_sd * hi_sd + mean_term + 1e-9))
            if qd_lo > qd_hi:
                continue
            q_start = qd_lo + ((qd_lo & 1) ^ parity)
            if q_start > qd_hi:
                continue
            if n <= 40 and r <= 10:
                if _exact_int_sprite_dp(n, s_d, r, q_start, qd_hi, attained):
                    return True
            else:
                # For large N or wide ranges, bounded integer variance + parity check is exact necessary
                q_target = denom * (err * scale) ** 2 + mean_term
                q_mid = max(q_start, min(qd_hi, int(round(q_target))))
                cands = (
                    [q for q in (q_mid - 1, q_mid + 1) if q_start <= q <= qd_hi]
                    if (q_mid & 1) != parity
                    else [q for q in (q_mid - 2, q_mid, q_mid + 2) if q_start <= q <= qd_hi]
                ) or [q_start]
                for q_val in cands:
                    cand_err = math.sqrt(max(0.0, (q_val - mean_term) / denom)) / scale
                    if abs(cand_err - err) <= tol_e:
                        return True
    return False


def check_sprite_table(
    sheet: SheetData,
    scale_min: int | None = None,
    scale_max: int | None = None,
) -> list[Finding]:
    """Check summary tables for continuous ``[Min, Max]`` bounds & integer SPRITE (``SL-STAT-006``)."""
    n_cols, mean_cols, err_cols, min_cols, max_cols = _match_summary_columns(sheet)
    if not n_cols or not mean_cols or not err_cols:
        return []
    has_user_scale = scale_min is not None and scale_max is not None and scale_min < scale_max
    if not has_user_scale and not (min_cols and max_cols):
        return []

    rule_spec = get_rule("SL-STAT-006")
    findings: list[Finding] = []

    for ecol in err_cols:
        mcol = _pair_column(ecol, mean_cols)
        ncol = _pair_column(ecol, n_cols)
        if mcol is None or ncol is None or mcol is ncol:
            continue
        locol = _pair_column(ecol, min_cols) if min_cols else None
        hicol = _pair_column(ecol, max_cols) if max_cols else None
        use_table_bounds = locol is not None and hicol is not None and locol is not hicol
        if not use_table_bounds and not has_user_scale:
            continue

        is_sem = bool(ecol.header and _SEM_HEADER_RE.search(ecol.header))
        kind_lbl = "SEM" if is_sem else "SD"

        cont_failed: list[tuple[int, str, tuple[float, float]]] = []
        sprite_tested: list[int] = []
        sprite_failed: list[int] = []

        n_rows = min(len(ecol.values), len(mcol.values), len(ncol.values))
        if use_table_bounds:
            n_rows = min(n_rows, len(locol.values), len(hicol.values))

        for i in range(n_rows):
            mean, err, nval = mcol.values[i], ecol.values[i], ncol.values[i]
            if not (np.isfinite(mean) and np.isfinite(err) and np.isfinite(nval)):
                continue
            if nval < 2 or nval % 1 or err < 0:
                continue
            n_int = int(nval)
            mdec = int(mcol.decimals[i])
            edec = int(ecol.decimals[i])

            # 1. Universal continuous [Min, Max] bounds check (zero-FP even on continuous data)
            if use_table_bounds:
                lo_v, hi_v = locol.values[i], hicol.values[i]
                if np.isfinite(lo_v) and np.isfinite(hi_v):
                    lodec, hidec = int(locol.decimals[i]), int(hicol.decimals[i])
                    ok_c, reason, rng_err = continuous_bounds_consistent(
                        float(mean), float(err), n_int, float(lo_v), float(hi_v),
                        mdec, edec, lodec, hidec, is_sem=is_sem, attained=True,
                    )
                    if not ok_c:
                        cont_failed.append((i, reason or "out of mathematical bounds", rng_err))
                        continue

            # 2. Integer SPRITE check when explicit scale bounds are provided by user
            if has_user_scale:
                assert scale_min is not None and scale_max is not None
                lo_i, hi_i = int(scale_min), int(scale_max)
                attained = False
                if use_table_bounds:
                    lo_v, hi_v = locol.values[i], hicol.values[i]
                    if (
                        np.isfinite(lo_v) and np.isfinite(hi_v)
                        and lo_v % 1 == 0 and hi_v % 1 == 0
                        and int(lo_v) >= lo_i and int(hi_v) <= hi_i
                    ):
                        lo_i, hi_i, attained = int(lo_v), int(hi_v), True
                if not grim_consistent(float(mean), n_int, mdec, n_items=1):
                    continue
                sprite_tested.append(i)
                if not sprite_integer_consistent(
                    float(mean), float(err), n_int, lo_i, hi_i, mdec, edec,
                    is_sem=is_sem, attained=attained,
                ):
                    sprite_failed.append(i)

        if cont_failed:
            idxs = [x[0] for x in cont_failed]
            rows = [int(ecol.row_numbers[i]) for i in idxs]
            reasons = sorted({x[1] for x in cont_failed})
            first_rng = cont_failed[0][2]
            findings.append(
                Finding(
                    rule_spec.rule_id,
                    "Impossible summary statistics for reported [Min, Max]",
                    Severity.HIGH,
                    0.96,
                    ecol.location(idxs[0], idxs[-1] + 1),
                    f"{len(cont_failed)} row(s) (rows {', '.join(map(str, rows[:10]))}) have "
                    f"mathematically impossible ({mcol.name}, {ecol.name}) values for the "
                    f"reported N and [{locol.name}, {hicol.name}] range ({'; '.join(reasons)}).",
                    rule_spec.recommended_action,
                    related=[mcol.location(idxs[0], idxs[-1] + 1)],
                    details={
                        "kind": "SUMMARY-BOUNDS-IMPOSSIBLE",
                        "failed": len(cont_failed),
                        "rows": rows[:10],
                        "error_type": kind_lbl,
                        "reasons": reasons,
                    },
                    evidence={
                        "first_feasible_err_range": [round(first_rng[0], 6), round(first_rng[1], 6)],
                    },
                )
            )

        if sprite_failed:
            rows = [int(ecol.row_numbers[i]) for i in sprite_failed]
            mostly_failing = len(sprite_tested) >= 4 and len(sprite_failed) / len(sprite_tested) > 0.5
            findings.append(
                Finding(
                    rule_spec.rule_id,
                    "SPRITE-inconsistent integer summary statistics",
                    Severity.INFO if mostly_failing else Severity.HIGH,
                    0.35 if mostly_failing else 0.92,
                    ecol.location(sprite_failed[0], sprite_failed[-1] + 1),
                    f"{len(sprite_failed)} of {len(sprite_tested)} row(s) (rows "
                    f"{', '.join(map(str, rows[:10]))}) have no valid integer distribution on "
                    f"[{scale_min}, {scale_max}] matching ({mcol.name}, {ecol.name}, {ncol.name})"
                    + (" - most rows fail, so verify the scale bounds or whether data are integers."
                       if mostly_failing else "."),
                    rule_spec.recommended_action,
                    related=[mcol.location(sprite_failed[0], sprite_failed[-1] + 1)],
                    details={
                        "kind": "SPRITE-IMPOSSIBLE",
                        "tested": len(sprite_tested),
                        "failed": len(sprite_failed),
                        "scale_min": scale_min,
                        "scale_max": scale_max,
                        "error_type": kind_lbl,
                    },
                )
            )
    return findings


# --------------------------------------------------------------------------- #
# SL-STAT-007: Statcheck-style p-value recomputation (t, F, chi2, z)
# --------------------------------------------------------------------------- #
_PVAL_HEADER_RE = re.compile(
    r"^\s*(?:p|p[\s_.-]*val(?:ue)?s?|sig\.?)\s*$", re.IGNORECASE
)
_PVAL_EXCLUDE_RE = re.compile(
    r"(?:adj|fdr|q[\s_.-]*val|bonf|holm|bh|corr|perm|boot)", re.IGNORECASE
)
_T_STAT_RE = re.compile(r"^\s*(?:t|t[\s_.-]*(?:stat(?:istic)?|val(?:ue)?))\s*$", re.IGNORECASE)
_F_STAT_RE = re.compile(r"^\s*(?:f|f[\s_.-]*(?:stat(?:istic)?|val(?:ue)?))\s*$", re.IGNORECASE)
_CHI2_STAT_RE = re.compile(
    r"^\s*(?:chi2|chi[\s_.-]*sq(?:uare|uared)?|χ2|x2)\s*$", re.IGNORECASE
)
_Z_STAT_RE = re.compile(r"^\s*(?:z|z[\s_.-]*(?:stat(?:istic)?|score|val(?:ue)?))\s*$", re.IGNORECASE)
_DF_HEADER_RE = re.compile(
    r"^\s*(?:df|d\.?f\.?|dof|degrees?\s+of\s+freedom)\s*$", re.IGNORECASE
)
_DF1_HEADER_RE = re.compile(
    r"^\s*(?:df[\s_.-]*1|df[\s_.-]*num(?:erator)?|num[\s_.-]*df)\s*$", re.IGNORECASE
)
_DF2_HEADER_RE = re.compile(
    r"^\s*(?:df[\s_.-]*2|df[\s_.-]*den(?:ominator)?|den[\s_.-]*df)\s*$", re.IGNORECASE
)
_INEQ_PVAL_RE = re.compile(r"^\s*([<>]=?)\s*([0-9]*\.?[0-9]+(?:[eE][+-]?\d+)?)\s*$")
_PAIR_DF_RE = re.compile(r"^\s*\(?\s*([0-9]+(?:\.[0-9]+)?)\s*[,;/]\s*([0-9]+(?:\.[0-9]+)?)\s*\)?\s*$")


def _recompute_p_interval(
    kind: str,
    stat: float,
    stat_decimals: int,
    df1: float | None = None,
    df2: float | None = None,
) -> tuple[float, float, float, float, float] | None:
    """Return ``(p_exact_2t, p2_lo, p2_hi, p1_lo, p1_hi)`` across rounding of ``stat``."""
    if not math.isfinite(stat):
        return None
    tol_s = 0.5 * 10.0 ** (-max(stat_decimals, 0)) + 1e-9
    s_abs = abs(stat)
    s_lo = max(0.0, s_abs - tol_s)
    s_hi = s_abs + tol_s

    if kind == "t":
        if df1 is None or df1 <= 0:
            return None
        p_ex = float(2.0 * sps.t.sf(s_abs, df1))
        p1_lo, p1_hi = float(sps.t.sf(s_hi, df1)), float(sps.t.sf(s_lo, df1))
        return p_ex, min(1.0, 2.0 * p1_lo), min(1.0, 2.0 * p1_hi), p1_lo, p1_hi
    if kind == "z":
        p_ex = float(2.0 * sps.norm.sf(s_abs))
        p1_lo, p1_hi = float(sps.norm.sf(s_hi)), float(sps.norm.sf(s_lo))
        return p_ex, min(1.0, 2.0 * p1_lo), min(1.0, 2.0 * p1_hi), p1_lo, p1_hi
    if kind == "f":
        if stat < 0 or df1 is None or df2 is None or df1 <= 0 or df2 <= 0:
            return None
        p_ex = float(sps.f.sf(stat, df1, df2))
        p_lo, p_hi = float(sps.f.sf(s_hi, df1, df2)), float(sps.f.sf(s_lo, df1, df2))
        return p_ex, p_lo, p_hi, p_lo, p_hi
    if kind == "chi2":
        if stat < 0 or df1 is None or df1 <= 0:
            return None
        p_ex = float(sps.chi2.sf(stat, df1))
        p_lo, p_hi = float(sps.chi2.sf(s_hi, df1)), float(sps.chi2.sf(s_lo, df1))
        return p_ex, p_lo, p_hi, p_lo, p_hi
    return None


def pvalue_consistent(
    kind: str,
    stat: float,
    stat_decimals: int,
    reported_p: float,
    p_decimals: int,
    df1: float | None = None,
    df2: float | None = None,
    *,
    inequality: str | None = None,
) -> tuple[bool, float, bool]:
    """Check whether ``reported_p`` is consistent with ``(kind, stat, df1, df2)``.

    Returns ``(consistent, recomputed_p, is_decision_error)``.
    Accepts both two-tailed and one-tailed p-values for ``t`` and ``z`` tests,
    and accounts for rounding of both the test statistic and the p-value.
    """
    if not (math.isfinite(reported_p) and 0.0 <= reported_p <= 1.0):
        return False, float("nan"), False
    res = _recompute_p_interval(kind, stat, stat_decimals, df1, df2)
    if res is None:
        return True, float("nan"), False
    p_ex, p2_lo, p2_hi, p1_lo, p1_hi = res
    tol_p = 0.5 * 10.0 ** (-max(p_decimals, 0)) + 1e-6

    if inequality in ("<", "<="):
        ok = (p2_lo <= reported_p + 1e-9) or (p1_lo <= reported_p + 1e-9)
        dec_err = not ok and (reported_p <= 0.05 < p_ex)
        return ok, p_ex, dec_err
    if inequality in (">", ">="):
        ok = (p2_hi >= reported_p - 1e-9) or (p1_hi >= reported_p - 1e-9)
        dec_err = not ok and (p_ex < 0.05 <= reported_p)
        return ok, p_ex, dec_err

    rep_lo, rep_hi = max(0.0, reported_p - tol_p), min(1.0, reported_p + tol_p)
    ok_2t = not (p2_hi < rep_lo or p2_lo > rep_hi)
    ok_1t = not (p1_hi < rep_lo or p1_lo > rep_hi)
    if ok_2t or ok_1t:
        return True, p_ex, False
    dec_err = (reported_p < 0.05 < p_ex) or (p_ex < 0.05 < reported_p)
    return False, p_ex, dec_err


def check_pvalues_table(sheet: SheetData) -> list[Finding]:
    """Recompute p-values from ``t``/``F``/``chi2``/``z`` + ``df`` columns (``SL-STAT-007``)."""
    p_cols = [
        c for c in sheet.columns
        if c.header and _PVAL_HEADER_RE.match(c.header) and not _PVAL_EXCLUDE_RE.search(c.header)
    ]
    if not p_cols:
        return []

    stat_cols: list[tuple[str, Any]] = []
    for c in sheet.columns:
        if not c.header or c.n_numeric < 1:
            continue
        if _T_STAT_RE.match(c.header):
            stat_cols.append(("t", c))
        elif _F_STAT_RE.match(c.header):
            stat_cols.append(("f", c))
        elif _CHI2_STAT_RE.match(c.header):
            stat_cols.append(("chi2", c))
        elif _Z_STAT_RE.match(c.header):
            stat_cols.append(("z", c))
    if not stat_cols:
        return []

    df_cols = [c for c in sheet.columns if c.header and _DF_HEADER_RE.match(c.header)]
    df1_cols = [c for c in sheet.columns if c.header and _DF1_HEADER_RE.match(c.header)]
    df2_cols = [c for c in sheet.columns if c.header and _DF2_HEADER_RE.match(c.header)]

    rule_spec = get_rule("SL-STAT-007")
    findings: list[Finding] = []

    for pcol in p_cols:
        # Pair with nearest statistic column in the same block
        same_blk = [(k, c) for k, c in stat_cols if c is not pcol and c.block == pcol.block]
        pool = same_blk if same_blk else [(k, c) for k, c in stat_cols if c is not pcol]
        if not pool:
            continue
        kind, scol = min(pool, key=lambda kc: (abs(kc[1].index - pcol.index), kc[1].index))

        dfcol = _pair_column(scol, df_cols)
        df1col = _pair_column(scol, df1_cols)
        df2col = _pair_column(scol, df2_cols)
        if kind in ("t", "chi2") and dfcol is None and df1col is None:
            continue
        if kind == "f" and dfcol is None and (df1col is None or df2col is None):
            continue

        mismatches: list[tuple[int, float, float, bool]] = []
        n_rows = min(len(pcol.values), len(scol.values))
        for i in range(n_rows):
            sv = scol.values[i]
            if not np.isfinite(sv):
                continue
            sdec = int(scol.decimals[i])

            # Parse reported p-value (numeric or inequality string like "< 0.001")
            ineq: str | None = None
            pv = pcol.values[i]
            pdec = int(pcol.decimals[i])
            if not np.isfinite(pv):
                raw_txt = (pcol.texts[i] or "") if i < len(pcol.texts) else ""
                m_ineq = _INEQ_PVAL_RE.match(raw_txt) if raw_txt else None
                if not m_ineq:
                    continue
                ineq = m_ineq.group(1)
                pv = float(m_ineq.group(2))
                pdec = len(m_ineq.group(2).split(".")[1]) if "." in m_ineq.group(2) else 0
            if not (0.0 <= float(pv) <= 1.0):
                continue

            # Parse df1 / df2
            df1: float | None = None
            df2: float | None = None
            if kind in ("t", "chi2"):
                src_df = dfcol or df1col
                if src_df is not None and i < len(src_df.values) and np.isfinite(src_df.values[i]):
                    df1 = float(src_df.values[i])
            elif kind == "f":
                if (
                    df1col is not None and df2col is not None
                    and i < len(df1col.values) and i < len(df2col.values)
                    and np.isfinite(df1col.values[i]) and np.isfinite(df2col.values[i])
                ):
                    df1, df2 = float(df1col.values[i]), float(df2col.values[i])
                elif dfcol is not None:
                    raw_df = (dfcol.texts[i] or "") if i < len(dfcol.texts) else ""
                    m_df = _PAIR_DF_RE.match(raw_df) if raw_df else None
                    if m_df:
                        df1, df2 = float(m_df.group(1)), float(m_df.group(2))

            ok, p_ex, dec_err = pvalue_consistent(
                kind, float(sv), sdec, float(pv), pdec, df1, df2, inequality=ineq
            )
            if not ok and math.isfinite(p_ex):
                mismatches.append((i, float(pv), p_ex, dec_err))

        if not mismatches:
            continue
        idxs = [m[0] for m in mismatches]
        rows = [int(pcol.row_numbers[i]) for i in idxs]
        has_dec_err = any(m[3] for m in mismatches)
        n_dec = sum(m[3] for m in mismatches)
        first_rep, first_rec = mismatches[0][1], mismatches[0][2]
        findings.append(
            Finding(
                rule_spec.rule_id,
                "Decision-changing p-value mismatch (statcheck)" if has_dec_err
                else rule_spec.title,
                Severity.HIGH if has_dec_err else Severity.WARN,
                0.95 if has_dec_err else 0.85,
                pcol.location(idxs[0], idxs[-1] + 1),
                f"{len(mismatches)} reported p-value(s) (rows {', '.join(map(str, rows[:10]))}) "
                f"disagree with exact {kind}-test recomputation from '{scol.name}'"
                + (f" ({n_dec} cross the p = 0.05 significance threshold)." if has_dec_err else "."),
                rule_spec.recommended_action,
                related=[scol.location(idxs[0], idxs[-1] + 1)],
                details={
                    "kind": "STATCHECK-DECISION-ERROR" if has_dec_err else "STATCHECK-MISMATCH",
                    "test": kind,
                    "mismatches": len(mismatches),
                    "decision_errors": n_dec,
                    "rows": rows[:10],
                    "stat_column": scol.label,
                },
                evidence={
                    "first_reported_p": first_rep,
                    "first_recomputed_p": round(first_rec, 6),
                },
            )
        )
    return findings
