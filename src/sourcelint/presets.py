"""Journal-specific Source Data pre-submission checklist presets (v0.5).

Supported presets:
* ``nature``  — *Nature* Portfolio (*Nature*, *Nature Communications*, etc.)
* ``science`` — *Science* Family (*Science*, *Science Advances*, etc.)
* ``cell``    — *Cell Press* (*Cell*, *Neuron*, *STAR Methods* / Data S1)
* ``elife``   — *eLife* (Figure-linked Source Data files)

Presets are opt-in (``--preset <name>``) so default scans keep their exact
baseline behavior. When enabled, a preset:

1. Runs journal-specific structural readiness checks (``SL-PRESET-001`` for
   generic tab names / missing column headers, ``SL-PRESET-002`` for
   summary-only Mean+SD/SEM tables lacking individual data points).
2. Elevates hidden numeric Excel data (``SL-EXCEL-002`` ``WARN`` -> ``HIGH``)
   per journal Source Data desk-check policies.
3. Builds a structured PASS / REVIEW / FAIL submission checklist rendered into
   Markdown, HTML, JSON, PDF, and browser scanner reports.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .io_utils import SheetData
from .models import Finding, Location, Severity
from .rules import get_rule


@dataclass(frozen=True)
class JournalPreset:
    """Configuration and policy metadata for a journal Source Data preset."""

    key: str
    name: str
    short_name: str
    policy_summary: str
    strict_hidden: bool = True
    warn_unlabeled_headers: bool = False
    require_figure_tab_names: bool = True
    require_individual_points: bool = True
    checklist_note: str = ""


PRESETS: dict[str, JournalPreset] = {
    "nature": JournalPreset(
        key="nature",
        name="Nature Portfolio",
        short_name="Nature",
        policy_summary=(
            "Nature Portfolio Source Data policy: figure-linked Excel/CSV tabs "
            "(e.g. Fig. 1a, Extended Data Fig. 2), individual data points for "
            "graphs, no hidden tabs/rows/columns, and exact formula/summary consistency."
        ),
        strict_hidden=True,
        warn_unlabeled_headers=False,
        require_figure_tab_names=True,
        require_individual_points=True,
        checklist_note="Aligned with Nature Portfolio Source Data preparation guidelines.",
    ),
    "science": JournalPreset(
        key="science",
        name="Science Family",
        short_name="Science",
        policy_summary=(
            "Science Family Data & Materials Availability: machine-readable raw "
            "data underlying all figures and tables with unambiguous column headers "
            "and units, individual observations, and no hidden or broken Excel cells."
        ),
        strict_hidden=True,
        warn_unlabeled_headers=True,
        require_figure_tab_names=True,
        require_individual_points=True,
        checklist_note="Aligned with Science / Science Advances raw Source Data guidelines.",
    ),
    "cell": JournalPreset(
        key="cell",
        name="Cell Press (STAR Methods / Data S1)",
        short_name="Cell Press",
        policy_summary=(
            "Cell Press STAR Methods & Data S1 guidelines: individual replicate "
            "values with exact N and summary consistency, clean figure-labeled tabs, "
            "and no hidden scratch data or placeholder entries."
        ),
        strict_hidden=True,
        warn_unlabeled_headers=False,
        require_figure_tab_names=True,
        require_individual_points=True,
        checklist_note="Aligned with Cell Press STAR Methods / Data S1 guidelines.",
    ),
    "elife": JournalPreset(
        key="elife",
        name="eLife",
        short_name="eLife",
        policy_summary=(
            "eLife Figure Source Data guidelines: figure-linked source data files "
            "and tabs with clear headers, raw individual observations for plotted "
            "summaries, and zero hidden numeric tabs/rows or formula errors."
        ),
        strict_hidden=True,
        warn_unlabeled_headers=True,
        require_figure_tab_names=True,
        require_individual_points=True,
        checklist_note="Aligned with eLife figure-linked Source Data guidelines.",
    ),
}

PRESET_CHOICES: tuple[str, ...] = tuple(PRESETS.keys())


def get_preset(name: str) -> JournalPreset:
    """Look up a journal preset (case-insensitive)."""
    key = name.strip().lower()
    if key not in PRESETS:
        valid = ", ".join(PRESET_CHOICES)
        raise ValueError(f"unknown journal preset {name!r} (choose from: {valid})")
    return PRESETS[key]


_GENERIC_SHEET_RE = re.compile(
    r"^\s*(sheet|表|工作表|feuil|tabelle|hoja|foglio|arkusz|лист)\s*\d+\s*$",
    re.IGNORECASE,
)
_MEAN_COL_RE = re.compile(r"^\s*(mean|average|avg)\b", re.IGNORECASE)
_ERR_COL_RE = re.compile(
    r"(?:^|\b)(sd|std|stdev|std\.?\s*dev\.?|sem|s\.e\.m\.?|std\.?\s*err(?:or)?|"
    r"standard\s+(?:deviation|error))(?:\b|$)",
    re.IGNORECASE,
)
_SUMMARY_ONLY_HEADER_RE = re.compile(
    r"^\s*(mean|average|avg|sd|std|stdev|std\.?\s*dev\.?|sem|s\.e\.m\.?|"
    r"std\.?\s*err(?:or)?|standard\s+(?:deviation|error)|se|median|iqr|"
    r"min|minimum|max|maximum|n|count|sample\s*size|total|sum|ci|95%?\s*ci|"
    r"lower|upper|p[\s_-]*val(?:ue)?|q\s*val(?:ue)?|fdr|padj|adj\.?\s*p|"
    r"fold\s*change|log2?fc|group|id|index|time|dose|conc(?:entration)?|"
    r"bin|day|hour|week|month|year)\b",
    re.IGNORECASE,
)


def check_preset_readiness(sheets: list[SheetData], preset_name: str) -> list[Finding]:
    """Run journal-specific readiness checks (``SL-PRESET-001``, ``SL-PRESET-002``)."""
    preset = get_preset(preset_name)
    rule_naming = get_rule("SL-PRESET-001")
    rule_summary = get_rule("SL-PRESET-002")
    findings: list[Finding] = []

    sheets_per_file: dict[str, int] = {}
    for sh in sheets:
        sheets_per_file[sh.file] = sheets_per_file.get(sh.file, 0) + 1

    for sh in sheets:
        num_cols = [c for c in sh.columns if c.n_numeric >= 2]
        if not num_cols:
            continue

        # SL-PRESET-001a: Generic default Excel tab name (e.g. Sheet1, Sheet2)
        if (
            preset.require_figure_tab_names
            and sh.sheet
            and _GENERIC_SHEET_RE.match(sh.sheet)
        ):
            multi = sheets_per_file.get(sh.file, 1) > 1
            findings.append(
                Finding(
                    rule_naming.rule_id,
                    f"Generic worksheet name for {preset.short_name} submission",
                    Severity.WARN if multi else Severity.INFO,
                    0.85 if multi else 0.5,
                    Location(sh.file, sh.sheet),
                    f"Worksheet '{sh.sheet}' uses a default spreadsheet name rather than a "
                    f"figure/panel label expected by {preset.name} Source Data guidelines.",
                    "Rename worksheet tabs to match manuscript figures (e.g., 'Fig. 1a', "
                    "'Extended Data Fig. 2') before submission.",
                    details={
                        "kind": "PRESET-GENERIC-SHEET",
                        "preset": preset.key,
                        "sheet": sh.sheet,
                    },
                )
            )

        # SL-PRESET-001b: Multiple unlabeled numeric columns
        unlabeled = [c for c in num_cols if not (c.header and c.header.strip())]
        if len(num_cols) >= 3 and len(unlabeled) >= 2 and len(unlabeled) / len(num_cols) >= 0.4:
            sev = Severity.WARN if preset.warn_unlabeled_headers else Severity.INFO
            letters = ", ".join(c.letter for c in unlabeled[:8])
            findings.append(
                Finding(
                    rule_naming.rule_id,
                    f"Unlabeled numeric columns ({preset.short_name} readiness)",
                    sev,
                    0.75 if sev is Severity.WARN else 0.45,
                    Location(sh.file, sh.sheet, letters),
                    f"{len(unlabeled)} of {len(num_cols)} numeric columns ({letters}"
                    + ("..." if len(unlabeled) > 8 else "")
                    + f") lack column headers, reducing machine-readability under {preset.name} "
                    f"Source Data guidelines.",
                    "Add descriptive column headers (including measurement units and group labels) "
                    "to all numeric data columns.",
                    details={
                        "kind": "PRESET-UNLABELED-COLS",
                        "preset": preset.key,
                        "unlabeled_count": len(unlabeled),
                        "total_numeric_cols": len(num_cols),
                    },
                )
            )

        # SL-PRESET-002: Summary-only table (Mean + SD/SEM) without raw replicate columns
        if preset.require_individual_points:
            has_mean = any(c.header and _MEAN_COL_RE.match(c.header) for c in num_cols)
            has_err = any(c.header and _ERR_COL_RE.search(c.header) for c in num_cols)
            if has_mean and has_err:
                non_summary = [
                    c for c in num_cols
                    if not (c.header and _SUMMARY_ONLY_HEADER_RE.match(c.header))
                ]
                if not non_summary:
                    findings.append(
                        Finding(
                            rule_summary.rule_id,
                            f"Summary-only table without individual data points ({preset.short_name})",
                            Severity.WARN,
                            0.8,
                            Location(sh.file, sh.sheet),
                            f"Worksheet contains summary columns (Mean + SD/SEM) without apparent "
                            f"individual replicate columns. {preset.name} Source Data guidelines "
                            f"generally require underlying individual data points alongside or "
                            f"instead of summary-only bar/error tables.",
                            "Include raw individual replicate measurements (not only Mean +/- SD/SEM) "
                            "or document why only summary statistics are applicable.",
                            details={
                                "kind": "PRESET-SUMMARY-ONLY",
                                "preset": preset.key,
                                "n_numeric_cols": len(num_cols),
                            },
                        )
                    )

    return findings


def apply_preset_adjustments(findings: list[Finding], preset_name: str) -> list[Finding]:
    """Adjust finding severities to match a journal preset's strictness policy."""
    preset = get_preset(preset_name)
    if not preset.strict_hidden:
        return findings
    adjusted: list[Finding] = []
    for f in findings:
        if f.rule_id == "SL-EXCEL-002" and f.severity is Severity.WARN:
            adjusted.append(
                Finding(
                    rule_id=f.rule_id,
                    title=f.title,
                    severity=Severity.HIGH,
                    confidence=f.confidence,
                    location=f.location,
                    message=f"{f.message} [Elevated to HIGH by {preset.name} preset]",
                    recommendation=f.recommendation,
                    related=list(f.related),
                    details={**f.details, "elevated_by_preset": preset.key},
                    evidence=dict(f.evidence),
                )
            )
        else:
            adjusted.append(f)
    return adjusted


