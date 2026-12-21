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
from datetime import date, timedelta
from functools import lru_cache
from typing import Sequence

import numpy as np

from ..io_utils import ColumnData, SheetData, column_letter
from ..models import Finding, Location, Severity
from ..rules import get_rule

#: Seeds most frequently found in tutorials, notebooks, scripts and templates.
DEFAULT_SEEDS: tuple[int, ...] = (
    0, 1, 2, 3, 4, 5, 7, 10,
    42, 43, 44, 45,
    100, 123, 666, 999, 1000, 1001, 1234, 12345,
    2020, 2021, 2022, 2023, 2024, 2025, 2026,
)

#: Number of draws generated per reference stream (max detectable offset + length).
DEFAULT_STREAM_LENGTH = 10000

#: Compact stream length used for optional ``YYYYMMDD`` calendar date seeds.
DEFAULT_DATE_STREAM_LENGTH = 250

#: Maximum number of values from a column used for the PRNG search window.
MAX_PRNG_WINDOW = 64


def expand_date_seeds(spec: str) -> tuple[int, ...]:
    """Expand a date-seed specification into ``YYYYMMDD`` integer seeds.

    Accepts comma-separated items of the form ``YYYY`` (full calendar year),
    ``YYYY-YYYY`` (inclusive year range), ``YYYYMMDD`` (single date), or
    ``YYYYMMDD-YYYYMMDD`` (inclusive date range).
    """
    def _parse_bound(token: str, *, is_end: bool) -> date:
        t = token.strip()
        if len(t) == 4 and t.isdigit():
            y = int(t)
            return date(y, 12, 31) if is_end else date(y, 1, 1)
        if len(t) == 8 and t.isdigit():
            return date(int(t[:4]), int(t[4:6]), int(t[6:8]))
        raise ValueError(f"invalid date-seed token: {token!r} (expected YYYY or YYYYMMDD)")

    out: list[int] = []
    seen: set[int] = set()
    for part in spec.split(","):
        p = part.strip()
        if not p:
            continue
        if "-" in p:
            lo_s, hi_s = p.split("-", 1)
            d0 = _parse_bound(lo_s, is_end=False)
            d1 = _parse_bound(hi_s, is_end=True)
        else:
            d0 = _parse_bound(p, is_end=False)
            d1 = _parse_bound(p, is_end=True)
        if d1 < d0:
            raise ValueError(f"date-seed range end precedes start: {p!r}")
        if (d1 - d0).days > 7310:
            raise ValueError(f"date-seed range exceeds 20 years: {p!r}")
        cur = d0
        step = timedelta(days=1)
        while cur <= d1:
            code = cur.year * 10000 + cur.month * 100 + cur.day
            if code not in seen:
                seen.add(code)
                out.append(code)
            cur += step
    if not out:
        raise ValueError("date-seed specification produced no valid dates")
    return tuple(out)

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
    r"seconds|hours?|hrs?|h|days?|weeks?|months?|years?|dose|doses|conc|concn|"
    r"concentration|position|pos|distance|frame|cycle|replicate|rep|lane|"
    r"trial|session|batch|group|x|wavelength|frequency|freq|step|bin|bins|level|"
    r"ph|ratio|peg|n/p|temp|temperature|voltage|current|m/z|mz)(?![a-z])",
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


def is_geometric_sequence(values: np.ndarray, rtol: float = 1e-6) -> bool:
    """Return True for a strictly positive geometric progression (log-spaced bins)."""
    if len(values) < 4 or not np.all(values > 0):
        return False
    ratios = values[1:] / values[:-1]
    return bool(np.all(np.abs(ratios - ratios[0]) <= rtol * abs(ratios[0])) and ratios[0] != 1.0)


def is_strictly_monotonic(values: np.ndarray, max_tie_fraction: float = 0.01) -> bool:
    """Monotonic sequence; a tiny fraction of ties (repeated time stamps) is tolerated."""
    if len(values) < 2:
        return False
    d = np.diff(values)
    ties = int(np.sum(d == 0))
    if ties > max_tie_fraction * len(d):
        return False
    return bool(np.all(d >= 0) or np.all(d <= 0))


