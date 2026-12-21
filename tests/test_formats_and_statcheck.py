"""Unit tests for .pzfx (GraphPad Prism), .ods, .zip parsers and SL-STAT-007 (statcheck)."""

from __future__ import annotations

import zipfile
from pathlib import Path

import numpy as np
from scipy import stats as sps

from sourcelint.detectors.stats import check_pvalues_table, pvalue_consistent
from sourcelint.io_utils import build_sheet, load_sources
from sourcelint.models import Severity
from sourcelint.scanner import scan


def test_pzfx_parser_replicates_excluded_and_duplication(tmp_path: Path) -> None:
    rng = np.random.default_rng(314159)
    vals = np.round(rng.normal(25.0, 4.0, 14), 4).tolist()
    shifted = [round(v + 5.0, 4) for v in vals]

    d_ctrl = "".join(f"<d>{v:.4f}</d>" for v in vals)
    d_excl = f'<d Excluded="1">999999</d>' + "".join(f"<d>{v:.4f}</d>" for v in shifted[1:])
    d_full = "".join(f"<d>{v:.4f}</d>" for v in shifted)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<GraphPadPrismFile PrismXMLVersion="5.00">'
        '<Table ID="Table0" TableType="OneWay">'
        '<Title>Fig1_Viability</Title>'
        f'<YColumn><Title>Control</Title><Subcolumn>{d_ctrl}</Subcolumn></YColumn>'
        f'<YColumn><Title>DrugA</Title><Subcolumn>{d_excl}</Subcolumn><Subcolumn>{d_full}</Subcolumn></YColumn>'
        '</Table></GraphPadPrismFile>'
    )
    pzfx = tmp_path / "study.pzfx"
    pzfx.write_text(xml, encoding="utf-8")

    res = scan(pzfx)
    assert res.n_sheets == 1
    assert res.sheets[0].sheet == "Fig1_Viability"
    # Excluded cell (999999) must not appear as numeric data
    drug_rep1 = next(c for c in res.sheets[0].columns if c.header == "DrugA (rep 1)")
    assert np.isnan(drug_rep1.values[0])
    # Copy-shifted Control vs DrugA (rep 2) must trigger SL-DUP-002
    assert any(f.rule_id == "SL-DUP-002" for f in res.findings)


def test_ods_and_zip_archive_scanning(tmp_path: Path) -> None:
    rng = np.random.default_rng(271828)
    col_a = np.round(rng.normal(10.0, 2.0, 16), 4).tolist()

    rows = [
        '<table:table-row>'
        '<table:table-cell office:value-type="string"><text:p>Ctrl</text:p></table:table-cell>'
        '<table:table-cell office:value-type="string"><text:p>Dup</text:p></table:table-cell>'
        '</table:table-row>'
    ]
    for v in col_a:
        rows.append(
            f'<table:table-row>'
            f'<table:table-cell office:value-type="float" office:value="{v}"><text:p>{v:.4f}</text:p></table:table-cell>'
            f'<table:table-cell office:value-type="float" office:value="{v}"><text:p>{v:.4f}</text:p></table:table-cell>'
            f'</table:table-row>'
        )
    # Include a giant LibreOffice empty tail row to ensure safe trimming
    rows.append(
        '<table:table-row table:number-rows-repeated="1000000">'
        '<table:table-cell table:number-columns-repeated="16384"/>'
        '</table:table-row>'
    )
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content '
        'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" office:version="1.2">'
        '<office:body><office:spreadsheet>'
        f'<table:table table:name="Sheet_ODS">{"".join(rows)}</table:table>'
        '</office:spreadsheet></office:body></office:document-content>'
    )
    ods_path = tmp_path / "calc.ods"
    with zipfile.ZipFile(ods_path, "w") as zf:
        zf.writestr("content.xml", content)

    # Bundle inside a .zip along with __MACOSX junk (must be ignored)
    zip_path = tmp_path / "bundle.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.write(ods_path, arcname="SourceData/calc.ods")
        zf.writestr("__MACOSX/SourceData/._calc.ods", b"junk")

    loaded = load_sources(zip_path)
    try:
        assert loaded.files == ["bundle.zip/SourceData/calc.ods"]
        assert len(loaded.sheets) == 1
        assert loaded.sheets[0].n_rows == 17  # header + 16 rows (empty tail trimmed)
    finally:
        loaded.close()

    res = scan(zip_path)
    assert any(f.rule_id == "SL-DUP-001" for f in res.findings)


def test_statcheck_pvalue_recomputation() -> None:
    # 1. Helper checks (t, F, chi2, z + one-tailed tolerance + inequalities)
    p_t = float(2.0 * sps.t.sf(2.50, 20))
    ok, _, _ = pvalue_consistent("t", 2.50, 2, round(p_t, 4), 4, df1=20)
    assert ok is True
    # One-tailed t-test must also pass without false positive
    ok_1t, _, _ = pvalue_consistent("t", 2.50, 2, round(p_t / 2, 4), 4, df1=20)
    assert ok_1t is True
    # Decision error: t(24)=1.50 -> p=0.1467, reported p=0.032 -> FAIL + decision_error=True
    ok_bad, rec, dec_err = pvalue_consistent("t", 1.50, 2, 0.032, 3, df1=24)
    assert ok_bad is False and dec_err is True and abs(rec - 0.1467) < 1e-3

    # F-test
    p_f = float(sps.f.sf(4.20, 2, 27))
    assert pvalue_consistent("f", 4.20, 2, round(p_f, 4), 4, df1=2, df2=27)[0] is True
    assert pvalue_consistent("f", 1.10, 2, 0.010, 3, df1=2, df2=27)[0] is False

    # chi2-test
    p_c = float(sps.chi2.sf(6.63, 1))
    assert pvalue_consistent("chi2", 6.63, 2, round(p_c, 4), 4, df1=1)[0] is True
    # Inequality "< 0.001" when true p = 0.01 -> FAIL
    assert pvalue_consistent("chi2", 6.63, 2, 0.001, 3, df1=1, inequality="<")[0] is False

    # 2. Sheet check: F-table with string "df1, df2" and decision-changing p mismatch -> HIGH
    grid = [
        ["Model", "F", "df", "p-value", "padj"],
        ["A", "4.20", "2, 27", f"{p_f:.4f}", "0.0500"],
        ["B", "1.10", "2, 27", "0.0120", "0.0240"],  # true p = 0.347 -> decision error!
    ]
    sh = build_sheet("anova.csv", Path("anova.csv"), None, grid)
    findings = check_pvalues_table(sh)
    assert len(findings) == 1
    assert findings[0].rule_id == "SL-STAT-007"
    assert findings[0].severity is Severity.HIGH
    assert findings[0].details["decision_errors"] == 1
