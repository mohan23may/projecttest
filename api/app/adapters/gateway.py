"""GatewayAdapter. The gateway (Rafay Token Router, or LiteLLM) serves customer traffic and owns API keys.

Per SPEC.md 17.2 the gateway is the system of record for keys: it creates the secret, and the console keeps only the
name, the last four characters and the gateway's id. This replaces `upsert_key(key_hash, ...)` from section 7.
"""
import hashlib
import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Protocol

from .. import config


@dataclass(frozen=True)
class CreatedKey:
    external_id: str
    secret: str          # returned once, never stored by the console


class GatewayError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class GatewayAdapter(Protocol):
    def create_key(self, organisation_id: str, project_id: str, name: str, scopes: list[str]) -> CreatedKey: ...
    def revoke_key(self, external_id: str) -> None: ...
    def publish_endpoint(self, endpoint_id: str, url: str, model_name: str, organisation_id: str, project_id: str) -> None: ...
    def unpublish_endpoint(self, endpoint_id: str) -> None: ...
    def chat(self, model_name: str, messages: list[dict], params: dict) -> dict: ...


def _tokens(text: str) -> int:
    return max(1, len(text.split()))


class MockGateway:
    """Behaves like the gateway: holds hashed keys and published models, answers OpenAI-style chat requests."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.keys: dict[str, dict] = {}       # external_id -> {hash, organisation_id, project_id, scopes, revoked}
        self.published: dict[str, dict] = {}  # model_name -> {endpoint_id, url, organisation_id, project_id}
        self.requests: list[dict] = []        # token counts per request, as Token Factory meters them
        self.clock = time.time
        self._seen_prompts: set[str] = set()

    def create_key(self, organisation_id, project_id, name, scopes):
        secret = "sk-mock-" + secrets.token_urlsafe(24)
        external_id = "key-" + uuid.uuid4().hex[:12]
        self.keys[external_id] = {"hash": hashlib.sha256(secret.encode()).hexdigest(), "organisation_id": organisation_id,
                                  "project_id": project_id, "scopes": list(scopes), "revoked": False}
        self.calls.append(("create_key", external_id, project_id))
        return CreatedKey(external_id, secret)

    def revoke_key(self, external_id):
        self.calls.append(("revoke_key", external_id))
        if external_id in self.keys:
            self.keys[external_id]["revoked"] = True

    def publish_endpoint(self, endpoint_id, url, model_name, organisation_id, project_id):
        self.calls.append(("publish_endpoint", endpoint_id, model_name))
        self.published[model_name] = {"endpoint_id": endpoint_id, "url": url, "organisation_id": organisation_id,
                                      "project_id": project_id}

    def unpublish_endpoint(self, endpoint_id):
        self.calls.append(("unpublish_endpoint", endpoint_id))
        for name in [n for n, p in self.published.items() if p["endpoint_id"] == endpoint_id]:
            del self.published[name]

    def chat(self, model_name, messages, params):
        if model_name not in self.published:
            raise GatewayError(404, "model_not_found", f"No published endpoint for {model_name}")
        prompt = " ".join(str(m.get("content", "")) for m in messages)
        reply = f"Mock reply from {model_name}."
        target = self.published[model_name]
        digest = hashlib.sha256(prompt.encode()).hexdigest()       # the gateway's prompt cache; the prompt is not kept
        cached = _tokens(prompt) if digest in self._seen_prompts else 0
        self._seen_prompts.add(digest)
        self.requests.append({"ts": self.clock(), "endpoint_id": target["endpoint_id"], "organisation_id": target["organisation_id"],
                              "project_id": target["project_id"], "input_tokens": _tokens(prompt) - cached,
                              "cache_read_input_tokens": cached, "output_tokens": _tokens(reply)})
        return {"id": "chatcmpl-mock-" + uuid.uuid4().hex[:8], "object": "chat.completion", "model": model_name,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": _tokens(prompt), "completion_tokens": _tokens(reply),
                          "total_tokens": _tokens(prompt) + _tokens(reply)}}

    def handle_customer_request(self, bearer: str, model_name: str, messages: list[dict]) -> dict:
        """What the real gateway does with `POST /v1/chat/completions`. Used by tests in place of the gateway host."""
        digest = hashlib.sha256(bearer.encode()).hexdigest()
        key = next((k for k in self.keys.values() if k["hash"] == digest), None)
        if key is None or key["revoked"]:
            raise GatewayError(401, "invalid_api_key", "Invalid or revoked API key")
        target = self.published.get(model_name)
        if target is None or target["project_id"] != key["project_id"]:
            raise GatewayError(404, "model_not_found", f"No published endpoint for {model_name}")
        if "inference" not in key["scopes"]:
            raise GatewayError(403, "scope_not_allowed", "Key does not allow inference")
        return self.chat(model_name, messages, {})


class OpenAIGateway(MockGateway):
    """GATEWAY_ADAPTER=openai: keys and published models are kept as in the mock, but chats go to a real
    OpenAI-compatible runtime (vLLM, llm-d, Dynamo, Triton's OpenAI frontend or NIM; GATEWAY_RUNTIME picks which).
    Token counts come from the runtime's `usage` object, as a gateway meters them; prompts and replies are not kept.
    For development and connection tests; production traffic goes through Rafay Token Router (SPEC.md 17.2)."""

    def __init__(self, client=None) -> None:
        super().__init__()
        from .runtimes import RuntimeClient
        self.client = client or RuntimeClient.from_config(config.GATEWAY_RUNTIME)

    def chat(self, model_name, messages, params):
        from .runtimes import RuntimeError_
        if model_name not in self.published:
            raise GatewayError(404, "model_not_found", f"No published endpoint for {model_name}")
        target = self.published[model_name]
        try:
            res = self.client.chat(messages, model=params.get("runtime_model"), max_tokens=int(params.get("max_tokens") or 128),
                                   temperature=float(params.get("temperature") or 0.0))
        except RuntimeError_ as e:
            raise GatewayError(502, "runtime_error", e.message) from e
        self.requests.append({"ts": self.clock(), "endpoint_id": target["endpoint_id"], "organisation_id": target["organisation_id"],
                              "project_id": target["project_id"], "input_tokens": res.input_tokens,
                              "cache_read_input_tokens": res.cache_read_input_tokens, "output_tokens": res.output_tokens})
        prompt = res.input_tokens + res.cache_read_input_tokens
        return {"id": "chatcmpl-" + uuid.uuid4().hex[:12], "object": "chat.completion", "model": model_name,
                "runtime": self.client.kind, "runtime_model": res.model,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": res.content}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": prompt, "completion_tokens": res.output_tokens, "total_tokens": prompt + res.output_tokens,
                          "prompt_tokens_details": {"cached_tokens": res.cache_read_input_tokens}}}


class NotBuiltGateway:
    def __init__(self, reason: str) -> None:
        self.reason = reason

    def __getattr__(self, name):
        raise NotImplementedError(self.reason)


_instance = None


def get_gateway() -> GatewayAdapter:
    global _instance
    if _instance is None:
        if config.GATEWAY_ADAPTER == "mock":
            _instance = MockGateway()
        elif config.GATEWAY_ADAPTER == "openai":
            _instance = OpenAIGateway()
        elif config.GATEWAY_ADAPTER == "local":
            from .local_runtime import LocalGateway
            _instance = LocalGateway()
        elif config.GATEWAY_ADAPTER == "rafay":
            _instance = NotBuiltGateway("Rafay Token Router adapter is blocked until Rafay supplies its API reference (SPEC.md 4)")
        else:
            _instance = NotBuiltGateway("LiteLLM adapter is phase 6 (SPEC.md 11)")
    return _instance
