"""Excel workbooks with live formulas, and Word valuation reports."""

import io
import re
from typing import Literal

from docx import Document as Docx
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import BaseModel, Field

from .finance import Dcf
from .valuation import SalesComparison

INPUT = Font(color="0000FF")  # convention: blue = hard-coded input, black = formula
BOLD = Font(bold=True)
HEAD = PatternFill("solid", fgColor="DDE6E3")
MONEY, PERCENT = "#,##0.00", "0.00%"


def _finish(wb: Workbook) -> bytes:
    for ws in wb:
        for column in ws.columns:
            width = max((len(str(c.value)) for c in column if c.value is not None and not str(c.value).startswith("=")), default=8)
            ws.column_dimensions[get_column_letter(column[0].column)].width = min(max(width + 2, 14), 60)
    wb.calculation.fullCalcOnLoad = True
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _put(ws, ref: str, value, fmt: str | None = None, font: Font | None = None, text: bool = False):
    cell = ws[ref]
    cell.value = value
    if text:
        cell.data_type = "s"  # a name like "=x" must stay text, not become a formula
    if fmt:
        cell.number_format = fmt
    if font:
        cell.font = font


def comparison_workbook(p: SalesComparison, currency: str) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Adjustment grid"
    factors = list(dict.fromkeys(a.factor for c in p.comparables for a in c.adjustments))
    first, last = "B", get_column_letter(1 + len(p.comparables))
    labels = ["Comparable", "Source", f"Price ({currency})", f"Area ({p.area_unit})", "Unit rate"]
    labels += [f"Adj: {f}" for f in factors]
    labels += ["Net adjustment", "Gross adjustment", "Adjusted rate", "Weight"]
    for row, label in enumerate(labels, 1):
        _put(ws, f"A{row}", label, font=BOLD, text=True)
    adj0, adj1 = 6, 5 + len(factors)
    net, gross, adjusted, weight = adj1 + 1, adj1 + 2, adj1 + 3, adj1 + 4
    for i, c in enumerate(p.comparables):
        col = get_column_letter(2 + i)
        _put(ws, f"{col}1", c.name, font=BOLD, text=True)
        _put(ws, f"{col}2", c.source, text=True)
        _put(ws, f"{col}3", c.price, MONEY, INPUT)
        _put(ws, f"{col}4", c.area, "#,##0.00", INPUT)
        _put(ws, f"{col}5", f"={col}3/{col}4", MONEY)
        for j, factor in enumerate(factors):
            total = sum(a.percent for a in c.adjustments if a.factor == factor)
            _put(ws, f"{col}{adj0 + j}", total / 100, PERCENT, INPUT)
        span = f"{col}{adj0}:{col}{adj1}"
        _put(ws, f"{col}{net}", f"=SUM({span})" if factors else 0, PERCENT)
        _put(ws, f"{col}{gross}", f"=SUMPRODUCT(ABS({span}))" if factors else 0, PERCENT)
        _put(ws, f"{col}{adjusted}", f"={col}5*(1+{col}{net})", MONEY)
        _put(ws, f"{col}{weight}", c.weight, "0.00", INPUT)
    for cell in ws[1]:
        cell.fill = HEAD
    r = weight + 2
    weights = f"{first}{weight}:{last}{weight}"
    _put(ws, f"A{r}", "Reconciled rate", font=BOLD)
    _put(ws, f"B{r}", f"=SUMPRODUCT({first}{adjusted}:{last}{adjusted},{weights})/SUM({weights})", MONEY)
    _put(ws, f"A{r + 1}", f"Subject area ({p.area_unit})", font=BOLD)
    _put(ws, f"B{r + 1}", p.subject_area, "#,##0.00", INPUT)
    _put(ws, f"A{r + 2}", f"Market value ({currency})", font=BOLD)
    _put(ws, f"B{r + 2}", f"=B{r}*B{r + 1}", MONEY, BOLD)
    ws.freeze_panes = "B2"
    return _finish(wb)


