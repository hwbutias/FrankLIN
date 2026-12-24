import io
import json
import sqlite3

import pytest
from docx import Document

from app import config, db

CLOUD_PATHS = ("/v1", "/v1beta")


def cloud_requests(stub):
    return [p for p, _ in stub.requests if p.startswith(CLOUD_PATHS)]


def kinds(events):
    return [e["type"] for e in events]


def text(events):
    return "".join(e["text"] for e in events if e["type"] == "text")


@pytest.mark.parametrize("model", ["local", "claude", "gemini"])
def test_tool_loop_on_every_provider(chat, cloud, stub, client, model):
    cid, events = chat("value this", model=model)
    assert events[0]["provider"] == model
    assert "1250000" in text(events), events
    assert kinds(events)[-1] == "done"
    [tool] = [e for e in events if e["type"] == "tool"]
    assert not tool["is_error"]
    user, reply = client.get(f"/conversations/{cid}/messages").json()
    assert reply["content"] == text(events).strip() and reply["provider"] == model


def test_opaque_reasoning_is_replayed(chat, cloud, stub):
    chat("value this", model="claude")
    second = [b for p, b in stub.requests if p.startswith("/v1/messages")][1]
    assert second["messages"][1]["content"][0]["signature"] == "sig"
    assert second["system"][0]["cache_control"] == {"type": "ephemeral"}
    chat("value this", model="gemini")
    second = [b for p, b in stub.requests if "streamGenerateContent" in p][1]
    assert second["contents"][1]["parts"][0]["thoughtSignature"] == "c2ln"


def test_cached_tokens_reported(chat, cloud):
    _, events = chat("value this", model="claude")
    assert events[-1] == {"type": "done", "input_tokens": 220, "cached_tokens": 200, "output_tokens": 40}


def test_history_prefix_is_stable(chat, cloud, stub):
    cid, _ = chat("value this", model="claude")
    chat("value again", conversation=cid, model="claude")
    bodies = [b for p, b in stub.requests if p.startswith("/v1/messages")]
    assert bodies[2]["messages"][0] == bodies[0]["messages"][0] and bodies[2]["system"] == bodies[0]["system"]


def test_auto_falls_back_before_any_output(chat, cloud, stub):
    stub.fail.add("/v1/messages")
    _, events = chat("dcf value")
    assert [e["provider"] for e in events if e["type"] == "route"] == ["claude", "gemini"]
    assert events[-1]["type"] == "done"


def test_local_only_never_falls_back_to_cloud(chat, cloud, stub):
    stub.fail.add("/api/chat")
    _, events = chat("dcf value", local_only=True)
    assert events[-1]["type"] == "error"
    assert not cloud_requests(stub)


def test_local_only_is_one_way_and_refuses_cloud(client, cloud, stub):
    cid = client.post("/conversations", json={"local_only": True}).json()["id"]
    assert client.patch(f"/conversations/{cid}", json={"local_only": False}).status_code == 409
    r = client.post(f"/conversations/{cid}/chat", json={"message": "hi", "model": "claude"})
    assert r.status_code == 409 and not cloud_requests(stub)


def test_confidential_documents_stay_out_of_cloud_capable_conversations(client, chat, upload, stub, cloud):
    doc = upload("ssnit.txt", b"Ridge office rent roll secret", confidential="true").json()
    cid = client.post("/conversations", json={}).json()["id"]
    r = client.post(f"/conversations/{cid}/chat", json={"message": "hi", "document_ids": [doc["id"]]})
    assert r.status_code == 409
    kb, args = client.app.state.knowledge, ("personal", "Ridge office rent roll")
    assert client.portal.call(lambda: kb.search(*args, allow_confidential=False)) == []
    assert client.portal.call(lambda: kb.search(*args, allow_confidential=True))[0]["document"] == "ssnit.txt"
    chat("summarise", local_only=True, document_ids=[doc["id"]])
    assert "rent roll secret" in stub.requests[-1][1]["messages"][-1]["content"]


def test_tools_refuse_confidential_and_foreign_documents(client, upload):
    from app.providers import ToolCall
    from app.tools import ToolContext, run_tool

    doc = upload("a.txt", b"hidden figures", confidential="true").json()["id"]

    def read(tenant, allowed):
        ctx = ToolContext(tenant, "c", allowed, client.app.state.knowledge, "")
        return client.portal.call(run_tool, ToolCall("1", "read_document", {"document_id": doc}), ctx)

    assert read("personal", False).is_error and read("someone-else", True).is_error
    assert "hidden figures" in read("personal", True).content


