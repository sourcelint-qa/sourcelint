# SourceLint Rule Reference (`SL-*`)

> **Disclaimer:** SourceLint is a pre-submission QA tool only. Flags indicate statistical or structural anomalies requiring human review, **NOT** proof of misconduct or fabrication.

All rules run **100% offline** with deterministic algorithms and zero LLM dependencies. Findings use three standardized severity levels:

- **`HIGH`**: High-priority anomaly — verify against raw instrument files before submission.
- **`WARN`**: Structural or statistical warning — review recommended.
- **`INFO`**: Informational context only (e.g., index-like sequences or large-N digit notes).

---

## PRNG, Placeholders & Synthetic Patterns

### `SL-PRNG-001` — Seeded PRNG Sequence (`HIGH`)
- **Trigger logic:** Flags contiguous numeric runs (length >= 6) that reproduce the output of common seeded pseudorandom generators (`numpy.random.default_rng`, legacy `numpy.random.seed`, Python `random.seed`; normal & uniform distributions; default seeds `0, 1, 2, 42, 123, 1234, 2024, 2025, 2026`), either exactly within rounding tolerance or under a linear transform `a * x + b` (`|r| >= 0.9999`).
- **Common benign false positives:** Legitimate Monte Carlo simulations, bootstrap resamples, or synthetic benchmark figures included intentionally in Source Data.
- **Why it matters:** Plotting scripts and notebook templates frequently initialize dummy data with `seed=42` or `seed=123`; catching leftover simulated columns before submission prevents embarrassing corrections.

### `SL-PRNG-002` — Placeholder, Error Code, or Trivial Synthetic Pattern (`WARN` / `INFO`)
- **Trigger logic:** Flags placeholder tokens (`TODO`, `TBD`, `dummy`, `fake`, `placeholder`, `test`), draft sheet names, spreadsheet error values (`#DIV/0!`, `#REF!`, `#N/A`, etc.), constant columns, exact arithmetic progressions, exactly repeating short blocks, and uncleaned missing-value sentinels (`-999`, `9999`). Index/time/dose progressions and small-integer group codes are downgraded to `INFO`.
- **Common benign false positives:** Fixed experimental parameters (constant gain/temperature), evenly spaced time/dose axes, or intentionally coded factor levels.
- **Why it matters:** Draft comments, broken Excel formulas, and sentinel codes (`-999`) silently corrupt downstream plots and summary statistics if left in submitted tables.

---

## Duplication

### `SL-DUP-001` — Exact or Near-Identical Duplicated Data (`HIGH` / `WARN`)
- **Trigger logic:** Uses vectorized 64-bit polynomial rolling hashes over sliding windows (default length >= 8) to detect identical columns, duplicated subsequences, re-rounded near-duplicates (4 significant digits), and duplicated sheets across columns, sheets, and files.
- **Common benign false positives:** A shared control group intentionally reused across multiple figure panels, or a reference standard curve repeated for convenience.
- **Why it matters:** Accidental copy-paste of one panel's data into another is one of the most frequent causes of post-publication errata and PubPeer queries.

### `SL-DUP-002` — Shift/Scale Duplicated Data (Copy-Shift) (`HIGH` / `WARN`)
- **Trigger logic:** Detects pairs of distinct non-trivial columns or subsequences (length >= 6) not already flagged by `SL-DUP-001` where one is a constant offset (`y = x + b`, near-zero variance in `y - x`) or a linear transform (`y = a * x + b`, `|r| >= 0.9999`) of the other.
- **Common benign false positives:** Intentional unit conversions (e.g., Celsius to Fahrenheit, mV to V), baseline-subtracted vs. raw columns stored side by side, or fold-change normalized columns.
- **Why it matters:** Copy-shifted or linearly rescaled series across supposedly independent experimental groups are a well-documented PubPeer anomaly; confirming whether the relationship is an intentional derived column takes seconds before submission.

---

## Statistical Sanity

