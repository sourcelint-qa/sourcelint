# SourceLint Rule Reference (`SL-*`)

> **Disclaimer:** SourceLint is a pre-submission QA tool only. Flags indicate statistical or structural anomalies requiring human review, **NOT** proof of misconduct or fabrication.

All rules run **100% offline** with deterministic algorithms and zero LLM dependencies. Findings use three standardized severity levels:

- **`HIGH`**: High-priority anomaly — verify against raw instrument files before submission.
- **`WARN`**: Structural or statistical warning — review recommended.
- **`INFO`**: Informational context only (e.g., index-like sequences or large-N digit notes).

---

## PRNG, Placeholders & Synthetic Patterns

### `SL-PRNG-001` — Seeded PRNG Sequence (`HIGH` / `WARN`)
- **Trigger logic:** Uses an ordinal-pattern (Lehmer-code, window 8) index with tie tolerance over NumPy (`default_rng`, legacy `RandomState`), Python (`random`), MATLAB (`rng` `rand`/`randn`, including `rng default`), R (`set.seed` `rnorm`/`runif`), and Java (`java.util.Random` `nextDouble`/`nextGaussian`) across common default seeds (`0, 1, 2, 3, 4, 5, 7, 10, 42, 43, 44, 45, 100, 123, 666, 999, 1000, 1001, 1234, 12345, 2020–2026`; 10,000 draws per stream). Scans both columns and rows, handles separately rescaled groups and clipped gaps, and verifies every match within displayed rounding tolerance plus a strict information-content significance margin.
- **Common benign false positives:** Legitimate Monte Carlo simulations, bootstrap resamples, or synthetic benchmark figures included intentionally in Source Data.
- **Why it matters:** Plotting scripts and notebook templates frequently initialize dummy data with `seed=42`, `rng default`, or `set.seed(123)`; catching leftover simulated columns before submission prevents embarrassing corrections.

### `SL-PRNG-002` — Placeholder, Error Code, or Trivial Synthetic Pattern (`WARN` / `INFO`)
- **Trigger logic:** Flags placeholder tokens (`TODO`, `TBD`, `dummy`, `fake`, `placeholder`, `test`), draft sheet names, spreadsheet error values (`#DIV/0!`, `#REF!`, `#N/A`, etc.), constant columns, exact arithmetic progressions, exactly repeating short blocks, and uncleaned missing-value sentinels (`-999`, `9999`). Index/time/dose progressions and small-integer group codes are downgraded to `INFO`.
- **Common benign false positives:** Fixed experimental parameters (constant gain/temperature), evenly spaced time/dose axes, or intentionally coded factor levels.
- **Why it matters:** Draft comments, broken Excel formulas, and sentinel codes (`-999`) silently corrupt downstream plots and summary statistics if left in submitted tables.

### `SL-PRNG-003` — Seeded PRNG Additive Noise (`HIGH`)
- **Trigger logic:** Detects seeded pseudorandom noise added on top of a smooth signal or copied replicate via two complementary passes:
  1. **Smooth-trend noise (`PRNG-NOISE-CURVE`):** Indexes second differences (`diff(x, 2)`) of all reference PRNG streams and matches `diff(y, 2)` (and `diff(log10(y), 2)` for wide-dynamic-range positive series), requiring high Pearson and Spearman correlation, at least a 4x reduction in second-difference MAD after subtracting the PRNG stream, and conservative autocorrelation-adjusted significance.
  2. **Correlated residual / ratio noise (`PRNG-NOISE-RESIDUAL` / `PRNG-NOISE-RATIO` / `PRNG-NOISE-ROW-RATIO`):** For each column's (or wide-table row's) strongest correlated non-identical partner, tests whether the exact 3-parameter regression residual `y2 = c1*y1 + a*stream + b` or element-wise ratio `y2 / y1` reproduces a seeded PRNG stream within displayed rounding tolerance.
- **Common benign false positives:** Simulated noisy curves or synthetic jitter added intentionally for visualization (e.g., beeswarm plots) or benchmark evaluation.
- **Why it matters:** Adding synthetic PRNG noise to a smooth curve or copied replicate is invisible to standard exact-sequence detectors and duplication checks; flagging it locally before submission helps catch leftover simulation code.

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

### `SL-STAT-005` — GRIMMER-Inconsistent SD or SEM (`WARN` / `INFO`)
- **Trigger logic:** Applies the GRIMMER test (Anaya 2016; Allard 2018) to summary tables with `N`, `Mean`, and `SD` (or `SEM`) columns. For rows passing GRIM where error granularity constrains variance, verifies whether any integer sum-of-squares with matching parity (`sum(x_i^2) ≡ sum(x_i) mod 2`) reproduces the reported `SD`/`SEM` under either sample (`ddof=1`) or population (`ddof=0`) conventions. Downgraded to `INFO` if > 50% of testable rows fail (suggesting continuous data).
- **Common benign false positives:** Continuous measurements, weighted SDs, or effective sample size differing from reported `N` due to missing values.
- **Why it matters:** Even when a reported mean passes GRIM, an impossible SD/SEM immediately exposes transcription errors, rounding mistakes, or miscalculated error bars on integer scales.

