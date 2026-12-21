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
import shutil
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .models import Location

SUPPORTED_EXTENSIONS: tuple[str, ...] = (
    ".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".pzfx", ".ods", ".zip",
)
_INNER_EXTENSIONS: tuple[str, ...] = (
    ".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".pzfx", ".ods",
)
_MAX_ZIP_BYTES = 200 * 1024 * 1024  # 200 MB uncompressed safety cap
_MAX_ZIP_FILES = 200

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
#: Maximum rows read per worksheet before truncating with a warning.
MAX_SHEET_ROWS = 50_000
#: Stop reading an .xlsx sheet after this many consecutive empty rows past data.
_MAX_EMPTY_TAIL_ROWS = 2_000
_MAX_LEADING_EMPTY_ROWS = 5_000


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
    v = float(value)
    if not math.isfinite(v):
        return -1
    if v.is_integer():
        return 0
    s = repr(v)
    e_pos = s.find("e")
    if e_pos == -1:
        dot = s.find(".")
        return min(len(s) - dot - 1, 15) if dot != -1 else 0
    exp = int(s[e_pos + 1 :])
    dot = s.find(".")
    mant_dec = (e_pos - dot - 1) if dot != -1 else 0
    dec = mant_dec - exp
    return 0 if dec <= 0 else (15 if dec > 15 else dec)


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
    #: Panel context from title rows above the header (e.g. ``"Figure 3b"``).
    context: str | None = None
    #: Index of the vertically stacked table block this column segment belongs to.
    block: int = 0
    #: 1-based inclusive row span of the block (header rows included).
    block_span: tuple[int, int] | None = None
    #: True if this is the left-most non-empty column of a side-by-side panel.
    panel_start: bool = False

    @property
    def letter(self) -> str:
        return column_letter(self.index)

    @property
    def name(self) -> str:
        """Header text, or ``"Column X"`` when the sheet has no header."""
        return self.header or f"Column {self.letter}"

    @property
    def label(self) -> str:
        """Display label combining letter, panel context and header.

        e.g. ``"C (Treatment)"`` or ``"AA (Figure 7h › Ref. PEG=0.5%)"``.
        """
        parts = [p for p in (self.context, self.header) if p]
        return f"{self.letter} ({' › '.join(parts)})" if parts else self.letter

    def covers_row(self, row_number: int) -> bool:
        """True if ``row_number`` lies inside this column segment's block."""
        if self.block_span is None:
            return True
        return self.block_span[0] <= row_number <= self.block_span[1]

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

    def column_by_index(self, index: int, row_number: int | None = None) -> ColumnData | None:
        """Column segment at ``index``; with ``row_number``, the block containing that row."""
        for col in self.columns:
            if col.index == index and (row_number is None or col.covers_row(row_number)):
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
    _temp_dirs: list[Path] = field(default_factory=list, repr=False)

    def close(self) -> None:
        """Remove any temporary directories created while extracting ``.zip`` archives."""
        while self._temp_dirs:
            d = self._temp_dirs.pop()
            shutil.rmtree(d, ignore_errors=True)


# --------------------------------------------------------------------------- #
# Raw grid readers
# --------------------------------------------------------------------------- #
Grid = list[list[Any]]


def _trim_row(row: tuple[Any, ...] | list[Any]) -> list[Any]:
    """Convert a row sequence to a list without trailing ``None`` cells."""
    end = len(row)
    while end > 0 and row[end - 1] is None:
        end -= 1
    return list(row[:end]) if end else []


def _read_xlsx(
    path: Path,
    max_rows: int | None = MAX_SHEET_ROWS,
    warnings: list[str] | None = None,
    file_label: str | None = None,
) -> list[tuple[str, Grid]]:
    """Read every worksheet of an ``.xlsx``/``.xlsm`` file as a raw grid.

    Uses streaming ``read_only=True`` with cached formula results
    (``data_only=True``); formulas never calculated by Excel appear as empty
    cells. Trailing empty rows/columns (common Excel formatting bloat up to
    row 1,048,576) are trimmed, and sheets exceeding ``max_rows`` are capped
    with a warning.
    """
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    label = file_label or path.name
    try:
        out: list[tuple[str, Grid]] = []
        for ws in wb.worksheets:
            grid: Grid = []
            last_nonempty = 0
            truncated = False
            for r_idx, raw_row in enumerate(ws.iter_rows(min_row=1, min_col=1, values_only=True), 1):
                trimmed = _trim_row(raw_row)
                if trimmed:
                    if max_rows is not None and r_idx > max_rows:
                        truncated = True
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
            if truncated and warnings is not None:
                warnings.append(
                    f"{label}:{ws.title}: sheet exceeds {max_rows:,} rows; "
                    f"scanned first {max_rows:,} rows only"
                )
            out.append((ws.title, grid[:last_nonempty]))
        return out
    finally:
        wb.close()


