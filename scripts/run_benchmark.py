"""Reproducible SourceLint QA benchmark: recall, false-positive rate, and speed.

Usage::

    python scripts/run_benchmark.py

Generates synthetic positive (planted anomalies across all SL-* rules and
formats) and clean negative control Source Data suites in a temporary
directory, scans each with SourceLint, and prints a reproducible Markdown
summary table.
"""

from __future__ import annotations

import json
import tempfile
import time
import zipfile
from pathlib import Path

import numpy as np
import openpyxl
from scipy import stats as sps

from sourcelint import __version__, generators as G
from sourcelint.models import Severity
from sourcelint.scanner import ScanConfig, scan


def _make_clean_ods(path: Path, values_a: list[float], values_b: list[float]) -> None:
    rows_xml = [
        '<table:table-row>'
        '<table:table-cell office:value-type="string"><text:p>Ctrl</text:p></table:table-cell>'
        '<table:table-cell office:value-type="string"><text:p>Treat</text:p></table:table-cell>'
        '</table:table-row>'
    ]
    for a, b in zip(values_a, values_b):
        rows_xml.append(
            f'<table:table-row>'
            f'<table:table-cell office:value-type="float" office:value="{a}"><text:p>{a:.4f}</text:p></table:table-cell>'
            f'<table:table-cell office:value-type="float" office:value="{b}"><text:p>{b:.4f}</text:p></table:table-cell>'
            f'</table:table-row>'
        )
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content '
        'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" office:version="1.2">'
        '<office:body><office:spreadsheet>'
        f'<table:table table:name="Fig1_ODS">{"".join(rows_xml)}</table:table>'
        '</office:spreadsheet></office:body></office:document-content>'
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("content.xml", content)


def _make_pzfx(path: Path, title: str, col_a: list[float], col_b: list[float]) -> None:
    da = "".join(f"<d>{v:.4f}</d>" for v in col_a)
    db = "".join(f"<d>{v:.4f}</d>" for v in col_b)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<GraphPadPrismFile PrismXMLVersion="5.00">'
        f'<Table ID="Table0" TableType="OneWay"><Title>{title}</Title>'
        f'<YColumn><Title>Control</Title><Subcolumn>{da}</Subcolumn></YColumn>'
        f'<YColumn><Title>Treated</Title><Subcolumn>{db}</Subcolumn></YColumn>'
        '</Table></GraphPadPrismFile>'
    )
    path.write_text(xml, encoding="utf-8")


