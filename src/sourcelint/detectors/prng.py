"""Placeholder, trivial-pattern and PRNG-sequence detection.

Three families of checks live here:

1. **Placeholders** - leftover text such as ``TODO``, ``TBD``, ``dummy``,
   ``placeholder``, spreadsheet error codes (``#DIV/0!``) and sentinel
   numbers (``-999``).
2. **Trivial synthetic patterns** - constant columns, exact arithmetic
   progressions and exactly repeating short blocks.
3. **PRNG sequences** - numeric runs that reproduce the output of common
   pseudorandom generators seeded with "popular" seeds (``42``, ``123``,
   ``2024`` ...), either exactly (within rounding) or after a linear
   transformation ``a * x + b`` (as produced by ``rng.normal(loc, scale)``
   or ``rng.uniform(low, high)``).

None of these patterns prove anything on their own: index columns are
legitimately arithmetic and template data are often left in by accident.
Findings are therefore graded and always paired with a recommended human
check.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Sequence

import numpy as np

from ..io_utils import ColumnData, SheetData, column_letter
from ..models import Finding, Location, Severity
from ..rules import get_rule

#: Seeds most frequently found in tutorials, notebooks and templates.
DEFAULT_SEEDS: tuple[int, ...] = (0, 1, 2, 42, 123, 1234, 2024, 2025, 2026)

#: Number of draws generated per reference stream (max detectable offset + length).
DEFAULT_STREAM_LENGTH = 2000

#: Maximum number of values from a column used for the PRNG search window.
MAX_PRNG_WINDOW = 64

# --------------------------------------------------------------------------- #
# Placeholders
# --------------------------------------------------------------------------- #
_STRONG_PLACEHOLDER_RE = re.compile(
    r"(?<![a-z0-9])("
    r"todo|tbd|tbc|fixme|placeholder|dummy|fake|lorem ipsum|xxx+|"
    r"to be (?:determined|confirmed|added|updated)|fill[ -]?in|"
    r"insert (?:value|data|number)s?|change ?me|replace ?me"
    r")(?![a-z0-9])",
    re.IGNORECASE,
)
_WEAK_PLACEHOLDER_RE = re.compile(
    r"^(test(?:ing)?[ _-]?\d*|asdf\w*|qwerty|foo|bar|baz|foobar|"
    r"sample data|example|xyz|\?+)$",
    re.IGNORECASE,
)
_ERROR_RE = re.compile(
    r"^#(?:N/A|REF!|DIV/0!|VALUE!|NAME\?|NUM!|NULL!|SPILL!|CALC!|GETTING_DATA)$",
    re.IGNORECASE,
)
_SENTINELS = (-999.0, -9999.0, -99999.0, 9999.0, 99999.0, 999999.0)

_ID_LIKE_RE = re.compile(
    r"(?<![a-z])(id|ids|index|idx|no|nr|num|number|#|sample|subject|patient|"
    r"animal|mouse|mice|well|plate|rank|order|time|t|min|mins|minutes|sec|"
    r"seconds|hours?|hrs?|h|days?|weeks?|months?|years?|dose|doses|conc|"
    r"concentration|position|pos|distance|frame|cycle|replicate|rep|lane|"
    r"trial|session|batch|group|x|wavelength|frequency|step|bin|level)(?![a-z])",
    re.IGNORECASE,
)

_AXIS_METADATA_RE = re.compile(
    r"(?<![a-z])("
    r"bins?|cent(?:er|re)s?|histogram|time|t\s*\([^)]*\)|wavelength|ph|"
    r"conc(?:entration)?|steps?|index|idx|ids?|frames?|pixels?|x[- ]?axis|"
    r"m/z|retention|distance|position|pos|frequency|freq"
    r")(?![a-z])|^\s*%(?:\s|$)",
    re.IGNORECASE,
)


def is_id_like(name: str | None) -> bool:
    """Heuristic: does a header look like an index/design variable (ID, time, dose)?"""
    return bool(name) and bool(_ID_LIKE_RE.search(name or ""))


def is_axis_or_metadata_header(name: str | None) -> bool:
    """Heuristic: does a header indicate an independent axis or metadata column?

    Used by duplication detectors (``SL-DUP-001`` / ``SL-DUP-002``) to skip
    shared coordinate axes such as ``Histogram bin center``, ``t (ms)``,
    ``Wavelength``, ``pH``, ``Conc``, ``Pixel``, ``Frame``, or ``X-axis``.
    """
    return bool(name) and bool(_AXIS_METADATA_RE.search(name or ""))


def is_arithmetic_sequence(values: np.ndarray, rtol: float = 1e-9) -> bool:
    """Return True if ``values`` is a strict arithmetic progression (or constant).

    Checks ``np.std(np.diff(values)) < rtol * max(1.0, abs(np.mean(np.diff(values))))``.
    """
    if len(values) < 4:
        return False
    diffs = np.diff(values)
    mean_d = float(np.mean(diffs))
    return float(np.std(diffs)) < rtol * max(1.0, abs(mean_d))


def _column_labels(sheet: SheetData) -> dict[int, str]:
    return {c.index: c.label for c in sheet.columns}


def _summarise_rows(rows: list[int], limit: int = 10) -> str:
    shown = ", ".join(str(r) for r in rows[:limit])
    return shown + (f", ... (+{len(rows) - limit} more)" if len(rows) > limit else "")


def detect_placeholders(sheet: SheetData) -> list[Finding]:
    """Flag placeholder text, spreadsheet error codes and placeholder sheet names.

    Hits are grouped per (column, rule, token) so one forgotten ``TODO``
    column does not flood the report.
    """
    labels = _column_labels(sheet)
    groups: dict[tuple[int, str, str], list[tuple[int, bool]]] = {}
    for cell in sheet.text_cells:
        text = cell.text.strip()
        if _ERROR_RE.match(text):
            key = (cell.col_index, "SHEET-FORMULA-ERROR", text.upper())
        else:
            m = _STRONG_PLACEHOLDER_RE.search(text)
            if m:
                key = (cell.col_index, "PLACEHOLDER-TEXT", m.group(1).lower())
            elif _WEAK_PLACEHOLDER_RE.match(text):
                key = (cell.col_index, "PLACEHOLDER-WEAK", text.lower())
            else:
                continue
        groups.setdefault(key, []).append((cell.row_number, cell.is_header))

    findings: list[Finding] = []
    rule_spec = get_rule("SL-PRNG-002")
    for (ci, subkind, token), hits in sorted(groups.items()):
        rows = sorted(r for r, _ in hits)
        in_header = any(h for _, h in hits)
        loc = Location(sheet.file, sheet.sheet, labels.get(ci, column_letter(ci)), rows[0], rows[-1])
        details = {"kind": subkind, "token": token, "count": len(rows), "rows": _summarise_rows(rows)}
        where = "header" if in_header and len(rows) == 1 else f"{len(rows)} cell(s)"
        if subkind == "SHEET-FORMULA-ERROR":
            findings.append(
                Finding(
                    rule_spec.rule_id, "Spreadsheet formula error value", Severity.WARN, 0.95, loc,
                    f"Error value '{token}' found in {where} (rows {details['rows']}).",
                    "Fix the broken formula or reference; error values usually mean the "
                    "exported numbers are incomplete or point to missing cells.",
                    details=details,
                )
            )
        elif subkind == "PLACEHOLDER-TEXT":
            findings.append(
                Finding(
                    rule_spec.rule_id, "Placeholder text", Severity.WARN, 0.9, loc,
                    f"Placeholder token '{token}' found in {where} (rows {details['rows']}).",
                    "Replace placeholder entries with final values or remove them; confirm "
                    "neighbouring numbers are final rather than template values.",
                    details=details,
                )
            )
        else:
            findings.append(
                Finding(
                    rule_spec.rule_id, "Possible placeholder text", Severity.WARN, 0.5, loc,
                    f"Cell content '{token}' looks like a test/placeholder entry "
                    f"({where}, rows {details['rows']}).",
                    "Check whether this is a genuine label or a leftover test entry.",
                    details=details,
                )
            )

    if sheet.sheet and (
        _STRONG_PLACEHOLDER_RE.search(sheet.sheet) or _WEAK_PLACEHOLDER_RE.match(sheet.sheet.strip())
    ):
        findings.append(
            Finding(
                rule_spec.rule_id, "Placeholder sheet name", Severity.WARN, 0.6,
                Location(sheet.file, sheet.sheet),
                "Sheet name suggests a test, draft or placeholder sheet.",
                "Confirm the sheet belongs in the submitted Source Data; remove scratch sheets.",
                details={"kind": "PLACEHOLDER-SHEETNAME"},
            )
        )
    return findings


# --------------------------------------------------------------------------- #
# Trivial numeric patterns
# --------------------------------------------------------------------------- #
def rounding_tolerance(decimals: int, scale: float = 1.0) -> float:
    """Absolute tolerance for values displayed with ``decimals`` decimal places."""
    if decimals < 0:
        decimals = 0
    if decimals > 12:
        return max(1e-9 * max(abs(scale), 1.0), 1e-12)
    return 0.5 * 10.0 ** (-decimals) * (1 + 1e-6) + 1e-12


def longest_arithmetic_run(values: np.ndarray, atol: float) -> tuple[int, int]:
    """Return ``(start, length)`` of the longest exact arithmetic progression.

    Steps must be non-zero; constant stretches are not counted.
    """
    n = len(values)
    if n < 3:
        return 0, min(n, 1)
    diffs = np.diff(values)
    best_start, best_len = 0, 1
    start = 0
    for i in range(1, len(diffs) + 1):
        if i < len(diffs) and abs(diffs[i] - diffs[start]) <= atol and abs(diffs[start]) > atol:
            continue
        length = i - start + 1  # number of values covered by diffs[start:i]
        if abs(diffs[start]) > atol and length > best_len:
            best_start, best_len = start, length
        start = i
    return best_start, best_len


def find_period(values: np.ndarray, rtol: float = 1e-9) -> int | None:
    """Smallest period ``p >= 1`` with ``values[i] == values[i + p]`` for all i.

    Only periods allowing at least two full repetitions (``p <= n // 2``)
    are considered. Returns ``None`` if the sequence is not periodic.
    """
    n = len(values)
    scale = max(float(np.max(np.abs(values))) if n else 1.0, 1.0)
    atol = rtol * scale
    for p in range(1, n // 2 + 1):
        if np.all(np.abs(values[p:] - values[:-p]) <= atol):
            return p
    return None


def _ap_tolerance(decimals: int, scale: float) -> float:
    """Tolerance for detecting an exact arithmetic progression."""
    if decimals <= 0:
        return max(1e-9 * max(abs(scale), 1.0), 1e-12)
    return 2 * rounding_tolerance(decimals, scale)


def column_is_trivial(col: ColumnData, min_length: int = 6) -> bool:
    """True for constant columns or columns that are one exact arithmetic progression.

    Used by other detectors to ignore index-like columns (sample IDs, time
    points) that would otherwise produce duplicate/digit noise.
    """
    v = col.numeric_values()
    if len(v) < 2:
        return True
    if np.ptp(v) == 0:
        return True
    dec = int(col.decimals[col.numeric_mask].max(initial=0))
    atol = _ap_tolerance(dec, float(np.max(np.abs(v))))
    _, length = longest_arithmetic_run(v, atol)
    return length == len(v) and len(v) >= min(min_length, 3)


def detect_trivial_patterns(sheet: SheetData, min_length: int = 6) -> list[Finding]:
    """Flag constant columns, arithmetic progressions, repeated blocks and sentinels."""
    findings: list[Finding] = []
    rule_spec = get_rule("SL-PRNG-002")
    for col in sheet.numeric_columns():
        nums = col.numeric_values()
        id_like = is_id_like(col.header)

        if len(nums) >= 5 and np.ptp(nums) == 0:
            findings.append(
                Finding(
                    rule_spec.rule_id, "Constant numeric column",
                    Severity.INFO if id_like else Severity.WARN, 0.6, col.location(),
                    f"All {len(nums)} numeric values in this column are identical.",
                    "Confirm the column is a fixed experimental parameter and not a "
                    "fill-down or placeholder value.",
                    details={"kind": "PATTERN-CONSTANT", "n": len(nums)},
                )
            )
            continue

        for start, stop in col.numeric_runs(min_length):
            v = col.values[start:stop]
            dec = int(col.decimals[start:stop].max(initial=0))
            atol = _ap_tolerance(dec, float(np.max(np.abs(v))))
            ap_start, ap_len = longest_arithmetic_run(v, atol)
            whole_run = ap_len == len(v)
            if ap_len >= min_length and (whole_run or ap_len >= 8):
                step = float(v[ap_start + 1] - v[ap_start])
                index_like = id_like or (
                    whole_run and abs(step - 1) < 1e-9 and float(v[0]) in (0.0, 1.0)
                )
                sev = Severity.INFO if index_like else Severity.WARN
                findings.append(
                    Finding(
                        rule_spec.rule_id, "Exact arithmetic progression", sev,
                        0.4 if index_like else 0.8,
                        col.location(start + ap_start, start + ap_start + ap_len),
                        f"{ap_len} consecutive values increase by an exactly constant step"
                        + (" (looks like an index/design variable)." if index_like else "."),
                        "Measured data rarely form exact progressions. Confirm this is an "
                        "index, time or dose column rather than filled-series placeholder data.",
                        details={"kind": "PATTERN-ARITHMETIC", "length": ap_len,
                                 "index_like": index_like},
                        evidence={"start_value": float(v[ap_start]), "step": step},
                    )
                )
                continue

            if len(v) >= min_length:
                period = find_period(v)
                if period and period >= 2 and len(np.unique(v[:period])) >= 2:
                    block = v[:period]
                    is_small_int = bool(
                        np.all(np.mod(block, 1) == 0) and float(np.max(np.abs(block))) <= 20
                    )
                    factor_like = is_small_int
                    findings.append(
                        Finding(
                            rule_spec.rule_id, "Exactly repeating block",
                            Severity.INFO if factor_like else Severity.WARN,
                            0.4 if factor_like else 0.85,
                            col.location(start, stop),
                            f"A block of {period} values repeats exactly "
                            f"{len(v) / period:.1f} times"
                            + (" (looks like group/factor codes)." if factor_like else "."),
                            "Check for copy-paste or fill-down of a short block; replicate "
                            "measurements should not repeat exactly.",
                            details={"kind": "PATTERN-REPEATED-BLOCK", "period": period,
                                     "repetitions": round(len(v) / period, 2)},
                        )
                    )

        median_abs = float(np.median(np.abs(nums))) if len(nums) else 0.0
        sentinel_hits = [
            i for i in np.flatnonzero(col.numeric_mask)
            if col.values[i] in _SENTINELS and abs(col.values[i]) > 10 * max(median_abs, 1e-12)
        ]
        if sentinel_hits:
            rows = [int(col.row_numbers[i]) for i in sentinel_hits]
            findings.append(
                Finding(
                    rule_spec.rule_id, "Sentinel / missing-value code", Severity.WARN, 0.6,
                    col.location(sentinel_hits[0], sentinel_hits[-1] + 1),
                    f"{len(rows)} cell(s) contain a typical missing-value code such as -999 "
                    f"(rows {_summarise_rows(rows)}).",
                    "Replace sentinel codes with empty cells / NA and make sure they were "
                    "excluded from plotted statistics.",
                    details={"kind": "PATTERN-SENTINEL", "count": len(rows),
                             "rows": _summarise_rows(rows)},
                )
            )
    return findings


# --------------------------------------------------------------------------- #
# PRNG reference library
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ReferenceStream:
    """Metadata of one pseudorandom reference stream."""

    seed: int
    call: str
    distribution: str


@dataclass
class PrngLibrary:
    """Pre-generated reference streams plus cumulative sums for fast sliding stats."""

    streams: list[ReferenceStream]
    matrix: np.ndarray  # shape (n_streams, length)
    csum: np.ndarray  # shape (n_streams, length + 1)
    csum2: np.ndarray

    @property
    def length(self) -> int:
        return int(self.matrix.shape[1])


def _python_stream(seed: int, kind: str, n: int) -> np.ndarray:
    r = random.Random(seed)  # identical to random.seed(seed) on the global instance
    if kind == "random":
        return np.fromiter((r.random() for _ in range(n)), dtype=np.float64, count=n)
    if kind == "gauss":
        return np.fromiter((r.gauss(0.0, 1.0) for _ in range(n)), dtype=np.float64, count=n)
    return np.fromiter((r.normalvariate(0.0, 1.0) for _ in range(n)), dtype=np.float64, count=n)


@lru_cache(maxsize=8)
def reference_library(
    seeds: tuple[int, ...] = DEFAULT_SEEDS, length: int = DEFAULT_STREAM_LENGTH
) -> PrngLibrary:
    """Generate reference streams for every seed and generator family.

    Families covered (each also catches its affine variants such as
    ``normal(loc, scale)`` / ``uniform(low, high)`` via linear matching):

    * ``numpy.random.default_rng(seed)``: ``standard_normal`` and ``random``
    * legacy ``numpy.random.seed(seed)`` / ``RandomState``: ``randn`` and ``rand``
    * Python ``random.seed(seed)``: ``random``, ``gauss``, ``normalvariate``
    """
    streams: list[ReferenceStream] = []
    rows: list[np.ndarray] = []

    def add(seed: int, call: str, dist: str, values: np.ndarray) -> None:
        streams.append(ReferenceStream(seed, call, dist))
        rows.append(np.asarray(values, dtype=np.float64))

    for s in seeds:
        add(s, f"numpy.random.default_rng({s}).standard_normal()", "normal",
            np.random.default_rng(s).standard_normal(length))
        add(s, f"numpy.random.default_rng({s}).random()", "uniform",
            np.random.default_rng(s).random(length))
        if 0 <= s < 2**32:
            add(s, f"numpy.random.seed({s}); numpy.random.randn()", "normal",
                np.random.RandomState(s).standard_normal(length))
            add(s, f"numpy.random.seed({s}); numpy.random.rand()", "uniform",
                np.random.RandomState(s).random_sample(length))
        add(s, f"random.seed({s}); random.random()", "uniform", _python_stream(s, "random", length))
        add(s, f"random.seed({s}); random.gauss()", "normal", _python_stream(s, "gauss", length))
        add(s, f"random.seed({s}); random.normalvariate()", "normal",
            _python_stream(s, "normalvariate", length))

    matrix = np.vstack(rows)
    zeros = np.zeros((matrix.shape[0], 1))
    csum = np.hstack([zeros, np.cumsum(matrix, axis=1)])
    csum2 = np.hstack([zeros, np.cumsum(matrix**2, axis=1)])
    return PrngLibrary(streams, matrix, csum, csum2)


def exact_prng_match(
    y: np.ndarray, decimals: int, library: PrngLibrary
) -> tuple[int, int] | None:
    """Find a stream/offset reproducing ``y`` exactly within rounding tolerance.

    Returns ``(stream_index, offset)`` or ``None``.
    """
    n = len(y)
    if n > library.length:
        return None
    tol = rounding_tolerance(decimals, float(np.max(np.abs(y))))
    head = library.matrix[:, : library.length - n + 1]
    for si, k in np.argwhere(np.abs(head - y[0]) <= tol):
        if np.all(np.abs(library.matrix[si, k : k + n] - y) <= tol):
            return int(si), int(k)
    return None


def linear_prng_match(
    y: np.ndarray, library: PrngLibrary, threshold: float = 0.9999
) -> tuple[int, int, float] | None:
    """Find the window best correlated with ``y`` (``y ~ a * x + b``).

    Uses sliding-window Pearson correlation computed with ``np.correlate``
    and cumulative sums (O(streams * length * n), all vectorised in C).
    Returns ``(stream_index, offset, r)`` when ``|r| >= threshold``.
    """
    n = len(y)
    if n < 3 or n > library.length:
        return None
    yc = y - y.mean()
    ynorm = float(np.sqrt(np.dot(yc, yc)))
    if ynorm == 0:
        return None
    num = np.vstack([np.correlate(row, yc, mode="valid") for row in library.matrix])
    sums = library.csum[:, n:] - library.csum[:, :-n]
    sums2 = library.csum2[:, n:] - library.csum2[:, :-n]
    var = np.maximum(sums2 - sums**2 / n, 1e-300)
    r = num / (np.sqrt(var) * ynorm)
    flat = int(np.nanargmax(np.abs(r)))
    si, k = np.unravel_index(flat, r.shape)
    best = float(r[si, k])
    if abs(best) >= threshold:
        return int(si), int(k), best
    return None


def _matched_extent(col_vals: np.ndarray, stream: np.ndarray, offset: int, a: float, b: float,
                    tol: float) -> int:
    """Number of leading values of ``col_vals`` that keep matching ``a * stream + b``."""
    avail = min(len(col_vals), len(stream) - offset)
    pred = a * stream[offset : offset + avail] + b
    ok = np.abs(col_vals[:avail] - pred) <= tol
    return int(avail if ok.all() else np.argmin(ok))


def detect_prng_sequences(
    sheet: SheetData,
    seeds: Sequence[int] = DEFAULT_SEEDS,
    stream_length: int = DEFAULT_STREAM_LENGTH,
    min_length: int = 6,
    corr_threshold: float = 0.9999,
) -> list[Finding]:
    """Detect numeric runs reproducing seeded PRNG output (exact or ``a * x + b``).

    For each numeric column, up to three contiguous runs of at least
    ``min_length`` values are tested (first ``MAX_PRNG_WINDOW`` values of
    each run). Exact matching requires either >= 2 decimals or >= 12 values,
    so heavily rounded short columns cannot match by chance.
    """
    library = reference_library(tuple(int(s) for s in seeds), int(stream_length))
    rule_spec = get_rule("SL-PRNG-001")
    findings: list[Finding] = []
    for col in sheet.numeric_columns():
        if column_is_trivial(col) or len(np.unique(col.numeric_values())) < 5:
            continue
        for start, stop in col.numeric_runs(min_length)[:3]:
            n = min(stop - start, MAX_PRNG_WINDOW)
            y = col.values[start : start + n]
            if len(np.unique(y)) < 5:
                continue
            dec = int(col.decimals[start : start + n].max(initial=0))
            run_vals = col.values[start:stop]
            tol = rounding_tolerance(dec, float(np.max(np.abs(y))))

            hit = exact_prng_match(y, dec, library) if (dec >= 2 or n >= 12) else None
            if hit is not None:
                si, k = hit
                ref = library.streams[si]
                extent = max(n, _matched_extent(run_vals, library.matrix[si], k, 1.0, 0.0, tol))
                findings.append(
                    Finding(
                        rule_spec.rule_id, "Seeded PRNG sequence (exact match)", Severity.HIGH,
                        0.99 if extent >= 10 else 0.9, col.location(start, start + extent),
                        f"{extent} consecutive values reproduce `{ref.call}` exactly "
                        f"(within rounding to {dec} decimals), starting at draw #{k}.",
                        rule_spec.recommended_action,
                        details={"kind": "PRNG-EXACT", "seed": ref.seed, "generator": ref.call,
                                 "draw_offset": k, "matched_values": extent, "decimals": dec},
                    )
                )
                break

            lin = linear_prng_match(y, library, corr_threshold)
            if lin is not None:
                si, k, r = lin
                ref = library.streams[si]
                x = library.matrix[si, k : k + n]
                a, b = (float(c) for c in np.polyfit(x, y, 1))
                resid = float(np.max(np.abs(y - (a * x + b))))
                extent = max(n, _matched_extent(run_vals, library.matrix[si], k, a, b,
                                                max(4 * resid, tol)))
                sev = Severity.HIGH if extent >= 10 else Severity.WARN
                findings.append(
                    Finding(
                        rule_spec.rule_id, "Seeded PRNG sequence (linear transform)", sev,
                        0.97 if extent >= 10 else 0.8, col.location(start, start + extent),
                        f"{extent} consecutive values equal a*x + b of `{ref.call}` "
                        f"(draw #{k} onward), Pearson |r| = {abs(r):.7f}.",
                        rule_spec.recommended_action,
                        details={"kind": "PRNG-LINEAR", "seed": ref.seed, "generator": ref.call,
                                 "draw_offset": k, "matched_values": extent,
                                 "pearson_r": round(abs(r), 8)},
                        evidence={"a": a, "b": b},
                    )
                )
                break
    return findings