### `SL-STAT-001` — GRIM-Inconsistent Mean (`WARN` / `INFO`)
- **Trigger logic:** Applies the Granularity-Related Inconsistency of Means (GRIM) test to tables containing `Mean` and `N` columns, checking whether each reported mean can be expressed as `integer_sum / (N * n_items)` within half a unit of the last displayed decimal. Downgraded to `INFO` if > 50% of rows fail (suggesting continuous rather than integer underlying data).
- **Common benign false positives:** Continuous measurements (fluorescence, mass, concentration), missing values where effective `N` differs from reported `N`, or weighted means.
- **Why it matters:** For integer scales (Likert items, cell/colony counts, clinical scores), GRIM immediately catches typos in reported means or sample sizes.

### `SL-STAT-002` — Summary Row Mismatch (`HIGH` / `WARN`)
- **Trigger logic:** Recomputes `Mean`, `SD` (both sample `ddof=1` and population `ddof=0`), `SEM`, `Median`, `N`, `Sum`, `Min`, and `Max` summary rows from the raw numeric block immediately above them and flags discrepancies beyond rounding tolerance.
- **Common benign false positives:** Undocumented outlier exclusions, weighted averages, or summary rows referencing a non-contiguous range.
- **Why it matters:** Editing raw data after pasting static summary values is a classic spreadsheet mistake that leads to figure bars disagreeing with published Source Data.

### `SL-STAT-003` — Repeated Summary or Error Values (`WARN`)
- **Trigger logic:** Flags identical multi-decimal (`>= 2` decimals, `>= 3` significant digits) SD or SEM values appearing in summary rows across independent groups/columns (excluding byte-identical raw columns already flagged by `SL-DUP-001`), as well as repeated `(Mean, SD/SEM)` tuples or repeated multi-decimal error values in summary tables.
- **Common benign false positives:** Small integer datasets with limited possible variance values, or heavily rounded summary tables.
- **Why it matters:** Identical multi-decimal error bars across independent experimental conditions are a frequent indicator of copy-pasted SD/SEM cells.

### `SL-STAT-004` — Terminal-Digit Distribution Note (`INFO`)
- **Trigger logic:** Runs a chi-square test on terminal digits when `N >= 50` (and values have >= 3 significant digits), flagging extreme non-uniformity or suspiciously exact uniformity (`p < 1e-4`) strictly as `INFO`.
- **Common benign false positives:** Instrument quantization/resolution limits, calibration steps, or unit conversions (e.g., multiplying integers by 2.5).
- **Why it matters:** Provides low-noise statistical context to review only alongside higher-severity flags.

---

## Excel Workbook Structure

### `SL-EXCEL-001` — Mixed Formula and Hardcoded Numeric Values (`HIGH`)
- **Trigger logic:** Inspects underlying formulas in `.xlsx`/`.xlsm` workbooks (`openpyxl`, `data_only=False`). Flags any column or row where the majority of numeric cells (`>= 60%`, at least 3 cells) use formulas, yet one or more cells contain hardcoded numeric constants.
- **Common benign false positives:** Intentional manual baseline overrides, boundary/initial conditions in recursive formulas (e.g., row 2 = `0`, rows 3+ = `=A2+...`), or pasted calibration constants.
- **Why it matters:** A single silently hardcoded value inside a formula column or summary row often indicates an accidental manual overwrite or broken drag-fill.

### `SL-EXCEL-002` — Hidden Sheet, Row, or Column with Numeric Data (`WARN` / `INFO`)
- **Trigger logic:** Inspects `.xlsx`/`.xlsm` sheet visibility (`hidden` / `veryHidden`) and row/column hidden flags, flagging any hidden sheet, row, or column that contains numeric values or formulas.
- **Common benign false positives:** Helper calculation columns intentionally hidden for presentation, or intermediate lookup tables.
- **Why it matters:** Authors frequently hide draft tabs, failed pilot runs, or excluded samples instead of removing or documenting them—accidentally publishing private or unannotated data in journal Source Data workbooks.
