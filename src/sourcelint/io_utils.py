"""Input parsing for Source Data files (``.xlsx``/``.xlsm``/``.xls``/``.csv``/``.tsv``).

Design goals:

* **Traceability** - every numeric value keeps its original 1-based
  spreadsheet row number and column letter, so findings can point at exact
  cells.
* **Robustness** - malformed or unreadable files are reported as warnings,
  never as crashes.
* **Offline** - only local file I/O; no network access of any kind.

The parser reads each sheet as a raw grid of cells, detects the header row,
separates summary rows (``Mean``, ``SD``, ``SEM`` ...) from data rows, and
exposes per-column numeric arrays aligned with their row numbers.
"""

from __future__ import annotations

import csv
import datetime as _dt
import io
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .models import Location

SUPPORTED_EXTENSIONS: tuple[str, ...] = (".xlsx", ".xlsm", ".xls", ".csv", ".tsv")

_NUMERIC_RE = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$")

#: Normalised row labels that mark a summary row, mapped to a canonical kind.
SUMMARY_LABELS: dict[str, str] = {
    "mean": "mean",
    "avg": "mean",
    "average": "mean",
    "arithmetic mean": "mean",
    "mean value": "mean",
    "sd": "sd",
    "s d": "sd",
    "std": "sd",
    "stdev": "sd",
    "std dev": "sd",
    "stddev": "sd",
    "standard deviation": "sd",
    "sem": "sem",
    "se": "sem",
    "s e m": "sem",
    "s e": "sem",
    "std error": "sem",
    "standard error": "sem",
    "standard error of the mean": "sem",
    "median": "median",
    "n": "n",
    "count": "n",
    "sum": "sum",
    "total": "sum",
    "min": "min",
    "minimum": "min",
    "max": "max",
    "maximum": "max",
}

#: Minimum numeric cells (and fraction of non-empty cells) for a numeric column.
MIN_NUMERIC_VALUES = 3
MIN_NUMERIC_FRACTION = 0.6
_HEADER_SEARCH_ROWS = 30


# --------------------------------------------------------------------------- #
# Cell-level helpers
# --------------------------------------------------------------------------- #
def column_letter(index: int) -> str:
    """Convert a 0-based column index to a spreadsheet letter (0 -> ``A``)."""
    if index < 0:
        raise ValueError("column index must be >= 0")
    letters = ""
    n = index + 1
    while n:
        n, rem = divmod(n - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def normalize_label(text: str) -> str:
    """Lower-case a label and collapse punctuation/whitespace (``"S.D.:"`` -> ``"s d"``)."""
    t = text.strip().lower()
    t = re.sub(r"[.:_\-]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def float_decimals(value: float) -> int:
    """Infer the number of displayed decimals of a float (shortest round-trip repr).

    Excel stores numbers as binary doubles, so trailing zeros (``2.50``) are
    lost; this returns the minimum number of decimals needed to represent the
    stored value, capped at 15.
    """
    if not math.isfinite(value):
        return -1
    if float(value).is_integer() and abs(value) < 1e15:
        return 0
    s = np.format_float_positional(value, trim="-")
    return min(len(s.split(".", 1)[1]), 15) if "." in s else 0


@dataclass(frozen=True)
class ParsedCell:
    """A normalised cell: numeric value (or NaN), optional text, inferred decimals."""

    number: float
    text: str | None
    decimals: int

    @property
    def is_empty(self) -> bool:
        return self.text is None and math.isnan(self.number)

    @property
    def is_numeric(self) -> bool:
        return not math.isnan(self.number)


_EMPTY = ParsedCell(math.nan, None, -1)


def parse_cell(value: Any) -> ParsedCell:
    """Normalise a raw cell value coming from openpyxl, xlrd or the csv module.

    Numbers stored as text (common in CSV and in pasted Excel data) are
    converted to floats, and their decimal places are taken from the text so
    that rounding-sensitive checks (GRIM, summary rows) are exact.
    """
    if value is None:
        return _EMPTY
    if isinstance(value, bool):
        return ParsedCell(math.nan, str(value), -1)
    if isinstance(value, int):
        return ParsedCell(float(value), None, 0)
    if isinstance(value, float):
        if not math.isfinite(value):
            return _EMPTY
        return ParsedCell(value, None, float_decimals(value))
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time, _dt.timedelta)):
        return ParsedCell(math.nan, str(value), -1)
    text = str(value).strip()
    if not text:
        return _EMPTY
    if _NUMERIC_RE.match(text):
        number = float(text)
        if not math.isfinite(number):
            return ParsedCell(math.nan, text, -1)
        if "e" in text.lower():
            decimals = float_decimals(number)
        else:
            decimals = len(text.split(".", 1)[1]) if "." in text else 0
        return ParsedCell(number, None, decimals)
    return ParsedCell(math.nan, text, -1)


