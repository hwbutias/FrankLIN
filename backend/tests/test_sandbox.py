import base64
import importlib.util
from pathlib import Path

import pytest

path = Path(__file__).parents[2] / "sandbox" / "server.py"
spec = importlib.util.spec_from_file_location("sandbox_server", path)
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


def test_runs_code_with_inputs_and_returns_new_files():
    r = server.run("print(open('in.csv').read()); open('out.txt','w').write('hi')", {"../in.csv": base64.b64encode(b"a,b").decode()})
    assert r["exit_code"] == 0 and "a,b" in r["stdout"]
    assert {k: base64.b64decode(v) for k, v in r["files"].items()} == {"out.txt": b"hi"}


def test_errors_environment_and_symlinks(monkeypatch):
    monkeypatch.setenv("SECRET", "x")
    r = server.run("import os; os.symlink('/etc/passwd','leak'); print('SECRET' in os.environ); 1/0", {})
    assert r["exit_code"] == 1 and "ZeroDivisionError" in r["stderr"]
    assert "False" in r["stdout"] and r["files"] == {}


def test_timeout(monkeypatch):
    monkeypatch.setattr(server, "TIMEOUT", 1)
    assert server.run("import time; time.sleep(30)", {})["timed_out"]


def test_memory_limit():
    assert "MemoryError" in server.run("x = bytearray(3 * 1024**3)", {})["stderr"]
