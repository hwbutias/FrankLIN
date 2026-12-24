"""Tools offered to every model. Inputs are validated here, whichever model sent them."""

import base64
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import PurePath

import httpx
from pydantic import BaseModel, Field, ValidationError

from .db import Artifact, Document, get_owned, session
from .engines import exports, finance, tax, valuation
from .providers import ToolCall, ToolResult, ToolSpec
from .rag import KnowledgeBase, RetrievalError, visible_documents


@dataclass
class ToolContext:
    tenant_id: str
    conversation_id: str
    # True only in Local-Only conversations, whose history can never reach a cloud model.
    allow_confidential: bool
    knowledge: KnowledgeBase
    sandbox_url: str
    page_chars: int = 20_000  # most document text one tool call may return
    events: list[dict] = field(default_factory=list)  # drained by the orchestrator

    def save_artifact(self, name: str, blob: bytes) -> str:
        name = PurePath(name.replace("\\", "/")).name[:150] or "file"
        with session() as db:
            row = Artifact(tenant_id=self.tenant_id, conversation_id=self.conversation_id, name=name, blob=blob)
            db.add(row)
            db.commit()
            self.events.append({"type": "artifact", "id": row.id, "name": name})
        return f"Created {name}. The user can already see its download link."


class ToolError(Exception):
    """Reported back to the model so it can correct itself."""


class SearchKnowledge(BaseModel):
    query: str = Field(min_length=2)
    category: str | None = Field(None, description="Only search one category, as shown by list_documents")


class ListDocuments(BaseModel):
    """No inputs."""


class ReadDocument(BaseModel):
    document_id: str
    offset: int = Field(0, ge=0, description="Character to start from")


class ExportComparison(BaseModel):
    filename: str
    currency: str
    valuation: valuation.SalesComparison


class ExportDcf(BaseModel):
    filename: str
    currency: str
    dcf: finance.Dcf


class ExportWorkbook(BaseModel):
    filename: str
    workbook: exports.WorkbookSpec


class ExportReport(BaseModel):
    filename: str
    report: exports.ReportSpec


class RunPython(BaseModel):
    code: str = Field(max_length=100_000)
    document_ids: list[str] = Field([], max_length=10, description="Uploaded files to place in the working directory")


async def _search(p: SearchKnowledge, ctx: ToolContext) -> dict:
    try:
        hits = await ctx.knowledge.search(
            ctx.tenant_id, p.query, allow_confidential=ctx.allow_confidential, category=p.category
        )
    except RetrievalError as e:
        raise ToolError(str(e)) from e
    for h in hits:
        ctx.events.append({"type": "citation", "document_id": h["document_id"], "document": h["document"], "location": h["location"]})
    return {"passages": hits}


async def _list(_: ListDocuments, ctx: ToolContext) -> dict:
    docs = visible_documents(ctx.tenant_id, ctx.allow_confidential)
    return {"documents": [{"document_id": d.id, "name": d.name, "category": d.category} for d in docs]}


def _load(ctx: ToolContext, db, document_id: str) -> Document:
    doc = get_owned(db, Document, ctx.tenant_id, document_id)
    if doc is None or (doc.confidential and not ctx.allow_confidential):
        raise ToolError(f"No document {document_id!r} is available in this conversation")
    return doc


async def _read(p: ReadDocument, ctx: ToolContext) -> dict:
    size = ctx.page_chars
    with session() as db:
        doc = _load(ctx, db, p.document_id)
        end = p.offset + size
        return {
            "name": doc.name,
            "text": doc.text[p.offset : end],
            "next_offset": end if end < len(doc.text) else None,
            "length": len(doc.text),
        }


async def _run_python(p: RunPython, ctx: ToolContext) -> dict:
    files = {}
    with session() as db:
        for document_id in p.document_ids:
            doc = _load(ctx, db, document_id)
            files[doc.name] = base64.b64encode(doc.blob).decode()
    try:
        async with httpx.AsyncClient(timeout=150, trust_env=False) as client:
            response = await client.post(f"{ctx.sandbox_url}/run", json={"code": p.code, "files": files})
            result = response.raise_for_status().json()
    except httpx.HTTPError as e:
        raise ToolError("The Python sandbox is unavailable") from e
    saved = [ctx.save_artifact(name, base64.b64decode(data)) for name, data in result.pop("files", {}).items()]
    return {**result, "files": saved}