# --------------------------------------------------------------------------- #
# Data containers
# --------------------------------------------------------------------------- #
@dataclass
class ColumnData:
    """One column of a sheet, restricted to data rows (header/summary rows removed).

    Attributes:
        file: File label relative to the scan root.
        sheet: Sheet name (``None`` for CSV).
        index: 0-based column index in the sheet.
        header: Header text, if a header row was detected.
        values: float64 array, NaN where the cell is empty or non-numeric.
        texts: Raw text for non-numeric cells (``None`` elsewhere).
        decimals: Inferred decimals per cell (-1 where not numeric).
        row_numbers: 1-based spreadsheet row of each entry.
    """

    file: str
    sheet: str | None
    index: int
    header: str | None
    values: np.ndarray
    texts: list[str | None]
    decimals: np.ndarray
    row_numbers: np.ndarray

    @property
    def letter(self) -> str:
        return column_letter(self.index)

    @property
    def name(self) -> str:
        """Header text, or ``"Column X"`` when the sheet has no header."""
        return self.header or f"Column {self.letter}"

    @property
    def label(self) -> str:
        """Display label combining letter and header, e.g. ``"C (Treatment)"``."""
        return f"{self.letter} ({self.header})" if self.header else self.letter

    @property
    def numeric_mask(self) -> np.ndarray:
        return ~np.isnan(self.values)

    @property
    def n_numeric(self) -> int:
        return int(self.numeric_mask.sum())

    @property
    def n_nonempty(self) -> int:
        return self.n_numeric + sum(t is not None for t in self.texts)

    @property
    def is_numeric(self) -> bool:
        """True if the column is predominantly numeric."""
        n = self.n_numeric
        return n >= MIN_NUMERIC_VALUES and n / max(self.n_nonempty, 1) >= MIN_NUMERIC_FRACTION

    def numeric_values(self) -> np.ndarray:
        """Numeric values only (NaNs dropped), in row order."""
        return self.values[self.numeric_mask]

    def numeric_runs(self, min_length: int = 1) -> list[tuple[int, int]]:
        """Contiguous runs of numeric cells as ``(start, stop)`` index pairs (stop exclusive)."""
        runs: list[tuple[int, int]] = []
        mask = self.numeric_mask
        start: int | None = None
        for i, ok in enumerate(mask):
            if ok and start is None:
                start = i
            elif not ok and start is not None:
                if i - start >= min_length:
                    runs.append((start, i))
                start = None
        if start is not None and len(mask) - start >= min_length:
            runs.append((start, len(mask)))
        return runs

    def location(self, start: int | None = None, stop: int | None = None) -> Location:
        """Location for entries ``[start, stop)``; whole numeric extent if omitted."""
        if len(self.row_numbers) == 0:
            return Location(self.file, self.sheet, self.label)
        if start is None or stop is None:
            idx = np.flatnonzero(self.numeric_mask)
            if len(idx) == 0:
                idx = np.arange(len(self.row_numbers))
            start, stop = int(idx[0]), int(idx[-1]) + 1
        stop = max(stop, start + 1)
        return Location(
            self.file,
            self.sheet,
            self.label,
            int(self.row_numbers[start]),
            int(self.row_numbers[stop - 1]),
        )


@dataclass
class SummaryRow:
    """A row labelled ``Mean``/``SD``/``SEM``/... below a block of raw data."""

    row_number: int
    label: str
    kind: str
    values: dict[int, float]
    decimals: dict[int, int]


@dataclass
class TextCell:
    """A non-numeric text cell anywhere in a sheet (used for placeholder scans)."""

    row_number: int
    col_index: int
    text: str
    is_header: bool = False


@dataclass
class SheetData:
    """A parsed worksheet (or a CSV file, which is treated as one sheet)."""

    file: str
    path: Path
    sheet: str | None
    header_row: int | None
    columns: list[ColumnData]
    summary_rows: list[SummaryRow]
    text_cells: list[TextCell]
    n_rows: int

    def column_by_index(self, index: int) -> ColumnData | None:
        for col in self.columns:
            if col.index == index:
                return col
        return None

    def numeric_columns(self) -> list[ColumnData]:
        return [c for c in self.columns if c.is_numeric]

    def location(self) -> Location:
        return Location(self.file, self.sheet)


