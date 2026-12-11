"""Connections to the inference and LLMOps runtimes named in the project document (sections 3.6, 3.7 and 14.4):

| Kind     | Project                                   | Role in the console                          | API spoken            |
|----------|-------------------------------------------|----------------------------------------------|-----------------------|
| vllm     | github.com/vllm-project/vllm              | Default engine (endpoints.engine = vllm)     | OpenAI-compatible     |
| llm-d    | github.com/llm-d/llm-d                    | Cache-aware routing over vLLM (routing)      | OpenAI-compatible     |
| dynamo   | github.com/ai-dynamo/dynamo               | NVIDIA's open-source serving framework:      | OpenAI-compatible     |
|          |                                           | router and frontend over vLLM (routing)      |                       |
| triton   | github.com/triton-inference-server/server | NVIDIA's open-source model server, now part  | KServe v2; OpenAI     |
|          |                                           | of Dynamo as Dynamo-Triton                   | frontend for chat     |
| nim      | NVIDIA NIM for LLMs (NGC containers)      | Vendor-supported engine (engine = nim)       | OpenAI-compatible     |
| nemo     | NeMo microservices, now NeMo Helix        | Managed customisation and evaluation         | Helix REST            |
|          | (github.com/NVIDIA-NeMo/nemo-platform)    |                                              |                       |

The NeMo Agent Toolkit (NAT) is not connected: NVIDIA marked it end-of-life on 7 December 2026, and model serving is
covered by NVIDIA's open-source serving stack above (Dynamo, with Triton).

Each runtime is configured with a base URL (`RUNTIME_URLS`, e.g. `vllm=http://gpu-1:8000,dynamo=http://router:8000`).
A key, where one is needed (a NIM on NVIDIA's hosted API, a secured gateway), is read from the environment variable
named in `RUNTIME_KEY_ENVS` (e.g. `nim=NVIDIA_API_KEY`) and sent as a Bearer token; it is never stored.

`probe()` checks health, lists models and reads the Prometheus metrics each project documents. `chat()` sends one
OpenAI chat request and returns the reply with token usage (input, cached, output), reading cached tokens from
`usage.prompt_tokens_details.cached_tokens` where the engine reports it (vLLM needs `--enable-prompt-tokens-details`).
The console does not keep prompts or replies.
"""
import os
import time
from dataclasses import asdict, dataclass, field

import httpx

from .. import config

# Per kind: health paths (first that answers 200 wins), models path, metrics path, and the metric names to look for.
PROFILES: dict[str, dict] = {
    "vllm": {"health": ["/health"], "models": "/v1/models", "metrics": "/metrics", "version": "/version",
             "metric_names": ["vllm:prompt_tokens_total", "vllm:generation_tokens_total", "vllm:prefix_cache_hits_total",
                              "vllm:prefix_cache_queries_total", "vllm:time_to_first_token_seconds",
                              "vllm:num_requests_running", "vllm:num_requests_waiting"]},
    # llm-d's model servers are vLLM; its inference simulator (llm-d-inference-sim) exposes the same routes and metrics.
    # The router's Endpoint Picker reports llm_d_epp_* metrics on its own port, not here.
    "llm-d": {"health": ["/health/ready", "/health"], "models": "/v1/models", "metrics": "/metrics", "version": None,
              "metric_names": ["vllm:prompt_tokens_total", "vllm:generation_tokens_total", "vllm:num_requests_running",
                               "vllm:num_requests_waiting", "llm_d_epp_request_total"]},
    "dynamo": {"health": ["/health", "/live"], "models": "/v1/models", "metrics": "/metrics", "version": None,
               "metric_names": ["dynamo_frontend_requests_total", "dynamo_frontend_input_tokens_total",
                                "dynamo_frontend_output_tokens_total", "dynamo_frontend_time_to_first_token_seconds",
                                "dynamo_frontend_inflight_requests"]},
    "nim": {"health": ["/v1/health/ready", "/v1/health/live"], "models": "/v1/models", "metrics": "/v1/metrics",
            "version": "/v1/metadata", "metric_names": ["prompt_tokens_total", "generation_tokens_total",
                                                        "time_to_first_token_seconds", "num_requests_running"]},
    # Triton: health and metrics on the KServe v2 server (metrics are usually on port 8002, so give that URL as
    # `triton-metrics` if it differs); chat through Triton's OpenAI-compatible frontend at the same base URL.
    "triton": {"health": ["/v2/health/ready", "/v2/health/live"], "models": "/v1/models", "metrics": "/metrics",
               "version": "/v2", "metric_names": ["nv_inference_request_success", "nv_inference_count",
                                                  "nv_inference_queue_duration_us"]},
    "nemo": {"health": ["/apis/customization/v2/healthz", "/apis/evals/v1/healthz"], "models": None, "metrics": None,
             "version": None, "metric_names": []},
}
CHAT_KINDS = {"vllm", "llm-d", "dynamo", "triton", "nim"}


