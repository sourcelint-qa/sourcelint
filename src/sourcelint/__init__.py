"""SourceLint - offline pre-submission QA for manuscript Source Data.

100% local: no network calls, no external APIs, no LLMs.
"""

__version__ = "0.3.0"

from .models import Finding, Location, Severity  # noqa: E402
from .rules import RULES, RuleSpec, get_rule  # noqa: E402
from .scanner import ScanConfig, ScanResult, scan  # noqa: E402

__all__ = [
    "Finding",
    "Location",
    "RULES",
    "RuleSpec",
    "ScanConfig",
    "ScanResult",
    "Severity",
    "__version__",
    "get_rule",
    "scan",
]