@dataclass
class LoadResult:
    """Everything parsed from a scan target."""

    root: Path
    files: list[str] = field(default_factory=list)
    sheets: list[SheetData] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Raw grid readers
# --------------------------------------------------------------------------- #
Grid = list[list[Any]]


def _read_xlsx(path: Path) -> list[tuple[str, Grid]]:
    """Read every worksheet of an ``.xlsx``/``.xlsm`` file as a raw grid.

    Uses cached formula results (``data_only=True``); formulas never
    calculated by Excel appear as empty cells.
    """
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True, read_only=False)
    try:
        out: list[tuple[str, Grid]] = []
        for ws in wb.worksheets:
            if ws.max_row is None or ws.max_column is None:
                out.append((ws.title, []))
                continue
            grid = [
                list(row)
                for row in ws.iter_rows(
                    min_row=1,
                    min_col=1,
                    max_row=ws.max_row,
                    max_col=ws.max_column,
                    values_only=True,
                )
            ]
            out.append((ws.title, grid))
        return out
    finally:
        wb.close()


def _read_xls(path: Path) -> list[tuple[str, Grid]]:
    """Read a legacy ``.xls`` workbook (requires the optional ``xlrd`` package)."""
    try:
        import xlrd  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise RuntimeError(
            "reading .xls requires the optional dependency 'xlrd' "
            "(pip install 'sourcelint[xls]')"
        ) from exc

    book = xlrd.open_workbook(str(path))
    out: list[tuple[str, Grid]] = []
    for sh in book.sheets():
        grid: Grid = []
        for r in range(sh.nrows):
            row: list[Any] = []
            for c in range(sh.ncols):
                cell = sh.cell(r, c)
                if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                    row.append(None)
                elif cell.ctype == xlrd.XL_CELL_ERROR:
                    row.append(xlrd.error_text_from_code.get(cell.value, "#ERROR"))
                elif cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        row.append(xlrd.xldate_as_datetime(cell.value, book.datemode))
                    except Exception:  # noqa: BLE001 - malformed date stays text
                        row.append(str(cell.value))
                elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                    row.append(bool(cell.value))
                else:
                    row.append(cell.value)
            grid.append(row)
        out.append((sh.name, grid))
    return out


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")  # pragma: no cover


