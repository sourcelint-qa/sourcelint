"""Centralized registry of standardized SourceLint Rule IDs.

Every detector emits one of the ``SL-*`` Rule IDs defined in :data:`RULES`.
This keeps reports, CLI filters, JSON exports, and documentation consistent.
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import Severity


@dataclass(frozen=True)
class RuleSpec:
    """Metadata for a single SourceLint QA rule."""

    rule_id: str
    title: str
    default_severity: Severity
    rationale: str
    recommended_action: str


RULES: dict[str, RuleSpec] = {
    "SL-PRNG-001": RuleSpec(
        rule_id="SL-PRNG-001",
        title="Seeded PRNG sequence",
        default_severity=Severity.HIGH,
        rationale=(
            "Consecutive numeric values reproduce a common pseudorandom number "
            "generator stream (exact or linear transform a*x + b), often left over "
            "from plotting templates or simulation notebooks."
        ),
        recommended_action=(
            "Verify against raw instrument files and lab notebooks; replace any "
            "accidental template/simulated values with final experimental data."
        ),
    ),
    "SL-PRNG-002": RuleSpec(
        rule_id="SL-PRNG-002",
        title="Placeholder, error code, or trivial synthetic pattern",
        default_severity=Severity.WARN,
        rationale=(
            "Placeholder tokens (TODO/TBD/dummy), spreadsheet formula errors "
            "(#DIV/0!, #REF!), constant columns, exact arithmetic progressions, "
            "repeating short blocks, or -999 sentinels often indicate draft data."
        ),
        recommended_action=(
            "Replace placeholders or sentinel codes with final values, fix broken "
            "formulas, and confirm patterned columns are design variables (e.g., time/dose)."
        ),
    ),
    "SL-DUP-001": RuleSpec(
        rule_id="SL-DUP-001",
        title="Exact or near-identical duplicated data",
        default_severity=Severity.HIGH,
        rationale=(
            "Identical or re-rounded numeric columns, blocks, or whole sheets "
            "across panels/files frequently result from copy-paste errors."
        ),
        recommended_action=(
            "Check whether a series was unintentionally reused across panels and "
            "confirm each panel links to its own raw experimental data."
        ),
    ),
    "SL-DUP-002": RuleSpec(
        rule_id="SL-DUP-002",
        title="Shift/scale duplicated data (copy-shift)",
        default_severity=Severity.HIGH,
        rationale=(
            "Two distinct columns or subsequences are related by a constant offset "
            "(y = x + b) or exact linear transform (y = a*x + b, |r| >= 0.9999), "
            "a common signature of copy-shifted or rescaled series."
        ),
        recommended_action=(
            "Confirm whether one series is an intentional unit conversion or baseline "
            "correction of the other; if they are independent groups, inspect raw data."
        ),
    ),
    "SL-STAT-001": RuleSpec(
        rule_id="SL-STAT-001",
        title="GRIM-inconsistent mean",
        default_severity=Severity.WARN,
        rationale=(
            "A reported mean is mathematically incompatible with any integer sum "
            "divided by the reported sample size N."
        ),
        recommended_action=(
            "If the underlying measurements are integers (counts, Likert scores), "
            "re-derive the mean and verify N and rounding; ignore for continuous data."
        ),
    ),
    "SL-STAT-002": RuleSpec(
        rule_id="SL-STAT-002",
        title="Summary row mismatch",
        default_severity=Severity.HIGH,
        rationale=(
            "A summary row (Mean, SD, SEM, Median, N, Sum, Min, Max) disagrees "
            "with the raw numeric values immediately above it."
        ),
        recommended_action=(
            "Inspect formula ranges, check for stale pasted summary numbers after "
            "raw data edits, and document any excluded outliers."
        ),
    ),
    "SL-STAT-003": RuleSpec(
        rule_id="SL-STAT-003",
        title="Repeated summary or error values",
        default_severity=Severity.WARN,
        rationale=(
            "Identical multi-decimal SD/SEM values or repeated (Mean, SD/SEM) tuples "
            "across independent groups can indicate copy-pasted error bars or summaries."
        ),
        recommended_action=(
            "Recompute SD/SEM for each group from its raw replicates and confirm "
            "error values were not accidentally copied across columns or panels."
        ),
    ),
    "SL-STAT-004": RuleSpec(
        rule_id="SL-STAT-004",
        title="Terminal-digit distribution note",
        default_severity=Severity.INFO,
        rationale=(
            "Terminal digits in a large sample (N >= 50) show an unusually uniform "
            "or strongly non-uniform chi-square distribution."
        ),
        recommended_action=(
            "Informational only: instrument resolution, rounding, or unit conversion "
            "often explains this; review only alongside other flags."
        ),
    ),
    "SL-EXCEL-001": RuleSpec(
        rule_id="SL-EXCEL-001",
        title="Mixed formula and hardcoded numeric values",
        default_severity=Severity.HIGH,
        rationale=(
            "A column or row in an Excel workbook predominantly uses formulas, "
            "but one or more cells contain hardcoded numeric values."
        ),
        recommended_action=(
            "Inspect the hardcoded cell(s) in Excel to confirm whether the formula "
            "was unintentionally overwritten or manually overridden."
        ),
    ),
    "SL-EXCEL-002": RuleSpec(
        rule_id="SL-EXCEL-002",
        title="Hidden sheet, row, or column with numeric data",
        default_severity=Severity.WARN,
        rationale=(
            "Hidden worksheets, rows, or columns containing numeric data may be "
            "leftover drafts, uncleaned exclusions, or private scratch calculations."
        ),
        recommended_action=(
            "Unhide and review the hidden data before submission; remove scratch "
            "sheets or document excluded rows/columns explicitly."
        ),
    ),
}


def get_rule(rule_id: str) -> RuleSpec:
    """Look up a rule specification by its standardized ``SL-*`` ID."""
    return RULES[rule_id]
