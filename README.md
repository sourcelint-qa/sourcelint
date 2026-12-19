# SourceLint

**Open-source, 100% offline, zero-LLM pre-submission QA for academic manuscript Source Data.**

Journals such as *Nature*, *Science*, and *Cell* increasingly require authors to submit underlying **Source Data** (Excel workbooks and CSV tables) alongside figures. Even diligent labs occasionally ship accidental template placeholders, copy-pasted columns across panels, stale summary rows, or simulated numbers left over from plotting scripts.

**SourceLint** (`sourcelint`) lets PIs, postdocs, and data managers run fast, air-gapped sanity checks on Source Data before submission—catching structural and statistical anomalies locally before peer review.

> **Disclaimer:** Pre-submission QA tool only. Flags indicate statistical or structural anomalies requiring human review, **NOT** proof of misconduct or fabrication.

---

## Core Guarantees

- **100% Offline — Zero Data Leaves Your Machine:** Runs entirely on your local workstation or air-gapped lab server. No network calls, no telemetry, no cloud APIs, and no LLM dependencies.
- **Redacted Reports by Default:** Generated Markdown/HTML/JSON reports pinpoint `File -> Sheet -> Column -> Row range -> Rule -> Severity/Confidence -> Recommended check` without dumping unpublished raw numbers (opt in with `--show-values` only when needed).
- **Open-Source (AGPL-3.0):** Transparent, auditable, deterministic Python checks you can inspect and extend.

---

## Quickstart

### Install

```bash
# From source (Python >= 3.9)
pip install -e .

# Optional legacy .xls support
pip install -e ".[xls]"

# Development & test dependencies
pip install -e ".[dev]"
```

### Scan Source Data

```bash
# Scan a directory of Excel/CSV Source Data files and write a Markdown report
sourcelint scan ./Source_Data --out report.md

# Also generate a standalone static HTML report and JSON output
sourcelint scan ./Source_Data --out report.md --html report.html --json report.json

# Scan a single workbook and include raw values in evidence (off by default)
sourcelint scan ./Figure1_SourceData.xlsx --out fig1_qa.md --show-values

# Fail CI / pre-submission hook if any HIGH-severity anomaly is flagged
sourcelint scan ./Source_Data --out report.md --fail-on high
```

### Common CLI Options

| Flag | Default | Description |
|---|---|---|
| `-o, --out PATH` | `sourcelint_report.md` | Output report path (format inferred from `.md`, `.html`, `.json`). |
| `--html PATH` | — | Also write a self-contained static HTML report (no external assets). |
| `--json PATH` | — | Also write machine-readable JSON output. |
| `--show-values` | off | Include raw values in report evidence (redacted by default). |
| `--seeds LIST` | `0,1,2,42,123,1234,2024,2025,2026` | Comma-separated PRNG seeds to test. |
| `--min-dup-run N` | `8` | Minimum consecutive values for duplicate block detection. |
| `--min-prng-length N` | `6` | Minimum run length for PRNG sequence matching. |
| `--grim-items N` | `1` | Items per subject for GRIM on multi-item integer scales. |
| `--fail-on LEVEL` | `never` | Exit with code `1` if findings reach `high`, `warn`, or `info`. |

---

## What SourceLint Checks

See [docs/rules.md](docs/rules.md) for full trigger logic and benign false-positive notes for every rule.