def is_axis_column(col: ColumnData, min_length: int = 5) -> bool:
    """Heuristic: is this column an independent axis (x values, bins, doses, time)?

    True if the header names an axis (``t (ms)``, ``Histogram bin center``,
    ``Conc``...), or if the values are strictly monotonic and either form an
    arithmetic/geometric progression or sit in the left-most column of a
    side-by-side panel (the conventional x-axis position in Source Data).
    """
    if is_axis_or_metadata_header(col.header):
        return True
    v = col.numeric_values()
    if len(v) < min_length or not is_strictly_monotonic(v):
        return False
    return bool(
        getattr(col, "panel_start", False)
        or is_arithmetic_sequence(v)
        or is_geometric_sequence(v)
    )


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


_DISTRIBUTION_HEADER_RE = re.compile(
    r"^\s*(frequency|freq|counts?|events|probability|density|pdf|percent(?:age)?|%)\b",
    re.IGNORECASE,
)


def _precedes_distribution_column(sheet: SheetData, col: ColumnData) -> bool:
    """True if the next column (same block) is a histogram y-column (``Frequency``...)."""
    nxt = next(
        (c for c in sheet.columns if c.index == col.index + 1 and c.block == col.block), None
    )
    return bool(nxt and nxt.header and _DISTRIBUTION_HEADER_RE.match(nxt.header))