def test_uploads_with_personal_ids_become_confidential(upload):
    r = upload("lease.txt", b"Tenant card GHA-123456789-0").json()
    assert r["confidential"] and r["marked_confidential_automatically"]


def test_search_ranks_and_cites(client, upload):
    pages = "[Page 1]\n" + "general notes " * 150 + "\n[Page 2]\nAdum office sale evidence at 2500 per square metre\n" + "filler words " * 100
    upload("kumasi.txt", pages.encode(), category="comparables")
    upload("other.txt", b"Cooking recipes for jollof rice")
    kb = client.app.state.knowledge
    [top, *_] = client.portal.call(lambda: kb.search("personal", "Adum office sale evidence", allow_confidential=False))
    assert top["document"] == "kumasi.txt" and "Adum" in top["passage"]
    assert client.portal.call(lambda: kb.search("other", "Adum office", allow_confidential=True)) == []


def test_docx_upload_and_bad_files(upload):
    buffer = io.BytesIO()
    d = Document()
    d.add_paragraph("Hello")
    d.save(buffer)
    assert upload("a.docx", buffer.getvalue()).status_code == 201
    assert upload("a.pdf", b"not a pdf").status_code == 422
    assert upload("a.exe", b"x").status_code == 422
    assert upload("a.txt", b"  ").status_code == 422


def test_failed_indexing_leaves_nothing_behind(client, upload, stub):
    stub.fail.add("/api/embed")
    assert upload("a.txt", b"text").status_code == 503
    assert client.get("/documents").json() == []


def test_content_is_encrypted_at_rest(chat, upload, tmp_path):
    upload("private-name.txt", b"plaintext-marker")
    chat("another-marker")
    raw = b"".join(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())
    for secret in (b"plaintext-marker", b"another-marker", b"private-name"):
        assert secret not in raw
    assert sqlite3.connect(tmp_path / "franklin.db").execute("select count(*) from documents").fetchone() == (1,)


def test_too_long_for_every_model_is_an_error_not_truncation(chat, stub):
    _, events = chat("x" * 200_000, local_only=True)
    assert events[-1]["type"] == "error" and "too long" in events[-1]["message"]
    assert not stub.requests


def test_invalid_tool_input_goes_back_to_model(client):
    from app.providers import ToolCall
    from app.tools import ToolContext, run_tool

    ctx = ToolContext("personal", "c", False, client.app.state.knowledge, "")
    for args in ({"net_income": 1}, {"net_income": 1, "cap_rate": 0}, "nonsense"):
        r = client.portal.call(run_tool, ToolCall("1", "value_by_direct_capitalisation", args), ctx)
        assert r.is_error and "Invalid input" in r.content
    assert client.portal.call(run_tool, ToolCall("1", "run_python", {"code": "1"}), ctx).is_error


def test_artifacts_download_and_tenant_scope(client):
    from app.providers import ToolCall
    from app.tools import ToolContext, run_tool

    cid = client.post("/conversations", json={}).json()["id"]
    ctx = ToolContext("personal", cid, False, client.app.state.knowledge, "")
    args = {"filename": "../../Adum – DCF", "currency": "GHS", "dcf": {"cash_flows": [1, 2], "discount_rate": 10, "terminal_method": "none"}}
    assert not client.portal.call(run_tool, ToolCall("1", "export_dcf_model", args), ctx).is_error
    [event] = ctx.events
    assert event["name"] == "Adum – DCF.xlsx"
    r = client.get(f"/artifacts/{event['id']}")
    assert r.content[:2] == b"PK" and r.headers["content-disposition"].startswith("attachment")
    with db.session() as s:
        assert db.get_owned(s, db.Artifact, "someone-else", event["id"]) is None
    assert client.delete(f"/conversations/{cid}").status_code == 204
    assert client.get(f"/artifacts/{event['id']}").status_code == 404


def test_api_token(client, monkeypatch):
    monkeypatch.setattr(config.get_settings(), "api_token", "s3cret")
    assert client.get("/conversations").status_code == 401
    assert client.get("/conversations", headers={"Authorization": "Bearer s3cret"}).status_code == 200


def test_tool_schemas_have_no_refs():
    from app.tools import tool_specs

    assert "$ref" not in json.dumps([s.schema for s in tool_specs(True)])
