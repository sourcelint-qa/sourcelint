"""Excel workbook structural integrity checks (``.xlsx`` / ``.xlsm``).

Inspects underlying workbook metadata and formulas using ``openpyxl`` with
``data_only=False``:

* ``SL-EXCEL-001`` - **Mixed Formula & Hardcoded Values**: flags columns or
  rows where the majority of numeric cells use formulas, yet one or more cells
  contain hardcoded numeric constants.
* ``SL-EXCEL-002`` - **Hidden Sheets / Rows / Columns with Numeric Data**:
  flags hidden worksheets, hidden rows, or hidden columns containing numeric
  values or formulas, helping authors catch leftover drafts before submission.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from ..io_utils import column_letter
from ..models import Finding, Location, Severity
from ..rules import get_rule

_EXCEL_EXTS = {".xlsx", ".xlsm"}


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


def _hidden_col_indices(ws: Any) -> set[int]:
    """Return 1-based indices of all hidden columns in an openpyxl worksheet."""
    from openpyxl.utils import column_index_from_string

    hidden: set[int] = set()
    for key, dim in ws.column_dimensions.items():
        if not getattr(dim, "hidden", False):
            continue
        start = getattr(dim, "min", None)
        end = getattr(dim, "max", None)
        if isinstance(start, int) and isinstance(end, int) and start <= end:
            hidden.update(range(start, end + 1))
        elif isinstance(key, str) and key.isalpha():
            hidden.add(column_index_from_string(key))
    return hidden


def _col_header(ws: Any, col_idx: int) -> str:
    letter = column_letter(col_idx - 1)
    v = ws.cell(row=1, column=col_idx).value
    if isinstance(v, str) and v.strip() and not v.startswith("="):
        return f"{letter} ({v.strip()})"
    return letter


def inspect_excel_workbook(
    path: Path,
    file_label: str,
    min_formula_cells: int = 3,
    min_formula_ratio: float = 0.6,
) -> list[Finding]:
    """Run ``SL-EXCEL-001`` and ``SL-EXCEL-002`` on one ``.xlsx``/``.xlsm`` file."""
    if path.suffix.lower() not in _EXCEL_EXTS:
        return []

    import openpyxl

    rule_mixed = get_rule("SL-EXCEL-001")
    rule_hidden = get_rule("SL-EXCEL-002")
    findings: list[Finding] = []

    wb = openpyxl.load_workbook(path, data_only=False, read_only=False)
    try:
        for ws in wb.worksheets:
            max_row = ws.max_row or 0
            max_col = ws.max_column or 0
            if max_row == 0 or max_col == 0:
                continue

            grid = [
                list(row)
                for row in ws.iter_rows(
                    min_row=1,
                    min_col=1,
                    max_row=max_row,
                    max_col=max_col,
                    values_only=True,
                )
            ]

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
                hidden_rows_with_data: list[int] = []
                hidden_row_cells = 0
                for r_idx in range(1, max_row + 1):
                    dim = ws.row_dimensions.get(r_idx)
                    if dim is not None and getattr(dim, "hidden", False):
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

                hidden_cols = sorted(_hidden_col_indices(ws))
                for c_idx in hidden_cols:
                    if c_idx > max_col:
                        continue
                    data_rows = [
                        r_idx
                        for r_idx in range(1, max_row + 1)
                        if _is_hardcoded_number(grid[r_idx - 1][c_idx - 1])
                        or _is_formula(grid[r_idx - 1][c_idx - 1])
                    ]
                    if data_rows:
                        findings.append(
                            Finding(
                                rule_hidden.rule_id,
                                "Hidden column contains numeric data",
                                Severity.WARN,
                                0.9,
                                Location(
                                    file_label,
                                    ws.title,
                                    _col_header(ws, c_idx),
                                    data_rows[0],
                                    data_rows[-1],
                                ),
                                f"Hidden column '{_col_header(ws, c_idx)}' contains "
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
            flagged_cells: set[tuple[int, int]] = set()

            # Per-column check
            for c_idx in range(1, max_col + 1):
                formula_rows: list[int] = []
                hardcoded_rows: list[int] = []
                for r_idx in range(1, max_row + 1):
                    val = grid[r_idx - 1][c_idx - 1]
                    if _is_formula(val):
                        formula_rows.append(r_idx)
                    elif _is_hardcoded_number(val):
                        hardcoded_rows.append(r_idx)
                total = len(formula_rows) + len(hardcoded_rows)
                if (
                    len(formula_rows) >= min_formula_cells
                    and len(hardcoded_rows) >= 1
                    and len(formula_rows) / total >= min_formula_ratio
                ):
                    for r_idx in hardcoded_rows:
                        flagged_cells.add((r_idx, c_idx))
                    col_label = _col_header(ws, c_idx)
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

            # Per-row check (catches e.g. a summary row of formulas with one manual override)
            for r_idx in range(1, max_row + 1):
                formula_cols: list[int] = []
                hardcoded_cols: list[int] = []
                for c_idx in range(1, max_col + 1):
                    val = grid[r_idx - 1][c_idx - 1]
                    if _is_formula(val):
                        formula_cols.append(c_idx)
                    elif _is_hardcoded_number(val):
                        hardcoded_cols.append(c_idx)
                unflagged_hard = [c for c in hardcoded_cols if (r_idx, c) not in flagged_cells]
                total = len(formula_cols) + len(hardcoded_cols)
                if (
                    len(formula_cols) >= min_formula_cells
                    and len(unflagged_hard) >= 1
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