### `SL-STAT-006` — SPRITE & Summary-Bounds Impossibility (`HIGH` / `INFO`)
- **Trigger logic:** Runs two mathematically sound checks on summary tables with `N`, `Mean`, and `SD`/`SEM`:
  1. **Universal continuous `[Min, Max]` bounds (`SUMMARY-BOUNDS-IMPOSSIBLE`, `HIGH`):** Whenever `Min` and `Max` columns are present, computes the exact minimum and maximum variance attainable by *any* real-valued dataset of size `N` attaining `[Min, Max]` with the reported mean (allowing full rounding tolerance and both `ddof=1`/`ddof=0`). Flags rows strictly outside these bounds.
  2. **Exact integer SPRITE feasibility (`SPRITE-IMPOSSIBLE`):** When `--scale-min` and `--scale-max` are provided (e.g., Likert `1..5` or `1..7`), checks bounded integer variance limits and runs an exact bitmask dynamic program (for `N <= 40`, range `<= 10`) proving whether any integer multiset on `[scale_min, scale_max]` can produce the reported `(N, Mean, SD/SEM)`.
- **Common benign false positives:** Continuous-bounds failures have essentially zero false positives unless `Min`/`Max` represent trimmed quantiles (e.g., IQR/P5-P95) rather than true extremes; integer SPRITE flags require the scale bounds passed via CLI to match the actual questionnaire/count scale.
- **Why it matters:** Catches transposed SD vs. SEM columns, copy-paste row shifts between `Mean`/`SD` and `Min`/`Max`, and impossible summary-only tables.

### `SL-STAT-007` — Recomputed p-Value Mismatch (`HIGH` / `WARN`)
- **Trigger logic:** Statcheck-style exact recomputation for statistical results tables containing a test statistic (`t`, `F`, `chi2`/`χ2`, or `z`), degrees of freedom (`df`, `df1`/`df2`, or `"df1, df2"` text), and an unadjusted p-value (`p`, `p-value`, or inequality string like `< 0.001`; adjusted columns such as `padj`/`FDR`/`q-value` are excluded). Accounts for rounding of both the test statistic and p-value, and accepts both two-tailed and one-tailed values for `t`/`z`. Discrepancies that cross the `p = 0.05` significance boundary are elevated to `HIGH`; smaller inconsistencies emit `WARN`.
- **Common benign false positives:** Multiple-testing-adjusted p-values placed in a column labeled simply `p`, or non-parametric/permutation p-values paired with parametric test statistics.
- **Why it matters:** Catches transcription typos, wrong degrees of freedom, and decision-changing p-value errors in summary tables before peer review.

---

## Excel Workbook Structure

### `SL-EXCEL-001` — Mixed Formula and Hardcoded Numeric Values (`HIGH`)
- **Trigger logic:** Inspects underlying formulas in `.xlsx`/`.xlsm` workbooks (`openpyxl`, `data_only=False`). Flags any column or row where the majority of numeric cells (`>= 60%`, at least 3 cells) use formulas, yet one or more cells contain hardcoded numeric constants.
- **Common benign false positives:** Intentional manual baseline overrides, boundary/initial conditions in recursive formulas (e.g., row 2 = `0`, rows 3+ = `=A2+...`), or pasted calibration constants.
- **Why it matters:** A single silently hardcoded value inside a formula column or summary row often indicates an accidental manual overwrite or broken drag-fill.

### `SL-EXCEL-002` — Hidden Sheet, Row, or Column with Numeric Data (`WARN` / `INFO`)
- **Trigger logic:** Inspects `.xlsx`/`.xlsm` sheet visibility (`hidden` / `veryHidden`) and row/column hidden flags, flagging any hidden sheet, row, or column that contains numeric values or formulas. Under journal presets (`--preset nature|science|cell|elife`), `WARN`-level hidden numeric data is elevated to `HIGH`.
- **Common benign false positives:** Helper calculation columns intentionally hidden for presentation, or intermediate lookup tables.
- **Why it matters:** Authors frequently hide draft tabs, failed pilot runs, or excluded samples instead of removing or documenting them—accidentally publishing private or unannotated data in journal Source Data workbooks.

---

## Journal Pre-Submission Presets (`--preset`)

Only enabled when `--preset {nature,science,cell,elife}` is specified. Also renders a structured PASS / REVIEW / FAIL **Journal Submission Checklist** in Markdown, HTML, JSON, PDF, and browser scanner reports.

### `SL-PRESET-001` — Journal Tab Naming & Header Readiness (`WARN` / `INFO`)
- **Trigger logic:** Flags numeric worksheets that still carry default spreadsheet tab names (`Sheet1`, `Sheet2`, `工作表1`, etc.) rather than figure-linked names (`Fig. 1a`, `Extended Data Fig. 2`), as well as sheets where a large fraction of numeric columns lack descriptive headers.
- **Common benign false positives:** Single-tab supplementary CSV/Excel exports whose filename already identifies the figure.
- **Why it matters:** Clear figure-linked tabs and column headers with units speed up editorial Source Data desk checks and reader reuse.

### `SL-PRESET-002` — Summary-Only Table Missing Individual Data Points (`WARN`)
- **Trigger logic:** Flags worksheets containing `Mean` and `SD`/`SEM` columns without underlying raw replicate columns.
- **Common benign false positives:** Meta-analyses, population-level registries, or tables summarizing datasets with thousands of subjects where raw records are deposited separately.
- **Why it matters:** *Nature* Portfolio, *Science*, *Cell Press* (STAR Methods / Data S1), and *eLife* generally expect individual replicate values rather than summary-only bar-graph tables.