| Rule ID | Severity | Module | What it detects |
|---|---|---|---|
| `SL-PRNG-001` | `HIGH` | `detectors/prng.py` | Numeric runs reproducing common seeded PRNG streams (`np.random.default_rng`, legacy `np.random.seed`, Python `random.seed`; normal & uniform) exactly or under `a * x + b` (`|r| >= 0.9999`, length >= 6). |
| `SL-PRNG-002` | `WARN` / `INFO` | `detectors/prng.py` | Placeholder tokens (`TODO`, `TBD`, `dummy`, `fake`, `placeholder`), formula errors (`#DIV/0!`, `#REF!`), constant columns, arithmetic progressions, repeating blocks, and `-999` sentinels. |
| `SL-DUP-001` | `HIGH` / `WARN` | `detectors/duplication.py` | Exact or re-rounded near-identical numeric columns, subsequences, and whole sheets across sheets/files (64-bit rolling hashes). |
| `SL-DUP-002` | `HIGH` / `WARN` | `detectors/duplication.py` | **Shift/Scale Duplication (Copy-Shift):** distinct columns/subsequences (length >= 6) related by `y = x + b` or `y = a * x + b` (`|r| >= 0.9999`). |
| `SL-STAT-001` | `WARN` / `INFO` | `detectors/stats.py` | GRIM inconsistency for integer-scale means when `Mean` and `N` columns are present. |
| `SL-STAT-002` | `HIGH` / `WARN` | `detectors/stats.py` | Summary rows (`Mean`, `SD`, `SEM`, `Median`, `N`, `Sum`, `Min`, `Max`) that disagree with raw values above them. |
| `SL-STAT-003` | `WARN` | `detectors/stats.py` | **Repeated Summary/Error Values:** identical multi-decimal SD/SEM values or repeated `(Mean, SD/SEM)` tuples across independent groups. |
| `SL-STAT-004` | `INFO` | `detectors/stats.py` | Low-severity informational note for extreme terminal-digit chi-square distributions (`N >= 50`). |
| `SL-EXCEL-001` | `HIGH` | `detectors/excel.py` | **Mixed Formula & Hardcoded Values:** `.xlsx`/`.xlsm` columns or rows where most numeric cells use formulas but one or more cells are hardcoded. |
| `SL-EXCEL-002` | `WARN` / `INFO` | `detectors/excel.py` | **Hidden Numeric Data:** hidden worksheets, rows, or columns in `.xlsx`/`.xlsm` workbooks containing numeric data. |

---

## Project Layout

```text
SourceLint/
├── LICENSE                       # AGPL-3.0
├── pyproject.toml
├── README.md
├── src/sourcelint/
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py                    # `sourcelint` CLI entry point
│   ├── models.py                 # Severity, Location, Finding
│   ├── io_utils.py               # .xlsx/.xlsm/.xls/.csv/.tsv parser
│   ├── scanner.py                # Scan orchestration & fault isolation
│   ├── report.py                 # Standalone Markdown, HTML, JSON reports
│   └── detectors/
│       ├── __init__.py
│       ├── prng.py               # Placeholders, trivial patterns & PRNG matching
│       ├── duplication.py        # Rolling-hash cross-sheet / cross-file duplicates
│       └── stats.py              # Summary row verification, GRIM & terminal digits
└── tests/
    ├── generate_fixtures.py      # Synthetic fixtures with planted anomalies
    ├── test_io.py
    ├── test_prng.py
    ├── test_duplication.py
    ├── test_stats.py
    └── test_report_and_cli.py
```

---

## Performance Benchmark & Roadmap

### Performance (v0.2.0)

- **Typical manuscript Source Data package** (5–20 sheets, 20–100 numeric columns): **< 1 second** on a standard laptop CPU.
- **PRNG scanning** uses precomputed cumulative sums and vectorized `np.correlate` over 63 reference streams (9 default seeds x 7 generator/distribution families x 2,000 draws).
- **Duplication scanning** uses vectorized 64-bit polynomial rolling hashes over sliding windows (`O(total cells)` + matches) plus first-difference shift hashing.

### Roadmap

- [x] **v0.2:** Standardized `SL-*` rule registry, copy-shift duplication (`SL-DUP-002`), repeated SD/SEM error detection (`SL-STAT-003`), and Excel formula/hidden-data auditing (`SL-EXCEL-001`, `SL-EXCEL-002`).
- [ ] **v0.3:** R (`set.seed` Mersenne-Twister / `rnorm` / `runif`) and MATLAB (`rng`) PRNG stream libraries.
- [ ] **v0.4:** GRIMMER (SD granularity test) and SPRITE plausibility checks for summary-only tables.
- [ ] **v0.5:** Journal-specific Source Data checklist presets (*Nature* Portfolio, *Science*, *Cell Press*, *eLife*).

---

## Running the Test Suite

```bash
# Generate synthetic fixtures with planted anomalies
python tests/generate_fixtures.py

# Run all unit and integration tests
pytest
```

---

## Pre-submission Audit

SourceLint is designed to be run independently by any lab at zero cost. Labs that would like a confidential, expert human review of flagged items—via an offline redacted report or read-only VDI access—can reach out for a pre-submission data integrity audit.

---

## License

Licensed under the **GNU Affero General Public License v3.0 (AGPL-3.0)** — see [LICENSE](LICENSE).
