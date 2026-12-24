import json
import runpy
from pathlib import Path

import pytest

from app.prompts import system_prompt
from app.tools import TOOLS, select_tools, tool_specs

JOBS = runpy.run_path(str(Path(__file__).parents[1] / "scripts" / "check_model.py"))["JOBS"]


@pytest.mark.parametrize("name,message,tool,_", JOBS)
def test_needed_tool_is_offered_and_prompt_is_small(name, message, tool, _):
    chosen = select_tools([message], has_documents=False)
    assert tool is None and not chosen or tool in chosen
    size = len(system_prompt("ghana", brief=True)) + len(json.dumps([[s.description, s.schema] for s in tool_specs(True, chosen)]))
    assert size < 8_000  # about 2,000 tokens


def test_follow_up_keeps_earlier_tools():
    first = "Value this by term and reversion"
    assert select_tools([first], has_documents=False) <= select_tools([first, "now at 9%"], has_documents=False)


def test_document_tools_need_documents():
    assert select_tools(["hello"], has_documents=True) == {"search_knowledge", "list_documents", "read_document"}
    assert select_tools(["hello"], has_documents=False) == set()


def test_unmatched_figures_get_python():
    assert select_tools(["split 900 between 7 people"], has_documents=False) == {"run_python"}


def test_property_named_title_survives():
    [spec] = [s for s in tool_specs(True) if s.name == "export_valuation_report"]
    assert "title" in spec.schema["properties"]["report"]["properties"]
    assert set(TOOLS) == {s.name for s in tool_specs(True)}


def test_length_rules_do_not_conflict():
    full, brief = system_prompt("ghana"), system_prompt("ghana", brief=True)
    assert "Show the key steps" in full and "Do not repeat or list the steps" not in full
    assert "Show the key steps" not in brief and "Do not repeat or list the steps" in brief
    assert "{" not in full + brief
