"""Fast seeded-PRNG sequence search with an ordinal-pattern index (SL-PRNG-001).

Why ordinal patterns
--------------------
Fabricated Source Data is usually ``a * x + b`` of a generator stream ``x``,
rounded to the displayed decimals, and often split into groups that were
rescaled separately (each group to a "round" mean), clipped at a floor, or
duplicated. The *rank order* of ``w`` consecutive values is invariant under
``a * x + b`` (reversed when ``a < 0``) and under monotone rounding (apart from
ties). Indexing every length-``w`` window of every reference stream by its rank
pattern (Lehmer code) therefore turns the search into a hash lookup:

1. every tie-free window of a data sequence is looked up (forward and
   reversed pattern) -> a few dozen candidate stream offsets;
2. candidates are verified exactly: a least-squares ``a, b`` must reproduce
   all ``w`` values within their rounding tolerance;
3. verified seeds are extended along the sequence with the same ``a, b``
   (tolerating a few non-matching cells, e.g. clipped values);
4. a match is reported only if its information content (decimal digits of
   agreement beyond the fitted ``a, b``) exceeds the number of hypotheses
   tested by a wide margin, so heavily rounded short runs cannot match by
   chance.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from functools import lru_cache
from typing import Callable, Sequence

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .. import generators as G

#: Window length of the ordinal index (8! = 40320 patterns).
WINDOW = 8
_N_PATTERNS = math.factorial(WINDOW)
_FACT = np.array([math.factorial(WINDOW - 1 - i) for i in range(WINDOW)], dtype=np.int64)
#: Window length for second-difference noise index (9! = 362880 patterns; reduces autocorrelation bucket skew).
WINDOW_D2 = 9
_N_PATTERNS_D2 = math.factorial(WINDOW_D2)
_FACT_D2 = np.array([math.factorial(WINDOW_D2 - 1 - i) for i in range(WINDOW_D2)], dtype=np.int64)
#: Extra decimal digits of evidence required beyond the hypothesis count.
SIGNIFICANCE_MARGIN = 8.0
#: Max consecutive non-matching cells tolerated while extending a match.
MAX_GAP = 3
#: Cap on query windows per sequence (evenly strided beyond this).
MAX_QUERIES = 400
#: Core seeds indexed to full stream length; secondary seeds use a shorter horizon when many seeds are active.
_CORE_SEEDS: frozenset[int] = frozenset({0, 1, 2, 42, 123, 1234, 2024, 2025, 2026})
_SECONDARY_HORIZON = 2500


@dataclass(frozen=True)
class StreamInfo:
    seed: int
    call: str
    distribution: str


@dataclass
class OrdinalIndex:
    streams: list[StreamInfo]
    matrix: np.ndarray  # (S, L) float64 reference streams
    offsets: np.ndarray  # (_N_PATTERNS + 1,) int32 bucket boundaries per Lehmer code
    flat_pos: np.ndarray  # (N,) int32 stream * L + offset grouped by Lehmer code

    @property
    def length(self) -> int:
        return int(self.matrix.shape[1])

    @property
    def n_windows(self) -> int:
        return int(len(self.flat_pos))


def lehmer_codes(windows: np.ndarray, fact: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Lehmer code of each row's rank pattern, plus a mask of tie-free rows."""
    w = windows.shape[1]
    if fact is None:
        fact = _FACT if w == WINDOW else (_FACT_D2 if w == WINDOW_D2 else np.array(
            [math.factorial(w - 1 - i) for i in range(w)], dtype=np.int64
        ))
    codes = np.zeros(windows.shape[0], dtype=np.int64)
    tie_free = np.ones(windows.shape[0], dtype=bool)
    for i in range(w - 1):
        later = windows[:, i + 1 :]
        cur = windows[:, i : i + 1]
        codes += (later < cur).sum(axis=1) * fact[i]
        tie_free &= ~(later == cur).any(axis=1)
    return codes, tie_free


def _py_stream(seed: int, kind: str, n: int) -> np.ndarray:
    r = random.Random(seed)
    if kind == "random":
        f: Callable[[], float] = r.random
    elif kind == "gauss":
        f = lambda: r.gauss(0.0, 1.0)  # noqa: E731
    else:
        f = lambda: r.normalvariate(0.0, 1.0)  # noqa: E731
    return np.fromiter((f() for _ in range(n)), dtype=np.float64, count=n)


