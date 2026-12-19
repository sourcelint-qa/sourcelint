"""Synthetic Source Data fixtures with planted anomalies (v0.2).

Run directly to (re)create ``tests/fixtures``::

    python tests/generate_fixtures.py [output_dir]

Planted anomalies (see ``PLANTED``):

* ``SL-PRNG-001``: ``experiment_A.xlsx`` / ``Fig1a`` / ``Treatment`` (NumPy
  ``default_rng(42)`` exact) and ``Response (mV)`` (legacy ``seed(123)`` linear).
* ``SL-PRNG-002``: ``TODO`` placeholder in ``Fig1a/Notes``, ``placeholder`` in
  ``experiment_B.csv``, arithmetic progression, repeated block, constant column.
* ``SL-DUP-001``: ``Fig1b/Baseline`` duplicates ``Fig1a/Control`` (cross-sheet);
  ``experiment_B.csv/Copied`` duplicates a 16-row block (cross-file).
* ``SL-DUP-002``: ``Fig1b/ShiftedCtrl`` equals ``Fig1a/Control + 1.5`` (copy-shift).
* ``SL-STAT-001``: ``Table S1/Mean score`` has one GRIM-inconsistent mean.
* ``SL-STAT-002``: ``Fig1a/Weight (g)`` has a mismatched ``Mean`` summary row.
* ``SL-STAT-003``: ``Fig1b`` ``SD`` summary row has identical 3-decimal SD values
  across two independent columns (``Recovery`` and ``Cohort B``).
* ``SL-EXCEL-001``: ``Fig2a/Computed`` has 8 formulas (``=A{r}*2``) and 1
  silently hardcoded numeric value.
* ``SL-EXCEL-002``: ``ScratchHidden`` is a hidden worksheet containing numeric data.
* ``clean.csv``: realistic data with correct summary rows (zero non-INFO flags).
* ``edge/``: a corrupt ``.xlsx`` and an empty ``.csv`` (robustness check).
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

import numpy as np
import openpyxl

N_ROWS_A = 30
N_ROWS_B = 24
N_ROWS_CLEAN = 60
WEIGHT_MEAN_OFFSET = 1.5  # planted error in the Fig1a "Mean" row

PLANTED = {
    "prng_exact": ("experiment_A.xlsx", "Fig1a", "Treatment", 42),
    "prng_linear": ("experiment_A.xlsx", "Fig1a", "Response (mV)", 123),
    "dup_sheet": ("experiment_A.xlsx", "Fig1b", "Baseline"),
    "dup_shift": ("experiment_A.xlsx", "Fig1b", "ShiftedCtrl"),
    "todo": ("experiment_A.xlsx", "Fig1a", "Notes"),
    "mean_mismatch": ("experiment_A.xlsx", "Fig1a", "Weight (g)"),
    "grim": ("experiment_A.xlsx", "Table S1", "Mean score"),
    "repeated_sd": ("experiment_A.xlsx", "Fig1b", "SD"),
    "mixed_formula": ("experiment_A.xlsx", "Fig2a", "Computed"),
    "hidden_sheet": ("experiment_A.xlsx", "ScratchHidden"),
    "dup_file": ("experiment_B.csv", None, "Copied"),
}


def fixture_arrays() -> dict[str, np.ndarray]:
    """Deterministic arrays used in the fixtures (also handy in tests)."""
    control = np.round(np.random.default_rng(987654).normal(10.0, 2.0, N_ROWS_A), 3)
    return {
        "control": control,
        "shifted_control": np.round(control + 1.5, 3),
        "treatment": np.round(np.random.default_rng(42).standard_normal(N_ROWS_A), 6),
        "response": np.round(3.7 * np.random.RandomState(123).randn(N_ROWS_A) + 12.5, 4),
        "weight": np.random.default_rng(777).integers(20, 41, N_ROWS_A).astype(int),
        "recovery": np.round(np.random.default_rng(55555).normal(14.0, 3.0, N_ROWS_A), 3),
        "cohort_b": np.round(np.random.default_rng(66666).normal(22.0, 2.5, N_ROWS_A), 3),
        "copied": np.concatenate(
            [control[4:20], np.round(np.random.default_rng(8888).normal(10.0, 2.0, 8), 3)]
        ),
    }


def _write_csv(path: Path, header: list[str], rows: list[list[object]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)


def _build_workbook(path: Path, arr: dict[str, np.ndarray]) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Fig1a"
    ws.append(["Sample ID", "Control", "Treatment", "Response (mV)", "Weight (g)", "Notes"])
    for i in range(N_ROWS_A):
        note = "TODO: re-measure" if i == 5 else None
        ws.append([
            i + 1,
            float(arr["control"][i]),
            float(arr["treatment"][i]),
            float(arr["response"][i]),
            int(arr["weight"][i]),
            note,
        ])
    ws.append([
        "Mean",
        round(float(np.mean(arr["control"])), 3),
        round(float(np.mean(arr["treatment"])), 6),
        round(float(np.mean(arr["response"])), 4),
        round(float(np.mean(arr["weight"])) + WEIGHT_MEAN_OFFSET, 2),  # planted SL-STAT-002
    ])
    ws.append([
        "SD",
        round(float(np.std(arr["control"], ddof=1)), 3),
        round(float(np.std(arr["treatment"], ddof=1)), 6),
        round(float(np.std(arr["response"], ddof=1)), 4),
        round(float(np.std(arr["weight"], ddof=1)), 2),
    ])

    ws2 = wb.create_sheet("Fig1b")
    ws2.append(["Sample ID", "Baseline", "ShiftedCtrl", "Recovery", "Cohort B"])
    for i in range(N_ROWS_A):
        ws2.append([
            i + 1,
            float(arr["control"][i]),          # SL-DUP-001 (exact copy of Fig1a Control)
            float(arr["shifted_control"][i]),  # SL-DUP-002 (Control + 1.5)
            float(arr["recovery"][i]),
            float(arr["cohort_b"][i]),
        ])
    # Plant SL-STAT-003: identical 3-decimal SD across independent columns Recovery & Cohort B
    rec_sd = round(float(np.std(arr["recovery"], ddof=1)), 3)
    ws2.append([
        "SD",
        round(float(np.std(arr["control"], ddof=1)), 3),
        round(float(np.std(arr["shifted_control"], ddof=1)), 3),
        rec_sd,
        rec_sd,  # copy-pasted identical multi-decimal SD
    ])

    ws3 = wb.create_sheet("Table S1")
    ws3.append(["Group", "N", "Mean score"])
    for row in (["A", 15, 3.47], ["B", 20, 3.55], ["C", 18, 3.33], ["D", 15, 3.48], ["E", 12, 3.42]):
        ws3.append(row)  # D: 3.48 with N=15 is GRIM-inconsistent (SL-STAT-001)

    # Plant SL-EXCEL-001: 8 formulas (=A{r}*2) + 1 silently hardcoded numeric value
    ws4 = wb.create_sheet("Fig2a")
    ws4.append(["Input", "Computed"])
    inputs = [3.1, 4.7, 2.9, 6.4, 5.2, 8.8, 7.1, 9.5, 4.3]
    for idx, val in enumerate(inputs, start=2):
        if idx == 6:
            ws4.append([val, 10.4])  # hardcoded override
        else:
            ws4.append([val, f"=A{idx}*2"])

    # Plant SL-EXCEL-002: hidden worksheet containing numeric data
    ws5 = wb.create_sheet("ScratchHidden")
    ws5.sheet_state = "hidden"
    ws5.append(["Pilot", "Reading"])
    for idx, reading in enumerate([12.4, 15.8, 11.2, 14.9, 13.7], start=1):
        ws5.append([idx, reading])

    wb.save(path)


def _build_experiment_b(path: Path, arr: dict[str, np.ndarray]) -> None:
    block = [1.37, 2.84, 0.92, 4.11]
    rows = []
    for i in range(N_ROWS_B):
        rows.append([
            5 * i,                      # Concentration: index-like progression (INFO)
            10 + 2 * i,                 # Signal: exact arithmetic progression
            block[i % 4],               # Replicate block: repeated short block
            float(arr["copied"][i]),    # Copied: rows 2-17 duplicate Fig1a Control rows 6-21
            2.5,                        # Instrument gain: constant column
            "placeholder" if i == 8 else "",
        ])
    _write_csv(
        path,
        ["Concentration (uM)", "Signal", "Replicate block", "Copied", "Instrument gain", "Comment"],
        rows,
    )


def _build_clean(path: Path) -> None:
    rng = np.random.default_rng(31415926)
    via = np.round(rng.normal(85.0, 6.0, N_ROWS_CLEAN), 2)
    expr = np.round(rng.normal(1.0, 0.25, N_ROWS_CLEAN), 3)
    area = np.round(rng.normal(250.0, 40.0, N_ROWS_CLEAN), 1)
    rows: list[list[object]] = [
        [i + 1, "A" if i % 2 == 0 else "B", f"{via[i]:.2f}", f"{expr[i]:.3f}", f"{area[i]:.1f}"]
        for i in range(N_ROWS_CLEAN)
    ]
    rows.append(["Mean", "", f"{np.mean(via):.2f}", f"{np.mean(expr):.3f}", f"{np.mean(area):.1f}"])
    rows.append([
        "SD",
        "",
        f"{np.std(via, ddof=1):.2f}",
        f"{np.std(expr, ddof=1):.3f}",
        f"{np.std(area, ddof=1):.1f}",
    ])
    _write_csv(path, ["Sample", "Group", "Viability (%)", "Expression (a.u.)", "Area (um2)"], rows)


def generate_fixtures(out_dir: str | Path) -> dict[str, Path]:
    """Create all fixture files in ``out_dir`` and return their paths."""
    out = Path(out_dir)
    (out / "edge").mkdir(parents=True, exist_ok=True)
    arr = fixture_arrays()
    paths = {
        "experiment_A": out / "experiment_A.xlsx",
        "experiment_B": out / "experiment_B.csv",
        "clean": out / "clean.csv",
        "corrupt": out / "edge" / "corrupt.xlsx",
        "empty": out / "edge" / "empty.csv",
    }
    _build_workbook(paths["experiment_A"], arr)
    _build_experiment_b(paths["experiment_B"], arr)
    _build_clean(paths["clean"])
    paths["corrupt"].write_bytes(b"this is not a real xlsx file")
    paths["empty"].write_text("", encoding="utf-8")
    (out / "notes.txt").write_text("unsupported file type; must be ignored", encoding="utf-8")
    return paths


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "fixtures"
    for name, p in generate_fixtures(target).items():
        print(f"{name:>14}: {p}")
