"""Wire-level stand-ins for Ollama, the Claude API and the Gemini API.

Each asks for one direct-capitalisation tool call when the user's message
mentions "value", then answers with the tool's output. Also runnable by hand:
    python tests/stub_models.py 11434
"""

import json
import re
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ARGS = {"net_income": 100000, "cap_rate": 8}
TOOL = "value_by_direct_capitalisation"


def embed(text: str) -> list[float]:
    """Bag of words hashed into 256 buckets: crude, but similar texts land close."""
    v = [0.0] * 256
    for word in re.findall(r"\w+", text.lower().split(": ", 1)[-1]):
        v[zlib.crc32(word.encode()) % 256] += 1
    return v


class Stub(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def _send(self, body: str, kind="application/json", status=200):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        self._send(json.dumps({"models": [{"name": "qwen3:4b-instruct"}, {"name": "nomic-embed-text:latest"}]}))

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, body))
        if self.path.split("?")[0] in self.server.fail:
            return self._send('{"type":"error","error":{"type":"invalid_request_error","message":"stub failure"}}', status=400)
        if self.path == "/api/embed":
            return self._send(json.dumps({"embeddings": [embed(t) for t in body["input"]]}))
        if self.path == "/api/chat":
            return self._ollama(body)
        if self.path.startswith("/v1/messages"):
            return self._claude(body)
        return self._gemini(body)

    def _ollama(self, body):
        last = body["messages"][-1]
        if last["role"] == "tool":
            lines = [{"message": {"content": "Result: "}}, {"message": {"content": last["content"][:200]}}]
        elif "value" in last["content"].rsplit("\n", 1)[-1]:
            lines = [{"message": {"content": "", "tool_calls": [{"function": {"name": TOOL, "arguments": ARGS}}]}}]
        else:
            lines = [{"message": {"content": "Hello from "}}, {"message": {"content": "the local model."}}]
        lines.append({"message": {"content": ""}, "done": True, "done_reason": "stop", "prompt_eval_count": 10, "eval_count": 5})
        if "slowly" not in last["content"]:
            return self._send("\n".join(map(json.dumps, lines)), "application/x-ndjson")
        self.send_response(200)
        self.end_headers()
        words = [{"message": {"content": f"word{i} "}} for i in range(20)]
        for line in words + lines[-1:]:
            self.wfile.write(json.dumps(line).encode() + b"\n")
            self.wfile.flush()
            time.sleep(self.server.delay)

    def _claude(self, body):
        content = body["messages"][-1]["content"]
        done = isinstance(content, list) and content[0]["type"] == "tool_result"
        events = [
            {"type": "message_start", "message": {
                "id": "msg_1", "type": "message", "role": "assistant", "model": body["model"], "content": [],
                "stop_reason": None, "stop_sequence": None,
                "usage": {"input_tokens": 7, "output_tokens": 1, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 3}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": "", "signature": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "sig"}},
            {"type": "content_block_stop", "index": 0},
        ]
        if done:
            events += [
                {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
                {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Result: " + content[0]["content"][:200]}},
            ]
        else:
            events += [
                {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "toolu_1", "name": TOOL, "input": {}}},
                {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": json.dumps(ARGS)}},
            ]
        events += [
            {"type": "content_block_stop", "index": 1},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn" if done else "tool_use", "stop_sequence": None}, "usage": {"output_tokens": 20}},
            {"type": "message_stop"},
        ]
        self._send("".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events), "text/event-stream")

    def _gemini(self, body):
        part = body["contents"][-1]["parts"][0]
        if "functionResponse" in part:
            reply = {"text": "Result: " + part["functionResponse"]["response"]["output"][:200]}
        else:
            reply = {"functionCall": {"name": TOOL, "args": ARGS}, "thoughtSignature": "c2ln"}
        chunk = {
            "candidates": [{"content": {"role": "model", "parts": [reply]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5},
        }
        self._send(f"data: {json.dumps(chunk)}\n\n", "text/event-stream")


def serve(port=0):
    server = ThreadingHTTPServer(("127.0.0.1", port), Stub)
    server.requests, server.fail, server.delay = [], set(), 0.05
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    serve(int(sys.argv[1]))
    threading.Event().wait()
