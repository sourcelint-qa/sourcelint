# SourceLint

**Open-source, 100% offline, zero-LLM pre-submission QA for academic manuscript Source Data.**

Peer-reviewed journals across all disciplines increasingly require authors to submit underlying **Source Data** (Excel, CSV, GraphPad Prism `.pzfx`, or OpenDocument `.ods` tables) alongside manuscripts and figures. Even diligent labs occasionally ship accidental template placeholders, copy-pasted columns across panels, stale summary rows, or simulated numbers left over from plotting scripts.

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

Requires Python >= 3.9.

```bash
# Recommended: install from PyPI
pip install sourcelint

# Optional: legacy .xls support
pip install "sourcelint[xls]"

# Latest unreleased version straight from GitHub
pip install "sourcelint @ git+https://github.com/sourcelint-qa/sourcelint.git"
```

No Python? Use the **[in-browser scanner at sourcelint.com](https://sourcelint.com/scan.html)**, which runs the exact same engine locally via WebAssembly (zero file uploads).

### Development setup

```bash
git clone https://github.com/sourcelint-qa/sourcelint.git
cd sourcelint
pip install -e ".[dev]"   # editable install + pytest + xlrd
pytest
```

### Use with AI agents (MCP)

SourceLint ships a [Model Context Protocol](https://modelcontextprotocol.io) server, so AI assistants such as Claude, Cursor or VS Code Copilot can scan Source Data directly — still 100% locally.

```bash
pip install "sourcelint[mcp]"   # requires Python >= 3.10
```

Claude Desktop / Cursor (`mcpServers` config):

```json
{
  "mcpServers": {
    "sourcelint": { "command": "sourcelint-mcp" }
  }
}
```

Claude Code: `claude mcp add sourcelint -- sourcelint-mcp`

Tools: `scan_source_data`, `list_rules`, `explain_rule`, `write_report`. Then just ask, e.g. *"Check ~/paper/Source_Data for problems before journal submission."* See [AGENTS.md](https://github.com/sourcelint-qa/sourcelint/blob/main/AGENTS.md) for agent integration details and [llms.txt](https://github.com/sourcelint-qa/sourcelint/blob/main/llms.txt) for an LLM-readable summary.

<!-- mcp-name: io.github.sourcelint-qa/sourcelint -->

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
| `--seeds LIST` | `0,1,2,3,4,5,7,10,42,43,44,45,100,123,666,999,1000,1001,1234,12345,2020–2026` | Comma-separated PRNG seeds to test. |
| `--date-seeds RANGE` | *(off)* | Optional `YYYYMMDD` calendar date-seed range (e.g. `2024-2026` or `20250901-20250930`). |
| `--min-dup-run N` | `8` | Minimum consecutive values for duplicate block detection. |
| `--min-prng-length N` | `6` | Minimum run length for PRNG sequence matching. |
| `--grim-items N` | `1` | Items per subject for GRIM/GRIMMER on multi-item integer scales. |
| `--scale-min N` / `--scale-max N` | *(off)* | Integer scale bounds (e.g. `1` and `5`) for exact SPRITE plausibility checks. |
| `--preset JOURNAL` | *(off)* | Journal Source Data checklist preset: `nature`, `science`, `cell`, or `elife`. |
| `--fail-on LEVEL` | `never` | Exit with code `1` if findings reach `high`, `warn`, or `info`. |

---

## What SourceLint Checks

See [docs/rules.md](https://github.com/sourcelint-qa/sourcelint/blob/main/docs/rules.md) for full trigger logic and benign false-positive notes for every rule.

| Rule ID | Severity | Module | What it detects |
|---|---|---|---|
| `SL-PRNG-001` | `HIGH` / `WARN` | `detectors/prng.py` | Numeric runs (columns & rows) reproducing seeded PRNG streams across NumPy (`default_rng`, `RandomState`), Python (`random`), MATLAB (`rng` `rand`/`randn`), R (`set.seed` `rnorm`/`runif`), and Java (`java.util.Random`) via an ordinal-pattern index (exact, affine `a*x+b`, rescaled groups, clipped gaps). |
| `SL-PRNG-002` | `WARN` / `INFO` | `detectors/prng.py` | Placeholder tokens (`TODO`, `TBD`, `dummy`, `fake`, `placeholder`), formula errors (`#DIV/0!`, `#REF!`), constant columns, arithmetic progressions, repeating blocks, and `-999` sentinels. |
| `SL-PRNG-003` | `HIGH` | `detectors/prng.py` | **Seeded PRNG Additive Noise:** smooth curves or linear trends with seeded PRNG noise (`diff(y, 2)` ordinal index) and correlated column/row pairs whose regression residual or ratio reproduces a seeded PRNG stream. |
| `SL-DUP-001` | `HIGH` / `WARN` | `detectors/duplication.py` | Exact or re-rounded near-identical numeric columns, subsequences, and whole sheets across sheets/files (64-bit rolling hashes). |
| `SL-DUP-002` | `HIGH` / `WARN` | `detectors/duplication.py` | **Shift/Scale Duplication (Copy-Shift):** distinct columns/subsequences (length >= 6) related by `y = x + b` or `y = a * x + b` (`|r| >= 0.9999`). |
| `SL-STAT-001` | `WARN` / `INFO` | `detectors/stats.py` | GRIM inconsistency for integer-scale means when `Mean` and `N` columns are present. |
| `SL-STAT-002` | `HIGH` / `WARN` | `detectors/stats.py` | Summary rows (`Mean`, `SD`, `SEM`, `Median`, `N`, `Sum`, `Min`, `Max`) that disagree with raw values above them. |
| `SL-STAT-003` | `WARN` | `detectors/stats.py` | **Repeated Summary/Error Values:** identical multi-decimal SD/SEM values or repeated `(Mean, SD/SEM)` tuples across independent groups. |
| `SL-STAT-004` | `INFO` | `detectors/stats.py` | Low-severity informational note for extreme terminal-digit chi-square distributions (`N >= 50`). |
| `SL-STAT-005` | `WARN` / `INFO` | `detectors/stats.py` | **GRIMMER:** SD/SEM granularity & parity consistency check for integer-scale summary tables. |
| `SL-STAT-006` | `HIGH` / `INFO` | `detectors/stats.py` | **SPRITE & Summary Bounds:** continuous `[Min, Max]` variance-bounds impossibility and exact integer SPRITE feasibility checks. |
| `SL-STAT-007` | `HIGH` / `WARN` | `detectors/stats.py` | **Statcheck p-Value Recomputation:** recomputes exact p-values from reported `t`/`F`/`chi2`/`z` statistics and `df`, flagging decision-changing mismatches as `HIGH`. |
| `SL-EXCEL-001` | `HIGH` | `detectors/excel.py` | **Mixed Formula & Hardcoded Values:** `.xlsx`/`.xlsm` columns or rows where most numeric cells use formulas but one or more cells are hardcoded. |
| `SL-EXCEL-002` | `WARN` / `INFO` | `detectors/excel.py` | **Hidden Numeric Data:** hidden worksheets, rows, or columns in `.xlsx`/`.xlsm` workbooks containing numeric data (elevated to `HIGH` under `--preset`). |
| `SL-PRESET-001` | `WARN` / `INFO` | `presets.py` | **Journal Tab & Header Readiness** (`--preset`): flags default tab names (`Sheet1`) and unlabeled numeric columns. |
| `SL-PRESET-002` | `WARN` | `presets.py` | **Summary-Only Table Check** (`--preset`): flags `Mean` + `SD`/`SEM` sheets lacking underlying individual data points. |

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
│   ├── agent_tools.py            # JSON tool wrappers for AI agents
│   ├── mcp_server.py             # `sourcelint-mcp` Model Context Protocol server
│   ├── models.py                 # Severity, Location, Finding
│   ├── generators.py             # Bit-exact MATLAB, R & Java PRNG ports
│   ├── io_utils.py               # .xlsx/.xlsm/.xls/.csv/.tsv parser (multi-panel & streaming)
│   ├── scanner.py                # Scan orchestration, progress callbacks & fault isolation
│   ├── presets.py                # Journal checklist presets (Nature, Science, Cell Press, eLife)
│   ├── report.py                 # Standalone Markdown, HTML, JSON, PDF reports
│   └── detectors/
│       ├── __init__.py
│       ├── prng.py               # Placeholders, trivial patterns, PRNG & noise matching
│       ├── prng_index.py         # Ordinal-pattern (Lehmer) & diff2 PRNG search index
│       ├── duplication.py        # Rolling-hash cross-sheet / cross-file duplicates
│       ├── excel.py              # Formula/hardcoded mix & hidden data checks
│       └── stats.py              # Summary rows, GRIM, GRIMMER, SPRITE & terminal digits
└── tests/
    ├── generate_fixtures.py      # Synthetic fixtures with planted anomalies
    ├── test_io.py
    ├── test_prng.py
    ├── test_duplication.py
    ├── test_excel.py
    ├── test_stats.py
    ├── test_multipanel.py
    ├── test_presets.py
    ├── test_wasm_compat.py       # Pyodide / 32-bit numpy compatibility
    └── test_report_and_cli.py
```

---

## Performance Benchmark & Roadmap

### Performance & Benchmark

See [docs/benchmark.md](https://github.com/sourcelint-qa/sourcelint/blob/main/docs/benchmark.md) (reproducible via `python scripts/run_benchmark.py`) for full recall, 0% clean-control false-positive rate, and speed numbers across `.xlsx`, `.csv`, `.pzfx` (GraphPad Prism), `.ods`, and `.zip`.

- **Typical manuscript Source Data package** (5–20 sheets, 20–100 numeric columns): **1–3 seconds** on a standard laptop CPU (streaming `read_only=True` `.xlsx` parsing with automatic blank-tail trimming and 50,000-row sheet cap).
- **PRNG scanning** uses an O(1) bucketed ordinal-pattern (Lehmer-code) index across 12 NumPy/Python/MATLAB/R/Java generator families × 10,000 draws per seed, plus a second-difference (`diff2`) index for additive PRNG noise (`SL-PRNG-003`).
- **Duplication scanning** uses vectorized 64-bit polynomial rolling hashes over sliding windows (`O(total cells)` + matches) plus first-difference shift hashing and multi-panel block/reference awareness.

### Roadmap

- [x] **v0.2:** Standardized `SL-*` rule registry, copy-shift duplication (`SL-DUP-002`), repeated SD/SEM error detection (`SL-STAT-003`), and Excel formula/hidden-data auditing (`SL-EXCEL-001`, `SL-EXCEL-002`).
- [x] **v0.3:** Bit-exact MATLAB (`rng`), R (`set.seed` `rnorm`/`runif`), and Java (`java.util.Random`) PRNG libraries, O(1) ordinal-pattern index (column + row scanning), multi-panel workbook parsing, and additive PRNG noise detection (`SL-PRNG-003`).
- [x] **v0.4:** GRIMMER (`SL-STAT-005`) SD/SEM granularity & parity checks, continuous `[Min, Max]` bounds + exact integer SPRITE (`SL-STAT-006`) checks, and opt-in `--date-seeds` calendar-seed PRNG scanning.
- [x] **v0.5:** Journal-specific Source Data checklist presets (`--preset nature|science|cell|elife`), structured PASS/REVIEW/FAIL submission checklists across all report formats & browser scanner, and `SL-PRESET-001` / `SL-PRESET-002` readiness checks.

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

- **Contact:** [review@sourcelint.com](mailto:review@sourcelint.com?subject=SourceLint%20Pre-submission%20Review%20Inquiry)
- **What to include:** target journal, submission timeline, and approximate number of Source Data workbooks. Please do **not** attach raw data in the first email; a redacted SourceLint report is enough to start.
- **Typical response:** within 24–48 hours. A mutual NDA is available before any flagged summaries are shared.
- **Deliverable:** an internal Pre-submission QA Audit Log (rule version, scan parameters, timestamps, and human triage notes per flagged item). This is an independent quality check for authors, not a journal endorsement or certification.

---

## License

Licensed under the **GNU Affero General Public License v3.0 (AGPL-3.0)** — see [LICENSE](https://github.com/sourcelint-qa/sourcelint/blob/main/LICENSE).