def _read_xls(
    path: Path,
    max_rows: int | None = MAX_SHEET_ROWS,
    warnings: list[str] | None = None,
    file_label: str | None = None,
) -> list[tuple[str, Grid]]:
    """Read a legacy ``.xls`` workbook (requires the optional ``xlrd`` package)."""
    try:
        import xlrd  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise RuntimeError(
            "reading .xls requires the optional dependency 'xlrd' "
            "(pip install 'sourcelint[xls]')"
        ) from exc

    book = xlrd.open_workbook(str(path))
    label = file_label or path.name
    out: list[tuple[str, Grid]] = []
    for sh in book.sheets():
        limit = min(sh.nrows, max_rows) if max_rows is not None else sh.nrows
        if max_rows is not None and sh.nrows > max_rows and warnings is not None:
            warnings.append(
                f"{label}:{sh.name}: sheet has {sh.nrows:,} rows; "
                f"scanned first {max_rows:,} rows only"
            )
        grid: Grid = []
        for r in range(limit):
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
            grid.append(_trim_row(row))
        out.append((sh.name, grid))
    return out


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")  # pragma: no cover


def _read_csv(
    path: Path,
    max_rows: int | None = MAX_SHEET_ROWS,
    warnings: list[str] | None = None,
    file_label: str | None = None,
) -> list[tuple[str | None, Grid]]:
    """Read a delimited text file; the delimiter is sniffed (``, ; TAB |``)."""
    text = _decode(path.read_bytes())
    if path.suffix.lower() == ".tsv":
        delimiter = "\t"
    else:
        try:
            delimiter = csv.Sniffer().sniff(text[:65536], delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    grid: Grid = []
    truncated = False
    for row in reader:
        if max_rows is not None and len(grid) >= max_rows:
            if any(c.strip() for c in row):
                truncated = True
                break
            continue
        grid.append(list(row))
    if truncated and warnings is not None:
        warnings.append(
            f"{file_label or path.name}: file exceeds {max_rows:,} rows; "
            f"scanned first {max_rows:,} rows only"
        )
    return [(None, grid)]


# --------------------------------------------------------------------------- #
# Sheet structuring
# --------------------------------------------------------------------------- #
@dataclass
class _ParsedGrid:
    """Compact array + sparse-text representation of a parsed worksheet."""

    n_rows: int
    width: int
    vals: np.ndarray  # (n_rows, width) float64, NaN where empty/text
    decs: np.ndarray  # (n_rows, width) int16, -1 where empty/text
    row_texts: list[list[tuple[int, str]]]  # per-row sorted (col_index, text)
    row_n_num: list[int]
    row_n_text: list[int]

    def text_at(self, ri: int, ci: int) -> str | None:
        for c, t in self.row_texts[ri]:
            if c == ci:
                return t
            if c > ci:
                break
        return None


def _parse_grid(grid: Grid) -> _ParsedGrid:
    """Parse raw cells directly into compact numeric arrays plus sparse text."""
    n_rows = len(grid)
    width = max((len(r) for r in grid), default=0)
    vals = np.full((n_rows, width), np.nan, dtype=np.float64)
    decs = np.full((n_rows, width), -1, dtype=np.int16)
    row_texts: list[list[tuple[int, str]]] = []
    row_n_num: list[int] = [0] * n_rows
    row_n_text: list[int] = [0] * n_rows

    isfinite = math.isfinite
    num_match = _NUMERIC_RE.match
    dt_types = (_dt.datetime, _dt.date, _dt.time, _dt.timedelta)

    for ri, row in enumerate(grid):
        rtexts: list[tuple[int, str]] = []
        n_num = 0
        for ci, v in enumerate(row):
            if v is None:
                continue
            tv = type(v)
            if tv is float:
                if isfinite(v):
                    vals[ri, ci] = v
                    decs[ri, ci] = float_decimals(v)
                    n_num += 1
                continue
            if tv is int:
                vals[ri, ci] = float(v)
                decs[ri, ci] = 0
                n_num += 1
                continue
            if tv is str:
                text = v.strip()
                if not text:
                    continue
                if num_match(text):
                    number = float(text)
                    if isfinite(number):
                        vals[ri, ci] = number
                        if "e" in text or "E" in text:
                            decs[ri, ci] = float_decimals(number)
                        else:
                            dot = text.find(".")
                            decs[ri, ci] = (len(text) - dot - 1) if dot != -1 else 0
                        n_num += 1
                    else:
                        rtexts.append((ci, text))
                else:
                    rtexts.append((ci, text))
                continue
            if tv is bool:
                rtexts.append((ci, str(v)))
                continue
            if isinstance(v, (int, np.integer)) and not isinstance(v, bool):
                vals[ri, ci] = float(v)
                decs[ri, ci] = 0
                n_num += 1
                continue
            if isinstance(v, (float, np.floating)):
                fv = float(v)
                if isfinite(fv):
                    vals[ri, ci] = fv
                    decs[ri, ci] = float_decimals(fv)
                    n_num += 1
                continue
            if isinstance(v, dt_types):
                rtexts.append((ci, str(v)))
                continue
            cell = parse_cell(v)
            if cell.is_numeric:
                vals[ri, ci] = cell.number
                decs[ri, ci] = cell.decimals
                n_num += 1
            elif cell.text is not None:
                rtexts.append((ci, cell.text))
        row_texts.append(rtexts)
        row_n_num[ri] = n_num
        row_n_text[ri] = len(rtexts)

    return _ParsedGrid(n_rows, width, vals, decs, row_texts, row_n_num, row_n_text)


def _summary_kind_row(pg: _ParsedGrid, ri: int) -> tuple[str, str] | None:
    """Return ``(kind, label)`` if row ``ri`` looks like a summary row."""
    if pg.row_n_num[ri] == 0 or pg.row_n_text[ri] == 0:
        return None
    ci, text = pg.row_texts[ri][0]
    if ci > 0 and np.isfinite(pg.vals[ri, :ci]).any():
        return None
    kind = SUMMARY_LABELS.get(normalize_label(text))
    if kind is None:
        return None
    return kind, text


def _detect_header(pg: _ParsedGrid) -> int | None:
    """Return the 0-based index of the header row, or ``None``.

    The header is the last text-dominant row appearing before the first
    numeric-dominant row (this skips figure titles placed above the table).
    """
    last_text_row: int | None = None
    first_nonempty: int | None = None
    for ri in range(min(pg.n_rows, _HEADER_SEARCH_ROWS)):
        n_text = pg.row_n_text[ri]
        n_num = pg.row_n_num[ri]
        if n_text + n_num == 0:
            continue
        if first_nonempty is None:
            first_nonempty = ri
        if n_num > n_text:
            return last_text_row
        if _summary_kind_row(pg, ri) is None:
            last_text_row = ri
    # No numeric-dominant row found (text-only sheet): use the first non-empty row.
    return first_nonempty


@dataclass
class _Block:
    """A vertically stacked table inside one worksheet (0-based grid row indices)."""

    header_rows: list[int]
    data_rows: list[int] = field(default_factory=list)
    end_row: int = -1  # last grid row (inclusive) belonging to the block


def _split_blocks(pg: _ParsedGrid, header_idx: int | None) -> list[_Block]:
    """Split a sheet into vertically stacked table blocks.

    Source Data workbooks frequently stack several panels in one sheet
    (``Figure 3a`` table, a blank row, then a ``Figure 3b`` table with its own
    header). A new block starts at a text-only row appearing after data rows
    and continues while rows stay text-dominant; the block's last such row is
    its header. Summary rows (``Mean``/``SD``...) never start a block.
    """
    n_num = pg.row_n_num
    n_text = pg.row_n_text
    first_nonempty = next((ri for ri in range(pg.n_rows) if n_num[ri] or n_text[ri]), None)
    if header_idx is not None:
        top = first_nonempty if first_nonempty is not None else header_idx
        head = [ri for ri in range(top, header_idx + 1) if n_num[ri] or n_text[ri]]
        first_data = header_idx + 1
    else:
        head, first_data = [], 0
    blocks = [_Block(header_rows=head)]
    ri, n = first_data, pg.n_rows
    while ri < n:
        if n_num[ri] == 0 and n_text[ri] == 0:
            ri += 1
            continue
        cur = blocks[-1]
        if cur.data_rows and n_text[ri] > 0 and n_num[ri] == 0:
            group = [ri]
            rj = ri + 1
            while rj < n:
                if n_num[rj] == 0 and n_text[rj] == 0:
                    rj += 1
                    continue
                if n_text[rj] > n_num[rj] and _summary_kind_row(pg, rj) is None:
                    group.append(rj)
                    rj += 1
                    continue
                break
            if rj < n:  # a header group must be followed by data to open a block
                cur.end_row = group[0] - 1
                blocks.append(_Block(header_rows=group))
                ri = rj
                continue
        cur.data_rows.append(ri)
        ri += 1
    blocks[-1].end_row = n - 1
    for i in range(len(blocks) - 1):
        if blocks[i].end_row < 0:
            blocks[i].end_row = blocks[i + 1].header_rows[0] - 1
    return blocks


def _block_layout(
    pg: _ParsedGrid, block: _Block
) -> tuple[dict[int, str | None], dict[int, str | None], set[int]]:
    """Return per-column ``(header, context)`` and the set of panel-start columns.

    Panels are runs of columns separated by fully empty columns within the
    block. Upper header rows (titles such as ``Figure 7f`` or merged labels
    such as ``1929 nt``) are filled forward across each panel to form the
    column context.
    """
    width = pg.width
    rows = block.header_rows + block.data_rows
    if rows and width:
        occ = np.isfinite(pg.vals[rows]).any(axis=0)
        for r in rows:
            for ci, _ in pg.row_texts[r]:
                occ[ci] = True
        occupied = occ.tolist()
    else:
        occupied = [False] * width
    panel_of: list[int] = []
    pid, prev = -1, False
    for ci in range(width):
        if occupied[ci] and not prev:
            pid += 1
        panel_of.append(pid if occupied[ci] else -1)
        prev = occupied[ci]
    starts = {ci for ci in range(width) if occupied[ci] and (ci == 0 or not occupied[ci - 1])}

    headers: dict[int, str | None] = {}
    contexts: dict[int, str | None] = {}
    if not block.header_rows:
        return headers, contexts, starts
    last = block.header_rows[-1]
    upper = block.header_rows[:-1]
    filled: dict[int, list[str | None]] = {}
    for r in upper:
        rmap = dict(pg.row_texts[r])
        carry: str | None = None
        cur_pid = None
        vals_row: list[str | None] = []
        for ci in range(width):
            if panel_of[ci] != cur_pid:
                carry, cur_pid = None, panel_of[ci]
            t = rmap.get(ci)
            if t is not None:
                carry = t.strip()
            vals_row.append(carry if panel_of[ci] >= 0 else None)
        filled[r] = vals_row
    last_texts = dict(pg.row_texts[last])
    upper_texts = [dict(pg.row_texts[r]) for r in upper]
    for ci in range(width):
        htext = last_texts.get(ci)
        hnum = pg.vals[last, ci]
        header: str | None = None
        if htext is not None:
            header = htext.strip()
        elif math.isfinite(hnum):
            header = format(float(hnum), "g")
        else:  # header cell empty: fall back to the nearest label directly above
            for umap in reversed(upper_texts):
                ut = umap.get(ci)
                if ut is not None:
                    header = ut.strip()
                    break
            else:  # replicate column under a merged group label: nearest label to the left
                for cj in range(ci - 1, -1, -1):
                    if panel_of[cj] != panel_of[ci] or cj in starts:
                        break  # never inherit the panel's axis/row-label header
                    lt = last_texts.get(cj)
                    if lt is not None:
                        header = lt.strip()
                        break
                    if math.isfinite(pg.vals[last, cj]):
                        break
        parts: list[str] = []
        for r in upper:
            t = filled[r][ci]
            if t and t != header and t not in parts:
                parts.append(t)
        headers[ci] = header or None
        contexts[ci] = " \u203a ".join(parts[:2]) if parts else None
    return headers, contexts, starts


def build_sheet(file_label: str, path: Path, sheet_name: str | None, grid: Grid) -> SheetData:
    """Turn a raw grid of cell values into a structured :class:`SheetData`.

    Vertically stacked tables are split into blocks; each block yields its own
    column segments (with block-local headers and panel context). All column
    arrays stay aligned on the sheet-wide data rows (NaN outside the block) so
    row-based checks keep working unchanged.
    """
    pg = _parse_grid(grid)
    header_idx = _detect_header(pg)
    blocks = _split_blocks(pg, header_idx)
    header_set = {r for b in blocks for r in b.header_rows[-1:]}
    if header_idx is not None:
        header_set.add(header_idx)

    text_cells: list[TextCell] = [
        TextCell(ri + 1, ci, text, is_header=ri in header_set)
        for ri, rtexts in enumerate(pg.row_texts)
        for ci, text in rtexts
    ]

    data_rows: list[int] = []
    data_block: list[int] = []
    summary_rows: list[SummaryRow] = []
    for bi, block in enumerate(blocks):
        for ri in block.data_rows:
            summary = _summary_kind_row(pg, ri)
            if summary is not None:
                kind, label = summary
                vrow = pg.vals[ri]
                drow = pg.decs[ri]
                num_cols = np.flatnonzero(np.isfinite(vrow))
                summary_rows.append(
                    SummaryRow(
                        row_number=ri + 1,
                        label=label,
                        kind=kind,
                        values={int(ci): float(vrow[ci]) for ci in num_cols},
                        decimals={int(ci): int(drow[ci]) for ci in num_cols},
                    )
                )
                continue
            data_rows.append(ri)
            data_block.append(bi)

    n_data = len(data_rows)
    data_rows_arr = np.asarray(data_rows, dtype=np.int64)
    row_numbers = data_rows_arr + 1
    block_ids = np.asarray(data_block, dtype=np.int64)
    multi = len(blocks) > 1
    columns: list[ColumnData] = []
    for bi, block in enumerate(blocks):
        headers, contexts, starts = _block_layout(pg, block)
        span_start = (
            block.header_rows[0]
            if block.header_rows
            else (block.data_rows[0] if block.data_rows else 0)
        )
        span = (span_start + 1, block.end_row + 1)
        if not multi:
            val_sub = pg.vals[data_rows_arr] if n_data and pg.width else np.empty((0, pg.width))
            dec_sub = pg.decs[data_rows_arr] if n_data and pg.width else np.empty((0, pg.width), dtype=np.int16)
            col_texts: dict[int, list[tuple[int, str]]] = {}
            for k, ri in enumerate(data_rows):
                rtexts = pg.row_texts[ri]
                if rtexts:
                    for ci, t in rtexts:
                        col_texts.setdefault(ci, []).append((k, t))
            has_num_col = np.isfinite(val_sub).any(axis=0) if n_data and pg.width else np.zeros(pg.width, dtype=bool)
            for ci in range(pg.width):
                header = headers.get(ci)
                ctexts = col_texts.get(ci)
                if not has_num_col[ci] and not ctexts and header is None:
                    continue
                numbers = val_sub[:, ci].copy() if n_data else np.empty(0, dtype=np.float64)
                decs = dec_sub[:, ci].astype(np.int64) if n_data else np.empty(0, dtype=np.int64)
                texts: list[str | None] = [None] * n_data
                if ctexts:
                    for k, t in ctexts:
                        texts[k] = t
                columns.append(
                    ColumnData(
                        file=file_label,
                        sheet=sheet_name,
                        index=ci,
                        header=header,
                        values=numbers,
                        texts=texts,
                        decimals=decs,
                        row_numbers=row_numbers,
                        context=contexts.get(ci),
                        block=bi,
                        block_span=None,
                        panel_start=ci in starts,
                    )
                )
        else:
            ks = np.flatnonzero(block_ids == bi)
            ris = data_rows_arr[ks]
            val_sub = pg.vals[ris] if len(ris) and pg.width else np.empty((0, pg.width))
            dec_sub = pg.decs[ris] if len(ris) and pg.width else np.empty((0, pg.width), dtype=np.int16)
            col_texts = {}
            for k_val, ri_val in zip(ks.tolist(), ris.tolist()):
                rtexts = pg.row_texts[ri_val]
                if rtexts:
                    for ci, t in rtexts:
                        col_texts.setdefault(ci, []).append((k_val, t))
            has_num_col = np.isfinite(val_sub).any(axis=0) if len(ris) and pg.width else np.zeros(pg.width, dtype=bool)
            for ci in range(pg.width):
                header = headers.get(ci)
                ctexts = col_texts.get(ci)
                if not has_num_col[ci] and not ctexts:
                    continue
                numbers = np.full(n_data, np.nan, dtype=np.float64)
                decs = np.full(n_data, -1, dtype=np.int64)
                if len(ks):
                    numbers[ks] = val_sub[:, ci]
                    decs[ks] = dec_sub[:, ci]
                texts = [None] * n_data
                if ctexts:
                    for k, t in ctexts:
                        texts[k] = t
                columns.append(
                    ColumnData(
                        file=file_label,
                        sheet=sheet_name,
                        index=ci,
                        header=header,
                        values=numbers,
                        texts=texts,
                        decimals=decs,
                        row_numbers=row_numbers,
                        context=contexts.get(ci),
                        block=bi,
                        block_span=span,
                        panel_start=ci in starts,
                    )
                )
    # A context shared by every column (a single sheet title) adds no information.
    if len({c.context for c in columns}) == 1:
        for c in columns:
            c.context = None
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


def read_file(
    path: Path,
    file_label: str | None = None,
    max_rows: int | None = MAX_SHEET_ROWS,
    warnings: list[str] | None = None,
) -> list[SheetData]:
    """Parse a single Source Data file into one :class:`SheetData` per sheet.

    Raises:
        ValueError: For unsupported extensions.
        Exception: Any reader error (callers should catch and report).
    """
    label = file_label or path.name
    ext = path.suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        grids: Iterable[tuple[str | None, Grid]] = _read_xlsx(path, max_rows, warnings, label)
    elif ext == ".xls":
        grids = _read_xls(path, max_rows, warnings, label)
    elif ext in (".csv", ".tsv"):
        grids = _read_csv(path, max_rows, warnings, label)
    elif ext == ".pzfx":
        grids = _read_pzfx(path, max_rows, warnings, label)
    elif ext == ".ods":
        grids = _read_ods(path, max_rows, warnings, label)
    else:
        raise ValueError(f"unsupported file type: {path.suffix}")
    return [build_sheet(label, path, name, grid) for name, grid in grids]


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _read_pzfx(
    path: Path,
    max_rows: int | None = MAX_SHEET_ROWS,
    warnings: list[str] | None = None,
    file_label: str | None = None,
) -> list[tuple[str, Grid]]:
    """Parse a GraphPad Prism ``.pzfx`` XML project file into one grid per data table."""
    tree = ET.parse(path)
    root = tree.getroot()
    tables_out: list[tuple[str, Grid]] = []
    seen_names: dict[str, int] = {}

    for elem in root.iter():
        if _local_tag(elem.tag) != "Table":
            continue
        title = ""
        headers: list[str] = []
        col_data: list[list[Any]] = []

        for child in elem:
            ctag = _local_tag(child.tag)
            if ctag == "Title":
                title = "".join(child.itertext()).strip()
            elif ctag == "RowTitlesColumn":
                vals: list[Any] = []
                for sub in child:
                    if _local_tag(sub.tag) == "Subcolumn":
                        for d in sub:
                            if _local_tag(d.tag) == "d":
                                txt = "".join(d.itertext()).strip()
                                vals.append(txt if txt else None)
                if any(v is not None for v in vals):
                    headers.append("Row Title")
                    col_data.append(vals)
            elif ctag in ("XColumn", "XAdvancedColumn", "YColumn"):
                col_title = ""
                subcols: list[list[Any]] = []
                for sub in child:
                    stag = _local_tag(sub.tag)
                    if stag == "Title":
                        col_title = "".join(sub.itertext()).strip()
                    elif stag == "Subcolumn":
                        vals = []
                        for d in sub:
                            if _local_tag(d.tag) != "d":
                                continue
                            if d.attrib.get("Excluded") == "1":
                                vals.append(None)
                                continue
                            txt = "".join(d.itertext()).strip()
                            vals.append(txt if txt else None)
                        subcols.append(vals)
                if not subcols:
                    continue
                base_name = col_title or ("X" if ctag.startswith("X") else "Y")
                for si, vals in enumerate(subcols):
                    if not any(v is not None for v in vals):
                        continue
                    hdr = base_name if len(subcols) == 1 else f"{base_name} (rep {si + 1})"
                    headers.append(hdr)
                    col_data.append(vals)

        if not col_data:
            continue
        n_rows = max(len(c) for c in col_data)
        if max_rows is not None and n_rows > max_rows:
            n_rows = max_rows
            if warnings is not None:
                warnings.append(
                    f"{file_label or path.name} -> {title or elem.attrib.get('ID', 'Table')}: "
                    f"capped at {max_rows:,} rows."
                )
        grid: Grid = [headers]
        for r in range(n_rows):
            row = [c[r] if r < len(c) else None for c in col_data]
            grid.append(_trim_row(row))

        name = title or elem.attrib.get("ID") or f"Table {len(tables_out) + 1}"
        if name in seen_names:
            seen_names[name] += 1
            name = f"{name} ({seen_names[name]})"
        else:
            seen_names[name] = 1
        tables_out.append((name, grid))

    return tables_out


def _read_ods(
    path: Path,
    max_rows: int | None = MAX_SHEET_ROWS,
    warnings: list[str] | None = None,
    file_label: str | None = None,
) -> list[tuple[str, Grid]]:
    """Parse an OpenDocument Spreadsheet (``.ods``) via stdlib zipfile + XML."""
    _TABLE_NS = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
    _OFFICE_NS = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
    _TEXT_NS = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"

    with zipfile.ZipFile(path) as zf:
        if "content.xml" not in zf.namelist():
            raise ValueError("missing content.xml in .ods archive")
        xml_bytes = zf.read("content.xml")

    root = ET.fromstring(xml_bytes)
    out: list[tuple[str, Grid]] = []
    for table in root.iter(f"{_TABLE_NS}table"):
        sheet_name = table.attrib.get(f"{_TABLE_NS}name") or f"Sheet{len(out) + 1}"
        grid: Grid = []
        capped = False
        empty_streak = 0

        for row_el in table.findall(f"{_TABLE_NS}table-row"):
            row_rep = int(row_el.attrib.get(f"{_TABLE_NS}number-rows-repeated", "1"))
            row_vals: list[Any] = []
            for cell_el in row_el:
                ctag = _local_tag(cell_el.tag)
                if ctag not in ("table-cell", "covered-table-cell"):
                    continue
                col_rep = int(cell_el.attrib.get(f"{_TABLE_NS}number-columns-repeated", "1"))
                vtype = cell_el.attrib.get(f"{_OFFICE_NS}value-type", "")
                p_texts = ["".join(p.itertext()).strip() for p in cell_el.findall(f"{_TEXT_NS}p")]
                disp = "\n".join(t for t in p_texts if t)
                val: Any = None
                if vtype in ("float", "percentage", "currency"):
                    raw_num = cell_el.attrib.get(f"{_OFFICE_NS}value")
                    if disp and _parse_float_simple(disp) is not None:
                        val = disp
                    elif raw_num is not None:
                        try:
                            val = float(raw_num)
                        except ValueError:
                            val = disp or raw_num
                elif vtype == "boolean":
                    val = cell_el.attrib.get(f"{_OFFICE_NS}boolean-value") or disp or None
                elif disp:
                    val = disp

                if val is None and col_rep > 256:
                    continue
                row_vals.extend([val] * min(col_rep, 4096))

            trimmed = _trim_row(row_vals)
            if not trimmed:
                empty_streak += row_rep
                if empty_streak > _MAX_EMPTY_TAIL_ROWS:
                    break
                continue

            if empty_streak > 0 and grid:
                pad_n = min(empty_streak, 50)
                for _ in range(pad_n):
                    if max_rows is not None and len(grid) >= max_rows:
                        capped = True
                        break
                    grid.append([])
            empty_streak = 0

            eff_rep = min(row_rep, (max_rows - len(grid)) if max_rows is not None else row_rep)
            if max_rows is not None and row_rep > eff_rep:
                capped = True
            for _ in range(max(0, eff_rep)):
                grid.append(list(trimmed))
            if capped:
                break

        if capped and warnings is not None:
            warnings.append(
                f"{file_label or path.name} -> {sheet_name}: capped at {max_rows:,} rows."
            )
        if grid:
            out.append((sheet_name, grid))
    return out


def _parse_float_simple(text: str) -> float | None:
    try:
        v = float(text.replace(",", ""))
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def _load_zip(
    zip_path: Path,
    zip_label: str,
    max_rows: int | None,
    result: LoadResult,
) -> None:
    """Safely extract supported Source Data files from a ``.zip`` archive and parse them."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="sourcelint_zip_"))
    result._temp_dirs.append(tmp_dir)
    total_bytes = 0
    extracted_count = 0

    with zipfile.ZipFile(zip_path) as zf:
        for info in sorted(zf.infolist(), key=lambda i: i.filename.lower()):
            if info.is_dir():
                continue
            parts = Path(info.filename).parts
            if not parts or any(p in ("..", "") or p.startswith("__MACOSX") or p.startswith(".") for p in parts):
                continue
            name = parts[-1]
            if name.startswith("._") or name.startswith("~$"):
                continue
            ext = Path(name).suffix.lower()
            if ext not in _INNER_EXTENSIONS:
                continue
            if extracted_count >= _MAX_ZIP_FILES:
                result.warnings.append(
                    f"{zip_label}: archive has > {_MAX_ZIP_FILES} supported files; remaining entries skipped."
                )
                break
            if total_bytes + info.file_size > _MAX_ZIP_BYTES:
                result.warnings.append(
                    f"{zip_label}: skipped '{info.filename}' (exceeds 200 MB uncompressed safety cap)."
                )
                continue
            dest = tmp_dir / f"{extracted_count:04d}_{name}"
            with zf.open(info) as src, dest.open("wb") as dst:
                data = src.read(_MAX_ZIP_BYTES - total_bytes + 1)
                if len(data) > _MAX_ZIP_BYTES - total_bytes:
                    result.warnings.append(
                        f"{zip_label}: skipped '{info.filename}' (exceeds 200 MB uncompressed safety cap)."
                    )
                    continue
                dst.write(data)
                total_bytes += len(data)
            extracted_count += 1
            inner_label = f"{zip_label}/{info.filename}"
            try:
                sheets = read_file(dest, inner_label, max_rows=max_rows, warnings=result.warnings)
            except Exception as exc:  # noqa: BLE001
                result.warnings.append(f"{inner_label}: could not be read ({type(exc).__name__}: {exc})")
                continue
            result.files.append(inner_label)
            result.sheets.extend(sheets)


def load_sources(path: str | Path, max_rows: int | None = MAX_SHEET_ROWS) -> LoadResult:
    """Load one file or every supported file under a directory.

    Unreadable files are recorded in ``LoadResult.warnings`` instead of
    aborting the scan.
    """
    p = Path(path)
    root = p if p.is_dir() else p.parent
    result = LoadResult(root=root)
    for f in discover_files(p):
        label = f.relative_to(root).as_posix() if p.is_dir() else f.name
        if f.suffix.lower() == ".zip":
            try:
                _load_zip(f, label, max_rows=max_rows, result=result)
            except Exception as exc:  # noqa: BLE001
                result.warnings.append(f"{label}: could not open archive ({type(exc).__name__}: {exc})")
            continue
        try:
            sheets = read_file(f, label, max_rows=max_rows, warnings=result.warnings)
        except Exception as exc:  # noqa: BLE001 - never crash on a bad file
            result.warnings.append(f"{label}: could not be read ({type(exc).__name__}: {exc})")
            continue
        result.files.append(label)
        result.sheets.extend(sheets)
    return result