@dataclass(frozen=True)
class ChecklistItem:
    """Single item in a journal pre-submission QA checklist."""

    code: str
    requirement: str
    status: str  # "PASS", "REVIEW", or "FAIL"
    detail: str
    rule_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "requirement": self.requirement,
            "status": self.status,
            "detail": self.detail,
            "rule_ids": list(self.rule_ids),
        }


def build_preset_checklist(
    preset_name: str, findings: list[Finding]
) -> tuple[JournalPreset, list[ChecklistItem]]:
    """Summarize scan findings into a journal-specific PASS/REVIEW/FAIL checklist."""
    preset = get_preset(preset_name)

    def _eval(code: str, req: str, rule_ids: tuple[str, ...]) -> ChecklistItem:
        hits = [f for f in findings if f.rule_id in rule_ids]
        n_high = sum(f.severity is Severity.HIGH for f in hits)
        n_warn = sum(f.severity is Severity.WARN for f in hits)
        n_info = sum(f.severity is Severity.INFO for f in hits)
        if n_high > 0:
            status = "FAIL"
            detail = f"{n_high} HIGH" + (f", {n_warn} WARN" if n_warn else "") + " — resolve before submission"
        elif n_warn > 0:
            status = "REVIEW"
            detail = f"{n_warn} WARN" + (f", {n_info} INFO" if n_info else "") + " — human review recommended"
        elif n_info > 0:
            status = "PASS"
            detail = f"0 HIGH/WARN ({n_info} informational note(s))"
        else:
            status = "PASS"
            detail = "No anomalies flagged"
        return ChecklistItem(code, req, status, detail, rule_ids)

    items = [
        _eval(
            "CHK-1",
            "No leftover seeded PRNG sequences or synthetic noise",
            ("SL-PRNG-001", "SL-PRNG-003"),
        ),
        _eval(
            "CHK-2",
            "No unintended cross-panel data duplication or copy-shift",
            ("SL-DUP-001", "SL-DUP-002"),
        ),
        _eval(
            "CHK-3",
            "Summary statistics match raw data & pass GRIM/GRIMMER/SPRITE/p-value checks",
            ("SL-STAT-001", "SL-STAT-002", "SL-STAT-003", "SL-STAT-005", "SL-STAT-006", "SL-STAT-007"),
        ),
        _eval(
            "CHK-4",
            "Formula integrity & no hidden numeric tabs, rows, or columns",
            ("SL-EXCEL-001", "SL-EXCEL-002"),
        ),
        _eval(
            "CHK-5",
            "No draft placeholders, sentinel values, or Excel formula errors",
            ("SL-PRNG-002",),
        ),
        _eval(
            "CHK-6",
            f"{preset.short_name} tab naming, column headers & individual data points",
            ("SL-PRESET-001", "SL-PRESET-002"),
        ),
    ]
    return preset, items
