"""Command-line interface: ``sourcelint scan <path> --out report.md``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from . import __version__
from .detectors.prng import DEFAULT_SEEDS, expand_date_seeds
from .models import Severity
from .presets import PRESET_CHOICES
from .report import DISCLAIMER, write_report
from .scanner import ScanConfig, scan


def _seed_list(text: str) -> tuple[int, ...]:
    try:
        seeds = tuple(int(s) for s in text.replace(" ", "").split(",") if s)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("seeds must be comma-separated integers") from exc
    if not seeds or any(s < 0 for s in seeds):
        raise argparse.ArgumentTypeError("seeds must be non-negative integers")
    return seeds


def _date_seed_spec(text: str) -> tuple[int, ...]:
    try:
        return expand_date_seeds(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser."""
    parser = argparse.ArgumentParser(
        prog="sourcelint",
        description="Offline pre-submission QA for manuscript Source Data (Excel/CSV). "
        "No network, no APIs, no LLMs.",
    )
    parser.add_argument("--version", action="version", version=f"sourcelint {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    s = sub.add_parser("scan", help="scan a file or directory of Source Data")
    s.add_argument("path", type=Path, help=".xlsx/.xlsm/.xls/.csv/.tsv file or directory")
    s.add_argument("-o", "--out", type=Path, default=Path("sourcelint_report.md"),
                   help="report path; format from suffix: .md (default), .html, .json, .pdf")
    s.add_argument("--html", type=Path, help="also write a static HTML report")
    s.add_argument("--json", type=Path, help="also write a JSON report")
    s.add_argument("--pdf", type=Path, help="also write an offline PDF report")
    s.add_argument("--show-values", action="store_true",
                   help="include raw cell values in the report (redacted by default)")
    s.add_argument("--seeds", type=_seed_list, default=DEFAULT_SEEDS,
                   help="comma-separated PRNG seeds to test "
                   f"(default: {','.join(map(str, DEFAULT_SEEDS))})")
    s.add_argument("--date-seeds", type=_date_seed_spec, default=(),
                   metavar="RANGE",
                   help="also test YYYYMMDD calendar date seeds, e.g. '2024-2026' or '20250901-20250930'")
    s.add_argument("--min-dup-run", type=int, default=8,
                   help="minimum length of duplicated runs (default: 8)")
    s.add_argument("--min-prng-length", type=int, default=6,
                   help="minimum run length for PRNG matching (default: 6)")
    s.add_argument("--grim-items", type=int, default=1,
                   help="items per subject for GRIM/GRIMMER on multi-item scales (default: 1)")
    s.add_argument("--scale-min", type=int, default=None,
                   help="integer scale lower bound for SPRITE plausibility checks (e.g. 1)")
    s.add_argument("--scale-max", type=int, default=None,
                   help="integer scale upper bound for SPRITE plausibility checks (e.g. 5 or 7)")
    s.add_argument("--preset", choices=list(PRESET_CHOICES), default=None,
                   help="journal-specific Source Data checklist preset "
                   f"({', '.join(PRESET_CHOICES)})")
    s.add_argument("--fail-on", choices=["high", "warn", "medium", "low", "info", "never"],
                   default="never",
                   help="exit with code 1 if any finding is at or above this severity")
    s.add_argument("--no-footer", action="store_true", help="omit the report footer note")
    s.add_argument("-q", "--quiet", action="store_true", help="suppress console summary")
    return parser


def _run_scan(args: argparse.Namespace) -> int:
    if not args.path.exists():
        print(f"error: path not found: {args.path}", file=sys.stderr)
        return 2
    if args.min_dup_run < 4 or args.min_prng_length < 4 or args.grim_items < 1:
        print("error: --min-dup-run/--min-prng-length must be >= 4, --grim-items >= 1",
              file=sys.stderr)
        return 2
    if (args.scale_min is None) != (args.scale_max is None):
        print("error: --scale-min and --scale-max must be provided together", file=sys.stderr)
        return 2
    if args.scale_min is not None and args.scale_max is not None and args.scale_min >= args.scale_max:
        print("error: --scale-min must be less than --scale-max", file=sys.stderr)
        return 2
    cfg = ScanConfig(
        seeds=args.seeds,
        date_seeds=args.date_seeds,
        min_dup_run=args.min_dup_run,
        prng_min_length=args.min_prng_length,
        grim_items=args.grim_items,
        scale_min=args.scale_min,
        scale_max=args.scale_max,
        preset=args.preset,
    )
    result = scan(args.path, cfg)
    footer = not args.no_footer
    written = [write_report(result, args.out, show_values=args.show_values, include_footer=footer)]
    if args.html:
        written.append(write_report(result, args.html, "html", args.show_values, footer))
    if args.json:
        written.append(write_report(result, args.json, "json", args.show_values, footer))
    if args.pdf:
        written.append(write_report(result, args.pdf, "pdf", args.show_values, footer))

    if not args.quiet:
        sevs = (Severity.HIGH, Severity.WARN, Severity.INFO)
        counts = {s: sum(f.severity is s for f in result.findings) for s in sevs}
        print(f"SourceLint {__version__} - {DISCLAIMER}")
        print(f"Scanned {len(result.files)} file(s), {result.n_sheets} sheet(s), "
              f"{result.n_numeric_columns} numeric column(s) in {result.duration_s:.2f} s.")
        print("Findings: " + ", ".join(f"{s.label} {counts[s]}" for s in sevs))
        for w in result.warnings:
            print(f"warning: {w}", file=sys.stderr)
        for p in written:
            print(f"Report written to {p}")

    if args.fail_on != "never":
        sev_map = {
            "high": Severity.HIGH,
            "warn": Severity.WARN,
            "medium": Severity.WARN,
            "low": Severity.WARN,
            "info": Severity.INFO,
        }
        threshold = sev_map[args.fail_on].rank
        if any(f.severity.rank >= threshold for f in result.findings):
            return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point. Returns a process exit code."""
    args = build_parser().parse_args(argv)
    if args.command == "scan":
        return _run_scan(args)
    return 2  # pragma: no cover


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