def _read_csv(path: Path) -> list[tuple[str | None, Grid]]:
    """Read a delimited text file; the delimiter is sniffed (``, ; TAB |``)."""
    text = _decode(path.read_bytes())
    if path.suffix.lower() == ".tsv":
        delimiter = "\t"
    else:
        try:
            delimiter = csv.Sniffer().sniff(text[:65536], delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ","
    grid: Grid = [list(row) for row in csv.reader(io.StringIO(text), delimiter=delimiter)]
    return [(None, grid)]


# --------------------------------------------------------------------------- #
# Sheet structuring
# --------------------------------------------------------------------------- #
def _detect_header(parsed: list[list[ParsedCell]]) -> int | None:
    """Return the 0-based index of the header row, or ``None``.

    The header is the last text-dominant row appearing before the first
    numeric-dominant row (this skips figure titles placed above the table).
    """
    last_text_row: int | None = None
    first_nonempty: int | None = None
    for ri, row in enumerate(parsed[:_HEADER_SEARCH_ROWS]):
        n_text = sum(c.text is not None for c in row)
        n_num = sum(c.is_numeric for c in row)
        if n_text + n_num == 0:
            continue
        if first_nonempty is None:
            first_nonempty = ri
        if n_num > n_text:
            return last_text_row
        if _summary_kind(row) is None:
            last_text_row = ri
    # No numeric-dominant row found (text-only sheet): use the first non-empty row.
    return first_nonempty


def _summary_kind(row: list[ParsedCell]) -> tuple[str, str] | None:
    """Return ``(kind, label)`` if the row looks like a summary row."""
    for ci, cell in enumerate(row):
        if cell.is_empty:
            continue
        if cell.text is None:
            return None
        kind = SUMMARY_LABELS.get(normalize_label(cell.text))
        if kind is None:
            return None
        if any(c.is_numeric for c in row[ci + 1 :]):
            return kind, cell.text
        return None
    return None


def build_sheet(file_label: str, path: Path, sheet_name: str | None, grid: Grid) -> SheetData:
    """Turn a raw grid of cell values into a structured :class:`SheetData`."""
    width = max((len(r) for r in grid), default=0)
    parsed = [
        [parse_cell(row[c]) if c < len(row) else _EMPTY for c in range(width)] for row in grid
    ]
    header_idx = _detect_header(parsed)

    text_cells: list[TextCell] = []
    for ri, row in enumerate(parsed):
        for ci, cell in enumerate(row):
            if cell.text is not None:
                text_cells.append(TextCell(ri + 1, ci, cell.text, is_header=ri == header_idx))

    first_data = (header_idx + 1) if header_idx is not None else 0
    data_rows: list[int] = []
    summary_rows: list[SummaryRow] = []
    for ri in range(first_data, len(parsed)):
        row = parsed[ri]
        if all(c.is_empty for c in row):
            continue
        summary = _summary_kind(row)
        if summary is not None:
            kind, label = summary
            summary_rows.append(
                SummaryRow(
                    row_number=ri + 1,
                    label=label,
                    kind=kind,
                    values={ci: c.number for ci, c in enumerate(row) if c.is_numeric},
                    decimals={ci: c.decimals for ci, c in enumerate(row) if c.is_numeric},
                )
            )
            continue
        data_rows.append(ri)

    row_numbers = np.asarray([ri + 1 for ri in data_rows], dtype=np.int64)
    columns: list[ColumnData] = []
    for ci in range(width):
        header: str | None = None
        if header_idx is not None:
            hcell = parsed[header_idx][ci]
            if hcell.text is not None:
                header = hcell.text
            elif hcell.is_numeric:
                header = format(hcell.number, "g")
        cells = [parsed[ri][ci] for ri in data_rows]
        if header is None and all(c.is_empty for c in cells):
            continue
        columns.append(
            ColumnData(
                file=file_label,
                sheet=sheet_name,
                index=ci,
                header=header,
                values=np.asarray([c.number for c in cells], dtype=np.float64),
                texts=[c.text for c in cells],
                decimals=np.asarray([c.decimals for c in cells], dtype=np.int64),
                row_numbers=row_numbers,
            )
        )
    return SheetData(
        file=file_label,
        path=path,
        sheet=sheet_name,
        header_row=(header_idx + 1) if header_idx is not None else None,
        columns=columns,
        summary_rows=summary_rows,
        text_cells=text_cells,
        n_rows=len(grid),
    )


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def discover_files(path: str | Path) -> list[Path]:
    """Return supported Source Data files under ``path`` (recursively), sorted.

    Hidden files/directories and Excel lock files (``~$*.xlsx``) are skipped.
    """
    p = Path(path)
    if p.is_file():
        return [p] if p.suffix.lower() in SUPPORTED_EXTENSIONS else []
    if not p.is_dir():
        raise FileNotFoundError(f"path not found: {p}")
    found: list[Path] = []
    for f in p.rglob("*"):
        rel = f.relative_to(p)
        if any(part.startswith(".") for part in rel.parts):
            continue
        if f.name.startswith("~$"):
            continue
        if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS:
            found.append(f)
    return sorted(found, key=lambda x: x.relative_to(p).as_posix().lower())


def read_file(path: Path, file_label: str | None = None) -> list[SheetData]:
    """Parse a single Source Data file into one :class:`SheetData` per sheet.

    Raises:
        ValueError: For unsupported extensions.
        Exception: Any reader error (callers should catch and report).
    """
    label = file_label or path.name
    ext = path.suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        grids: Iterable[tuple[str | None, Grid]] = _read_xlsx(path)
    elif ext == ".xls":
        grids = _read_xls(path)
    elif ext in (".csv", ".tsv"):
        grids = _read_csv(path)
    else:
        raise ValueError(f"unsupported file type: {path.suffix}")
    return [build_sheet(label, path, name, grid) for name, grid in grids]


def load_sources(path: str | Path) -> LoadResult:
    """Load one file or every supported file under a directory.

    Unreadable files are recorded in ``LoadResult.warnings`` instead of
    aborting the scan.
    """
    p = Path(path)
    root = p if p.is_dir() else p.parent
    result = LoadResult(root=root)
    for f in discover_files(p):
        label = f.relative_to(root).as_posix() if p.is_dir() else f.name
        try:
            sheets = read_file(f, label)
        except Exception as exc:  # noqa: BLE001 - never crash on a bad file
            result.warnings.append(f"{label}: could not be read ({type(exc).__name__}: {exc})")
            continue
        result.files.append(label)
        result.sheets.extend(sheets)
    return result
