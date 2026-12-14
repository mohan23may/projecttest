"""ProviderAdapter: chat calls to an external inference cloud through its OpenAI-compatible API.

The operator connects an inference cloud (Baseten, Fireworks AI, Together AI, or any other OpenAI-compatible endpoint,
such as another neocloud or a deployment in a customer's own virtual private cloud), lists the models it may serve,
and a different person approves each customer that may call them (products/platform/providers.py). The customer then
calls `ext/<connection>/<model>` through the same gateway base URL and key as every other model.

What crosses the boundary: the request's messages and parameters go to the provider, and the reply comes back. Nothing
is stored: the adapter keeps token counts (as the provider reports them in `usage`) for metering, never the prompt or
the reply. The provider's API key is never stored either: a connection names an environment variable (`key_ref`,
always `PROVIDER_KEY_<NAME>`) that the deployment fills from its secret store, and the adapter reads it per call.

`MockProviders` answers deterministically (PROVIDER_ADAPTER=mock, the default). `HttpProviders` calls the provider
(PROVIDER_ADAPTER=http).
"""
import json
import os
import re
import time
from typing import Protocol

import httpx

from .. import config

# Base URLs from each provider's public documentation of its OpenAI-compatible API. A known kind's base URL is fixed;
# only `openai_compatible` takes one from the operator (https only).
KINDS = {
    "baseten": {"label": "Baseten", "base_url": "https://inference.baseten.co/v1"},
    "fireworks": {"label": "Fireworks AI", "base_url": "https://api.fireworks.ai/inference/v1"},
    "together": {"label": "Together AI", "base_url": "https://api.together.xyz/v1"},
    "openai_compatible": {"label": "Other OpenAI-compatible endpoint (another cloud, or a private or VPC deployment)",
                          "base_url": None},
}
KEY_REF = re.compile(r"^PROVIDER_KEY_[A-Z0-9_]{1,48}$")
# Parameters passed through to the provider; anything else in the request is not sent.
PASSTHROUGH = ("temperature", "top_p", "seed", "stop", "presence_penalty", "frequency_penalty")


class ProviderError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class ProviderAdapter(Protocol):
    def chat(self, conn: dict, model: str, body: dict) -> dict: ...
    def check(self, conn: dict) -> dict: ...


def base_url(conn: dict) -> str:
    return (KINDS[conn["kind"]]["base_url"] or conn["base_url"]).rstrip("/")


def request_body(model: str, req) -> dict:
    """An OpenAI Chat Completions body from the gateway's InferenceRequest. Images are not sent."""
    body: dict = {"model": model, "messages": [{"role": m["role"], "content": m.get("content") or ""} for m in req.messages],
                  "max_tokens": req.max_tokens, "stream": False}
    if req.tools:
        body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                            "parameters": t["parameters"]}} for t in req.tools]
        tc = req.tool_choice
        body["tool_choice"] = {"type": "function", "function": {"name": tc["name"]}} if isinstance(tc, dict) else tc
    if req.response_schema is not None:
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "reply", "schema": req.response_schema}}
    elif req.json_mode:
        body["response_format"] = {"type": "json_object"}
    for k in PASSTHROUGH:
        if req.sampling.get(k) is not None:
            body[k] = req.sampling[k]
    return body


def parse_reply(data: dict) -> dict:
    """The provider's chat completion, as the gateway's result fields: text, tool calls, finish reason and tokens."""
    try:
        choice = data["choices"][0]
        msg = choice.get("message") or {}
        usage = data.get("usage") or {}
        calls = []
        for t in msg.get("tool_calls") or []:
            args = t["function"].get("arguments") or "{}"
            calls.append({"name": t["function"]["name"], "arguments": json.loads(args) if isinstance(args, str) else args})
        cached = int(((usage.get("prompt_tokens_details") or {}).get("cached_tokens")) or 0)
        prompt = int(usage.get("prompt_tokens") or 0)
        return {"text": msg.get("content"), "tool_calls": calls or None,
                "finish_reason": "tool_calls" if calls else (choice.get("finish_reason") or "stop"),
                "input_tokens": max(prompt - cached, 0), "cache_read_input_tokens": cached,
                "output_tokens": int(usage.get("completion_tokens") or 0)}
    except (KeyError, IndexError, TypeError, ValueError) as e:
        raise ProviderError(502, "provider_bad_reply", "The provider's reply was not a chat completion") from e


