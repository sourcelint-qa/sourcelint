"""Bit-exact ports of non-Python pseudorandom generators (MATLAB, R, Java).

Only NumPy (plus SciPy ``ndtri`` for R) is required. These reproduce the
*default* generators that users of other languages typically hit in analysis
scripts:

* **MATLAB** (``rng default`` / ``rng(seed)``, Mersenne Twister):
  ``rand`` (53-bit ``genrand_res53``) and ``randn`` (MATLAB's 256-level
  ziggurat). ``rng(0)`` / ``rng default`` uses MT seed 5489. The ``randn``
  port follows the Python port published by Blacklight
  (blacklight.science, "Hundreds of papers report randomly generated numbers
  as data", 2026) and is verified against MATLAB's documented output of
  ``rng default; randn(5)``.
* **R** (``set.seed(seed)``, default ``Mersenne-Twister`` + ``Inversion``):
  ``runif`` and ``rnorm``.
* **Java** (``java.util.Random(seed)``, 48-bit LCG + polar Box-Muller):
  ``nextDouble`` and ``nextGaussian``.
"""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

_TWO32 = 2.0**32


# --------------------------------------------------------------------------- #
# Raw MT19937 word streams
# --------------------------------------------------------------------------- #
def _mt_init_genrand_words(seed: int, n: int) -> np.ndarray:
    """``n`` tempered 32-bit outputs of MT19937 seeded with ``init_genrand(seed)``."""
    bg = np.random.MT19937()
    bg._legacy_seeding(int(seed) & 0xFFFFFFFF)  # init_genrand, as MATLAB / RandomState
    return bg.random_raw(n).astype(np.uint64)


def _r_mt_words(seed: int, n: int) -> np.ndarray:
    """``n`` tempered 32-bit outputs of R's Mersenne-Twister after ``set.seed(seed)``."""
    s = int(seed) & 0xFFFFFFFF
    for _ in range(50):  # initial scrambling (RNG_Init)
        s = (69069 * s + 1) & 0xFFFFFFFF
    key = np.empty(625, dtype=np.uint64)
    for j in range(625):
        s = (69069 * s + 1) & 0xFFFFFFFF
        key[j] = s
    # i_seed[0] is the position slot (reset to 624 by FixupSeeds); i_seed[1:] is mt[].
    bg = np.random.MT19937()
    bg.state = {"bit_generator": "MT19937", "state": {"key": key[1:].astype(np.uint32), "pos": 624}}
    return bg.random_raw(n).astype(np.uint64)


# --------------------------------------------------------------------------- #
# MATLAB
# --------------------------------------------------------------------------- #
def _matlab_seed(seed: int) -> int:
    return 5489 if seed == 0 else seed


def matlab_rand(seed: int, n: int) -> np.ndarray:
    """MATLAB ``rand(n, 1)`` after ``rng(seed)`` (``rng default`` == ``rng(0)``)."""
    w = _mt_init_genrand_words(_matlab_seed(seed), 2 * n)
    a = (w[0::2] >> np.uint64(5)).astype(np.float64)
    b = (w[1::2] >> np.uint64(6)).astype(np.float64)
    return (a * 67108864.0 + b) / 9007199254740992.0


def _zig_table(c: int = 256, r: float = 3.6541528853610088, v: float = 4.928673233974655e-3):
    x = np.zeros(c + 1)
    f = np.exp(-0.5 * r * r)
    x[0] = v / f
    x[1] = r
    for i in range(2, c):
        x[i] = np.sqrt(-2 * np.log(v / x[i - 1] + f))
        f = np.exp(-0.5 * x[i] ** 2)
    return x


_ZX = _zig_table()
_ZRATIO = _ZX[1:] / _ZX[:-1]
_ZF = np.exp(-0.5 * _ZX**2)


@lru_cache(maxsize=64)
def _matlab_randn_cached(seed: int, n: int) -> np.ndarray:
    words = [int(v) for v in _mt_init_genrand_words(_matlab_seed(seed), 2 * n + 4096)]
    pos = 0

    def word() -> int:
        nonlocal pos, words
        if pos >= len(words):
            bg_extra = _mt_init_genrand_words(_matlab_seed(seed), len(words) + 4096)
            words = [int(v) for v in bg_extra]
        pos += 1
        return words[pos - 1]

    def unif() -> float:
        a, b = word() >> 5, word() >> 6
        return (a * 67108864 + b) / 9007199254740992

    out: list[float] = []
    while len(out) < n:
        a, b = word(), word()
        j = 255 - (b >> 24)
        u = 2 * (((a >> 3) << 23) | ((b & 0xFFFFFF) >> 1)) / 2.0**52 - 1
        if abs(u) < _ZRATIO[j]:
            out.append(u * _ZX[j])
            continue
        if j == 0:  # tail
            while True:
                x = -np.log(unif()) / _ZX[1]
                y = -np.log(unif())
                if y + y >= x * x:
                    break
            out.append(_ZX[1] + x if u > 0 else -_ZX[1] - x)
        else:  # wedge
            x = u * _ZX[j]
            if _ZF[j] + unif() * (_ZF[j + 1] - _ZF[j]) < np.exp(-0.5 * x * x):
                out.append(x)
    arr = np.array(out, dtype=np.float64)
    arr.setflags(write=False)
    return arr


