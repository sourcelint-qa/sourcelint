# SourceLint Reproducible Evaluation & Benchmark

This document summarizes SourceLint's measured **detection recall**, **false-positive rate (FPR)**, and **scan latency** across both a 100% reproducible synthetic benchmark suite and anonymized real-world academic Source Data corpora.

> **Reproduce locally:** Run `python scripts/run_benchmark.py` from the repository root (takes ~25 seconds on a standard laptop CPU, 100% offline).

---

## 1. Reproducible Synthetic Suite (`scripts/run_benchmark.py`)

### 1.1 Planted-Anomaly Recall (All Rules & Formats)

Every case below is generated deterministically in a temporary directory and scanned with default settings (except Likert SPRITE, which uses `--scale-min 1 --scale-max 5`):

| Anomaly / Format Case | Expected Rule | Detected | Latency (warm index) |
|---|---|---:|---:|
| Seeded PRNG streams (NumPy `default_rng`, MATLAB `rng`, R `rnorm`, Java `Random`) | `SL-PRNG-001` | Pass | 0.02 s |
| Seeded PRNG additive noise on smooth exponential curve | `SL-PRNG-003` | Pass | 0.02 s |
| Copy-shifted series (`y = x + 7.5`) in **GraphPad Prism (`.pzfx`)** | `SL-DUP-002` | Pass | 0.01 s |
| Exact duplicate column in **LibreOffice `.ods` inside `.zip`** archive | `SL-DUP-001` | Pass | 0.03 s |
| GRIM-inconsistent integer mean | `SL-STAT-001` | Pass | 0.01 s |
| GRIMMER-inconsistent integer SD | `SL-STAT-005` | Pass | <0.01 s |
| SPRITE-inconsistent Likert 1–5 `(N, Mean, SD)` | `SL-STAT-006` | Pass | <0.01 s |
| Statcheck decision-changing `t`-test p-value mismatch | `SL-STAT-007` | Pass | 0.01 s |
| Hardcoded numeric cell inside Excel formula column (`.xlsx`) | `SL-EXCEL-001` | Pass | 0.02 s |
| Hidden numeric worksheet (`.xlsx`) | `SL-EXCEL-002` | Pass | 0.01 s |
| Stale summary row disagreeing with raw values (`.xlsx`) | `SL-STAT-002` | Pass | 0.01 s |

**Synthetic Recall:** **11 / 11 (100%)** across `.xlsx`, `.csv`, `.pzfx`, `.ods`, and `.zip`.

---

### 1.2 Clean Negative Controls (False-Positive Rate)

Eight realistic clean Source Data files (5 multi-column `.xlsx` workbooks with verified `Mean`/`SD` summary rows, 1 consistent Likert + `t`-test summary table, 1 clean GraphPad Prism `.pzfx`, and 1 clean `.ods` workbook) plus 3 large random scaling workbooks (up to 200,000 numeric cells):

| Control Suite | Files | Total Numeric Cells | HIGH / WARN False Positives | False-Positive Rate |
|---|---:|---:|---:|---:|
| Clean experimental `.xlsx` / `.csv` / `.pzfx` / `.ods` | 8 | ~1,300 | **0** | **0.0%** |
| Large clean scaling workbooks (up to 20 sheets × 200 cols) | 3 | 212,500 | **0** | **0.0%** |

---

### 1.3 Scan Speed Scaling (Laptop CPU, Warm Index)

One-time cached PRNG + `diff2` ordinal-pattern index build: **~2.0 s** per process.

| Workbook Size Tier | Sheets | Numeric Cells | End-to-End Scan Time |
|---|---:|---:|---:|
| Small (typical single-figure Source Data) | 1 | 500 | **0.12 s** |
| Medium (typical multi-panel manuscript) | 10 | 12,000 | **1.21 s** |
| Large (high-throughput 200-column workbook) | 20 | 200,000 | **21.36 s** |

---

## 2. Anonymized Real-World Corpus Summary

To ensure detectors generalize beyond synthetic fixtures without drowning authors in false alarms, SourceLint is also evaluated against two real-world public Source Data collections (anonymized here):

1. **Published Multi-Panel Life-Sciences Source Data Workbook** (15 sheets, 560 numeric columns, ~3.2 MB `.xlsx`, stacked & side-by-side figure panels):
   - **End-to-end CLI scan:** ~14–17 s (Browser WebAssembly: ~33–38 s).
   - **Precision:** **0** PRNG false positives, **0** GRIM/GRIMMER/SPRITE/statcheck false positives, **0** Excel false positives; correctly separates intentionally labeled reference re-plots (`Ref.`, `WARN`) from unlabeled cross-panel duplicates (`HIGH`).
2. **Public 73-Workbook Seeded-PRNG Corpus** (Excel/CSV files spanning NumPy `default_rng`, legacy `RandomState`, Python `random`, MATLAB `rand`/`randn`, R `rnorm`/`runif`, and other generators):
   - **Default seeds recall:** **51 / 73 (69.9%)** audited zero-FP detections (up from 10 / 73 = 13.7% in legacy v0.2).
   - **With opt-in `--date-seeds` (`YYYYMMDD`):** **53 / 73 (72.6%)** audited zero-FP detections.
   - Remaining misses are predominantly non-default arbitrary seeds, non-normal distributions (e.g. `rgamma`), or heavily rounded/hand-edited sequences.

---

## 3. Scope & Interpretation Reminder

> SourceLint is a deterministic pre-submission QA linter, **not** an automated misconduct detector. A 0-flag report does not certify data validity, and flagged anomalies often have benign explanations (shared control groups, intentional simulations, unit conversions) that require human review against raw lab records.
