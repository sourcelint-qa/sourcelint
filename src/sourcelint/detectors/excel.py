"""Excel workbook structural integrity checks (``.xlsx`` / ``.xlsm``).

Inspects underlying workbook metadata and formulas using streaming
``openpyxl`` (``data_only=False, read_only=True``) plus a lightweight XML
pass for hidden row/column attributes so huge workbooks (or files with
1,048,576 empty formatted rows) stay fast and low-memory:

* ``SL-EXCEL-001`` - **Mixed Formula & Hardcoded Values**: flags columns or
  rows where the majority of numeric cells use formulas, yet one or more cells
  contain hardcoded numeric constants.
* ``SL-EXCEL-002`` - **Hidden Sheets / Rows / Columns with Numeric Data**:
  flags hidden worksheets, hidden rows, or hidden columns containing numeric
  values or formulas, helping authors catch leftover drafts before submission.
"""

from __future__ import annotations

import math
import posixpath
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from ..io_utils import (
    MAX_SHEET_ROWS,
    _MAX_EMPTY_TAIL_ROWS,
    _MAX_LEADING_EMPTY_ROWS,
    _trim_row,
    column_letter,
)
from ..models import Finding, Location, Severity
from ..rules import get_rule

_EXCEL_EXTS = {".xlsx", ".xlsm"}
_REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _is_formula(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("=")


def _is_hardcoded_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return math.isfinite(float(value))
    return False


def _summarise_ints(nums: list[int], limit: int = 10) -> str:
    shown = ", ".join(str(n) for n in nums[:limit])
    return shown + (f", ... (+{len(nums) - limit} more)" if len(nums) > limit else "")


def _is_truthy_xml(val: str | None) -> bool:
    return val is not None and val.strip().lower() in ("1", "true")


def _xlsx_hidden_metadata(
    path: Path, max_rows: int | None = MAX_SHEET_ROWS
) -> dict[str, tuple[set[int], set[int]]]:
    """Stream ``.xlsx`` XML to collect ``{sheet_title: (hidden_rows, hidden_cols)}``.

    Uses O(1) memory via ``ElementTree.iterparse`` without loading styles or
    building openpyxl ``Cell`` objects.
    """
    out: dict[str, tuple[set[int], set[int]]] = {}
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            if "xl/workbook.xml" not in names or "xl/_rels/workbook.xml.rels" not in names:
                return out
            rels: dict[str, str] = {}
            with zf.open("xl/_rels/workbook.xml.rels") as rf:
                for _ev, elem in ET.iterparse(rf, events=("start",)):
                    if elem.tag.endswith("}Relationship") or elem.tag == "Relationship":
                        rid = elem.attrib.get("Id")
                        target = elem.attrib.get("Target")
                        if rid and target:
                            norm = target.lstrip("/")
                            if not norm.startswith("xl/"):
                                norm = posixpath.normpath(posixpath.join("xl", norm))
                            rels[rid] = norm
                    elem.clear()

            sheet_targets: list[tuple[str, str]] = []
            with zf.open("xl/workbook.xml") as wf:
                for _ev, elem in ET.iterparse(wf, events=("start",)):
                    if elem.tag.endswith("}sheet") or elem.tag == "sheet":
                        title = elem.attrib.get("name")
                        rid = elem.attrib.get(_REL_NS)
                        if title and rid and rid in rels:
                            sheet_targets.append((title, rels[rid]))
                    elem.clear()

            for title, target in sheet_targets:
                if target not in names:
                    continue
                hidden_rows: set[int] = set()
                hidden_cols: set[int] = set()
                with zf.open(target) as sf:
                    for _ev, elem in ET.iterparse(sf, events=("start",)):
                        tag = elem.tag
                        if tag.endswith("}col") or tag == "col":
                            if _is_truthy_xml(elem.attrib.get("hidden")):
                                lo = elem.attrib.get("min")
                                hi = elem.attrib.get("max")
                                if lo and hi and lo.isdigit() and hi.isdigit():
                                    a, b = int(lo), min(int(hi), 16384)
                                    if a <= b:
                                        hidden_cols.update(range(a, b + 1))
                        elif tag.endswith("}row") or tag == "row":
                            r_attr = elem.attrib.get("r")
                            if r_attr and r_attr.isdigit():
                                r_num = int(r_attr)
                                if max_rows is not None and r_num > max_rows:
                                    break
                                if _is_truthy_xml(elem.attrib.get("hidden")):
                                    hidden_rows.add(r_num)
                        elem.clear()
                out[title] = (hidden_rows, hidden_cols)
    except Exception:  # noqa: BLE001 - best-effort XML scan
        return out
    return out


def _col_header_from_grid(grid: list[list[Any]], col_idx: int) -> str:
    letter = column_letter(col_idx - 1)
    if grid and col_idx <= len(grid[0]):
        v = grid[0][col_idx - 1]
        if isinstance(v, str) and v.strip() and not v.startswith("="):
            return f"{letter} ({v.strip()})"
    return letter


def inspect_excel_workbook(
    path: Path,
    file_label: str,
    min_formula_cells: int = 3,
    min_formula_ratio: float = 0.6,
    max_rows: int | None = MAX_SHEET_ROWS,
) -> list[Finding]:
    """Run ``SL-EXCEL-001`` and ``SL-EXCEL-002`` on one ``.xlsx``/``.xlsm`` file."""
    if path.suffix.lower() not in _EXCEL_EXTS:
        return []

    import openpyxl

    rule_mixed = get_rule("SL-EXCEL-001")
    rule_hidden = get_rule("SL-EXCEL-002")
    findings: list[Finding] = []
    hidden_meta = _xlsx_hidden_metadata(path, max_rows=max_rows)

    wb = openpyxl.load_workbook(path, data_only=False, read_only=True)
    try:
        for ws in wb.worksheets:
            grid: list[list[Any]] = []
            last_nonempty = 0
            for r_idx, raw_row in enumerate(
                ws.iter_rows(min_row=1, min_col=1, values_only=True), 1
            ):
                trimmed = _trim_row(raw_row)
                if trimmed:
                    if max_rows is not None and r_idx > max_rows:
                        break
                    last_nonempty = r_idx
                    grid.append(trimmed)
                else:
                    if last_nonempty > 0 and r_idx - last_nonempty >= _MAX_EMPTY_TAIL_ROWS:
                        break
                    if last_nonempty == 0 and r_idx >= _MAX_LEADING_EMPTY_ROWS:
                        break
                    if max_rows is None or r_idx <= max_rows:
                        grid.append([])
            grid = grid[:last_nonempty]
            max_row = len(grid)
            max_col = max((len(r) for r in grid), default=0)
            if max_row == 0 or max_col == 0:
                continue

            # --------------------------------------------------------------- #
            # SL-EXCEL-002: Hidden sheets / rows / columns with numeric data
            # --------------------------------------------------------------- #
            sheet_state = getattr(ws, "sheet_state", "visible") or "visible"
            if sheet_state != "visible":
                n_numeric = sum(
                    1
                    for row in grid
                    for val in row
                    if _is_hardcoded_number(val) or _is_formula(val)
                )
                if n_numeric > 0:
                    findings.append(
                        Finding(
                            rule_hidden.rule_id,
                            "Hidden worksheet contains numeric data",
                            Severity.WARN,
                            0.95,
                            Location(file_label, ws.title),
                            f"Worksheet '{ws.title}' is {sheet_state} and contains "
                            f"{n_numeric} numeric/formula cell(s).",
                            rule_hidden.recommended_action,
                            details={
                                "kind": "HIDDEN-SHEET",
                                "sheet_state": sheet_state,
                                "numeric_cells": n_numeric,
                            },
                        )
                    )
            else:
                hidden_rows_set, hidden_cols_set = hidden_meta.get(ws.title, (set(), set()))
                hidden_rows_with_data: list[int] = []
                hidden_row_cells = 0
                for r_idx in sorted(hidden_rows_set):
                    if 1 <= r_idx <= max_row:
                        cnt = sum(
                            1
                            for val in grid[r_idx - 1]
                            if _is_hardcoded_number(val) or _is_formula(val)
                        )
                        if cnt > 0:
                            hidden_rows_with_data.append(r_idx)
                            hidden_row_cells += cnt
                if hidden_rows_with_data:
                    sev = Severity.WARN if len(hidden_rows_with_data) >= 3 else Severity.INFO
                    findings.append(
                        Finding(
                            rule_hidden.rule_id,
                            "Hidden rows contain numeric data",
                            sev,
                            0.9,
                            Location(
                                file_label,
                                ws.title,
                                None,
                                hidden_rows_with_data[0],
                                hidden_rows_with_data[-1],
                            ),
                            f"{len(hidden_rows_with_data)} hidden row(s) (rows "
                            f"{_summarise_ints(hidden_rows_with_data)}) contain "
                            f"{hidden_row_cells} numeric/formula cell(s).",
                            rule_hidden.recommended_action,
                            details={
                                "kind": "HIDDEN-ROWS",
                                "hidden_rows": hidden_rows_with_data[:20],
                                "count": len(hidden_rows_with_data),
                                "numeric_cells": hidden_row_cells,
                            },
                        )
                    )

                for c_idx in sorted(hidden_cols_set):
                    if c_idx > max_col:
                        continue
                    data_rows = [
                        r_idx
                        for r_idx in range(1, max_row + 1)
                        if c_idx <= len(grid[r_idx - 1])
                        and (
                            _is_hardcoded_number(grid[r_idx - 1][c_idx - 1])
                            or _is_formula(grid[r_idx - 1][c_idx - 1])
                        )
                    ]
                    if data_rows:
                        col_label = _col_header_from_grid(grid, c_idx)
                        findings.append(
                            Finding(
                                rule_hidden.rule_id,
                                "Hidden column contains numeric data",
                                Severity.WARN,
                                0.9,
                                Location(
                                    file_label,
                                    ws.title,
                                    col_label,
                                    data_rows[0],
                                    data_rows[-1],
                                ),
                                f"Hidden column '{col_label}' contains "
                                f"{len(data_rows)} numeric/formula cell(s).",
                                rule_hidden.recommended_action,
                                details={
                                    "kind": "HIDDEN-COLUMN",
                                    "numeric_cells": len(data_rows),
                                },
                            )
                        )

            # --------------------------------------------------------------- #
            # SL-EXCEL-001: Mixed formula & hardcoded numeric values
            # --------------------------------------------------------------- #
            # Single pass over grid to index formula/hardcoded positions per col & row
            col_formulas: list[list[int]] = [[] for _ in range(max_col)]
            col_hard: list[list[int]] = [[] for _ in range(max_col)]
            row_formulas: dict[int, list[int]] = {}
            row_hard: dict[int, list[int]] = {}

            for r_idx, row in enumerate(grid, 1):
                rf: list[int] = []
                rh: list[int] = []
                for c_idx, val in enumerate(row, 1):
                    if val is None:
                        continue
                    if _is_formula(val):
                        col_formulas[c_idx - 1].append(r_idx)
                        rf.append(c_idx)
                    elif _is_hardcoded_number(val):
                        col_hard[c_idx - 1].append(r_idx)
                        rh.append(c_idx)
                if len(rf) >= min_formula_cells and rh:
                    row_formulas[r_idx] = rf
                    row_hard[r_idx] = rh

            flagged_cells: set[tuple[int, int]] = set()

            # Per-column check
            for c_idx in range(1, max_col + 1):
                formula_rows = col_formulas[c_idx - 1]
                hardcoded_rows = col_hard[c_idx - 1]
                total = len(formula_rows) + len(hardcoded_rows)
                if (
                    len(formula_rows) >= min_formula_cells
                    and len(hardcoded_rows) >= 1
                    and len(formula_rows) / total >= min_formula_ratio
                ):
                    for r_idx in hardcoded_rows:
                        flagged_cells.add((r_idx, c_idx))
                    col_label = _col_header_from_grid(grid, c_idx)
                    findings.append(
                        Finding(
                            rule_mixed.rule_id,
                            "Mixed formula and hardcoded numeric values in column",
                            Severity.HIGH,
                            0.95,
                            Location(
                                file_label,
                                ws.title,
                                col_label,
                                hardcoded_rows[0],
                                hardcoded_rows[-1],
                            ),
                            f"Column '{col_label}' has {len(formula_rows)} formula cell(s) "
                            f"but {len(hardcoded_rows)} hardcoded numeric value(s) at row(s) "
                            f"{_summarise_ints(hardcoded_rows)}.",
                            rule_mixed.recommended_action,
                            details={
                                "kind": "MIXED-COLUMN",
                                "formula_cells": len(formula_rows),
                                "hardcoded_cells": len(hardcoded_rows),
                                "hardcoded_rows": hardcoded_rows[:20],
                            },
                            evidence={
                                "hardcoded_values": [
                                    grid[r - 1][c_idx - 1] for r in hardcoded_rows[:10]
                                ]
                            },
                        )
                    )

            # Per-row check (only rows that already have >= min_formula_cells formulas)
            for r_idx, formula_cols in row_formulas.items():
                hardcoded_cols = row_hard[r_idx]
                unflagged_hard = [c for c in hardcoded_cols if (r_idx, c) not in flagged_cells]
                total = len(formula_cols) + len(hardcoded_cols)
                if (
                    len(unflagged_hard) >= 1
                    and len(formula_cols) / total >= min_formula_ratio
                ):
                    letters = [column_letter(c - 1) for c in unflagged_hard]
                    findings.append(
                        Finding(
                            rule_mixed.rule_id,
                            "Mixed formula and hardcoded numeric values in row",
                            Severity.HIGH,
                            0.92,
                            Location(
                                file_label,
                                ws.title,
                                ", ".join(letters[:5]),
                                r_idx,
                                r_idx,
                            ),
                            f"Row {r_idx} has {len(formula_cols)} formula cell(s) but "
                            f"{len(unflagged_hard)} hardcoded numeric value(s) in column(s) "
                            f"{', '.join(letters[:10])}.",
                            rule_mixed.recommended_action,
                            details={
                                "kind": "MIXED-ROW",
                                "formula_cells": len(formula_cols),
                                "hardcoded_cells": len(unflagged_hard),
                                "hardcoded_columns": letters[:20],
                            },
                            evidence={
                                "hardcoded_values": [
                                    grid[r_idx - 1][c - 1] for c in unflagged_hard[:10]
                                ]
                            },
                        )
                    )
    finally:
        wb.close()

    return findings
