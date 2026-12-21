"""Agent-facing helpers: JSON-friendly wrappers around the SourceLint scanner.

These functions have no dependency on any agent framework. They back the MCP
server in :mod:`sourcelint.mcp_server` and can also be called directly by
other tool-calling integrations. All processing stays local.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import __version__
from .detectors.prng import expand_date_seeds
from .models import Severity
from .presets import PRESET_CHOICES, build_preset_checklist
from .report import DISCLAIMER, write_report
from .rules import RULES
from .scanner import ScanConfig, scan

REVIEW_CONTACT = "review@sourcelint.com"

PRESENTATION_GUIDANCE = (
    "Present findings as anomalies that need checking against raw data, never as evidence "
    "of fabrication or misconduct. Lead with HIGH findings, cite each location "
    "(file -> sheet -> column -> rows), and mention benign explanations stated in the "
    "message (shared controls, re-plotted reference series, unit conversions). Do not "
    "repeat raw values from unpublished data unless the user asks. If the user wants a "
    f"human expert second opinion, they can email {REVIEW_CONTACT} with a redacted report."
)

_SEV_ORDER = {Severity.HIGH: 0, Severity.WARN: 1, Severity.INFO: 2}


def _error(message: str) -> dict[str, Any]:
    return {"ok": False, "error": message}


def _build_config(
    preset: str | None,
    scale_min: int | None,
    scale_max: int | None,
    date_seeds: str | None,
) -> ScanConfig:
    if preset:
        preset = preset.strip().lower()
        if preset not in PRESET_CHOICES:
            raise ValueError(f"unknown preset {preset!r}; choose from {', '.join(PRESET_CHOICES)}")
    if (scale_min is None) != (scale_max is None):
        raise ValueError("scale_min and scale_max must be given together")
    if scale_min is not None and scale_max is not None and scale_min >= scale_max:
        raise ValueError("scale_min must be less than scale_max")
    return ScanConfig(
        preset=preset or None,
        scale_min=scale_min,
        scale_max=scale_max,
        date_seeds=expand_date_seeds(date_seeds) if date_seeds else (),
    )


def scan_source_data(
    path: str,
    preset: str | None = None,
    scale_min: int | None = None,
    scale_max: int | None = None,
    date_seeds: str | None = None,
    show_values: bool = False,
    max_findings: int = 50,
) -> dict[str, Any]:
    """Scan a local Source Data file or folder and return a JSON-friendly summary.

    Args:
        path: Local ``.xlsx``/``.xlsm``/``.xls``/``.csv``/``.tsv`` file or a folder.
        preset: Optional journal checklist (``nature``, ``science``, ``cell``, ``elife``).
        scale_min: Integer scale lower bound for SPRITE checks (e.g. 1 for Likert 1-5).
        scale_max: Integer scale upper bound for SPRITE checks (e.g. 5 for Likert 1-5).
        date_seeds: Optional YYYYMMDD seed range for PRNG checks, e.g. ``"2024-2026"``.
        show_values: Include raw cell values in findings (off by default).
        max_findings: Maximum number of findings returned (most severe first).
    """
    p = Path(path).expanduser()
    if not p.exists():
        return _error(f"path not found: {path}")
    try:
        cfg = _build_config(preset, scale_min, scale_max, date_seeds)
    except ValueError as exc:
        return _error(str(exc))

    result = scan(p, cfg)
    counts = {s.value: 0 for s in (Severity.HIGH, Severity.WARN, Severity.INFO)}
    by_rule: dict[str, dict[str, int]] = {}
    for f in result.findings:
        counts[f.severity.value] += 1
        r = by_rule.setdefault(f.rule_id, {"high": 0, "warn": 0, "info": 0})
        r[f.severity.value] += 1

    limit = max(0, int(max_findings))
    ordered = sorted(result.findings, key=lambda f: (_SEV_ORDER.get(f.severity, 3), f.sort_key()))
    findings_out = []
    for f in ordered[:limit]:
        item = f.to_dict(include_evidence=show_values)
        item["location_text"] = f.location.describe()
        item["related_texts"] = [r.describe() for r in f.related]
        findings_out.append(item)

    out: dict[str, Any] = {
        "ok": True,
        "tool": "sourcelint",
        "version": __version__,
        "disclaimer": DISCLAIMER,
        "target": str(p),
        "files": result.files,
        "n_sheets": result.n_sheets,
        "n_numeric_columns": result.n_numeric_columns,
        "duration_s": round(result.duration_s, 2),
        "summary": counts,
        "rule_summary": by_rule,
        "findings": findings_out,
        "findings_truncated": len(result.findings) > limit,
        "warnings": result.warnings,
        "presentation_guidance": PRESENTATION_GUIDANCE,
        "human_review_contact": REVIEW_CONTACT,
    }
    if cfg.preset:
        preset_obj, checklist = build_preset_checklist(cfg.preset, result.findings)
        out["preset"] = {
            "key": preset_obj.key,
            "name": preset_obj.name,
            "checklist": [c.to_dict() for c in checklist],
        }
    return out


def list_rules() -> dict[str, Any]:
    """List every SourceLint rule with its title, default severity and rationale."""
    return {
        "ok": True,
        "rules": [
            {
                "rule_id": spec.rule_id,
                "title": spec.title,
                "default_severity": spec.default_severity.value,
                "rationale": spec.rationale,
            }
            for spec in RULES.values()
        ],
    }


def explain_rule(rule_id: str) -> dict[str, Any]:
    """Explain one rule (e.g. ``SL-DUP-001``): what triggers it and what to check."""
    key = rule_id.strip().upper()
    spec = RULES.get(key)
    if spec is None:
        return _error(f"unknown rule {rule_id!r}; call list_rules() for valid IDs")
    return {
        "ok": True,
        "rule_id": spec.rule_id,
        "title": spec.title,
        "default_severity": spec.default_severity.value,
        "rationale": spec.rationale,
        "recommended_action": spec.recommended_action,
        "docs": "https://github.com/sourcelint-qa/sourcelint/blob/main/docs/rules.md",
    }


def write_report_file(
    path: str,
    output_path: str,
    format: str | None = None,  # noqa: A002 - user-facing parameter name
    preset: str | None = None,
    show_values: bool = False,
) -> dict[str, Any]:
    """Scan ``path`` and write a full report file (md, html, json or pdf).

    Args:
        path: Local Source Data file or folder to scan.
        output_path: Where to write the report; format inferred from the suffix.
        format: Optional explicit format: ``md``, ``html``, ``json`` or ``pdf``.
        preset: Optional journal checklist (``nature``, ``science``, ``cell``, ``elife``).
        show_values: Include raw cell values in the report (off by default).
    """
    p = Path(path).expanduser()
    if not p.exists():
        return _error(f"path not found: {path}")
    fmt = format.lower().lstrip(".") if format else None
    if fmt is not None and fmt not in ("md", "markdown", "html", "htm", "json", "pdf"):
        return _error("format must be one of: md, html, json, pdf")
    if fmt == "markdown":
        fmt = "md"
    try:
        cfg = _build_config(preset, None, None, None)
    except ValueError as exc:
        return _error(str(exc))
    result = scan(p, cfg)
    written = write_report(result, Path(output_path).expanduser(), fmt, show_values)
    counts = {s.value: sum(f.severity is s for f in result.findings)
              for s in (Severity.HIGH, Severity.WARN, Severity.INFO)}
    return {"ok": True, "report_path": str(written.resolve()), "summary": counts}