class RuntimeError_(Exception):
    def __init__(self, kind: str, message: str, status: int | None = None) -> None:
        super().__init__(f"{kind}: {message}")
        self.kind, self.message, self.status = kind, message, status


@dataclass
class Probe:
    kind: str
    url: str
    reachable: bool = False
    healthy: bool = False
    health_path: str | None = None
    models: list[str] = field(default_factory=list)
    version: dict | None = None
    metrics_found: list[str] = field(default_factory=list)
    metrics_missing: list[str] = field(default_factory=list)
    latency_ms: float | None = None
    error: str | None = None

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class ChatResult:
    model: str
    content: str
    input_tokens: int          # prompt tokens not read from cache
    cache_read_input_tokens: int
    output_tokens: int
    cached_reported: bool      # the runtime reported cached tokens (else 0 is "not reported", not "none")
    choices: tuple = ()        # every choice's {"text", "finish_reason", "tool_calls", "reasoning", "logprobs"}


def parse_map(raw: str) -> dict[str, str]:
    out = {}
    for part in filter(None, (p.strip() for p in raw.split(","))):
        k, _, v = part.partition("=")
        if k.strip() and v.strip():
            out[k.strip()] = v.strip().rstrip("/")
    return out


def configured() -> dict[str, str]:
    return {k: v for k, v in parse_map(config.RUNTIME_URLS).items() if k in PROFILES}


