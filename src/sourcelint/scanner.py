"""Scan orchestration: load Source Data, run all detectors, collect findings."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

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


#: Signature of the optional progress callback: ``(fraction 0..1, stage, info)``.
ProgressCallback = Callable[[float, str, dict], None]


def scan(
    path: str | Path,
    config: ScanConfig | None = None,
    progress: ProgressCallback | None = None,
) -> ScanResult:
    """Scan a Source Data file or directory and return all findings.

    Args:
        path: A ``.xlsx``/``.xlsm``/``.xls``/``.csv``/``.tsv`` file or a directory
            (scanned recursively).
        config: Optional :class:`ScanConfig`.
        progress: Optional callback receiving ``(fraction, stage, info)`` updates,
            where ``stage`` is one of ``load``, ``index``, ``sheet``, ``dup``,
            ``summary``, ``excel``, ``preset`` or ``done``. Callback errors are ignored.
    """
    cfg = config or ScanConfig()
    if cfg.preset:
        get_preset(cfg.preset)  # validate early

    def report(frac: float, stage: str, **info: object) -> None:
        if progress is None:
            return
        try:
            progress(max(0.0, min(1.0, float(frac))), stage, info)
        except Exception:  # noqa: BLE001 - progress UI must never break a scan
            pass

    t0 = time.perf_counter()
    started = datetime.now().astimezone().isoformat(timespec="seconds")
    report(0.0, "load")
    loaded = load_sources(path)
    try:
        return _scan_loaded(path, loaded, cfg, t0, started, report, progress is not None)
    finally:
        loaded.close()


def _scan_loaded(
    path: str | Path,
    loaded: Any,
    cfg: ScanConfig,
    t0: float,
    started: str,
    report: Callable[..., None],
    has_progress: bool,
) -> ScanResult:
    warnings = list(loaded.warnings)
    findings: list[Finding] = []

    n_sheets = len(loaded.sheets)
    weights = [
        max(1, sum(c.n_numeric for c in s.numeric_columns())) for s in loaded.sheets
    ]
    total_weight = float(sum(weights)) or 1.0

    if has_progress and any(w > 1 for w in weights):
        # Build the (cached) PRNG reference indexes up front so the first sheet
        # does not appear to stall while they are generated.
        report(0.12, "index")
        try:
            from .detectors.prng_index import WINDOW, default_diff2_index, default_index

            default_index(tuple(cfg.seeds), max(int(cfg.prng_stream_length), WINDOW + 1))
            default_diff2_index(tuple(cfg.seeds), max(int(cfg.prng_stream_length), WINDOW + 3))
        except Exception:  # noqa: BLE001 - detectors will rebuild/report on their own
            pass

    SHEET_START, SHEET_END = 0.20, 0.78
    done_weight = 0.0
    for si, sheet in enumerate(loaded.sheets):
        report(
            SHEET_START + (SHEET_END - SHEET_START) * done_weight / total_weight,
            "sheet",
            current=si + 1,
            total=n_sheets,
            name=sheet.sheet or sheet.file,
        )
        done_weight += weights[si]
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
            f"pvalues@{where}",
            lambda: stats.check_pvalues_table(sheet),
            warnings,
        )
        findings += _safe(
            f"digits@{where}",
            lambda: stats.check_terminal_digits(sheet, cfg.terminal_digit_min_n),
            warnings,
        )

    report(SHEET_END, "dup")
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
    report(0.88, "summary")
    findings += _safe(
        "repeated-summary",
        lambda: stats.check_repeated_summary_values(loaded.sheets),
        warnings,
    )

    report(0.90, "excel")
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
        report(0.97, "preset")
        preset_key = cfg.preset
        findings += _safe(
            f"preset@{preset_key}",
            lambda: check_preset_readiness(loaded.sheets, preset_key),
            warnings,
        )
        findings = apply_preset_adjustments(findings, preset_key)

    findings.sort(key=lambda f: f.sort_key())
    report(1.0, "done")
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
