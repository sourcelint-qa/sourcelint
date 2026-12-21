"""Regression: PRNG indexes must build under wasm32 (Pyodide) numpy casting rules.

On 32-bit numpy (``np.intp == int32``), ``np.bincount`` rejects int64 input with
"Cannot cast array data from dtype('int64') to dtype('int32') according to the rule
'safe'". This silently disabled every PRNG detector in the browser scanner.
"""

from __future__ import annotations

import numpy as np
import pytest

from sourcelint.detectors import prng_index


def test_index_builders_avoid_int64_bincount(monkeypatch: pytest.MonkeyPatch) -> None:
    orig = np.bincount

    def strict_bincount(x, *args, **kwargs):
        arr = np.asarray(x)
        if not np.can_cast(arr.dtype, np.int32, "safe"):
            raise TypeError(
                f"Cannot cast array data from dtype('{arr.dtype}') to dtype('int32') "
                "according to the rule 'safe'"
            )
        return orig(x, *args, **kwargs)

    monkeypatch.setattr(prng_index.np, "bincount", strict_bincount)
    seeds = (7, 11)  # unusual seeds -> not served from the lru_cache of earlier tests
    base = prng_index.build_index.__wrapped__(seeds, 600)
    d2 = prng_index.build_diff2_index.__wrapped__(seeds, 600)
    assert base.n_windows > 0 and d2.n_windows > 0
    assert int(base.offsets[-1]) == base.n_windows
