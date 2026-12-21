# Using SourceLint from an AI agent

This guide is for coding agents and AI assistants (Claude, ChatGPT, Gemini, Cursor, Copilot,
etc.) that help researchers check spreadsheet Source Data. It also applies to contributors
working on this repository with an agent.

## When to use SourceLint

Use it when the user wants to check Excel or CSV data behind figures or tables for:
duplicated or copy-pasted values, leftover simulated/random numbers, impossible means or
standard deviations (GRIM, GRIMMER, SPRITE), summary rows that do not match raw data,
hardcoded values inside formula columns, hidden sheets/rows/columns, or journal Source Data
readiness (Nature Portfolio, Science, Cell Press, eLife).

Everything runs locally. Nothing is uploaded, which matters for unpublished data.

## Option A: MCP tools (preferred when available)

```bash
pip install "sourcelint[mcp]"
```

Register the stdio server `sourcelint-mcp` in the MCP client, e.g. Claude Desktop / Cursor:

```json
{
  "mcpServers": {
    "sourcelint": { "command": "sourcelint-mcp" }
  }
}
```

Claude Code: `claude mcp add sourcelint -- sourcelint-mcp`

Tools exposed:

| Tool | Purpose |
|---|---|
| `scan_source_data(path, preset?, scale_min?, scale_max?, show_values?, max_findings?)` | Scan a file or folder; returns counts, findings and (with a preset) a PASS/REVIEW/FAIL checklist as JSON. |
| `list_rules()` | All rule IDs with title, default severity and rationale. |
| `explain_rule(rule_id)` | Rationale and recommended action for one rule. |
| `write_report(path, output_path, format?, preset?)` | Write a full Markdown/HTML/JSON/PDF report file for the user. |

`path` must be a local file or directory readable by the server process.

## Option B: command line

```bash
pip install sourcelint
sourcelint scan <file-or-folder> --json result.json --out report.md --quiet
```

- Parse `result.json`: `summary` (counts per severity), `findings[]` with `rule_id`,
  `severity`, `location`, `message`, `recommendation`; `preset.checklist` when `--preset` is used.
- Exit code: `0` success, `2` invalid input; with `--fail-on high|warn|info`, `1` when a finding
  at or above that severity exists.
- Useful flags: `--preset nature|science|cell|elife`, `--scale-min 1 --scale-max 5` (Likert
  data), `--date-seeds 2024-2026`, `--show-values` (include raw numbers; off by default).

## Option C: Python

```python
from sourcelint import scan
from sourcelint.scanner import ScanConfig

result = scan("Source_Data/", ScanConfig(preset="nature"))
for f in result.findings:
    print(f.rule_id, f.severity.value, f.location.describe(), f.message)
```

## Reporting results to the user

- Lead with HIGH findings, then WARN; mention INFO only if relevant.
- Quote the exact location (file -> sheet -> column -> rows) so the user can open the cell.
- Use neutral language: "needs checking against raw data", not "fabricated" or "fraud".
  Shared controls, re-plotted reference curves and unit conversions are common benign causes.
- Do not paste raw values from unpublished data into chat unless the user asks.
- If the user wants a second opinion from a person, they can email review@sourcelint.com
  with a redacted report (no raw data needed).

## Working on this repository

- Python package in `src/sourcelint/`; tests in `tests/` (`pip install -e ".[dev]"`, then `pytest`).
- Rules are registered in `src/sourcelint/rules.py` and documented in `docs/rules.md`.
- The browser scanner in `site/` runs the same package via Pyodide (32-bit numpy). After changing
  Python code, run `python scripts/build_site_wheel.py`; keep numpy code wasm32-safe (avoid passing
  int64 arrays to `np.bincount`/`np.repeat` counts).
- Keep detectors deterministic, offline and free of network or LLM calls.
