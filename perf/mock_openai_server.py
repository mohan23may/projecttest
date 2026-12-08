#!/usr/bin/env python3
"""MOCK OpenAI-compatible server for smoke-running the perf harness (k6, promptfoo) without a GPU. It is not a model:
answers are fixed filler and token counts are word counts. It never logs or keeps request bodies.

    python perf/mock_openai_server.py --port 8090 [--capacity 20]

`--capacity` is the number of requests it serves at once; beyond that it sheds by x-service-tier (background first,
then standard, priority last) with 429 and a JSON error body, so P7's shedding logic can be exercised. Supports
/v1/models, /v1/chat/completions (incl. response_format json_schema and tools -> a tool call) and /v1/completions.
"""
from __future__ import annotations

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SHED_AT = {"background": 0.5, "standard": 0.8, "priority": 1.0}  # share of capacity at which each tier is refused


class State:
    def __init__(self, capacity: int, latency: float):
        self.capacity, self.latency, self.active, self.lock = capacity, latency, 0, threading.Lock()


def answer(body: dict) -> dict:
    words = sum(len(str(m.get("content", "")).split()) for m in body.get("messages", [])) or len(
        str(body.get("prompt", "")).split())
    max_tokens = int(body.get("max_tokens") or 16)
    message: dict = {"role": "assistant", "content": " ".join(["READY"] + ["ok"] * min(max_tokens - 1, 15))}
    finish = "stop" if max_tokens > 16 else "length"
    rf = body.get("response_format") or {}
    if rf.get("type") == "json_schema":
        schema = rf.get("json_schema", {}).get("schema", {})
        message["content"] = json.dumps({k: _example(v) for k, v in schema.get("properties", {}).items()})
        finish = "stop"
    if body.get("tools"):
        fn = body["tools"][0]["function"]
        args = {k: _example(v) for k, v in fn.get("parameters", {}).get("properties", {}).items()}
        message = {"role": "assistant", "content": None, "tool_calls": [
            {"id": "call_mock", "type": "function", "function": {"name": fn["name"], "arguments": json.dumps(args)}}]}
        finish = "tool_calls"
    completion = len(str(message.get("content") or "").split()) or 1
    return {"id": "mock", "object": "chat.completion", "created": int(time.time()), "model": body.get("model", "mock"),
            "choices": [{"index": 0, "message": message, "finish_reason": finish}],
            "usage": {"prompt_tokens": words, "completion_tokens": completion, "total_tokens": words + completion}}


def _example(schema: dict):
    t = schema.get("type")
    if "enum" in schema:
        return schema["enum"][0]
    return {"string": "mock", "integer": 1, "number": 1.0, "boolean": True, "array": [], "object": {}}.get(t, "mock")


def make_handler(state: State):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # no request logging
            pass

        def _send(self, status: int, payload: dict):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path.rstrip("/").endswith("/models"):
                return self._send(200, {"object": "list", "data": [{"id": "llama-3.1-8b-instruct", "object": "model"}]})
            self._send(404, {"error": {"message": "not found", "type": "not_found"}})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            tier = (self.headers.get("x-service-tier") or "standard").lower()
            with state.lock:
                if state.active >= state.capacity * SHED_AT.get(tier, 0.8):
                    return self._send(429, {"error": {"message": f"overloaded; {tier} shed", "type": "rate_limit",
                                                      "code": "overloaded"}})
                state.active += 1
            try:
                time.sleep(state.latency)
                out = answer(body)
                if self.path.endswith("/completions") and not self.path.endswith("/chat/completions"):
                    out["object"] = "text_completion"
                    out["choices"] = [{"index": 0, "text": "ok", "finish_reason": "length"}]
                self._send(200, out)
            finally:
                with state.lock:
                    state.active -= 1

    return Handler


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8090)
    p.add_argument("--capacity", type=int, default=20)
    p.add_argument("--latency", type=float, default=0.05, help="seconds per request")
    a = p.parse_args(argv)
    ThreadingHTTPServer((a.host, a.port), make_handler(State(a.capacity, a.latency))).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