class MockProviders:
    """Plays the provider: a short deterministic reply, and token counts like a provider's `usage`."""

    def __init__(self) -> None:
        self.calls = 0

    def chat(self, conn, model, body):
        if not conn.get("enabled", True):
            raise ProviderError(503, "provider_disabled", "This connection is switched off")
        self.calls += 1
        words = sum(len(str(m.get("content") or "").split()) for m in body["messages"])
        text = "{}" if body.get("response_format") else f"Reply from {KINDS[conn['kind']]['label']} ({model})."
        out = min(body.get("max_tokens") or 256, 8 + (words * 7) % 24)
        return {"id": f"mock-{self.calls}", "object": "chat.completion",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 12 + 2 * words, "completion_tokens": out, "total_tokens": 12 + 2 * words + out}}

    def check(self, conn):
        return {"ok": True, "status": 200, "models_listed": [m["id"] for m in conn.get("models") or []],
                "message": "Mock provider: no network call"}


class HttpProviders:
    def __init__(self, transport: httpx.BaseTransport | None = None, timeout: float | None = None) -> None:
        self.transport = transport
        self.timeout = timeout or config.PROVIDER_TIMEOUT

    def _client(self, conn: dict) -> httpx.Client:
        ref = conn["key_ref"]
        key = os.environ.get(ref) if KEY_REF.match(ref or "") else None
        if not key:
            raise ProviderError(503, "provider_key_missing", f"The secret {ref} is not set in this deployment")
        return httpx.Client(base_url=base_url(conn), headers={"Authorization": f"Bearer {key}"}, timeout=self.timeout,
                            transport=self.transport, follow_redirects=False)

    def chat(self, conn, model, body):
        if not conn.get("enabled", True):
            raise ProviderError(503, "provider_disabled", "This connection is switched off")
        with self._client(conn) as http:
            try:
                r = http.post("/chat/completions", json=body)
            except httpx.TimeoutException as e:
                raise ProviderError(504, "provider_timeout", "The provider did not answer in time") from e
            except httpx.HTTPError as e:
                raise ProviderError(502, "provider_unreachable", "The provider could not be reached") from e
        if r.status_code == 429:
            raise ProviderError(429, "provider_rate_limited", "The provider is rate limiting this connection")
        if r.status_code in (401, 403):
            raise ProviderError(502, "provider_auth_failed", "The provider refused this connection's key")
        if r.status_code >= 400:   # the provider's own message is not relayed: it can echo the request
            raise ProviderError(502, "provider_error", f"The provider answered {r.status_code}")
        try:
            return r.json()
        except ValueError as e:
            raise ProviderError(502, "provider_bad_reply", "The provider's reply was not JSON") from e

    def check(self, conn):
        """GET /models with the connection's key: proves the base URL and the key, and lists what the provider serves."""
        try:
            with self._client(conn) as http:
                r = http.get("/models")
        except ProviderError as e:
            return {"ok": False, "status": e.status, "models_listed": [], "message": e.message}
        except httpx.HTTPError:
            return {"ok": False, "status": 502, "models_listed": [], "message": "The provider could not be reached"}
        if r.status_code >= 400:
            return {"ok": False, "status": r.status_code, "models_listed": [], "message": f"The provider answered {r.status_code}"}
        try:
            listed = [m.get("id") for m in (r.json().get("data") or []) if isinstance(m, dict)]
        except (ValueError, AttributeError):
            listed = []
        return {"ok": True, "status": r.status_code, "models_listed": listed[:200], "message": "Connected"}


class Recorder:
    """Token counts per call, read by the metering source (products/platform/providers.py). Counts only."""

    def __init__(self, clock=time.time) -> None:
        self.clock, self.records, self.seq = clock, [], 0

    def add(self, ts: float | None = None, **rec) -> None:
        self.seq += 1
        self.records.append({"ts": self.clock() if ts is None else ts, **rec})

    def reset(self) -> None:
        self.records.clear()
        self.seq = 0


_instance = None
recorder = Recorder()


def get_providers() -> ProviderAdapter:
    global _instance
    if _instance is None:
        _instance = HttpProviders() if config.PROVIDER_ADAPTER == "http" else MockProviders()
    return _instance