def dcf_workbook(p: Dcf, currency: str) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "DCF"
    n = len(p.cash_flows)
    last = get_column_letter(1 + n)
    _put(ws, "A1", f"Discounted cash flow ({currency})", font=BOLD)
    _put(ws, "A2", "Discount rate")
    _put(ws, "B2", p.discount_rate / 100, PERCENT, INPUT)
    _put(ws, "A5", "Year", font=BOLD)
    _put(ws, "A6", "Net cash flow")
    _put(ws, "A7", "Discount factor")
    _put(ws, "A8", "Present value")
    for t, cf in enumerate(p.cash_flows, 1):
        col = get_column_letter(1 + t)
        _put(ws, f"{col}5", t, "0", BOLD)
        _put(ws, f"{col}6", cf, MONEY, INPUT)
        _put(ws, f"{col}7", f"=1/(1+$B$2)^{col}5", "0.0000")
        _put(ws, f"{col}8", f"={col}6*{col}7", MONEY)
    if p.terminal_method == "growth":
        _put(ws, "A3", "Terminal growth")
        _put(ws, "B3", p.terminal_growth / 100, PERCENT, INPUT)
        terminal = f"={last}6*(1+B3)/(B2-B3)"
    elif p.terminal_method == "exit_yield":
        _put(ws, "A3", "Exit yield")
        _put(ws, "B3", p.exit_yield / 100, PERCENT, INPUT)
        _put(ws, "A4", "Exit income")
        _put(ws, "B4", f"={last}6" if p.exit_income is None else p.exit_income, MONEY)
        terminal = "=B4/B3"
    else:
        terminal = 0
    rows = [
        ("Sum of present values", f"=SUM(B8:{last}8)"),
        ("Terminal value", terminal),
        ("PV of terminal value", f"=B11*{last}7"),
        ("Value", "=B10+B12"),
    ]
    if p.net_debt is not None:
        rows += [("Net debt", p.net_debt), ("Equity value", "=B13-B14")]
    for row, (label, value) in enumerate(rows, 10):
        _put(ws, f"A{row}", label, font=BOLD)
        _put(ws, f"B{row}", value, MONEY)
    return _finish(wb)


class SheetSpec(BaseModel):
    name: str = Field(min_length=1, max_length=31, pattern=r"^[^\[\]:*?/\\']+$")
    rows: list[list[str | float | None]] = Field(
        max_length=5000, description='Rows from A1. Strings starting with "=" are Excel formulas, e.g. "=SUM(B2:B9)"'
    )


class WorkbookSpec(BaseModel):
    sheets: list[SheetSpec] = Field(min_length=1, max_length=20)


# Functions and syntax that reach outside the workbook when it is opened.
_EXTERNAL = re.compile(r"WEBSERVICE|FILTERXML|IMPORTDATA|HYPERLINK|IMAGE\s*\(|RTD\s*\(|DDE|CALL\s*\(|REGISTER|\||\[|://", re.I)


def generic_workbook(p: WorkbookSpec) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for spec in p.sheets:
        ws = wb.create_sheet(spec.name)
        for r, row in enumerate(spec.rows, 1):
            for c, value in enumerate(row, 1):
                if isinstance(value, str) and value.startswith("=") and _EXTERNAL.search(value):
                    raise ValueError(f"formula in {spec.name} row {r} reaches outside the workbook: {value[:80]}")
                cell = ws.cell(r, c, value)
                if r == 1:
                    cell.font, cell.fill = BOLD, HEAD
                elif isinstance(value, (int, float)):
                    cell.font = INPUT
    return _finish(wb)


class ReportSection(BaseModel):
    heading: str
    paragraphs: list[str]


class ReportSpec(BaseModel):
    title: str
    client: str
    property_description: str
    purpose: str
    basis_of_value: Literal["Market Value", "Forced Sale Value", "Market Value and Forced Sale Value", "Fair Value", "Investment Value"]
    valuation_date: str
    scope_of_work: str
    construction_and_finishes: str
    method_and_working: list[str] = Field(description="Method, then the steps returned by the calculation tools")
    opinion_of_value: str = Field(description="Figure, currency and words. Must match a calculation tool result.")
    assumptions: list[str]
    other_sections: list[ReportSection] = []


def valuation_report(p: ReportSpec) -> bytes:
    doc = Docx()
    doc.add_heading(p.title, 0)
    note = doc.add_paragraph()
    note.add_run("DRAFT. Not a valuation until reviewed and signed by a qualified valuer.").bold = True
    sections = [
        ("Client", [p.client]),
        ("Purpose of valuation", [p.purpose]),
        ("Basis of value", [p.basis_of_value]),
        ("Valuation date", [p.valuation_date]),
        ("Scope of work", [p.scope_of_work]),
        ("Property description", [p.property_description]),
        ("Construction and finishes", [p.construction_and_finishes]),
        *((s.heading, s.paragraphs) for s in p.other_sections),
        ("Valuation method and working", p.method_and_working),
        ("Opinion of value", [p.opinion_of_value]),
    ]
    for number, (heading, paragraphs) in enumerate(sections, 1):
        doc.add_heading(f"{number}. {heading}", 1)
        for text in paragraphs:
            doc.add_paragraph(text)
    doc.add_heading(f"{len(sections) + 1}. Assumptions and limiting conditions", 1)
    for text in p.assumptions:
        doc.add_paragraph(text, style="List Bullet")
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