def detect_trivial_patterns(sheet: SheetData, min_length: int = 6) -> list[Finding]:
    """Flag constant columns, arithmetic progressions, repeated blocks and sentinels."""
    findings: list[Finding] = []
    rule_spec = get_rule("SL-PRNG-002")
    for col in sheet.numeric_columns():
        nums = col.numeric_values()
        id_like = is_id_like(col.header) or is_axis_or_metadata_header(col.header)
        # Structural x-axis (left-most monotonic column of a panel, or an axis header):
        # exact progressions there are expected and not worth a note.
        structural_axis = is_axis_column(col) and (
            col.panel_start
            or is_axis_or_metadata_header(col.header)
            or _precedes_distribution_column(sheet, col)
        )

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
                if structural_axis and whole_run:
                    continue
                step = float(v[ap_start + 1] - v[ap_start])
                index_like = (
                    id_like
                    or (whole_run and abs(step - 1) < 1e-9 and float(v[0]) in (0.0, 1.0))
                    or (whole_run and ap_len >= 50)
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


#: Maximum rows and total row-scan cells per block for horizontal PRNG checks.
_MAX_ROW_SCANS_PER_BLOCK = 2000
_MAX_ROW_CELLS_PER_BLOCK = 60_000


def _row_sequences(sheet: SheetData, min_len: int) -> list[tuple[str, int, np.ndarray, np.ndarray, list[ColumnData]]]:
    """Horizontal sequences: runs of numeric cells across adjacent columns of one row.

    Wide layouts (one row per model/subject, one column per fold/time point)
    store generated sequences row-wise. Very large tables are strided to stay
    within a fixed cell budget while always keeping the top rows.
    """
    out = []
    by_block: dict[int, list[ColumnData]] = {}
    for c in sheet.columns:
        by_block.setdefault(c.block, []).append(c)
    for cols in by_block.values():
        cols = sorted(cols, key=lambda c: c.index)
        if len(cols) < min_len:
            continue
        vals = np.vstack([c.values for c in cols]).T  # rows x cols
        decs = np.vstack([c.decimals for c in cols]).T
        idx = np.array([c.index for c in cols])
        fin_mat = np.isfinite(vals)
        cand_rows = np.flatnonzero(fin_mat.sum(axis=1) >= min_len)
        if len(cand_rows) == 0:
            continue
        row_cap = max(20, min(_MAX_ROW_SCANS_PER_BLOCK, _MAX_ROW_CELLS_PER_BLOCK // len(cols)))
        if len(cand_rows) > row_cap:
            head_n = row_cap // 2
            head = cand_rows[:head_n]
            tail = cand_rows[head_n:]
            pick = np.linspace(0, len(tail) - 1, row_cap - head_n).astype(np.int64)
            cand_rows = np.concatenate([head, tail[np.unique(pick)]])
        row_nums = cols[0].row_numbers
        for ri in cand_rows.tolist():
            row = vals[ri]
            fin = fin_mat[ri]
            start = None
            for j in range(len(row) + 1):
                ok = j < len(row) and fin[j] and (start is None or idx[j] == idx[j - 1] + 1)
                if ok and start is None:
                    start = j
                    continue
                if not ok and start is not None:
                    if j - start >= min_len:
                        rn = int(row_nums[ri])
                        out.append((f"row{rn}:{start}", rn, row[start:j], decs[ri, start:j],
                                    cols[start:j]))
                    start = j if (j < len(row) and fin[j]) else None
    return out


def detect_prng_sequences(
    sheet: SheetData,
    seeds: Sequence[int] = DEFAULT_SEEDS,
    stream_length: int = DEFAULT_STREAM_LENGTH,
    min_length: int = 6,
    corr_threshold: float = 0.9999,
    date_seeds: Sequence[int] = (),
    date_stream_length: int = DEFAULT_DATE_STREAM_LENGTH,
) -> list[Finding]:
    """Detect numeric runs reproducing seeded PRNG output (``SL-PRNG-001``).

    Every column run and every row run of >= 8 numeric cells is searched with
    the ordinal-pattern index of :mod:`.prng_index` over NumPy, Python,
    MATLAB, R and Java generators. Matches survive groups that were rescaled
    separately, clipped cells and repeated blocks; only statistically
    overwhelming matches are reported. When ``date_seeds`` is supplied (e.g.
    via ``--date-seeds 2024-2026``), a compact secondary index searches
    ``YYYYMMDD`` calendar seeds up to ``date_stream_length`` draws.
    """
    from .prng_index import WINDOW, _tolerances, default_index, match_sequence

    index = default_index(seeds, max(int(stream_length), WINDOW + 1))
    date_index = (
        default_index(date_seeds, max(int(date_stream_length), WINDOW + 1))
        if date_seeds
        else None
    )
    rule_spec = get_rule("SL-PRNG-001")
    findings: list[Finding] = []
    seen: set[bytes] = set()

    def emit(segs, idx_ref, loc_fn, y: np.ndarray, decs: np.ndarray, label_scope: str) -> None:
        tol_all = _tolerances(y, decs)
        by_stream: dict[int, list] = {}
        for s in segs:
            by_stream.setdefault(s.stream, []).append(s)
        for si, group in by_stream.items():
            ref = idx_ref.streams[si]
            first, last = min(s.first for s in group), max(s.last for s in group)
            matched = len(set().union(*(set(s.positions.tolist()) for s in group)))
            g0 = group[0]
            draws = ", ".join(f"#{s.offset}-#{s.offset + s.last - s.first}" for s in group[:4])
            exact = all(
                np.all(
                    ~np.isfinite(y[s.first : s.last + 1])
                    | (np.abs(y[s.first : s.last + 1]
                              - idx_ref.matrix[si, s.offset : s.offset + s.last - s.first + 1])
                       <= 1.05 * tol_all[s.first : s.last + 1])
                    | (np.abs(y[s.first : s.last + 1] - (s.a * idx_ref.matrix[
                        si, s.offset : s.offset + s.last - s.first + 1] + s.b))
                       > 1.05 * tol_all[s.first : s.last + 1])  # unmatched (clipped) cells
                )
                and abs(s.a - 1) < 1e-3 and abs(s.b) < 1e-3 * max(1.0, abs(s.a))
                for s in group
            )
            scales = {(round(s.a, 6), round(s.b, 6)) for s in group}
            x = np.concatenate([idx_ref.matrix[si, s.offset : s.offset + s.last - s.first + 1]
                                for s in group])
            yy = np.concatenate([y[s.first : s.last + 1] for s in group])
            fin = np.isfinite(yy)
            r = float(abs(np.corrcoef(x[fin], yy[fin])[0, 1])) if fin.sum() > 2 else 1.0
            how = "exactly" if exact else (
                "as a*x + b" if len(scales) == 1 else f"in {len(group)} separately rescaled segments"
            )
            span = last - first + 1
            findings.append(
                Finding(
                    rule_spec.rule_id,
                    "Seeded PRNG sequence (exact match)" if exact
                    else "Seeded PRNG sequence (linear transform)",
                    Severity.HIGH if matched >= 10 else Severity.WARN,
                    0.99 if matched >= 10 else 0.85,
                    loc_fn(first, last + 1),
                    f"{matched} of {span} consecutive "
                    f"{(label_scope + ' ') if label_scope else ''}values reproduce `{ref.call}` "
                    f"{how} (within displayed rounding; draws {draws}).",
                    rule_spec.recommended_action,
                    details={
                        "kind": "PRNG-EXACT" if exact else "PRNG-LINEAR",
                        "seed": ref.seed,
                        "generator": ref.call,
                        "draw_offset": g0.offset,
                        "matched_values": matched,
                        "segments": len(group),
                        "pearson_r": round(r, 8),
                        "evidence_digits": round(sum(s.info for s in group), 1),
                    },
                    evidence={"a": g0.a, "b": g0.b},
                )
            )

    for col in sheet.numeric_columns()[:_MAX_PRNG_COLS_PER_SHEET]:
        if column_is_trivial(col) or is_strictly_monotonic(col.numeric_values()):
            continue
        for start, stop in col.numeric_runs(WINDOW):
            y = col.values[start:stop]
            key = y.tobytes()
            if key in seen or len(np.unique(y)) < 5:
                continue
            seen.add(key)
            decs = col.decimals[start:stop]
            segs = match_sequence(y, decs, index)
            if segs:
                emit(segs, index, lambda a, b, s=start, c=col: c.location(s + a, s + b), y, decs, "")
            elif date_index is not None:
                dsegs = match_sequence(y, decs, date_index)
                if dsegs:
                    emit(dsegs, date_index, lambda a, b, s=start, c=col: c.location(s + a, s + b),
                         y, decs, "")
    for _key, rn, y, decs, cols in _row_sequences(sheet, WINDOW):
        key = b"row" + y.tobytes()
        if key in seen or len(np.unique(y)) < 5:
            continue
        seen.add(key)
        segs = match_sequence(y, decs, index)
        if segs:
            emit(
                segs,
                index,
                lambda a, b, cs=cols, r=rn: Location(
                    sheet.file, sheet.sheet, f"row {r}: {cs[a].letter}-{cs[b - 1].letter}", r, r
                ),
                y,
                decs,
                "row",
            )
        elif date_index is not None:
            dsegs = match_sequence(y, decs, date_index)
            if dsegs:
                emit(
                    dsegs,
                    date_index,
                    lambda a, b, cs=cols, r=rn: Location(
                        sheet.file, sheet.sheet, f"row {r}: {cs[a].letter}-{cs[b - 1].letter}", r, r
                    ),
                    y,
                    decs,
                    "row",
                )
    return findings


# --------------------------------------------------------------------------- #
# SL-PRNG-003: Additive PRNG noise on smooth curves and replicate residuals
# --------------------------------------------------------------------------- #
_MAX_PRNG_COLS_PER_SHEET = 500
_MAX_NOISE_PAIR_COLS = 60
_MAX_NOISE_PAIR_ROWS = 100


def _fast_corr(a: np.ndarray, b: np.ndarray) -> float:
    """Fast scalar Pearson correlation without np.corrcoef matrix overhead."""
    ac = a - a.mean()
    bc = b - b.mean()
    denom = float(np.sqrt(np.dot(ac, ac) * np.dot(bc, bc)))
    return float(np.dot(ac, bc) / denom) if denom > 0 else 0.0


def detect_prng_noise(
    sheet: SheetData,
    seeds: Sequence[int] = DEFAULT_SEEDS,
    stream_length: int = DEFAULT_STREAM_LENGTH,
    exclude_columns: set[tuple[int, int]] | None = None,
) -> list[Finding]:
    """Detect seeded PRNG additive/multiplicative noise (``SL-PRNG-003``).

    Two complementary passes:
    1. **Smooth-trend noise**: matches second differences ``diff(y, 2)`` against
       second differences of reference PRNG streams (and ``log10(y)`` for
       wide-dynamic-range positive series), catching smooth curves or linear
       trends with synthetic seeded noise added.
    2. **Pairwise replicate residual / ratio**: for correlated non-identical
       column pairs (or row pairs in wide tables), checks whether the linear
       regression residual ``y2 - (c1*y1 + c0)`` or ratio ``y2 / y1`` reproduces
       a seeded PRNG stream.
    """
    from .prng_index import (
        WINDOW,
        default_diff2_index,
        default_index,
        match_noise_sequence,
        match_residual_sequence,
        match_sequence,
    )

    length = max(int(stream_length), WINDOW + 3)
    base_idx = default_index(seeds, length)
    d2_idx = default_diff2_index(seeds, length)
    rule_spec = get_rule("SL-PRNG-003")
    excluded = exclude_columns or set()
    findings: list[Finding] = []
    flagged_cols: set[tuple[int, int]] = set(excluded)
    seen_runs: set[bytes] = set()

    # Pass 1: Smooth-trend / linear-trend additive noise via second differences
    for col in sheet.numeric_columns()[:_MAX_PRNG_COLS_PER_SHEET]:
        col_key = (col.block, col.index)
        if col_key in flagged_cols or column_is_trivial(col) or is_strictly_monotonic(col.numeric_values()):
            continue
        for start, stop in col.numeric_runs(16):
            y = col.values[start:stop]
            if len(np.unique(y)) < 8:
                continue
            rkey = y.tobytes()
            if rkey in seen_runs:
                continue
            seen_runs.add(rkey)
            segs = match_noise_sequence(y, base_idx, d2_idx, min_len=16, transform="linear")
            if not segs and np.all(y > 0) and float(y.max() / y.min()) > 100.0:
                segs = match_noise_sequence(
                    np.log10(y), base_idx, d2_idx, min_len=16, transform="log10"
                )
            if not segs:
                continue
            flagged_cols.add(col_key)
            s0 = segs[0]
            ref = base_idx.streams[s0.stream]
            how = "log-scale fluctuations" if s0.transform == "log10" else "fluctuations around a smooth trend"
            findings.append(
                Finding(
                    rule_spec.rule_id,
                    "Seeded PRNG noise on smooth trend",
                    Severity.HIGH,
                    0.97,
                    col.location(start + s0.first, start + s0.last + 1),
                    f"Second-difference {how} across {s0.matched} consecutive values "
                    f"reproduce `{ref.call}` (draws #{s0.offset}-#{s0.offset + s0.matched - 1}; "
                    f"r = {s0.pearson_r:.5f}, Spearman rho = {s0.spearman_r:.4f}, "
                    f"{s0.mad_reduction:.0f}x smoothness gain after subtracting PRNG).",
                    rule_spec.recommended_action,
                    details={
                        "kind": "PRNG-NOISE-CURVE",
                        "seed": ref.seed,
                        "generator": ref.call,
                        "draw_offset": s0.offset,
                        "matched_values": s0.matched,
                        "pearson_r": round(s0.pearson_r, 6),
                        "spearman_r": round(s0.spearman_r, 5),
                        "mad_reduction": s0.mad_reduction,
                        "evidence_digits": s0.evidence_digits,
                        "transform": s0.transform,
                    },
                    evidence={"scale": s0.a},
                )
            )
            break

    # Pass 2A: Top-1 correlated partner column regression residual & ratio per block (O(N) matches)
    by_block: dict[int, list[ColumnData]] = {}
    for c in sheet.numeric_columns():
        blk = by_block.get(c.block)
        if blk is not None and len(blk) >= _MAX_NOISE_PAIR_COLS:
            continue
        if not column_is_trivial(c) and not is_strictly_monotonic(c.numeric_values()):
            by_block.setdefault(c.block, []).append(c)

    for bi, cols in by_block.items():
        if len(cols) < 2:
            continue
        cand_cols = cols[:_MAX_NOISE_PAIR_COLS]
        # Find each column's single strongest non-identical correlated partner
        best_partner: dict[int, tuple[float, int, np.ndarray]] = {}
        for i in range(len(cand_cols)):
            c1 = cand_cols[i]
            for j in range(i + 1, len(cand_cols)):
                c2 = cand_cols[j]
                if (bi, c1.index) in flagged_cols and (bi, c2.index) in flagged_cols:
                    continue
                m = c1.numeric_mask & c2.numeric_mask
                if int(m.sum()) < 12:
                    continue
                idx_m = np.flatnonzero(m)
                a, b = c1.values[idx_m], c2.values[idx_m]
                if np.ptp(a) == 0 or np.ptp(b) == 0:
                    continue
                r = _fast_corr(a, b)
                if not np.isfinite(r) or abs(r) < 0.70 or abs(r) >= 0.9999:
                    continue
                ar = abs(r)
                if ar > best_partner.get(i, (0.0, -1, idx_m))[0]:
                    best_partner[i] = (ar, j, idx_m)
                if ar > best_partner.get(j, (0.0, -1, idx_m))[0]:
                    best_partner[j] = (ar, i, idx_m)

        tested_pairs: set[tuple[int, int]] = set()
        for dst_i, (_ar, src_i, idx_m) in best_partner.items():
            dst, src = cand_cols[dst_i], cand_cols[src_i]
            if (bi, dst.index) in flagged_cols:
                continue
            x, y = src.values[idx_m], dst.values[idx_m]
            res_hits = match_residual_sequence(x, y, dst.decimals[idx_m], base_idx)
            if res_hits:
                s0, slope = res_hits[0]
                ref = base_idx.streams[s0.stream]
                flagged_cols.add((bi, dst.index))
                findings.append(
                    Finding(
                        rule_spec.rule_id,
                        "Seeded PRNG noise added to correlated column",
                        Severity.HIGH,
                        0.98,
                        dst.location(int(idx_m[s0.first]), int(idx_m[s0.last]) + 1),
                        f"Linear-regression residual of this column against {src.label} "
                        f"reproduces `{ref.call}` across {s0.matched} values "
                        f"(draws #{s0.offset}-#{s0.offset + s0.last - s0.first}).",
                        rule_spec.recommended_action,
                        related=[src.location(int(idx_m[s0.first]), int(idx_m[s0.last]) + 1)],
                        details={
                            "kind": "PRNG-NOISE-RESIDUAL",
                            "seed": ref.seed,
                            "generator": ref.call,
                            "draw_offset": s0.offset,
                            "matched_values": s0.matched,
                            "evidence_digits": round(s0.info, 1),
                        },
                        evidence={"slope": slope, "a": s0.a, "b": s0.b},
                    )
                )
                continue
            pair_key = (min(src_i, dst_i), max(src_i, dst_i))
            if pair_key in tested_pairs:
                continue
            tested_pairs.add(pair_key)
            r = _fast_corr(x, y)
            if r >= 0.90 and np.all(x > 0) and np.all(y > 0):
                d_min = int(min(src.decimals[idx_m].max(initial=0), dst.decimals[idx_m].max(initial=0)))
                if d_min >= 2:
                    rat = y / x
                    decs_rat = np.full(len(rat), min(d_min, 5), dtype=np.int64)
                    segs = match_sequence(rat, decs_rat, base_idx)
                    if segs:
                        s0 = segs[0]
                        ref = base_idx.streams[s0.stream]
                        flagged_cols.add((bi, dst.index))
                        findings.append(
                            Finding(
                                rule_spec.rule_id,
                                "Seeded PRNG multiplicative jitter between columns",
                                Severity.HIGH,
                                0.98,
                                dst.location(int(idx_m[s0.first]), int(idx_m[s0.last]) + 1),
                                f"Element-wise ratio relative to {src.label} reproduces `{ref.call}` "
                                f"across {s0.matched} values (draws #{s0.offset}-#{s0.offset + s0.last - s0.first}).",
                                rule_spec.recommended_action,
                                related=[src.location(int(idx_m[s0.first]), int(idx_m[s0.last]) + 1)],
                                details={
                                    "kind": "PRNG-NOISE-RATIO",
                                    "seed": ref.seed,
                                    "generator": ref.call,
                                    "draw_offset": s0.offset,
                                    "matched_values": s0.matched,
                                    "evidence_digits": round(s0.info, 1),
                                },
                                evidence={"a": s0.a, "b": s0.b},
                            )
                        )

    # Pass 2B: Top-1 correlated partner row ratio noise in wide tables (copied samples + jitter)
    by_block_all: dict[int, list[ColumnData]] = {}
    for c in sheet.columns:
        if c.n_numeric >= 2:
            by_block_all.setdefault(c.block, []).append(c)
    for bi, cols in by_block_all.items():
        cols = sorted(cols, key=lambda c: c.index)
        if len(cols) < 12:
            continue
        vals = np.vstack([c.values for c in cols]).T  # (n_rows, n_cols)
        n_rows = vals.shape[0]
        if not (2 <= n_rows <= _MAX_NOISE_PAIR_ROWS):
            continue
        decs_mat = np.vstack([c.decimals for c in cols]).T
        row_nums = cols[0].row_numbers
        valid_rows = [ri for ri in range(n_rows) if int(np.isfinite(vals[ri]).sum()) >= 12]
        if len(valid_rows) < 2:
            continue
        best_row_partner: dict[int, tuple[float, int]] = {}
        for a_idx in range(len(valid_rows)):
            ri = valid_rows[a_idx]
            row_i = vals[ri]
            for b_idx in range(a_idx + 1, len(valid_rows)):
                rj = valid_rows[b_idx]
                row_j = vals[rj]
                m = np.isfinite(row_i) & np.isfinite(row_j) & (row_i > 0) & (row_j > 0)
                if int(m.sum()) < 12:
                    continue
                x, y = row_i[m], row_j[m]
                if np.ptp(x) == 0 or np.ptp(y) == 0:
                    continue
                r = _fast_corr(x, y)
                if not np.isfinite(r) or r < 0.92 or r >= 0.9999:
                    continue
                if r > best_row_partner.get(rj, (0.0, -1))[0]:
                    best_row_partner[rj] = (r, ri)
        for rj, (_r, ri) in best_row_partner.items():
            row_i, row_j = vals[ri], vals[rj]
            m = np.isfinite(row_i) & np.isfinite(row_j) & (row_i > 0) & (row_j > 0)
            d_min = int(min(decs_mat[ri, m].max(initial=0), decs_mat[rj, m].max(initial=0)))
            if d_min < 2:
                continue
            rat = row_j[m] / row_i[m]
            segs = match_sequence(rat, np.full(len(rat), min(d_min, 5), dtype=np.int64), base_idx)
            if segs:
                s0 = segs[0]
                ref = base_idx.streams[s0.stream]
                rn_i, rn_j = int(row_nums[ri]), int(row_nums[rj])
                pos_cols = np.flatnonzero(m)
                c_first = cols[int(pos_cols[s0.first])].letter
                c_last = cols[int(pos_cols[s0.last])].letter
                findings.append(
                    Finding(
                        rule_spec.rule_id,
                        "Seeded PRNG multiplicative jitter between rows",
                        Severity.HIGH,
                        0.98,
                        Location(sheet.file, sheet.sheet, f"row {rn_j}: {c_first}-{c_last}", rn_j, rn_j),
                        f"Element-wise ratio of row {rn_j} relative to row {rn_i} reproduces "
                        f"`{ref.call}` across {s0.matched} values "
                        f"(draws #{s0.offset}-#{s0.offset + s0.last - s0.first}).",
                        rule_spec.recommended_action,
                        related=[Location(sheet.file, sheet.sheet, f"row {rn_i}: {c_first}-{c_last}", rn_i, rn_i)],
                        details={
                            "kind": "PRNG-NOISE-ROW-RATIO",
                            "seed": ref.seed,
                            "generator": ref.call,
                            "draw_offset": s0.offset,
                            "matched_values": s0.matched,
                            "evidence_digits": round(s0.info, 1),
                        },
                        evidence={"a": s0.a, "b": s0.b},
                    )
                )
    return findings


def _legacy_detect_prng_sequences(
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