def matlab_randn(seed: int, n: int) -> np.ndarray:
    """MATLAB ``randn(n, 1)`` after ``rng(seed)`` (``rng default`` == ``rng(0)``)."""
    return np.array(_matlab_randn_cached(int(seed), int(n)))


# --------------------------------------------------------------------------- #
# R
# --------------------------------------------------------------------------- #
def _r_unif_from_words(w: np.ndarray) -> np.ndarray:
    u = w.astype(np.float64) * 2.3283064365386963e-10
    i2_32m1 = 2.328306437080797e-10  # fixup(): keep values strictly inside (0, 1)
    u[u <= 0.0] = 0.5 * i2_32m1
    u[1.0 - u <= 0.0] = 1.0 - 0.5 * i2_32m1
    return u


def r_runif(seed: int, n: int) -> np.ndarray:
    """R ``runif(n)`` after ``set.seed(seed)`` (default RNG kind)."""
    return _r_unif_from_words(_r_mt_words(seed, n))


def r_rnorm(seed: int, n: int) -> np.ndarray:
    """R ``rnorm(n)`` after ``set.seed(seed)`` (Mersenne-Twister + Inversion)."""
    from scipy.special import ndtri

    u = _r_unif_from_words(_r_mt_words(seed, 2 * n))
    big = 134217728.0  # 2^27
    v = (np.floor(big * u[0::2]) + u[1::2]) / big
    return ndtri(v)


# --------------------------------------------------------------------------- #
# Java (java.util.Random)
# --------------------------------------------------------------------------- #
_JAVA_MASK = (1 << 48) - 1
_JAVA_MULT = 0x5DEECE66D
_JAVA_ADD = 0xB
_JAVA_INV_2_53 = 1.0 / float(1 << 53)


@lru_cache(maxsize=64)
def _java_random_cached(seed: int, n: int) -> tuple[np.ndarray, np.ndarray]:
    state = (int(seed) ^ _JAVA_MULT) & _JAVA_MASK
    u = np.empty(n, dtype=np.float64)
    for i in range(n):
        state = (state * _JAVA_MULT + _JAVA_ADD) & _JAVA_MASK
        hi = state >> 22  # 26 bits
        state = (state * _JAVA_MULT + _JAVA_ADD) & _JAVA_MASK
        lo = state >> 21  # 27 bits
        u[i] = ((hi << 27) + lo) * _JAVA_INV_2_53

    state = (int(seed) ^ _JAVA_MULT) & _JAVA_MASK
    g = np.empty(n, dtype=np.float64)
    i = 0
    log = math.log
    sqrt = math.sqrt
    while i < n:
        while True:
            state = (state * _JAVA_MULT + _JAVA_ADD) & _JAVA_MASK
            hi = state >> 22
            state = (state * _JAVA_MULT + _JAVA_ADD) & _JAVA_MASK
            lo = state >> 21
            v1 = 2.0 * (((hi << 27) + lo) * _JAVA_INV_2_53) - 1.0
            state = (state * _JAVA_MULT + _JAVA_ADD) & _JAVA_MASK
            hi = state >> 22
            state = (state * _JAVA_MULT + _JAVA_ADD) & _JAVA_MASK
            lo = state >> 21
            v2 = 2.0 * (((hi << 27) + lo) * _JAVA_INV_2_53) - 1.0
            s = v1 * v1 + v2 * v2
            if 0.0 < s < 1.0:
                break
        mul = sqrt(-2.0 * log(s) / s)
        g[i] = v1 * mul
        i += 1
        if i < n:
            g[i] = v2 * mul
            i += 1
    u.setflags(write=False)
    g.setflags(write=False)
    return u, g


def java_random_double(seed: int, n: int) -> np.ndarray:
    """Java ``new java.util.Random(seed).nextDouble()`` repeated ``n`` times."""
    return np.array(_java_random_cached(int(seed), int(n))[0])


def java_random_gaussian(seed: int, n: int) -> np.ndarray:
    """Java ``new java.util.Random(seed).nextGaussian()`` repeated ``n`` times."""
    return np.array(_java_random_cached(int(seed), int(n))[1])


def self_check() -> None:
    """Assert the ports reproduce documented reference outputs."""
    assert np.allclose(np.round(matlab_randn(0, 5), 4), [0.5377, 1.8339, -2.2588, 0.8622, 0.3188])
    assert np.allclose(np.round(matlab_rand(0, 3), 4), [0.8147, 0.9058, 0.1270])
    # R: set.seed(42); rnorm(3) / set.seed(123); runif(3)
    assert np.allclose(np.round(r_rnorm(42, 3), 6), [1.370958, -0.564698, 0.363128])
    assert np.allclose(np.round(r_runif(123, 3), 7), [0.2875775, 0.7883051, 0.4089769])
    # Java: new java.util.Random(0/42) nextDouble() and nextGaussian()
    assert np.allclose(np.round(java_random_double(0, 3), 9), [0.730967787, 0.240536416, 0.637417425])
    assert np.allclose(np.round(java_random_gaussian(42, 3), 9), [1.141905315, 0.919407949, -0.949866637])