class RuntimeClient:
    def __init__(self, kind: str, base_url: str, api_key: str | None = None, transport: httpx.BaseTransport | None = None,
                 timeout: float = 30.0) -> None:
        if kind not in PROFILES:
            raise ValueError(f"Unknown runtime kind {kind!r}; expected one of {sorted(PROFILES)}")
        base_url = base_url.rstrip("/")
        if base_url.endswith("/v1"):          # accept OpenAI-style base URLs, e.g. https://integrate.api.nvidia.com/v1
            base_url = base_url[:-3]
        self.kind, self.base_url = kind, base_url
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.http = httpx.Client(base_url=self.base_url, headers=headers, timeout=timeout, transport=transport)

    @classmethod
    def from_config(cls, kind: str, transport: httpx.BaseTransport | None = None) -> "RuntimeClient":
        url = configured().get(kind)
        if not url:
            raise RuntimeError_(kind, f"no URL configured; set RUNTIME_URLS={kind}=http://host:port")
        env = parse_map(config.RUNTIME_KEY_ENVS).get(kind)
        return cls(kind, url, os.getenv(env) if env else None, transport)

    def probe(self) -> Probe:
        p = PROFILES[self.kind]
        out = Probe(self.kind, self.base_url)
        t0 = time.monotonic()
        try:
            for path in p["health"]:
                r = self.http.get(path)
                out.reachable = True
                if r.status_code == 200:
                    out.healthy, out.health_path = True, path
                    break
            out.latency_ms = round((time.monotonic() - t0) * 1000, 1)
            if p["models"]:
                r = self.http.get(p["models"])
                if r.status_code == 200:
                    out.models = [m.get("id") for m in r.json().get("data", [])]
            if p["version"]:
                r = self.http.get(p["version"])
                if r.status_code == 200:
                    out.version = r.json()
            if p["metrics"]:
                r = self.http.get(p["metrics"])
                text = r.text if r.status_code == 200 else ""
                names = {line.split("{")[0].split(" ")[0] for line in text.splitlines() if line and not line.startswith("#")}
                for want in p["metric_names"]:
                    hit = any(n == want or n.startswith(want + "_") or n.endswith(":" + want) or n.endswith(want)
                              for n in names)
                    (out.metrics_found if hit else out.metrics_missing).append(want)
        except httpx.HTTPError as e:
            out.error = f"{type(e).__name__}: {e}"
        except ValueError as e:                     # a body that is not JSON where JSON was expected
            out.error = f"unexpected response: {e}"
        return out

    def first_model(self) -> str:
        p = PROFILES[self.kind]
        if not p["models"]:
            raise RuntimeError_(self.kind, "this runtime does not list models; pass the model name")
        r = self.http.get(p["models"])
        if r.status_code != 200 or not r.json().get("data"):
            raise RuntimeError_(self.kind, "no models served", r.status_code)
        return r.json()["data"][0]["id"]

    def chat(self, messages: list[dict], model: str | None = None, max_tokens: int = 64, temperature: float | None = 0.0,
             extra: dict | None = None, path: str = "/v1/chat/completions") -> ChatResult:
        """One chat (or, with `path` /v1/completions and `extra["prompt"]`, one completion) request. `extra` carries
        the vLLM request fields the gateway passes through (sampling, structured_outputs, reasoning_effort,
        include_reasoning, cache_salt, priority); a temperature of None leaves the engine's default."""
        if self.kind not in CHAT_KINDS:
            raise RuntimeError_(self.kind, "does not serve chat requests")
        model = model or self.first_model()
        body = {"model": model, "max_tokens": max_tokens, "stream": False}
        if path.endswith("/chat/completions"):
            body["messages"] = messages
        if temperature is not None:
            body["temperature"] = temperature
        body.update(extra or {})
        try:
            r = self.http.post(path, json=body)
        except httpx.HTTPError as e:
            raise RuntimeError_(self.kind, f"{type(e).__name__}: {e}") from e
        if r.status_code != 200:
            raise RuntimeError_(self.kind, f"chat failed: {r.text[:200]}", r.status_code)
        data = r.json()
        usage = data.get("usage") or {}
        prompt = int(usage.get("prompt_tokens") or 0)
        details = usage.get("prompt_tokens_details") or {}
        cached = details.get("cached_tokens")
        choices = []
        for c in data.get("choices") or [{}]:
            msg = c.get("message") or {}
            calls = [{"name": (t.get("function") or {}).get("name"),
                      "arguments": _args((t.get("function") or {}).get("arguments"))} for t in msg.get("tool_calls") or []]
            lp = c.get("logprobs")
            choices.append({"text": msg.get("content") if "message" in c else c.get("text"),
                            "finish_reason": c.get("finish_reason") or "stop", "tool_calls": calls or None,
                            "reasoning": msg.get("reasoning") or msg.get("reasoning_content"),
                            "logprobs": lp.get("content") if isinstance(lp, dict) and "content" in lp else None})
        content = choices[0]["text"] or ""
        return ChatResult(data.get("model", model), content, max(0, prompt - int(cached or 0)), int(cached or 0),
                          int(usage.get("completion_tokens") or 0), cached is not None, tuple(choices))


def _args(raw) -> dict:
    import json
    if isinstance(raw, dict):
        return raw
    try:
        v = json.loads(raw or "{}")
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {}


def probe_all(transport: httpx.BaseTransport | None = None) -> list[dict]:
    out = []
    for kind in configured():
        try:
            out.append(RuntimeClient.from_config(kind, transport).probe().as_dict())
        except RuntimeError_ as e:
            out.append(Probe(kind, "", error=e.message).as_dict())
    return out
