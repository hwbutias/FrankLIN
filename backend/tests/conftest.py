import json
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
import stub_models  # noqa: E402

from app import config, crypto, db  # noqa: E402

CLOUD_KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "GEMINI_API_KEY", "GOOGLE_API_KEY")


@pytest.fixture
def stub():
    server = stub_models.serve()
    yield server
    server.shutdown()


@pytest.fixture
def client(stub, tmp_path, monkeypatch):
    url = f"http://127.0.0.1:{stub.server_port}"
    for key in [*CLOUD_KEYS, *(k for k in os.environ if k.startswith("FRANKLIN_"))]:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(tmp_path)  # so a developer's .env is not read either
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", url)
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", url)
    monkeypatch.setenv("FRANKLIN_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FRANKLIN_OLLAMA_URL", url)
    for cached in (config.get_settings, crypto._fernet, db.engine):
        cached.cache_clear()
    from app.main import app

    with TestClient(app) as c:
        yield c
    db.engine().dispose()


@pytest.fixture
def cloud(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("GEMINI_API_KEY", "test")


@pytest.fixture
def chat(client):
    def send(message, conversation=None, local_only=False, **body):
        conversation = conversation or client.post("/conversations", json={"local_only": local_only}).json()["id"]
        r = client.post(f"/conversations/{conversation}/chat", json={"message": message, **body})
        assert r.status_code == 200, r.text
        events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
        return conversation, events

    return send


@pytest.fixture
def upload(client):
    def send(name, data, **form):
        return client.post("/documents", files={"file": (name, data)}, data=form)

    return send
