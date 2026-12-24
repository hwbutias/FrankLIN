import io
import shutil
import subprocess

import pytest
from docx import Document
from openpyxl import load_workbook

from app.engines import exports, finance, valuation


def recalculate(data: bytes, tmp_path):
    """Open in LibreOffice, so the formulas themselves are what is checked."""
    if not shutil.which("soffice"):
        pytest.skip("LibreOffice is not installed")
    (tmp_path / "in.xlsx").write_bytes(data)
    subprocess.run(
        ["soffice", f"-env:UserInstallation=file://{tmp_path}/lo", "--headless", "--convert-to", "xlsx:Calc MS Excel 2007 XML", "--outdir", tmp_path / "out", tmp_path / "in.xlsx"],
        check=True, capture_output=True, timeout=120,
    )
    return load_workbook(tmp_path / "out" / "in.xlsx", data_only=True).active


def labelled(ws, label):
    return next(row[1].value for row in ws.iter_rows() if row[0].value == label)


@pytest.mark.parametrize("adjusted", [True, False])
def test_comparison_formulas_match_engine(tmp_path, adjusted):
    adjustments = [{"factor": "location", "percent": 10}, {"factor": "=size", "percent": -5}] if adjusted else []
    p = valuation.SalesComparison(subject_area=500, comparables=[
        {"name": "=Adum 1", "price": 1_000_000, "area": 400, "source": "report 12", "adjustments": adjustments},
        {"name": "Adum 2", "price": 1_200_000, "area": 500, "source": "report 14", "weight": 3},
    ])
    ws = recalculate(exports.comparison_workbook(p, "GHS"), tmp_path)
    assert labelled(ws, "Market value (GHS)") == pytest.approx(valuation.sales_comparison(p)["value"])
    assert ws["B1"].value == "=Adum 1"


@pytest.mark.parametrize("terminal", [
    {"terminal_method": "growth", "terminal_growth": 4, "net_debt": 500},
    {"terminal_method": "exit_yield", "exit_yield": 9},
    {"terminal_method": "exit_yield", "exit_yield": 9, "exit_income": 700},
    {"terminal_method": "none"},
])
def test_dcf_formulas_match_engine(tmp_path, terminal):
    p = finance.Dcf(cash_flows=[400, 450, 500], discount_rate=15, **terminal)
    ws, expected = recalculate(exports.dcf_workbook(p, "GHS"), tmp_path), finance.dcf(p)
    assert labelled(ws, "Value") == pytest.approx(expected["value"])
    if "equity_value" in expected:
        assert labelled(ws, "Equity value") == pytest.approx(expected["equity_value"])


def test_generic_workbook_blocks_external_formulas():
    def build(formula):
        return exports.generic_workbook(exports.WorkbookSpec(sheets=[{"name": "S", "rows": [["a"], [1], [formula]]}]))

    assert load_workbook(io.BytesIO(build("=SUM(A2:A2)"))).active["A3"].value == "=SUM(A2:A2)"
    for bad in ('=WEBSERVICE("http://x")', "=cmd|'/c calc'!A1", "=[other.xlsx]S!A1", '=HYPERLINK("http://x")'):
        with pytest.raises(ValueError):
            build(bad)


def test_report_has_required_sections_and_draft_notice():
    p = exports.ReportSpec(
        title="Valuation", client="c", property_description="d", purpose="p", basis_of_value="Market Value",
        valuation_date="1 Jan 2026", scope_of_work="s", construction_and_finishes="T&G ceilings",
        method_and_working=["m"], opinion_of_value="GHS 1", assumptions=["a"],
    )
    text = "\n".join(x.text for x in Document(io.BytesIO(exports.valuation_report(p))).paragraphs)
    for needed in ("DRAFT", "Basis of value", "Scope of work", "Construction and finishes", "Assumptions"):
        assert needed in text