def _families(seed: int, n: int) -> list[tuple[str, str, np.ndarray]]:
    s = seed
    out = [
        (f"numpy.random.default_rng({s}).standard_normal()/normal()", "normal",
         np.random.default_rng(s).standard_normal(n)),
        (f"numpy.random.default_rng({s}).random()/uniform()", "uniform",
         np.random.default_rng(s).random(n)),
        (f"random.seed({s}); random.random()/uniform()", "uniform", _py_stream(s, "random", n)),
        (f"random.seed({s}); random.gauss()", "normal", _py_stream(s, "gauss", n)),
        (f"random.seed({s}); random.normalvariate()", "normal", _py_stream(s, "normalvariate", n)),
        (f"MATLAB rng({s}); randn" + (" (rng default)" if s == 0 else ""), "normal",
         G.matlab_randn(s, n)),
        (f"R set.seed({s}); rnorm()", "normal", G.r_rnorm(s, n)),
        (f"R set.seed({s}); runif()", "uniform", G.r_runif(s, n)),
        (f"java.util.Random({s}).nextDouble()", "uniform", G.java_random_double(s, n)),
        (f"java.util.Random({s}).nextGaussian()", "normal", G.java_random_gaussian(s, n)),
    ]
    if 0 <= s < 2**32:
        out.append((f"numpy.random.seed({s}); randn()/normal()", "normal",
                    np.random.RandomState(s).standard_normal(n)))
        legacy_rand = np.random.RandomState(s).random_sample(n)
        if s == 0:
            out.append(("numpy.random.seed(0); rand()/uniform()", "uniform", legacy_rand))
            out.append(("MATLAB rng(0); rand (rng default)", "uniform", G.matlab_rand(0, n)))
        else:  # MATLAB rng(s) with s >= 1 seeds the same Mersenne Twister as RandomState(s)
            out.append((f"numpy.random.seed({s}); rand()/uniform() == MATLAB rng({s}); rand",
                        "uniform", legacy_rand))
    return out


@lru_cache(maxsize=4)
def build_index(seeds: tuple[int, ...], length: int) -> OrdinalIndex:
    """Generate all reference streams and index their windows by rank pattern.

    When more than 12 seeds are requested, core seeds (``0, 1, 2, 42, 123,
    1234, 2024-2026``) are indexed up to ``length`` draws while secondary seeds
    are indexed up to ``min(length, 2500)`` draws, keeping memory and lookup
    bucket sizes small without sacrificing recall on typical draw offsets.
    """
    streams: list[StreamInfo] = []
    rows: list[np.ndarray] = []
    eff_lengths: list[int] = []
    use_tiered = len(seeds) > 12 and length > _SECONDARY_HORIZON
    for s in seeds:
        si = int(s)
        eff_n = int(length) if (not use_tiered or si in _CORE_SEEDS) else _SECONDARY_HORIZON
        for call, dist, values in _families(si, eff_n):
            streams.append(StreamInfo(si, call, dist))
            if eff_n == int(length):
                rows.append(np.asarray(values, dtype=np.float64))
            else:
                padded = np.full(int(length), np.nan, dtype=np.float64)
                padded[:eff_n] = values
                rows.append(padded)
            eff_lengths.append(eff_n)
    matrix = np.vstack(rows)
    L = int(length)
    code_parts: list[np.ndarray] = []
    pos_parts: list[np.ndarray] = []
    for si, eff_n in enumerate(eff_lengths):
        n_pos = eff_n - WINDOW + 1
        if n_pos <= 0:
            continue
        win = sliding_window_view(matrix[si, :eff_n], WINDOW)
        c_row, tf_row = lehmer_codes(win)
        idx_ok = np.flatnonzero(tf_row)
        code_parts.append(c_row[idx_ok])
        pos_parts.append((si * L + idx_ok).astype(np.int32))
    codes = np.concatenate(code_parts) if code_parts else np.empty(0, dtype=np.int64)
    flat_pos = np.concatenate(pos_parts) if pos_parts else np.empty(0, dtype=np.int32)
    order = np.argsort(codes, kind="stable")
    counts = np.bincount(codes.astype(np.int32), minlength=_N_PATTERNS)  # int32: wasm32-safe
    offsets = np.empty(_N_PATTERNS + 1, dtype=np.int32)
    offsets[0] = 0
    np.cumsum(counts, out=offsets[1:])
    return OrdinalIndex(streams, matrix, offsets, flat_pos[order].astype(np.int32))


# --------------------------------------------------------------------------- #
# Matching
# --------------------------------------------------------------------------- #
@dataclass
class PrngSegment:
    """A run of sequence cells reproduced by ``a * stream[offset + i] + b``."""

    stream: int
    first: int  # first matched position in the sequence
    last: int  # last matched position (inclusive)
    offset: int  # stream draw index aligned with sequence position ``first``
    a: float
    b: float
    matched: int
    info: float  # decimal digits of evidence
    positions: np.ndarray | None = None  # matched sequence positions


def _tolerances(values: np.ndarray, decimals: np.ndarray) -> np.ndarray:
    """Per-cell absolute rounding tolerance (half a unit of the displayed precision).

    Because Excel strips trailing zeros (e.g. ``2.0000`` becomes ``2.0`` with
    ``decimals == 0``), each cell's precision is floored at the local 9-cell
    neighborhood's 75th-percentile precision. Using a local window (rather than
    a global column percentile) prevents exact zeros or trailing-zero values
    inside a high-precision/``1e-12`` column from getting a huge ``0.5``
    tolerance, while preserving genuine precision changes between stacked
    segments of different rounding in the same column.
    """
    clipped = np.clip(decimals, 0, None)
    n = len(clipped)
    if n >= 9:
        padded = np.pad(clipped, 4, mode="edge")
        local_p75 = np.partition(sliding_window_view(padded, 9), 6, axis=1)[:, 6]
        eff_dec = np.maximum(clipped, local_p75)
    elif n > 0:
        p75 = int(np.percentile(clipped, 75))
        eff_dec = np.maximum(clipped, p75)
    else:
        eff_dec = clipped
    dec = eff_dec.astype(np.float64)
    tol = 0.5 * 10.0 ** (-dec) * (1 + 1e-6) + 1e-15
    full = eff_dec >= 12  # stored at (near) full float precision or tiny sci-notation
    if np.any(full):
        scale_seq = float(np.max(np.abs(values))) if len(values) else 1.0
        tol[full] = np.maximum(1e-9 * np.maximum(np.abs(values[full]), 1e-3 * scale_seq), 1e-300)
    return tol


