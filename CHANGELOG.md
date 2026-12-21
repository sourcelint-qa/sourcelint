# Changelog

## 0.5.0 — 2026-12-20

### Added
- **Journal presets** (`--preset nature|science|cell|elife`) with a PASS / REVIEW / FAIL
  submission checklist in Markdown, HTML, JSON, PDF and the browser scanner.
  New rules `SL-PRESET-001` (generic tab names / unlabeled columns) and
  `SL-PRESET-002` (summary-only tables without individual data points).
- **GRIMMER** (`SL-STAT-005`) SD/SEM granularity and parity test.
- **SPRITE & summary bounds** (`SL-STAT-006`): continuous `[Min, Max]` variance bounds
  and exact integer SPRITE feasibility (`--scale-min` / `--scale-max`).
- **PRNG engine**: bit-exact MATLAB, R and Java generators, O(1) ordinal-pattern index,
  row-wise scanning, rescaled/clipped segments, and additive PRNG noise detection
  (`SL-PRNG-003`). Optional `--date-seeds` for `YYYYMMDD` calendar seeds.
- `scan(..., progress=callback)` progress reporting; live progress bar in the browser scanner.
- Browser scanner: journal preset selector; Expert Review copy-email and inquiry form.

### Changed
- Streaming `.xlsx` parsing and hidden-data audit (large workbooks load 10–100x faster).
- Multi-panel worksheet parsing (stacked and side-by-side figure panels).
- Faster duplication prefiltering on wide and long sheets.

### Fixed
- PRNG detectors failed in the browser scanner (Pyodide / 32-bit numpy `int64 -> int32`
  cast error), silently disabling `SL-PRNG-001` and `SL-PRNG-003` there.
- PRNG matches missed when a column stacks segments rounded to different precisions.

## 0.2.0
- Standardized `SL-*` rule registry, copy-shift duplication (`SL-DUP-002`), repeated
  SD/SEM detection (`SL-STAT-003`), Excel formula/hidden-data auditing.
