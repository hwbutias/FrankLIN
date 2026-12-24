"""Runs untrusted Python. Isolation comes from the container (see docker-compose.yml):
no route to the internet, read-only root, no capabilities, non-root, memory and
process limits. The rlimits here only stop one run from starving the next.

Runs share a user ID, so before serving several tenants each run needs its own
container or microVM.
"""

import base64
import json
import os
import resource
import signal
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

TIMEOUT = int(os.environ.get("SANDBOX_TIMEOUT", "120"))
MAX_OUTPUT = 50_000
MAX_FILES_BYTES = 50 * 1024 * 1024
MAX_BODY = 600 * 1024 * 1024


def _limits():
    resource.setrlimit(resource.RLIMIT_CPU, (TIMEOUT, TIMEOUT))
    resource.setrlimit(resource.RLIMIT_AS, (2 * 1024**3, 2 * 1024**3))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_FILES_BYTES, MAX_FILES_BYTES))


def _tail(path: Path) -> str:
    with path.open("rb") as f:
        f.seek(max(path.stat().st_size - MAX_OUTPUT, 0))
        return f.read().decode(errors="replace")


def run(code: str, files: dict[str, str]) -> dict:
    with tempfile.TemporaryDirectory() as root:
        work = Path(root, "work")
        work.mkdir()
        inputs = set()
        for name, data in files.items():
            safe = Path(name).name
            (work / safe).write_bytes(base64.b64decode(data))
            inputs.add(safe)
        script, out, err = Path(root, "main.py"), Path(root, "out"), Path(root, "err")
        script.write_text(code)
        env = {"PATH": os.environ["PATH"], "HOME": root, "MPLBACKEND": "Agg", "MPLCONFIGDIR": root, "OPENBLAS_NUM_THREADS": "2"}
        with out.open("wb") as o, err.open("wb") as e:
            process = subprocess.Popen(
                [sys.executable, str(script)],
                cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=o, stderr=e, preexec_fn=_limits, start_new_session=True,
            )
            timed_out = False
            try:
                process.wait(TIMEOUT)
            except subprocess.TimeoutExpired:
                timed_out = True
            try:  # also ends any children the script left behind
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
        produced, skipped, total = {}, [], 0
        for path in sorted(work.iterdir()):
            if path.name in inputs or path.is_symlink() or not path.is_file():
                continue
            size = path.stat().st_size
            if len(produced) >= 20 or total + size > MAX_FILES_BYTES:
                skipped.append(path.name)
                continue
            total += size
            produced[path.name] = base64.b64encode(path.read_bytes()).decode()
        return {
            "exit_code": process.returncode,
            "timed_out": timed_out,
            "stdout": _tail(out),
            "stderr": _tail(err),
            "files": produced,
            "files_skipped_over_limit": skipped,
        }


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        if self.path != "/run" or length > MAX_BODY:
            return self.send_error(400)
        body = json.loads(self.rfile.read(length))
        result = json.dumps(run(body["code"], body.get("files", {}))).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(result)))
        self.end_headers()
        self.wfile.write(result)

    def log_message(self, *args):  # code and data are private; keep them out of logs
        pass


if __name__ == "__main__":
    # One run at a time: each may use most of the container's memory.
    HTTPServer((os.environ.get("SANDBOX_HOST", "0.0.0.0"), 8001), Handler).serve_forever()
