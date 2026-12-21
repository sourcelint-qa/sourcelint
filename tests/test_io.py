"""Unit tests for SourceLint input parser (io_utils)."""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest

from sourcelint.io_utils import (
    column_letter,
    discover_files,
    load_sources,
    parse_cell,
    read_file,
)


def test_column_letter() -> None:
    assert column_letter(0) == "A"
    assert column_letter(25) == "Z"
    assert column_letter(26) == "AA"
    assert column_letter(27) == "AB"
    with pytest.raises(ValueError):
        column_letter(-1)


def test_parse_cell_variants() -> None:
    assert parse_cell(None).is_empty
    assert parse_cell("   ").is_empty
    c_int = parse_cell(42)
    assert c_int.is_numeric and c_int.number == 42.0 and c_int.decimals == 0
    c_str = parse_cell("3.140")
    assert c_str.is_numeric and c_str.number == pytest.approx(3.14) and c_str.decimals == 3
    c_txt = parse_cell("TODO")
    assert not c_txt.is_numeric and c_txt.text == "TODO"
    c_bool = parse_cell(True)
    assert not c_bool.is_numeric and c_bool.text == "True"


def test_read_csv_with_summary_and_traceability(tmp_path: Path) -> None:
    p = tmp_path / "data.csv"
    p.write_text(
        "Figure 1a Source Data,,\n"
        "Sample,Control,Treatment\n"
        "1,10.50,12.25\n"
        "2,11.00,13.75\n"
        "3,10.00,14.00\n"
        "Mean,10.50,13.33\n",
        encoding="utf-8",
    )
    sheets = read_file(p)
    assert len(sheets) == 1
    sh = sheets[0]
    assert sh.sheet is None
    assert sh.header_row == 2
    assert len(sh.summary_rows) == 1
    assert sh.summary_rows[0].kind == "mean"
    assert sh.summary_rows[0].row_number == 6
    ctrl = sh.column_by_index(1)
    assert ctrl is not None
    assert ctrl.header == "Control"
    assert ctrl.label == "B (Control)"
    assert list(ctrl.row_numbers) == [3, 4, 5]
    assert ctrl.location().rows() == "3-5"


def test_read_tsv(tmp_path: Path) -> None:
    p = tmp_path / "tab.tsv"
    p.write_text("ID\tVal\n1\t1.5\n2\t2.5\n3\t3.5\n", encoding="utf-8")
    sh = read_file(p)[0]
    assert len(sh.numeric_columns()) == 2
    assert sh.column_by_index(1).numeric_values().tolist() == [1.5, 2.5, 3.5]


def test_discover_and_load_skips_hidden_lock_and_handles_corrupt(tmp_path: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S1"
    ws.append(["A", "B"])
    for i in range(4):
        ws.append([i, i * 1.5])
    wb.save(tmp_path / "good.xlsx")

    # Should be ignored
    (tmp_path / "~$good.xlsx").write_bytes(b"lock")
    (tmp_path / ".hidden.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (tmp_path / "readme.txt").write_text("ignore", encoding="utf-8")

    # Corrupt file in nested dir -> warning, no crash
    sub = tmp_path / "nested"
    sub.mkdir()
    (sub / "broken.xlsx").write_bytes(b"not a zip")

    discovered = [f.name for f in discover_files(tmp_path)]
    assert discovered == ["good.xlsx", "broken.xlsx"]

    res = load_sources(tmp_path)
    assert res.files == ["good.xlsx"]
    assert len(res.sheets) == 1
    assert len(res.warnings) == 1
    assert "broken.xlsx" in res.warnings[0]


def test_missing_path_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        discover_files(tmp_path / "does_not_exist")


def test_xlsx_row_cap_warning_and_trailing_empty_trim(tmp_path: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Big"
    ws.append(["X", "Y"])
    for i in range(25):
        ws.append([i, i * 2.5])
    # Add trailing empty formatted rows
    for _ in range(10):
        ws.append([None, None])
    p = tmp_path / "capped.xlsx"
    wb.save(p)

    # Full read trims trailing empty rows
    full = load_sources(p)
    assert full.warnings == []
    assert full.sheets[0].n_rows == 26

    # Capped read truncates cleanly and emits a warning
    capped = load_sources(p, max_rows=10)
    assert len(capped.warnings) == 1
    assert "exceeds 10 rows" in capped.warnings[0]
    assert capped.sheets[0].n_rows == 10