def _exporter(suffix: str, build: Callable[[BaseModel], bytes]):
    async def run(p, ctx: ToolContext) -> str:
        return ctx.save_artifact(p.filename.removesuffix(suffix) + suffix, build(p))

    return run


def _pure(fn: Callable[[BaseModel], dict]):
    async def run(p, _ctx: ToolContext) -> dict:
        return fn(p)

    return run


@dataclass(frozen=True)
class Tool:
    description: str
    params: type[BaseModel]
    run: Callable[[BaseModel, ToolContext], Awaitable[dict | str]]
    # Words in a request that make this tool relevant to a small model (see select_tools).
    cue: str


TOOLS: dict[str, Tool] = {
    "search_knowledge": Tool(
        "Search the user's uploaded documents (past reports, comparables, standards, regulations) and return passages to cite.",
        SearchKnowledge,
        _search,
        cue=r"(?!)",
    ),
    "list_documents": Tool("List the user's uploaded documents and their categories.", ListDocuments, _list,
        cue=r"(?!)",
    ),
    "read_document": Tool("Read an uploaded document in full, one part at a time.", ReadDocument, _read,
        cue=r"(?!)",
    ),
    "value_by_sales_comparison": Tool(
        "Direct sales comparison with an adjustment grid. Returns the reconciled rate, value and working.",
        valuation.SalesComparison,
        _pure(valuation.sales_comparison),
        cue=r"\bcomparab|\bcomparison|\bsold for",
    ),
    "value_by_direct_capitalisation": Tool(
        "Capitalise a stabilised net income in perpetuity.", valuation.DirectCapitalisation, _pure(valuation.direct_capitalisation),
        cue=r"\bcapitali[sz]|\bcap(itali[sz]ation)? rate|\bperpetuity|\byield",
    ),
    "value_by_term_and_reversion": Tool(
        "Term and reversion income capitalisation.", valuation.TermAndReversion, _pure(valuation.term_and_reversion),
        cue=r"\breversion|\breverting|\bpassing rent",
    ),
    "value_by_hardcore_layer": Tool(
        "Hardcore/layer (top-slice) income capitalisation for a reversionary property.",
        valuation.HardcoreLayer,
        _pure(valuation.hardcore_layer),
        cue=r"\bhardcore|\blayer|\btop.?slice",
    ),
    "value_by_replacement_cost": Tool(
        "Cost approach: depreciated replacement cost plus land.",
        valuation.DepreciatedReplacementCost,
        _pure(valuation.depreciated_replacement_cost),
        cue=r"\bdrc\b|\breplacement cost|\bcost approach|\bdepreciat",
    ),
    "value_by_residual": Tool("Residual method for development land.", valuation.Residual, _pure(valuation.residual),
        cue=r"\bresidual|\bgdv\b|\bdevelopment (land|value|site)",
    ),
    "calculate_npv_irr": Tool("NPV and every IRR of a series of cash flows.", finance.CashFlows, _pure(finance.npv_irr),
        cue=r"\bnpv\b|\birr\b|\bpresent value|\brate of return",
    ),
    "calculate_dcf": Tool("DCF value with an optional terminal value, for a property or a business.", finance.Dcf, _pure(finance.dcf),
        cue=r"\bdcf\b|\bdiscount",
    ),
    "calculate_wacc": Tool("Weighted average cost of capital.", finance.Wacc, _pure(finance.wacc),
        cue=r"\bwacc\b|\bcost of (capital|equity|debt)",
    ),
    "lookup_ghana_rates": Tool(
        "The register of Ghana tax and levy rates, with sources. The only permitted origin for such rates.",
        tax.RateLookup,
        _pure(tax.lookup_rates),
        cue=r"\b(tax|vat|levy|levies|duty|ssnit|paye|gra|withholding|nhil|getfund)\b",
    ),
    "calculate_ghana_vat": Tool("VAT, NHIL and GETFund levy on a price.", tax.IndirectTax, _pure(tax.indirect_tax),
        cue=r"\bvat\b|\bnhil\b|\bgetfund\b|\binvoice",
    ),
    "calculate_ghana_stamp_duty": Tool("Stamp duty on a conveyance of land in Ghana.", tax.StampDuty, _pure(tax.stamp_duty),
        cue=r"\bstamp",
    ),
    "export_comparison_grid": Tool(
        "Create an Excel sales comparison grid with live formulas.",
        ExportComparison,
        _exporter(".xlsx", lambda p: exports.comparison_workbook(p.valuation, p.currency)),
        cue=r"\bgrid\b|\bcomparab.*\b(excel|spreadsheet|workbook)|\b(excel|spreadsheet|workbook)\b.*\bcomparab",
    ),
    "export_dcf_model": Tool(
        "Create an Excel DCF model with live formulas.",
        ExportDcf,
        _exporter(".xlsx", lambda p: exports.dcf_workbook(p.dcf, p.currency)),
        cue=r"\b(dcf|discount).*\b(excel|spreadsheet|workbook|model)|\b(excel|spreadsheet|workbook|model)\b.*\b(dcf|discount)",
    ),
    "export_workbook": Tool(
        "Create any other Excel workbook, such as financial statements, a budget or a BoQ. Use formulas for every derived figure.",
        ExportWorkbook,
        _exporter(".xlsx", lambda p: exports.generic_workbook(p.workbook)),
        cue=r"\bexcel|\bspreadsheet|\bworkbook|\bxlsx|\bbudget|\bboq\b|\bbill of quantities",
    ),
    "export_valuation_report": Tool(
        "Create a structured Word valuation report. Run the calculations first.",
        ExportReport,
        _exporter(".docx", lambda p: exports.valuation_report(p.report)),
        cue=r"\breport\b|\bword\b.*\bdoc|\.docx",
    ),
    "run_python": Tool(
        "Run Python in an isolated sandbox with no network (numpy, pandas, scipy, statsmodels, matplotlib, openpyxl). "
        "Print results. Files written to the working directory are given to the user. Nothing persists between calls.",
        RunPython,
        _run_python,
        cue=r"\bpython|\bregress|\barima|\bforecast|\bstatistic|\bchart|\bplot|\bgraph|\bsimulat",
    ),
}