def _verify(xw: np.ndarray, yw: np.ndarray, tw: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vectorised LS fit of ``y = a x + b`` per row; returns (ok, a, b)."""
    xm = xw.mean(axis=1, keepdims=True)
    ym = yw.mean(axis=1, keepdims=True)
    xc, yc = xw - xm, yw - ym
    sxx = (xc * xc).sum(axis=1)
    syy = (yc * yc).sum(axis=1)
    a = np.where(sxx > 0, (xc * yc).sum(axis=1) / np.where(sxx > 0, sxx, 1.0), 0.0)
    b = ym[:, 0] - a * xm[:, 0]
    resid = np.abs(yw - (a[:, None] * xw + b[:, None]))
    ok = (a * a * sxx >= 0.25 * syy) & (syy > 0) & np.all(resid <= 1.05 * tw, axis=1)
    return ok, a, b


def _information(y: np.ndarray, tol: np.ndarray, mask: np.ndarray) -> float:
    """Decimal digits of agreement carried by the matched cells (minus 2 fitted params)."""
    ym = y[mask]
    if len(ym) < 3:
        return 0.0
    spread = min(float(np.ptp(ym)), 3.4641016151377544 * float(np.std(ym)))
    if spread <= 0:
        return 0.0
    digits = np.log10(np.maximum(spread / (2 * tol[mask]), 1.0))
    return float(digits.sum() - 2 * np.median(digits))


_MAX_TIE_EXPAND_WINDOWS = 64


def _expand_tied_windows(
    qwin: np.ndarray, tie_free: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Expand windows with 1 or 2 tied pairs into their 2 or 4 strict rank patterns.

    Returns ``(row_indices, expanded_windows)`` where each expanded row is tie-free.
    """
    tied_idx = np.flatnonzero(~tie_free)
    if len(tied_idx) == 0:
        return np.empty(0, dtype=np.int64), np.empty((0, qwin.shape[1]), dtype=np.float64)
    if len(tied_idx) > _MAX_TIE_EXPAND_WINDOWS:
        pick = np.linspace(0, len(tied_idx) - 1, _MAX_TIE_EXPAND_WINDOWS).astype(np.int64)
        tied_idx = tied_idx[np.unique(pick)]

    out_idx: list[int] = []
    out_win: list[np.ndarray] = []
    for ri in tied_idx.tolist():
        w = qwin[ri]
        order = np.argsort(w, kind="stable")
        ws = w[order]
        diffs = np.diff(ws)
        pos_diffs = diffs[diffs > 0]
        if len(pos_diffs) == 0:
            continue
        # Only expand windows with 1 or 2 disjoint tied pairs (size-2 ties only).
        pairs: list[tuple[int, int]] = []
        ok = True
        k = 0
        while k < len(diffs):
            if diffs[k] == 0:
                if k + 1 < len(diffs) and diffs[k + 1] == 0:
                    ok = False  # 3+ way tie: skip
                    break
                pairs.append((int(order[k]), int(order[k + 1])))
                k += 2
            else:
                k += 1
        if not ok or not (1 <= len(pairs) <= 2):
            continue
        eps = 0.25 * float(pos_diffs.min())
        if len(pairs) == 1:
            a, b = pairs[0]
            for s1 in (-eps, eps):
                v = w.copy()
                v[a] += s1
                out_idx.append(ri)
                out_win.append(v)
        else:
            (a1, b1), (a2, b2) = pairs
            for s1 in (-eps, eps):
                for s2 in (-eps, eps):
                    v = w.copy()
                    v[a1] += s1
                    v[a2] += s2
                    out_idx.append(ri)
                    out_win.append(v)
    if not out_idx:
        return np.empty(0, dtype=np.int64), np.empty((0, qwin.shape[1]), dtype=np.float64)
    return np.asarray(out_idx, dtype=np.int64), np.vstack(out_win)


def match_sequence(
    y: np.ndarray,
    decimals: np.ndarray,
    index: OrdinalIndex,
    min_matched: int = 8,
    n_hypotheses: float | None = None,
) -> list[PrngSegment]:
    """Find all generator segments reproducing parts of a finite 1-D sequence ``y``."""
    n = len(y)
    if n < WINDOW:
        return []
    tol = _tolerances(y, decimals)
    win = sliding_window_view(y, WINDOW)
    n_win = n - WINDOW + 1
    if n_win <= 100:
        q_pos = np.arange(n_win, dtype=np.int64)
    elif n_win <= 400:
        q_pos = np.concatenate([
            np.arange(min(32, n_win), dtype=np.int64),
            np.arange(32, n_win, 2, dtype=np.int64),
        ])
    else:
        head = np.arange(32, dtype=np.int64)
        tail = np.unique(np.linspace(32, n_win - 1, MAX_QUERIES - 32).astype(np.int64))
        q_pos = np.concatenate([head, tail])
    qwin = win[q_pos]
    # Skip windows with < 5 distinct values or spread below rounding tolerance.
    srt = np.sort(qwin, axis=1)
    distinct = 1 + (np.diff(srt, axis=1) > 0).sum(axis=1)
    spread = srt[:, -1] - srt[:, 0]
    qtol = sliding_window_view(tol, WINDOW)[q_pos]
    keep = (distinct >= 5) & (spread > 2.5 * np.median(qtol, axis=1))
    q_pos, qwin = q_pos[keep], qwin[keep]
    if len(q_pos) == 0:
        return []

    base_codes, base_tf = lehmer_codes(qwin)
    tie_qidx, tie_wins = _expand_tied_windows(qwin, base_tf)
    if len(tie_qidx):
        all_qidx = np.concatenate([np.flatnonzero(base_tf), tie_qidx])
        all_wins = np.vstack([qwin[base_tf], tie_wins])
    else:
        all_qidx = np.flatnonzero(base_tf)
        all_wins = qwin[base_tf]
    if len(all_qidx) == 0:
        return []

    L = index.length
    hyp = n_hypotheses or float(index.n_windows) * 2 * max(len(all_qidx), 1)
    need = math.log10(max(hyp, 10.0)) + SIGNIFICANCE_MARGIN

    candidates: list[PrngSegment] = []
    seen_spans: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for sign in (1.0, -1.0):
        codes, tf = lehmer_codes(sign * all_wins)
        lo = index.offsets[codes]
        hi = index.offsets[codes + 1]
        counts = np.where(tf, hi - lo, 0)
        if counts.sum() == 0:
            continue
        qi = np.repeat(all_qidx, counts)
        starts = np.repeat(lo, counts)
        within = np.arange(counts.sum()) - np.repeat(np.cumsum(counts) - counts, counts)
        cand = index.flat_pos[starts + within]
        si, off = cand // L, cand % L
        xw = index.matrix[si[:, None], off[:, None] + np.arange(WINDOW)[None, :]]
        p = q_pos[qi]
        yw = win[p]
        tw = tol[p[:, None] + np.arange(WINDOW)[None, :]]
        ok, a_arr, b_arr = _verify(xw, yw, tw)
        for c in np.flatnonzero(ok):
            pos = int(p[c])
            s_i = int(si[c])
            o_i = int(off[c])
            align_key = (s_i, o_i - pos)
            if any(f0 <= pos + WINDOW - 1 and pos <= l0 for f0, l0 in seen_spans.get(align_key, [])):
                continue
            a_c, b_c = float(a_arr[c]), float(b_arr[c])
            stream = index.matrix[s_i]
            seg = _extend(y, tol, stream, pos, o_i, a_c, b_c)
            for _ in range(2):  # refit a, b on all matched cells, then re-extend
                if seg is None:
                    break
                first, last, offset, mask = seg
                js = np.flatnonzero(mask)
                xs = stream[offset + (js - first)]
                if len(js) >= 3:
                    xm = float(xs.mean())
                    xc = xs - xm
                    sxx_f = float(np.dot(xc, xc))
                    if sxx_f > 0:
                        yj = y[js]
                        ym = float(yj.mean())
                        a_c = float(np.dot(xc, yj - ym) / sxx_f)
                        b_c = ym - a_c * xm
                seg = _extend(y, tol, stream, pos, o_i, a_c, b_c) or seg
            if seg is None:
                continue
            first, last, offset, mask = seg
            matched = int(mask.sum())
            span = last - first + 1
            if matched < min_matched or matched / max(span, 1) < 0.70:
                continue
            js = np.flatnonzero(mask)
            xs = stream[offset + (js - first)]
            std_y = float(np.std(y[js]))
            if std_y <= 0 or abs(a_c) * float(np.std(xs)) < 0.5 * std_y:
                continue
            info = _information(y, tol, mask)
            if info < need:
                continue
            seen_spans.setdefault(align_key, []).append((first, last))
            candidates.append(
                PrngSegment(s_i, first, last, offset, a_c, b_c, matched, info, js)
            )

    # Greedily accept highest-evidence non-overlapping segments first.
    candidates.sort(key=lambda s: (s.info, s.matched), reverse=True)
    segments: list[PrngSegment] = []
    covered = np.zeros(n, dtype=bool)
    for seg in candidates:
        if covered[seg.first : seg.last + 1].mean() > 0.5:
            continue
        covered[seg.first : seg.last + 1] = True
        segments.append(seg)
    segments.sort(key=lambda s: s.first)
    return segments


# --------------------------------------------------------------------------- #
# Second-difference ordinal index for additive PRNG noise (SL-PRNG-003)
# --------------------------------------------------------------------------- #
@dataclass
class PrngNoiseSegment:
    """A run where ``y[first:last+1] ~ smooth(i) + a * stream[offset + i]``."""

    stream: int
    first: int
    last: int  # inclusive in original y coordinates
    offset: int  # stream draw index aligned with ``first``
    a: float
    matched: int
    pearson_r: float
    spearman_r: float
    mad_reduction: float
    evidence_digits: float
    transform: str = "linear"  # "linear" or "log10"


@lru_cache(maxsize=4)
def build_diff2_index(seeds: tuple[int, ...], length: int) -> OrdinalIndex:
    """Build an ordinal-pattern index (window 9) over second differences ``diff(x, n=2)``."""
    base = build_index(seeds, length)
    d2 = np.diff(base.matrix, n=2, axis=1)
    L = d2.shape[1]
    code_parts: list[np.ndarray] = []
    pos_parts: list[np.ndarray] = []
    for si in range(d2.shape[0]):
        row = d2[si]
        fin = np.isfinite(row)
        eff_n = int(fin.sum()) if fin.all() else int(np.argmin(fin))
        n_pos = eff_n - WINDOW_D2 + 1
        if n_pos <= 0:
            continue
        win = sliding_window_view(row[:eff_n], WINDOW_D2)
        c_row, tf_row = lehmer_codes(win, _FACT_D2)
        idx_ok = np.flatnonzero(tf_row)
        code_parts.append(c_row[idx_ok])
        pos_parts.append((si * L + idx_ok).astype(np.int32))
    codes = np.concatenate(code_parts) if code_parts else np.empty(0, dtype=np.int64)
    flat_pos = np.concatenate(pos_parts) if pos_parts else np.empty(0, dtype=np.int32)
    order = np.argsort(codes, kind="stable")
    counts = np.bincount(codes.astype(np.int32), minlength=_N_PATTERNS_D2)  # int32: wasm32-safe
    offsets = np.empty(_N_PATTERNS_D2 + 1, dtype=np.int32)
    offsets[0] = 0
    np.cumsum(counts, out=offsets[1:])
    return OrdinalIndex(base.streams, d2, offsets, flat_pos[order].astype(np.int32))


def _spearman_corr(x: np.ndarray, y: np.ndarray) -> float:
    """Fast Spearman rank correlation without scipy overhead on small arrays."""
    rx = np.argsort(np.argsort(x)).astype(np.float64)
    ry = np.argsort(np.argsort(y)).astype(np.float64)
    rx -= rx.mean()
    ry -= ry.mean()
    denom = float(np.sqrt(np.dot(rx, rx) * np.dot(ry, ry)))
    return float(np.dot(rx, ry) / denom) if denom > 0 else 0.0


def match_noise_sequence(
    y: np.ndarray,
    base_index: OrdinalIndex,
    d2_index: OrdinalIndex,
    min_len: int = 16,
    transform: str = "linear",
) -> list[PrngNoiseSegment]:
    """Detect ``y = smooth(i) + a * stream[offset + i]`` via second differences.

    Applies strict anti-false-positive guards: high Pearson *and* Spearman
    correlation on ``diff(y, 2)``, substantial MAD reduction when subtracting
    ``a * stream``, high non-zero density, and conservative autocorrelation-
    adjusted significance.
    """
    n = len(y)
    if n < min_len:
        return []
    dy = np.diff(y, n=2)
    m = len(dy)
    if m < WINDOW_D2:
        return []
    win = sliding_window_view(dy, WINDOW_D2)
    q_pos = np.arange(m - WINDOW_D2 + 1)
    if len(q_pos) > 250:
        q_pos = np.unique(np.linspace(0, m - WINDOW_D2, 250).astype(np.int64))
    qwin = win[q_pos]
    srt = np.sort(qwin, axis=1)
    distinct = 1 + (np.diff(srt, axis=1) > 0).sum(axis=1)
    keep = distinct >= 7
    q_pos, qwin = q_pos[keep], qwin[keep]
    if len(q_pos) == 0:
        return []

    L = d2_index.length
    candidates: list[PrngNoiseSegment] = []
    seen_align: set[tuple[int, int]] = set()
    for sign in (1.0, -1.0):
        codes, tf = lehmer_codes(sign * qwin, _FACT_D2)
        lo = d2_index.offsets[codes]
        hi = d2_index.offsets[codes + 1]
        counts = np.where(tf, hi - lo, 0)
        if counts.sum() == 0:
            continue
        qi = np.repeat(np.arange(len(q_pos)), counts)
        starts = np.repeat(lo, counts)
        within = np.arange(counts.sum()) - np.repeat(np.cumsum(counts) - counts, counts)
        cand = d2_index.flat_pos[starts + within]
        si, off = cand // L, cand % L
        xw = d2_index.matrix[si[:, None], off[:, None] + np.arange(WINDOW_D2)[None, :]]
        p = q_pos[qi]
        yw = win[p]
        xc = xw - xw.mean(axis=1, keepdims=True)
        yc = yw - yw.mean(axis=1, keepdims=True)
        sxx = (xc * xc).sum(axis=1)
        syy = (yc * yc).sum(axis=1)
        sxy = (xc * yc).sum(axis=1)
        denom = np.sqrt(sxx * syy)
        r9 = np.where(denom > 0, sxy / np.where(denom > 0, denom, 1.0), 0.0)
        hi_r = np.flatnonzero(np.abs(r9) >= 0.992)
        if len(hi_r) == 0:
            continue
        # Vectorised 11-cell prefilter: require >=2 adjacent d2 cells to fit within 0.40*std(yw)
        p11 = p[hi_r]
        si11 = si[hi_r]
        off11 = off[hi_r]
        a11 = sxy[hi_r] / np.where(sxx[hi_r] > 0, sxx[hi_r], 1.0)
        tol11 = 0.40 * np.sqrt(syy[hi_r] / WINDOW_D2)

        def _d2_ok(delta: int) -> np.ndarray:
            valid = (p11 + delta >= 0) & (p11 + delta < m) & (off11 + delta >= 0) & (off11 + delta < L)
            pp = np.clip(p11 + delta, 0, m - 1)
            oo = np.clip(off11 + delta, 0, L - 1)
            return valid & (np.abs(dy[pp] - a11 * d2_index.matrix[si11, oo]) <= tol11)

        r1, r2 = _d2_ok(WINDOW_D2), _d2_ok(WINDOW_D2 + 1)
        l1, l2 = _d2_ok(-1), _d2_ok(-2)
        pass11 = (r1 & r2) | (l1 & l2) | (l1 & r1)
        for c in hi_r[pass11]:
            s_i, o_i, pos = int(si[c]), int(off[c]), int(p[c])
            align = (s_i, o_i - pos)
            if align in seen_align:
                continue
            seen_align.add(align)
            stream_d2 = d2_index.matrix[s_i]
            x0, y0 = xw[c], yw[c]
            x0c = x0 - x0.mean()
            sxx0 = float(np.dot(x0c, x0c))
            if sxx0 <= 0:
                continue
            a = float(np.dot(x0c, y0 - y0.mean()) / sxx0)
            if a == 0.0:
                continue
            scale_dy = float(np.std(y0))
            if scale_dy <= 0:
                continue

            def cell_ok(j: int) -> bool:
                k = o_i + (j - pos)
                return 0 <= k < L and abs(dy[j] - a * stream_d2[k]) <= 0.35 * scale_dy

            right, gap, j = pos + WINDOW_D2 - 1, 0, pos + WINDOW_D2
            while j < m and gap <= 2:
                if cell_ok(j):
                    right, gap = j, 0
                else:
                    gap += 1
                j += 1
            left, gap, j = pos, 0, pos - 1
            while j >= 0 and gap <= 2:
                if cell_ok(j):
                    left, gap = j, 0
                else:
                    gap += 1
                j -= 1

            span_len = right - left + 1
            if span_len < min_len - 2:
                continue
            k0 = o_i + (left - pos)
            xs = stream_d2[k0 : k0 + span_len]
            ys = dy[left : right + 1]
            # Anti-FP guard 1: non-zero density (reject sparse step/spike series)
            if float(np.mean(np.abs(ys) > 0)) < 0.80:
                continue
            # Refit slope a across full span
            xsc = xs - xs.mean()
            sxx_full = float(np.dot(xsc, xsc))
            if sxx_full <= 0:
                continue
            a_full = float(np.dot(xsc, ys - ys.mean()) / sxx_full)
            r_full = abs(float(np.corrcoef(xs, ys)[0, 1]))
            if not math.isfinite(r_full) or r_full < 0.97:
                continue
            # Anti-FP guard 2: Spearman rank correlation (rejects outlier-driven Pearson r)
            rho = abs(_spearman_corr(xs, ys))
            if rho < 0.95:
                continue
            # Anti-FP guard 3: MAD of d2(y - a*x) must drop >= 4x vs MAD(d2(y))
            mad_before = float(np.median(np.abs(ys - np.median(ys))))
            if mad_before <= 0:
                continue
            res_d2 = ys - a_full * xs
            mad_after = float(np.median(np.abs(res_d2 - np.median(res_d2))))
            mad_ratio = mad_after / mad_before
            if mad_ratio > 0.25:
                continue
            # Anti-FP guard 4: conservative autocorrelation-adjusted evidence
            r2 = min(r_full * r_full, 1.0 - 1e-15)
            neg_log = -math.log10(max(1.0 - r2, 1e-15))
            ev_raw = 0.5 * (span_len - 2) * neg_log
            ev_eff = 0.5 * max(0.65 * span_len - 2.0, 1.0) * neg_log
            if ev_raw < 20.0 or ev_eff < 14.0:
                continue
            candidates.append(
                PrngNoiseSegment(
                    stream=s_i,
                    first=left,
                    last=right + 2,
                    offset=k0,
                    a=a_full,
                    matched=span_len + 2,
                    pearson_r=r_full,
                    spearman_r=rho,
                    mad_reduction=round(1.0 / max(mad_ratio, 1e-9), 1),
                    evidence_digits=round(ev_eff, 1),
                    transform=transform,
                )
            )

    candidates.sort(key=lambda s: (s.evidence_digits, s.matched), reverse=True)
    segments: list[PrngNoiseSegment] = []
    covered = np.zeros(n, dtype=bool)
    for seg in candidates:
        if covered[seg.first : seg.last + 1].mean() > 0.5:
            continue
        covered[seg.first : seg.last + 1] = True
        segments.append(seg)
    segments.sort(key=lambda s: s.first)
    return segments


def default_diff2_index(seeds: Sequence[int], length: int) -> OrdinalIndex:
    return build_diff2_index(tuple(int(s) for s in seeds), int(length))


def match_residual_sequence(
    x_cov: np.ndarray,
    y: np.ndarray,
    decimals: np.ndarray,
    index: OrdinalIndex,
    min_matched: int = 10,
) -> list[tuple[PrngSegment, float]]:
    """Detect ``y = c1 * x_cov + a * stream[offset + i] + b`` within rounding tolerance.

    Uses ordinal-pattern lookup on the initial OLS residual ``y - (s*x_cov + c)``,
    then refits the exact 3-parameter linear model ``[x_cov, stream, 1] -> y``
    so OLS slope-estimation bias does not break rounding-tolerance verification.
    Returns ``[(PrngSegment, c1), ...]``.
    """
    n = len(y)
    if n < max(WINDOW, min_matched) or len(np.unique(y)) < 12:
        return []
    slope0, int0 = (float(v) for v in np.polyfit(x_cov, y, 1))
    resid = y - (slope0 * x_cov + int0)
    std_resid = float(np.std(resid))
    if len(np.unique(resid)) < 8 or std_resid <= 0:
        return []
    tol = _tolerances(y, decimals)
    if float(np.median(tol)) > 0.12 * std_resid:
        return []
    win_r = sliding_window_view(resid, WINDOW)
    q_pos = np.arange(n - WINDOW + 1)
    if len(q_pos) > 1000:
        q_pos = np.unique(np.linspace(0, n - WINDOW, 1000).astype(np.int64))
    qwin = win_r[q_pos]
    srt = np.sort(qwin, axis=1)
    distinct = 1 + (np.diff(srt, axis=1) > 0).sum(axis=1)
    spread = srt[:, -1] - srt[:, 0]
    qtol = sliding_window_view(tol, WINDOW)[q_pos]
    keep = (distinct >= 6) & (spread > 4.0 * np.median(qtol, axis=1))
    q_pos, qwin = q_pos[keep], qwin[keep]
    if len(q_pos) == 0:
        return []

    L = index.length
    hyp = float(index.n_windows) * 2 * max(len(q_pos), 1)
    need = math.log10(max(hyp, 10.0)) + SIGNIFICANCE_MARGIN + 1.0
    std_x_cov = max(float(np.std(x_cov)), 1e-12)
    c1_band = max(abs(slope0) * 1.0, 2.5 * float(np.std(resid)) / std_x_cov)

    candidates: list[tuple[PrngSegment, float]] = []
    seen_align: set[tuple[int, int]] = set()
    for sign in (1.0, -1.0):
        codes, tf = lehmer_codes(sign * qwin)
        lo = index.offsets[codes]
        hi = index.offsets[codes + 1]
        counts = np.where(tf, hi - lo, 0)
        if counts.sum() == 0:
            continue
        qi = np.repeat(np.arange(len(q_pos)), counts)
        starts = np.repeat(lo, counts)
        within = np.arange(counts.sum()) - np.repeat(np.cumsum(counts) - counts, counts)
        cand = index.flat_pos[starts + within]
        si, off = cand // L, cand % L
        xw = index.matrix[si[:, None], off[:, None] + np.arange(WINDOW)[None, :]]
        p = q_pos[qi]
        idx_w = p[:, None] + np.arange(WINDOW)[None, :]
        uw = x_cov[idx_w]
        yw = y[idx_w]
        tw = tol[idx_w]
        # Vectorised 3-parameter OLS y = c1 * u + a * x + b via 2x2 normal equations
        um = uw.mean(axis=1, keepdims=True)
        xm = xw.mean(axis=1, keepdims=True)
        ym = yw.mean(axis=1, keepdims=True)
        uc, xc, yc = uw - um, xw - xm, yw - ym
        suu = (uc * uc).sum(axis=1)
        sxx = (xc * xc).sum(axis=1)
        sux = (uc * xc).sum(axis=1)
        suy = (uc * yc).sum(axis=1)
        sxy = (xc * yc).sum(axis=1)
        det = suu * sxx - sux * sux
        safe_det = np.where(det > 1e-30, det, 1.0)
        c1_arr = np.where(det > 1e-30, (sxx * suy - sux * sxy) / safe_det, 0.0)
        a_arr = np.where(det > 1e-30, (suu * sxy - sux * suy) / safe_det, 0.0)
        b_arr = ym[:, 0] - c1_arr * um[:, 0] - a_arr * xm[:, 0]
        pred = c1_arr[:, None] * uw + a_arr[:, None] * xw + b_arr[:, None]
        rw = win_r[p]
        rc = rw - rw.mean(axis=1, keepdims=True)
        srr = (rc * rc).sum(axis=1)
        sig_a = (a_arr * a_arr * sxx) >= 0.35 * srr
        ok = (
            (det > 1e-30)
            & sig_a
            & (np.abs(c1_arr - slope0) <= c1_band)
            & np.all(np.abs(yw - pred) <= 1.2 * tw, axis=1)
        )
        # Vectorised 10-cell filter: a length>=10 match must fit >=2 adjacent cells
        ok_idx = np.flatnonzero(ok)
        if len(ok_idx) == 0:
            continue
        p9 = p[ok_idx]
        si9 = si[ok_idx]
        off9 = off[ok_idx]
        c1_9, a_9, b_9 = c1_arr[ok_idx], a_arr[ok_idx], b_arr[ok_idx]

        def _fit_at(delta: int) -> np.ndarray:
            valid = (p9 + delta >= 0) & (p9 + delta < n) & (off9 + delta >= 0) & (off9 + delta < L)
            pp = np.clip(p9 + delta, 0, n - 1)
            oo = np.clip(off9 + delta, 0, L - 1)
            return valid & (
                np.abs(y[pp] - (c1_9 * x_cov[pp] + a_9 * index.matrix[si9, oo] + b_9))
                <= 1.3 * tol[pp]
            )

        r1, r2 = _fit_at(WINDOW), _fit_at(WINDOW + 1)
        l1, l2 = _fit_at(-1), _fit_at(-2)
        pass10 = (r1 & r2) | (l1 & l2) | (l1 & r1)
        for c in ok_idx[pass10]:
            s_i, o_i, pos = int(si[c]), int(off[c]), int(p[c])
            align = (s_i, o_i - pos)
            if align in seen_align:
                continue
            stream = index.matrix[s_i]
            c1, a_c, b_c = float(c1_arr[c]), float(a_arr[c]), float(b_arr[c])

            # Extend with y_adj = y - c1 * x_cov
            seg = _extend(y - c1 * x_cov, tol, stream, pos, o_i, a_c, b_c)
            for _ in range(2):
                if seg is None:
                    break
                first, last, offset, mask = seg
                js = np.flatnonzero(mask)
                if len(js) >= 4:
                    xs = stream[offset + (js - first)]
                    A_f = np.column_stack([x_cov[js], xs, np.ones(len(js))])
                    coef_f, *_ = np.linalg.lstsq(A_f, y[js], rcond=None)
                    c1, a_c, b_c = float(coef_f[0]), float(coef_f[1]), float(coef_f[2])
                seg = _extend(y - c1 * x_cov, tol, stream, pos, o_i, a_c, b_c) or seg
            if seg is None:
                continue
            first, last, offset, mask = seg
            matched = int(mask.sum())
            span = last - first + 1
            if matched < min_matched or matched / max(span, 1) < 0.85:
                continue
            js = np.flatnonzero(mask)
            xs = stream[offset + (js - first)]
            res_true = y[js] - c1 * x_cov[js]
            std_r = float(np.std(res_true))
            if std_r <= 0 or float(np.median(tol[js])) > 0.12 * std_r:
                continue
            if abs(a_c) * float(np.std(xs)) < 0.75 * std_r:
                continue
            r_res = abs(float(np.corrcoef(res_true, xs)[0, 1]))
            if not math.isfinite(r_res) or r_res < 0.99:
                continue
            err_std = float(np.std(res_true - (a_c * xs + b_c)))
            if err_std > 0.15 * std_r:
                continue
            info = _information(y - c1 * x_cov, tol, mask)
            if info < need:
                continue
            seen_align.add(align)
            candidates.append(
                (PrngSegment(s_i, first, last, offset, a_c, b_c, matched, info, js), c1)
            )
    candidates.sort(key=lambda t: (t[0].info, t[0].matched), reverse=True)
    return candidates[:1]


def _extend(y: np.ndarray, tol: np.ndarray, stream: np.ndarray, pos: int, off: int, a: float,
            b: float) -> tuple[int, int, int, np.ndarray] | None:
    """Grow a verified window in both directions while ``a * stream + b`` keeps matching."""
    n, L = len(y), len(stream)
    mask = np.zeros(n, dtype=bool)
    mask[pos : pos + WINDOW] = True

    def ok(j: int) -> bool:
        k = off + (j - pos)
        return 0 <= k < L and np.isfinite(y[j]) and abs(y[j] - (a * stream[k] + b)) <= 1.25 * tol[j]

    last, gap, j = pos + WINDOW - 1, 0, pos + WINDOW
    while j < n and gap <= MAX_GAP and off + (j - pos) < L:
        if ok(j):
            mask[j], last, gap = True, j, 0
        else:
            gap += 1
        j += 1
    first, gap, j = pos, 0, pos - 1
    while j >= 0 and gap <= MAX_GAP and off + (j - pos) >= 0:
        if ok(j):
            mask[j], first, gap = True, j, 0
        else:
            gap += 1
        j -= 1
    return first, last, off + (first - pos), mask


def default_index(seeds: Sequence[int], length: int) -> OrdinalIndex:
    return build_index(tuple(int(s) for s in seeds), int(length))
