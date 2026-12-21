"""Unit tests for Excel formula & hidden-data checks (SL-EXCEL-001, SL-EXCEL-002)."""

from __future__ import annotations

from pathlib import Path

import openpyxl

from sourcelint.detectors.excel import inspect_excel_workbook
from sourcelint.models import Severity


def test_mixed_formula_and_hardcoded_column_and_row(tmp_path: Path) -> None:
    p = tmp_path / "formulas.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["Raw", "Doubled", "Tripled", "Quad", "Quint"])
    for r in range(2, 11):
        val = float(r) * 1.1
        # Column B: 8 formulas + 1 hardcoded override at row 6
        b_cell = 13.2 if r == 6 else f"=A{r}*2"
        ws.append([val, b_cell, val + 1, val + 2, val + 3])
    # Summary row 11: 4 formulas + 1 hardcoded override in column E
    ws.append(["Mean", "=AVERAGE(B2:B10)", "=AVERAGE(C2:C10)", "=AVERAGE(D2:D10)", 9.99])
    wb.save(p)

    findings = inspect_excel_workbook(p, "formulas.xlsx")
    mixed = [f for f in findings if f.rule_id == "SL-EXCEL-001"]
    kinds = {f.details["kind"] for f in mixed}
    assert "MIXED-COLUMN" in kinds
    assert "MIXED-ROW" in kinds
    assert all(f.severity is Severity.HIGH for f in mixed)

    col_hit = next(f for f in mixed if f.details["kind"] == "MIXED-COLUMN")
    assert col_hit.location.row_start == 6
    assert col_hit.details["formula_cells"] == 9  # 8 data formulas + 1 summary formula
    assert col_hit.details["hardcoded_cells"] == 1


def test_hidden_sheet_rows_and_column_with_numeric_data(tmp_path: Path) -> None:
    p = tmp_path / "hidden.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Main"
    ws.append(["A", "B", "HiddenCol"])
    for r in range(1, 7):
        ws.append([r, r * 1.5, r * 10.0])
    # Hide rows 3, 4, 5 and column C
    for r in (3, 4, 5):
        ws.row_dimensions[r].hidden = True
    ws.column_dimensions["C"].hidden = True

    # Hidden sheet WITH numeric data -> flagged
    ws_hid = wb.create_sheet("DraftNumeric")
    ws_hid.sheet_state = "hidden"
    ws_hid.append(["X", "Y"])
    ws_hid.append([1.2, 3.4])

    # Hidden sheet WITHOUT numeric data (notes only) -> not flagged
    ws_notes = wb.create_sheet("HiddenNotes")
    ws_notes.sheet_state = "hidden"
    ws_notes.append(["Note", "Author"])
    ws_notes.append(["Internal memo", "Lab"])

    wb.save(p)

    findings = inspect_excel_workbook(p, "hidden.xlsx")
    hidden = [f for f in findings if f.rule_id == "SL-EXCEL-002"]
    kinds = {f.details["kind"] for f in hidden}
    assert kinds == {"HIDDEN-SHEET", "HIDDEN-ROWS", "HIDDEN-COLUMN"}
    assert not any(f.location.sheet == "HiddenNotes" for f in hidden)
    assert all(f.severity in (Severity.WARN, Severity.INFO) for f in hidden)


def test_excel_streaming_row_cap_and_blank_tail(tmp_path: Path) -> None:
    p = tmp_path / "big_formulas.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Calc"
    ws.append(["X", "Y"])
    for r in range(2, 22):
        ws.append([r, 999.0 if r == 5 else f"=A{r}*2"])
    # Trailing blank rows
    for _ in range(15):
        ws.append([None, None])
    wb.save(p)

    findings = inspect_excel_workbook(p, "big_formulas.xlsx", max_rows=10)
    mixed = [f for f in findings if f.rule_id == "SL-EXCEL-001"]
    assert len(mixed) == 1
    assert mixed[0].details["formula_cells"] == 8  # rows 2..10 minus row 5
    assert mixed[0].details["hardcoded_cells"] == 1
