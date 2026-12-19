"""Core data models shared across SourceLint modules.

Every detector returns a list of :class:`Finding` objects. A finding always
carries a :class:`Location` (file -> sheet -> column -> row range) so that a
human reviewer can trace it back to the exact cells in the Source Data.

Raw cell values are *never* stored in ``Finding.details`` (which is printed in
reports). Anything that could reveal unpublished data goes into
``Finding.evidence`` and is only rendered when the user explicitly opts in
with ``--show-values``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Severity(str, Enum):
    """Standardized severity levels: ``HIGH``, ``WARN``, and ``INFO``.

    ``MEDIUM`` and ``LOW`` are retained as aliases for ``WARN`` for
    backward compatibility.
    """

    HIGH = "high"
    WARN = "warn"
    INFO = "info"
    MEDIUM = "warn"
    LOW = "warn"

    @property
    def rank(self) -> int:
        """Numeric rank (higher = more urgent), useful for sorting/thresholds."""
        return {"high": 2, "warn": 1, "info": 0}[self.value]

    @property
    def label(self) -> str:
        """Upper-case label for display."""
        return self.value.upper()


@dataclass(frozen=True)
class Location:
    """A traceable position inside the scanned Source Data.

    Attributes:
        file: File path relative to the scan root (POSIX style).
        sheet: Worksheet name, or ``None`` for CSV files.
        column: Human-readable column label, e.g. ``"C (Treatment)"``.
        row_start: First 1-based spreadsheet row (inclusive), if applicable.
        row_end: Last 1-based spreadsheet row (inclusive), if applicable.
    """

    file: str
    sheet: str | None = None
    column: str | None = None
    row_start: int | None = None
    row_end: int | None = None

    @property
    def sheet_label(self) -> str:
        """Sheet name, or a placeholder for single-table formats such as CSV."""
        return self.sheet if self.sheet is not None else "(csv)"

    def rows(self) -> str:
        """Return the row range formatted for display (e.g. ``"2-31"``)."""
        if self.row_start is None:
            return "-"
        if self.row_end is None or self.row_end == self.row_start:
            return str(self.row_start)
        return f"{self.row_start}-{self.row_end}"

    def describe(self) -> str:
        """Full ``file -> sheet -> column -> rows`` path for display."""
        parts = [self.file, self.sheet_label]
        if self.column:
            parts.append(self.column)
        if self.row_start is not None:
            parts.append(f"rows {self.rows()}")
        return " -> ".join(parts)

    def to_dict(self) -> dict[str, Any]:
        """Serialise to a JSON-friendly dict."""
        return {
            "file": self.file,
            "sheet": self.sheet,
            "column": self.column,
            "row_start": self.row_start,
            "row_end": self.row_end,
        }


@dataclass
class Finding:
    """A single anomaly flagged by a detector.

    Attributes:
        rule_id: Stable machine-readable identifier (e.g. ``"PRNG-EXACT"``).
        title: Short human-readable rule name.
        severity: How urgently a human should look at it.
        confidence: Heuristic confidence in ``[0, 1]`` that the pattern is real
            (not that misconduct occurred).
        location: Where the anomaly was found.
        message: Explanation that contains no raw data values.
        recommendation: Suggested human check.
        related: Other locations involved (e.g. the other half of a duplicate).
        details: Non-sensitive structured metadata (seeds, counts, p-values).
        evidence: Potentially sensitive raw values; redacted unless requested.
    """

    rule_id: str
    title: str
    severity: Severity
    confidence: float
    location: Location
    message: str
    recommendation: str
    related: list[Location] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)
    evidence: dict[str, Any] = field(default_factory=dict)

    def sort_key(self) -> tuple[Any, ...]:
        """Sort by severity (desc), then file/sheet/column/row."""
        loc = self.location
        return (
            -self.severity.rank,
            -self.confidence,
            loc.file,
            loc.sheet or "",
            loc.column or "",
            loc.row_start or 0,
            self.rule_id,
        )

    def to_dict(self, include_evidence: bool = False) -> dict[str, Any]:
        """Serialise to a JSON-friendly dict (evidence redacted by default)."""
        out: dict[str, Any] = {
            "rule_id": self.rule_id,
            "title": self.title,
            "severity": self.severity.value,
            "confidence": round(float(self.confidence), 3),
            "location": self.location.to_dict(),
            "message": self.message,
            "recommendation": self.recommendation,
            "related": [r.to_dict() for r in self.related],
            "details": self.details,
        }
        if include_evidence:
            out["evidence"] = self.evidence
        elif self.evidence:
            out["evidence"] = "[redacted - rerun with --show-values]"
        return out
