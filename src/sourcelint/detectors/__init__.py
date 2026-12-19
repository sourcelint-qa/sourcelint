"""Detector modules. Each exposes pure functions returning lists of Findings."""

from .duplication import detect_duplication
from .excel import inspect_excel_workbook
from .prng import DEFAULT_SEEDS, detect_placeholders, detect_prng_sequences, detect_trivial_patterns
from .stats import (
    check_grim_table,
    check_repeated_summary_values,
    check_summary_rows,
    check_terminal_digits,
    grim_consistent,
)

__all__ = [
    "DEFAULT_SEEDS",
    "check_grim_table",
    "check_repeated_summary_values",
    "check_summary_rows",
    "check_terminal_digits",
    "detect_duplication",
    "detect_placeholders",
    "detect_prng_sequences",
    "detect_trivial_patterns",
    "grim_consistent",
    "inspect_excel_workbook",
]
