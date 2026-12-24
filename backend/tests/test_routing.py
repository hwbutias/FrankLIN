import pytest
from pydantic import ValidationError

from app.config import Settings
from app.routing import route


def go(prompt, context=None, **kw):
    kw = {"local_only": False, "choice": "auto", "local_limit": 20_000} | kw
    return route(prompt, context or prompt, **kw).providers


def test_routes():
    assert go("Draft a polite reminder email")[0] == "local"
    assert go("Reconcile the DCF against the comparables")[0] == "claude"
    assert go("Summarise", "x" * 90_000)[0] == "claude"
    assert go("Summarise", "x" * 900_000)[0] == "gemini"


def test_local_only_beats_everything():
    assert go("Refactor this code", "x" * 900_000, local_only=True, choice="claude") == ("local",)


def test_personal_ids_never_auto_route_to_cloud():
    assert go("Value this", "Tenant GHA-123456789-0") == ("local",)
    assert go("Value this", "SSNIT C012345678901") == ("local",)


def test_choice_has_no_silent_fallback():
    assert go("hi", choice="gemini") == ("gemini",)


@pytest.mark.parametrize("name", ["gpt-oss:120b-cloud", "qwen3-coder:480b-cloud", "x:cloud"])
def test_ollama_cloud_models_refused(name):
    with pytest.raises(ValidationError):
        Settings(local_model=name)