DOCUMENT_TOOLS = ("search_knowledge", "list_documents", "read_document")


def select_tools(requests: list[str], *, has_documents: bool) -> set[str]:
    """The tools worth showing a small local model.

    A laptop reads roughly 50-100 tokens a second, so describing every tool costs
    minutes per message. All the user's requests in the conversation count, so the
    set only grows and the model's cached prompt stays usable on follow-ups.
    """
    text = "\n".join(requests)
    chosen = {name for name, tool in TOOLS.items() if re.search(tool.cue, text, re.IGNORECASE)}
    if has_documents:
        chosen.update(DOCUMENT_TOOLS)
    else:
        chosen.difference_update(DOCUMENT_TOOLS)
    if re.search(r"\d.*\d", text) and chosen <= set(DOCUMENT_TOOLS):
        chosen.add("run_python")  # figures, but no dedicated tool: still do not guess
    return chosen


def _compact(node, defs: dict):
    """Expand $ref, which not every backend resolves, and drop pydantic's redundant titles."""
    if isinstance(node, dict):
        if "$ref" in node:
            return _compact(defs[node["$ref"].rsplit("/", 1)[1]], defs)
        # A property may itself be called "title"; only the string annotation goes.
        return {
            k: _compact(v, defs) for k, v in node.items() if k != "$defs" and not (k == "title" and isinstance(v, str))
        }
    if isinstance(node, list):
        return [_compact(v, defs) for v in node]
    return node


def tool_specs(sandbox: bool, only: set[str] | None = None) -> list[ToolSpec]:
    specs = []
    for name, tool in TOOLS.items():
        if (name == "run_python" and not sandbox) or (only is not None and name not in only):
            continue
        schema = tool.params.model_json_schema()
        specs.append(ToolSpec(name, tool.description, _compact(schema, schema.get("$defs", {}))))
    return specs


async def run_tool(call: ToolCall, ctx: ToolContext) -> ToolResult:
    tool = TOOLS.get(call.name)
    if tool is None or (call.name == "run_python" and not ctx.sandbox_url):
        return ToolResult(call, f"There is no tool named {call.name!r}", True)
    try:
        output = await tool.run(tool.params.model_validate(call.args), ctx)
    except ValidationError as e:
        problems = [f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors(include_url=False)]
        return ToolResult(call, "Invalid input. " + "; ".join(problems), True)
    except (ToolError, ValueError, OverflowError, ZeroDivisionError) as e:
        return ToolResult(call, str(e), True)
    return ToolResult(call, output if isinstance(output, str) else json.dumps(output, ensure_ascii=False))
