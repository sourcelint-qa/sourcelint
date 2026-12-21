"""Scan orchestration: load Source Data, run all detectors, collect findings."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from .detectors import duplication, excel, prng, stats
from .io_utils import SheetData, load_sources
from .models import Finding
from .presets import apply_preset_adjustments, check_preset_readiness, get_preset


@dataclass
class ScanConfig:
    """Tunable parameters for a scan (all have conservative defaults)."""

    seeds: tuple[int, ...] = prng.DEFAULT_SEEDS
    prng_stream_length: int = prng.DEFAULT_STREAM_LENGTH
    prng_min_length: int = 6
    prng_corr_threshold: float = 0.9999
    min_dup_run: int = 8
    near_dup_sig_digits: int = 4
    min_shift_run: int = 6
    shift_corr_threshold: float = 0.9999
    terminal_digit_min_n: int = 50
    grim_items: int = 1
    scale_min: int | None = None
    scale_max: int | None = None
    date_seeds: tuple[int, ...] = ()
    date_stream_length: int = prng.DEFAULT_DATE_STREAM_LENGTH
    preset: str | None = None


@dataclass
class ScanResult:
    """Outcome of a scan, consumed by the report generator."""

    target: str
    files: list[str]
    n_sheets: int
    n_columns: int
    n_numeric_columns: int
    findings: list[Finding]
    warnings: list[str]
    config: ScanConfig
    started_at: str
    duration_s: float
    sheets: list[SheetData] = field(default_factory=list, repr=False)


def _safe(name: str, fn: Callable[[], list[Finding]], warnings: list[str]) -> list[Finding]:
    """Run a detector; a detector bug is reported as a warning, never a crash."""
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"detector '{name}' failed ({type(exc).__name__}: {exc})")
        return []


def scan(path: str | Path, config: ScanConfig | None = None) -> ScanResult:
    """Scan a Source Data file or directory and return all findings.

    Args:
        path: A ``.xlsx``/``.xlsm``/``.xls``/``.csv``/``.tsv`` file or a directory
            (scanned recursively).
        config: Optional :class:`ScanConfig`.
    """
    cfg = config or ScanConfig()
    if cfg.preset:
        get_preset(cfg.preset)  # validate early
    t0 = time.perf_counter()
    started = datetime.now().astimezone().isoformat(timespec="seconds")
    loaded = load_sources(path)
    warnings = list(loaded.warnings)
    findings: list[Finding] = []

    for sheet in loaded.sheets:
        where = f"{sheet.file}:{sheet.sheet or 'csv'}"
        findings += _safe(f"placeholders@{where}", lambda: prng.detect_placeholders(sheet), warnings)
        findings += _safe(
            f"patterns@{where}",
            lambda: prng.detect_trivial_patterns(sheet, cfg.prng_min_length),
            warnings,
        )
        prng_hits = _safe(
            f"prng@{where}",
            lambda: prng.detect_prng_sequences(
                sheet,
                cfg.seeds,
                cfg.prng_stream_length,
                cfg.prng_min_length,
                cfg.prng_corr_threshold,
                date_seeds=cfg.date_seeds,
                date_stream_length=cfg.date_stream_length,
            ),
            warnings,
        )
        findings += prng_hits
        flagged_prng_cols = {
            (c.block, c.index)
            for f in prng_hits
            for c in sheet.columns
            if f.location.column == c.label
        }
        findings += _safe(
            f"prng-noise@{where}",
            lambda ex=flagged_prng_cols: prng.detect_prng_noise(
                sheet,
                cfg.seeds,
                cfg.prng_stream_length,
                exclude_columns=ex,
            ),
            warnings,
        )
        findings += _safe(f"summary@{where}", lambda: stats.check_summary_rows(sheet), warnings)
        findings += _safe(
            f"grim@{where}",
            lambda: stats.check_grim_table(sheet, cfg.grim_items),
            warnings,
        )
        findings += _safe(
            f"grimmer@{where}",
            lambda: stats.check_grimmer_table(sheet, cfg.grim_items),
            warnings,
        )
        findings += _safe(
            f"sprite@{where}",
            lambda: stats.check_sprite_table(sheet, cfg.scale_min, cfg.scale_max),
            warnings,
        )
        findings += _safe(
            f"digits@{where}",
            lambda: stats.check_terminal_digits(sheet, cfg.terminal_digit_min_n),
            warnings,
        )

    findings += _safe(
        "duplication",
        lambda: duplication.detect_duplication(
            loaded.sheets,
            cfg.min_dup_run,
            cfg.near_dup_sig_digits,
            cfg.min_shift_run,
            cfg.shift_corr_threshold,
        ),
        warnings,
    )
    findings += _safe(
        "repeated-summary",
        lambda: stats.check_repeated_summary_values(loaded.sheets),
        warnings,
    )

    seen_excel: set[tuple[str, Path]] = set()
    for sheet in loaded.sheets:
        if sheet.path.suffix.lower() in (".xlsx", ".xlsm"):
            key = (sheet.file, sheet.path)
            if key not in seen_excel:
                seen_excel.add(key)
                findings += _safe(
                    f"excel@{sheet.file}",
                    lambda p=sheet.path, lbl=sheet.file: excel.inspect_excel_workbook(p, lbl),
                    warnings,
                )

    if cfg.preset:
        preset_key = cfg.preset
        findings += _safe(
            f"preset@{preset_key}",
            lambda: check_preset_readiness(loaded.sheets, preset_key),
            warnings,
        )
        findings = apply_preset_adjustments(findings, preset_key)

    findings.sort(key=lambda f: f.sort_key())
    return ScanResult(
        target=str(path),
        files=loaded.files,
        n_sheets=len(loaded.sheets),
        n_columns=sum(len(s.columns) for s in loaded.sheets),
        n_numeric_columns=sum(len(s.numeric_columns()) for s in loaded.sheets),
        findings=findings,
        warnings=warnings,
        config=cfg,
        started_at=started,
        duration_s=time.perf_counter() - t0,
        sheets=loaded.sheets,
    )