def run_benchmark() -> dict:
    with tempfile.TemporaryDirectory(prefix="sourcelint_bench_") as tmp_s:
        tmp = Path(tmp_s)
        pos_dir = tmp / "positives"
        neg_dir = tmp / "clean_controls"
        pos_dir.mkdir()
        neg_dir.mkdir()

        # Warm up PRNG index cache once (reported separately)
        t_warm0 = time.perf_counter()
        from sourcelint.detectors.prng import DEFAULT_SEEDS, DEFAULT_STREAM_LENGTH
        from sourcelint.detectors.prng_index import default_diff2_index, default_index

        default_index(DEFAULT_SEEDS, DEFAULT_STREAM_LENGTH)
        default_diff2_index(DEFAULT_SEEDS, DEFAULT_STREAM_LENGTH)
        index_build_s = time.perf_counter() - t_warm0

        # ------------------------------------------------------------------ #
        # 1. Planted-anomaly positive cases
        # ------------------------------------------------------------------ #
        cases: list[tuple[str, str, Path, ScanConfig]] = []
        rng_real = np.random.default_rng(918273645)

        # PRNG-001: NumPy, MATLAB, R, Java
        p_prng = pos_dir / "prng_families.csv"
        a_np = np.round(10.0 + 2.0 * np.random.default_rng(42).standard_normal(24), 4)
        a_mat = np.round(5.0 + 1.5 * G.matlab_randn(0, 24), 4)
        a_r = np.round(100.0 + 15.0 * G.r_rnorm(123, 24), 4)
        a_java = np.round(G.java_random_gaussian(42, 24), 5)
        p_prng.write_text(
            "NumPy42,MATLAB0,R123,Java42\n"
            + "\n".join(f"{a_np[i]},{a_mat[i]},{a_r[i]},{a_java[i]}" for i in range(24)),
            encoding="utf-8",
        )
        cases.append(("PRNG families (NumPy/MATLAB/R/Java)", "SL-PRNG-001", p_prng, ScanConfig()))

        # PRNG-003: Smooth trend + seeded PRNG noise
        p_noise = pos_dir / "prng_noise_curve.csv"
        x_t = np.linspace(0.0, 4.0, 60)
        y_sig = 20.0 * np.exp(-0.5 * x_t) + 0.15 * np.random.default_rng(42).standard_normal(60)
        p_noise.write_text(
            "Time,Signal\n" + "\n".join(f"{x_t[i]:.3f},{y_sig[i]:.6f}" for i in range(60)),
            encoding="utf-8",
        )
        cases.append(("Seeded PRNG noise on smooth curve", "SL-PRNG-003", p_noise, ScanConfig()))

        # DUP-001 & DUP-002 in GraphPad Prism .pzfx
        p_pzfx = pos_dir / "prism_dup.pzfx"
        base_col = np.round(rng_real.normal(50.0, 12.0, 20), 4).tolist()
        _make_pzfx(p_pzfx, "Fig2_Prism", base_col, [round(v + 7.5, 4) for v in base_col])
        cases.append(("Copy-shifted series in GraphPad Prism (.pzfx)", "SL-DUP-002", p_pzfx, ScanConfig()))

        # DUP-001 in .ods inside .zip archive
        p_ods = pos_dir / "inner_dup.ods"
        _make_clean_ods(p_ods, base_col, base_col)
        p_zip = pos_dir / "source_bundle.zip"
        with zipfile.ZipFile(p_zip, "w") as zf:
            zf.write(p_ods, arcname="PanelA/data.ods")
        p_ods.unlink()
        cases.append(("Exact duplicate in .ods inside .zip bundle", "SL-DUP-001", p_zip, ScanConfig()))

        # STAT-001 (GRIM) + STAT-005 (GRIMMER) + STAT-006 (SPRITE Likert 1..5)
        p_stat = pos_dir / "summary_likert.csv"
        p_stat.write_text(
            "Group,N,Mean,SD\n"
            "A,15,3.47,1.19\n"
            "B,15,3.48,1.19\n"  # GRIM impossible
            "C,10,3.20,1.27\n"  # GRIMMER impossible
            "D,10,4.50,1.80\n", # SPRITE impossible on 1..5
            encoding="utf-8",
        )
        cases.append(("GRIM impossible mean", "SL-STAT-001", p_stat, ScanConfig(scale_min=1, scale_max=5)))
        cases.append(("GRIMMER impossible SD", "SL-STAT-005", p_stat, ScanConfig(scale_min=1, scale_max=5)))
        cases.append(("SPRITE impossible Likert 1-5 SD", "SL-STAT-006", p_stat, ScanConfig(scale_min=1, scale_max=5)))

        # STAT-007 (statcheck p-value decision error)
        p_pval = pos_dir / "stats_pvalues.csv"
        t_ok = 2.45
        p_ok = float(2.0 * sps.t.sf(abs(t_ok), 24))
        p_pval.write_text(
            "Comparison,t,df,p-value\n"
            f"Ctrl vs A,{t_ok:.2f},24,{p_ok:.4f}\n"
            "Ctrl vs B,1.50,24,0.0320\n",  # true p = 0.1467 -> decision error!
            encoding="utf-8",
        )
        cases.append(("Statcheck p-value decision mismatch", "SL-STAT-007", p_pval, ScanConfig()))

        # EXCEL-001 & EXCEL-002 + STAT-002
        p_xlsx = pos_dir / "excel_audit.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Fig1"
        ws.append(["Sample", "Raw", "Scaled"])
        for i in range(1, 9):
            v = float(round(rng_real.normal(20, 4), 3))
            ws.append([f"S{i}", v, f"=B{i + 1}*2" if i != 5 else 99.999])
        ws.append(["Mean", 999.0, None])
        ws_h = wb.create_sheet("HiddenScratch")
        ws_h.sheet_state = "hidden"
        ws_h.append(["Draft"])
        for i in range(6):
            ws_h.append([i * 1.5])
        wb.save(p_xlsx)
        cases.append(("Hardcoded cell in formula column (.xlsx)", "SL-EXCEL-001", p_xlsx, ScanConfig()))
        cases.append(("Hidden numeric sheet (.xlsx)", "SL-EXCEL-002", p_xlsx, ScanConfig()))
        cases.append(("Summary row mismatch (.xlsx)", "SL-STAT-002", p_xlsx, ScanConfig()))

        pos_results = []
        for name, expected_rule, path, cfg in cases:
            t0 = time.perf_counter()
            res = scan(path, cfg)
            dt = time.perf_counter() - t0
            hit = any(f.rule_id == expected_rule for f in res.findings)
            pos_results.append({"case": name, "rule": expected_rule, "detected": hit, "secs": round(dt, 3)})

        # ------------------------------------------------------------------ #
        # 2. Clean negative control suite (must produce 0 HIGH / 0 WARN)
        # ------------------------------------------------------------------ #
        clean_files: list[tuple[str, Path, ScanConfig]] = []
        for idx in range(5):
            cp = neg_dir / f"clean_exp_{idx + 1}.xlsx"
            wb_c = openpyxl.Workbook()
            ws_c = wb_c.active
            ws_c.title = f"Fig. {idx + 1}"
            ws_c.append(["Time_h", "Ctrl_rep1", "Ctrl_rep2", "Drug_rep1", "Drug_rep2"])
            arr = np.round(rng_real.normal(100.0 + idx * 10, 15.0, (25, 4)), 4)
            for r in range(25):
                ws_c.append([r * 2, *arr[r].tolist()])
            ws_c.append(["Mean", *[round(float(arr[:, c].mean()), 4) for c in range(4)]])
            ws_c.append(["SD", *[round(float(arr[:, c].std(ddof=1)), 4) for c in range(4)]])
            wb_c.save(cp)
            clean_files.append((cp.name, cp, ScanConfig()))

        # Clean Likert + statcheck summary table
        cp_stat = neg_dir / "clean_stats.csv"
        lik_a = np.array([1, 2, 2, 3, 3, 3, 4, 4, 5, 5], dtype=float)
        lik_b = np.array([2, 2, 3, 3, 4, 4, 4, 5, 5, 5], dtype=float)
        t_val, p_val = sps.ttest_ind(lik_a, lik_b)
        cp_stat.write_text(
            "Group,N,Mean,SD,Min,Max,t,df,p-value\n"
            f"A,10,{lik_a.mean():.2f},{lik_a.std(ddof=1):.2f},1,5,{t_val:.3f},18,{p_val:.4f}\n"
            f"B,10,{lik_b.mean():.2f},{lik_b.std(ddof=1):.2f},2,5,{t_val:.3f},18,{p_val:.4f}\n",
            encoding="utf-8",
        )
        clean_files.append((cp_stat.name, cp_stat, ScanConfig(scale_min=1, scale_max=5)))

        # Clean .pzfx & .ods
        cp_pzfx = neg_dir / "clean_prism.pzfx"
        _make_pzfx(
            cp_pzfx, "Fig3_Clean",
            np.round(rng_real.normal(30, 5, 18), 4).tolist(),
            np.round(rng_real.normal(45, 7, 18), 4).tolist(),
        )
        clean_files.append((cp_pzfx.name, cp_pzfx, ScanConfig()))

        cp_ods = neg_dir / "clean_calc.ods"
        _make_clean_ods(
            cp_ods,
            np.round(rng_real.normal(12, 2, 20), 4).tolist(),
            np.round(rng_real.normal(19, 3, 20), 4).tolist(),
        )
        clean_files.append((cp_ods.name, cp_ods, ScanConfig()))

        neg_results = []
        for name, path, cfg in clean_files:
            t0 = time.perf_counter()
            res = scan(path, cfg)
            dt = time.perf_counter() - t0
            n_hw = sum(f.severity in (Severity.HIGH, Severity.WARN) for f in res.findings)
            neg_results.append({"file": name, "high_warn_fps": n_hw, "secs": round(dt, 3)})

        # ------------------------------------------------------------------ #
        # 3. Scaling / speed suite
        # ------------------------------------------------------------------ #
        speed_results = []
        for label, n_sheets, n_cols, n_rows in [
            ("Small (1 sheet, 10 cols, 50 rows)", 1, 10, 50),
            ("Medium (10 sheets, 60 cols, 200 rows)", 10, 6, 200),
            ("Large (20 sheets, 200 cols, 1,000 rows)", 20, 10, 1000),
        ]:
            sp = tmp / f"speed_{n_sheets}.xlsx"
            wb_s = openpyxl.Workbook()
            wb_s.remove(wb_s.active)
            for si in range(n_sheets):
                ws_s = wb_s.create_sheet(f"Fig_{si + 1}")
                ws_s.append([f"Col_{c + 1}" for c in range(n_cols)])
                mat = np.round(rng_real.normal(50.0, 10.0, (n_rows, n_cols)), 4)
                for r in range(n_rows):
                    ws_s.append(mat[r].tolist())
            wb_s.save(sp)
            t0 = time.perf_counter()
            res = scan(sp)
            dt = time.perf_counter() - t0
            speed_results.append({
                "tier": label,
                "cells": n_sheets * n_cols * n_rows,
                "secs": round(dt, 2),
                "high_warn": sum(f.severity in (Severity.HIGH, Severity.WARN) for f in res.findings),
            })

        return {
            "version": __version__,
            "index_build_s": round(index_build_s, 2),
            "positives": pos_results,
            "clean_controls": neg_results,
            "speed": speed_results,
        }


if __name__ == "__main__":
    out = run_benchmark()
    print(json.dumps(out, indent=2))
