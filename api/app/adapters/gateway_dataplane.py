"""The gateway's data plane, as the mock plays it (project document A1.3, A1.5, A1.8, A1.14, A1.17 to A1.21).

In production this is Rafay Token Router in front of Token Factory deployments (vLLM): it authenticates API keys,
applies per-key and per-project policy (rate limits, token budgets, approved models), picks a capacity pool, sheds
load by service tier, resolves virtual model names through routing rules, sends the request to the engine and meters
tokens. The console only pushes configuration to it through the GatewayAdapter (SPEC.md 17.2); it does not enforce
anything itself.

`DataPlaneMixin` adds that behaviour to `MockGateway`. Everything is deterministic: the same requests in the same
order give the same replies, ids and token counts. Prompts and replies are never kept: the gateway records token
counts only, and the engine's prefix cache keeps hashes of token blocks.

Mock capacity model (A1.17): each pool has a capacity in tokens per minute and a sliding 60-second window of tokens
admitted. A request is admitted when `used + estimate <= threshold(tier) x capacity`. Thresholds: priority 1.0,
standard 0.8, background and batch 0.5, so under rising load Background and Batch are shed first, then Standard,
and Priority last. A reservation (A1.18) is its own pool, carved out of the model's shared pool capacity, so another
tenant's burst on the shared pool cannot reach it.
"""
import hashlib
import json
import math
import struct
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone

TIER_THRESHOLDS = {"priority": 1.0, "standard": 0.8, "background": 0.5, "batch": 0.5}
SHED_ORDER = ["batch", "background", "standard", "priority"]       # first shed first (A1.17, test P7)
TIERS = ("standard", "priority", "background")                     # request classes a client may ask for
DEFAULT_ENDPOINT_TPM = 600_000                                     # mock capacity of one dedicated endpoint
WINDOW = 60.0
# vLLM's per-request `priority` (lower is handled earlier; chat_completion/protocol.py:428-436, int32 range
# generate/base/protocol.py:46-49). The gateway sets it from the service tier, and only on lanes whose engine runs
# `--scheduling-policy priority` (vllm/config/scheduler.py:20,200-206): vLLM refuses any priority other than 0
# otherwise. The platform's shared pool runs that policy (chart engine.schedulingPolicy); dedicated endpoints get 0.
TIER_PRIORITY = {"priority": -10, "standard": 0, "background": 10, "batch": 20}
MOCK_IMAGE_TOKENS = 64                                             # mock prompt tokens per image part
RETRYABLE = {"capacity_exceeded", "reservation_exceeded", "model_not_found", "model_unavailable", "licence_not_approved",
             "model_not_approved", "rate_limit_exceeded", "serverless_not_enabled", "runtime_error"}


# Upper bounds (ms) of the gateway's inter-token latency histogram; one overflow bucket follows. Finer than vLLM's
# own vllm:inter_token_latency_seconds buckets, because the gateway times the gaps of the stream it relays itself.
ITL_BUCKETS_MS = (2, 4, 6, 8, 10, 12, 14, 16, 20, 25, 30, 40, 50, 75, 100, 150, 200, 300, 500, 1000)


def itl_bucket(gap_ms: float) -> int:
    for i, b in enumerate(ITL_BUCKETS_MS):
        if gap_ms <= b:
            return i
    return len(ITL_BUCKETS_MS)


def mock_latency(n_in: int, n_cached: int, n_out: int, tier: str) -> dict:
    """Deterministic timings for the mock engine, shaped like vLLM's request metrics: time to first token
    (vllm:time_to_first_token_seconds) grows with uncached prompt tokens; each later token arrives after an
    inter-token gap (vllm:inter_token_latency_seconds) of about 11 ms, varying a little, with a longer stall now and
    then when another request's prefill is batched in; end-to-end latency (vllm:e2e_request_latency_seconds) is the
    first token plus the gaps, and time per output token (vllm:request_time_per_output_token_seconds) is
    (end-to-end - first token) / (output tokens - 1). Priority runs a little faster and Background slower. Real
    gateways report measured values. Counts and timings only."""
    factor = {"priority": 0.85, "standard": 1.0, "background": 1.6, "batch": 2.0}.get(tier, 1.0)
    ttft = (45 + 0.08 * n_in + 0.01 * n_cached) * factor
    base = 11 * factor
    hist = [0] * (len(ITL_BUCKETS_MS) + 1)
    decode = 0.0
    for i in range(1, n_out):
        gap = base * (0.85 + 0.03 * ((i * 7 + n_in) % 11))
        if (i + n_in) % 23 == 0:
            gap *= 4
        decode += gap
        hist[itl_bucket(gap)] += 1
    ttft_ms, latency_ms = round(ttft), round(ttft + decode)
    tpot_us = (latency_ms - ttft_ms) * 1000 // (n_out - 1) if n_out > 1 else None
    return {"ttft_ms": ttft_ms, "latency_ms": latency_ms, "itl_hist": hist if n_out > 1 else None, "tpot_us": tpot_us}


@dataclass
class InferenceRequest:
    """A request in the gateway's own terms; the product's routers translate the OpenAI and Anthropic formats into it."""
    model: str
    kind: str = "chat"                        # chat | embeddings | rerank
    messages: list[dict] = field(default_factory=list)    # [{"role", "content": str}]
    max_tokens: int = 256
    tools: list[dict] | None = None           # [{"name", "description", "parameters"}]
    tool_choice: object = "auto"              # "auto" | "none" | "required" | {"name": ...}
    response_schema: dict | None = None       # JSON schema the reply must satisfy (structured output)
    json_mode: bool = False
    service_tier: str = "standard"
    task: str | None = None                   # routing tag (A1.19)
    inputs: list[str] = field(default_factory=list)       # embeddings
    query: str = ""                           # rerank
    documents: list[str] = field(default_factory=list)    # rerank
    batch_id: str | None = None               # set by the batch system (A1.9): billed at the batch rate
    # vLLM SamplingParams fields, validated by products/inference/sampling.py (temperature, top_p, top_k, min_p, seed,
    # stop, presence/frequency/repetition penalty, logit_bias, n, logprobs, top_logprobs)
    sampling: dict = field(default_factory=dict)
    structured: dict | None = None            # vLLM `structured_outputs` (json | json_object | regex | choice | grammar | structural_tag)
    reasoning_effort: str | None = None       # vLLM ReasoningEffort (renderers/params.py:28)
    include_reasoning: bool = True            # chat_completion/protocol.py:306
    cache_salt: str | None = None             # the customer's own salt; the gateway always derives the one sent
    prompt: str | None = None                 # kind "completion": the prompt (legacy /v1/completions)
    suffix: str | None = None                 # kind "completion": text after the insertion point (fill-in-the-middle)


@dataclass
class Lane:
    pool: str
    threshold: float | None                   # None: the request's tier threshold
    kind: str                                 # dedicated | lora | serverless | reserved | batch
    resource_id: str
    sku_prefix: str
    service_key: str
    shared: bool = False                      # an engine that serves more than one organisation (prefix-cache salt)


@dataclass
class Target:
    model: str                                # the concrete model served
    model_type: str                           # chat | embedding | rerank
    tool_parser: str
    lanes: list[Lane]
    published_limits: dict | None = None      # serverless models: public rate limits per model (A1.8)
    reasoning_parser: str | None = None       # --reasoning-parser the engine runs with (None: not a reasoning model)
    vision: bool = False                      # image content parts are accepted


class TokenBucket:
    """A token bucket refilled continuously at `per_minute / 60` per second, capped at `per_minute`."""

    def __init__(self, per_minute: int, clock) -> None:
        self.capacity = float(per_minute)
        self.tokens = float(per_minute)
        self.clock = clock
        self.ts = clock()

    def _refill(self) -> None:
        now = self.clock()
        self.tokens = min(self.capacity, self.tokens + (now - self.ts) * self.capacity / 60.0)
        self.ts = now

    def wait_for(self, n: float) -> float:
        """Seconds until `n` (capped at the capacity) is available; 0 when it is available now."""
        self._refill()
        need = min(n, self.capacity) - self.tokens
        return 0.0 if need <= 0 else need * 60.0 / self.capacity

    def take(self, n: float) -> None:
        self._refill()
        self.tokens -= n                      # may go negative: a long reply is paid for by the next requests


class Pool:
    def __init__(self, capacity_tpm: int, clock) -> None:
        self.capacity = capacity_tpm
        self.clock = clock
        self.events: deque = deque()

    def used(self) -> float:
        cutoff = self.clock() - WINDOW
        while self.events and self.events[0][0] <= cutoff:
            self.events.popleft()
        return sum(n for _, n in self.events)

    def admits(self, estimate: float, threshold: float) -> bool:
        return self.capacity > 0 and self.used() + estimate <= threshold * self.capacity

    def retry_after(self) -> int:
        self.used()
        return max(1, math.ceil(self.events[0][0] + WINDOW - self.clock())) if self.events else 1

    def add(self, n: float) -> None:
        self.events.append((self.clock(), n))


# ---- the mock model: deterministic output ----

def tool_parser_for(model: str) -> str:
    """The vLLM tool-call parser a model family needs (`--tool-call-parser`, names from vLLM v0.35.0
    vllm/tool_parsers/__init__.py:23-): gpt-oss `openai` (docs/features/tool_calling.md:422-429), Nemotron 3
    `qwen3_coder` (Qwen3's <tool_call> XML format, vllm/parser/nemotron_v3.py:4-7), Llama 3.x `llama3_json`,
    Mistral `mistral`, Qwen 2.5 and the default `hermes` (tool_calling.md:396-400). The catalogue's own table
    (products/inference/catalogue.py SERVING_DEFAULTS) wins where a model is listed."""
    m = model.lower()
    if "gpt-oss" in m:
        return "openai"
    if "nemotron-3" in m or "nemotron3" in m:
        return "qwen3_coder"
    if "llama" in m:
        return "llama3_json"
    if "mistral" in m:
        return "mistral"
    return "hermes"


def reasoning_parser_for(model: str) -> str | None:
    """The vLLM `--reasoning-parser` of a reasoning model family (vllm/reasoning/__init__.py:71-74 openai_gptoss,
    :143-146 nemotron_v3), or None."""
    m = model.lower()
    if "gpt-oss" in m:
        return "openai_gptoss"
    if "nemotron-3" in m or "nemotron3" in m:
        return "nemotron_v3"
    return None


def is_vision(model: str) -> bool:
    m = model.lower()
    return "-vl" in m or "vision" in m


def _unit(text: str) -> float:
    return int(hashlib.sha256(text.encode()).hexdigest()[:8], 16) / 2 ** 32


def _g(v) -> str:
    """A number as the mock echoes it: 0.7, 1, 42 (the same text in the in-browser mock)."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    f = float(v)
    return str(int(f)) if f.is_integer() else repr(round(f, 6))


SAMPLING_ECHO = ("temperature", "top_p", "top_k", "min_p", "seed", "presence_penalty", "frequency_penalty",
                 "repetition_penalty")


def mock_logprobs(words: list[str], sampling: dict) -> list[dict] | None:
    """Deterministic logprobs per output token in the OpenAI shape, when asked for (logprobs: true). The chosen
    token's log probability falls as temperature rises; top_logprobs lists it first, then made-up alternatives."""
    if not sampling.get("logprobs"):
        return None
    temp = float(sampling.get("temperature", 1.0))
    k = int(sampling.get("top_logprobs") or 0)
    out = []
    for i, w in enumerate(words):
        tok = w if i == 0 else " " + w
        lp = -round(_unit(f"{w}\x1f{i}\x1f{sampling.get('seed', '')}") * (0.05 + temp), 4)
        alts = [{"token": tok, "logprob": lp, "bytes": list(tok.encode())}]
        for j in range(1, k):
            alt = f"{tok}~{j}"
            alts.append({"token": alt, "logprob": round(lp - j - _unit(alt), 4), "bytes": list(alt.encode())})
        out.append({"token": tok, "logprob": lp, "bytes": list(tok.encode()), "top_logprobs": alts[:k]})
    return out


def instance_from_schema(schema: dict, depth: int = 0):
    """A deterministic value for a JSON schema: what a grammar-constrained engine (XGrammar) would be forced to emit.
    Covers the common keywords; anything it cannot honour (e.g. `pattern`) is caught by the validation afterwards."""
    if not isinstance(schema, dict) or depth > 8:
        return None
    if "const" in schema:
        return schema["const"]
    if schema.get("enum"):
        return schema["enum"][0]
    for k in ("anyOf", "oneOf", "allOf"):
        if schema.get(k):
            return instance_from_schema(schema[k][0], depth + 1)
    t = schema.get("type", "object" if "properties" in schema else "string")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), "null")
    if t == "object":
        props = schema.get("properties", {})
        return {k: instance_from_schema(v, depth + 1) for k, v in props.items()}
    if t == "array":
        n = max(1, int(schema.get("minItems", 1)))
        return [instance_from_schema(schema.get("items", {}), depth + 1) for _ in range(n)]
    if t == "integer":
        return int(schema.get("minimum", 0))
    if t == "number":
        return float(schema.get("minimum", 0))
    if t == "boolean":
        return True
    if t == "null":
        return None
    fmt = schema.get("format")
    s = {"date": "2026-01-01", "date-time": "2026-01-01T00:00:00Z", "email": "user@example.com", "uri": "https://example.com"}.get(fmt, "mock")
    return s.ljust(int(schema.get("minLength", 0)), "x")


def format_tool_call(parser: str, name: str, args: dict) -> str:
    """The raw text a model family emits for one tool call; the product's parsers turn it into OpenAI tool_calls."""
    if parser == "llama3_json":
        return json.dumps({"name": name, "parameters": args})
    if parser == "mistral":
        return "[TOOL_CALLS]" + json.dumps([{"name": name, "arguments": args}])
    return "<tool_call>\n" + json.dumps({"name": name, "arguments": args}) + "\n</tool_call>"


def _structured_reply(model: str, so: dict) -> str:
    if "json" in so:
        return json.dumps(instance_from_schema(so["json"]))
    if so.get("json_object"):
        return json.dumps({"reply": f"Mock reply from {model}."})
    if "choice" in so:
        return str(so["choice"][0])
    return "mock"                             # regex, grammar, structural_tag: constrained by the engine, not mocked


def mock_reply(model: str, parser: str, req: InferenceRequest, index: int = 0) -> tuple[str, str, list[dict] | None]:
    """(text, finish reason, tool calls) for one choice of a chat or completion request, as vLLM with
    `--enable-auto-tool-choice --tool-call-parser <parser>` returns it: tool calls already parsed (the raw text in
    the model family's format is what the gateway's fallback parsers read when an engine runs without a parser).
    Sampling parameters the request set are echoed at the end, so the reply shows they reached the engine."""
    if req.kind == "chat" and req.tools and req.tool_choice != "none":
        forced = req.tool_choice.get("name") if isinstance(req.tool_choice, dict) else None
        last = req.messages[-1]["role"] if req.messages else "user"
        if forced or req.tool_choice == "required" or last == "user":
            tool = next((t for t in req.tools if t["name"] == forced), req.tools[0])
            args = instance_from_schema(tool.get("parameters") or {"type": "object", "properties": {}}) or {}
            return format_tool_call(parser, tool["name"], args), "tool_calls", [{"name": tool["name"], "arguments": args}]
    if req.structured is not None:
        return _structured_reply(model, req.structured), "stop", None
    if req.response_schema is not None:
        return json.dumps(instance_from_schema(req.response_schema)), "stop", None
    if req.json_mode:
        return json.dumps({"reply": f"Mock reply from {model}."}), "stop", None
    if req.kind == "completion":
        received = len((req.prompt or "").split()) + len((req.suffix or "").split())
        words = f"Mock completion from {model} ({received} words received).".split()
    else:
        received = sum(len(str(m.get("content") or "").split()) for m in req.messages)
        words = f"Mock reply from {model} ({received} words received).".split()
    echo = [f"{k}={_g(req.sampling[k])}" for k in SAMPLING_ECHO if k in req.sampling]
    if echo:
        words += ("[" + ", ".join(echo) + "]").split()
    if index:
        words.append(f"(choice {index + 1})")
    text, finish = " ".join(words), "stop"
    stops = req.sampling.get("stop") or []
    cut = min((text.find(st) for st in stops if st in text), default=-1)
    if cut >= 0:
        text = text[:cut].rstrip()
    words = text.split()
    if len(words) > req.max_tokens:
        return " ".join(words[:req.max_tokens]), "length", None
    return text, finish, None


def mock_reasoning(target_reasoning: str | None, req: InferenceRequest) -> str | None:
    """What a reasoning model thinks before answering, as vLLM's reasoning parser splits it out (`reasoning`,
    chat_completion/protocol.py:112-113). The mock thinks only when the request asks for an effort other than none."""
    if not target_reasoning or req.reasoning_effort in (None, "none"):
        return None
    received = sum(len(str(m.get("content") or "").split()) for m in req.messages) or len((req.prompt or "").split())
    return f"Thinking at {req.reasoning_effort} effort about {received} words."


def mock_embedding(text: str, dims: int) -> list[float]:
    raw = hashlib.shake_256(text.encode()).digest(dims * 2)
    vals = [struct.unpack_from(">h", raw, 2 * i)[0] / 32768.0 for i in range(dims)]
    norm = math.sqrt(sum(v * v for v in vals)) or 1.0
    return [round(v / norm, 6) for v in vals]


def mock_rerank_score(query: str, doc: str) -> float:
    q = {w.strip(".,!?").lower() for w in query.split()}
    d = {w.strip(".,!?").lower() for w in doc.split()}
    return round(len(q & d) / len(q), 6) if q else 0.0


def prompt_tokens(req: InferenceRequest) -> list[str]:
    """Whitespace tokens of the rendered prompt; tools and the schema are part of the prompt, as in a chat template.
    Each image part counts MOCK_IMAGE_TOKENS tokens, keyed by a hash of its URL (the URL itself is not kept)."""
    toks: list[str] = []
    if req.kind == "completion":
        toks.extend((req.prompt or "").split())
        if req.suffix:
            toks.append("<suffix>")
            toks.extend(req.suffix.split())
        return toks
    for m in req.messages:
        toks.append(f"<{m.get('role', 'user')}>")
        toks.extend(str(m.get("content") or "").split())
        for img in m.get("images") or []:
            digest = hashlib.sha256(str(img).encode()).hexdigest()[:12]
            toks.extend(f"<img:{digest}:{i}>" for i in range(MOCK_IMAGE_TOKENS))
    if req.tools:
        toks.extend(json.dumps(req.tools, sort_keys=True).split())
    if req.response_schema is not None:
        toks.extend(json.dumps(req.response_schema, sort_keys=True).split())
    return toks


def _month_start(ts: float) -> float:
    d = datetime.fromtimestamp(ts, timezone.utc)
    return datetime(d.year, d.month, 1, tzinfo=timezone.utc).timestamp()


class DataPlaneMixin:
    """Gateway policy, pools, tiers, reservations, routing, adapters and token metering for `MockGateway`."""

    def _init_dataplane(self) -> None:
        self.token_records: list[dict] = []       # counts only, as Token Factory meters them (A1.5)
        self.policies: dict[tuple, dict] = {}     # ("key", external_id) | ("project", project_id) -> policy
        self.buckets: dict[tuple, TokenBucket] = {}
        self.serverless_models: dict[str, dict] = {}
        self.pools: dict[str, Pool] = {}
        self.pool_capacity: dict[str, int] = {}   # overrides, e.g. for overload tests
        self.reservations: dict[str, dict] = {}   # reservation id -> {organisation_id, project_id, model, tpm, created, cancelled}
        self.routes: dict[tuple, dict] = {}       # (project_id, name) -> {"rules": [...], "default": [...]}
        self.adapters: dict[str, dict] = {}       # "<endpoint model>:<adapter>" -> {adapter_id, endpoint_id, organisation_id, project_id}
        self.blocked: dict[str, str] = {}         # endpoint id -> reason (licence gate, A1.6)
        self.guardrails: dict[str, dict] = {}     # project id -> rail switches (docs/REDESIGN.md section 5)
        self.refusals: list[dict] = []            # refused requests: time, organisation, project, key, model, code (counts only)
        self._seq = 0

    # ---- configuration pushed by the console ----

    def configure_serverless(self, catalogue: dict[str, dict]) -> None:
        """The shared-pool models with their published limits, pool size and prices (A1.8)."""
        self.serverless_models = {k: dict(v) for k, v in catalogue.items()}

    def set_policy(self, scope: str, ref: str, policy: dict | None) -> None:
        if policy is None:
            self.policies.pop((scope, ref), None)
        else:
            self.policies[(scope, ref)] = dict(policy)
        for k in [k for k in self.buckets if k[:2] == (scope, ref)]:
            del self.buckets[k]

    def set_reservation(self, reservation_id: str, organisation_id: str, project_id: str, model: str, tpm: int) -> None:
        self.reservations[reservation_id] = {"organisation_id": organisation_id, "project_id": project_id, "model": model,
                                             "tpm": tpm, "created": self.clock(), "cancelled": None}

    def cancel_reservation(self, reservation_id: str) -> None:
        r = self.reservations.get(reservation_id)
        if r and r["cancelled"] is None:
            r["cancelled"] = self.clock()

    def reserved_tpm(self, model: str) -> int:
        return sum(r["tpm"] for r in self.reservations.values() if r["model"] == model and r["cancelled"] is None)

    def set_guardrails(self, project_id: str, config: dict | None) -> None:
        if config is None:
            self.guardrails.pop(project_id, None)
        else:
            self.guardrails[project_id] = config

    def set_route(self, project_id: str, name: str, rules: dict | None) -> None:
        if rules is None:
            self.routes.pop((project_id, name), None)
        else:
            self.routes[(project_id, name)] = rules

    def publish_adapter(self, model_name: str, adapter_id: str, endpoint_id: str, organisation_id: str, project_id: str) -> None:
        self.adapters[model_name] = {"adapter_id": adapter_id, "endpoint_id": endpoint_id,
                                     "organisation_id": organisation_id, "project_id": project_id}

    def unpublish_adapter(self, model_name: str) -> None:
        self.adapters.pop(model_name, None)

    def set_blocked(self, endpoint_id: str, reason: str | None) -> None:
        if reason is None:
            self.blocked.pop(endpoint_id, None)
        else:
            self.blocked[endpoint_id] = reason

    def set_pool_capacity(self, pool: str, tpm: int) -> None:
        self.pool_capacity[pool] = tpm
        if pool in self.pools:
            self.pools[pool].capacity = tpm

    # ---- pools ----

    def _capacity(self, pool: str) -> int:
        if pool in self.pool_capacity:
            return self.pool_capacity[pool]
        if pool.startswith("shared:"):
            model = pool.split(":", 1)[1]
            return max(0, int(self.serverless_models.get(model, {}).get("pool_tpm", 0)) - self.reserved_tpm(model))
        if pool.startswith("reserved:"):
            r = self.reservations.get(pool.split(":", 1)[1])
            return r["tpm"] if r and r["cancelled"] is None else 0
        return DEFAULT_ENDPOINT_TPM

    def pool(self, name: str) -> Pool:
        p = self.pools.get(name)
        if p is None:
            p = self.pools[name] = Pool(self._capacity(name), self.clock)
        else:
            p.capacity = self._capacity(name)     # reservations change the shared pool's size
        return p

    def has_spare_capacity(self, model: str) -> bool:
        """Batch runs only on spare capacity (A1.9): the shared pool is below the batch threshold."""
        if model in self.serverless_models:
            return self.pool(f"shared:{model}").admits(0, TIER_THRESHOLDS["batch"])
        target = self.published.get(model)
        return target is None or self.pool(f"endpoint:{target['endpoint_id']}").admits(0, TIER_THRESHOLDS["batch"])

    # ---- requests ----

    def authenticate(self, bearer: str) -> dict:
        from .gateway import GatewayError
        digest = hashlib.sha256((bearer or "").encode()).hexdigest()
        for external_id, k in self.keys.items():
            if k["hash"] == digest:
                if k["revoked"]:
                    break
                return {**k, "external_id": external_id}
        raise GatewayError(401, "invalid_api_key", "Invalid or revoked API key")

    def key_info(self, external_id: str) -> dict:
        from .gateway import GatewayError
        k = self.keys.get(external_id)
        if k is None or k["revoked"]:
            raise GatewayError(401, "invalid_api_key", "Invalid or revoked API key")
        return {**k, "external_id": external_id}

    def infer(self, bearer: str, req: InferenceRequest, serverless_allowed: bool = False) -> dict:
        return self.infer_for_key(self.authenticate(bearer), req, serverless_allowed)

    def infer_for_key(self, key: dict, req: InferenceRequest, serverless_allowed: bool = False) -> dict:
        from .gateway import GatewayError
        if "inference" not in key["scopes"]:
            raise GatewayError(403, "scope_not_allowed", "Key does not allow inference")
        if req.service_tier not in TIERS:
            raise GatewayError(400, "invalid_service_tier", f"service_tier must be one of {list(TIERS)}")
        try:
            rails = self.guardrails.get(key["project_id"]) if req.kind == "chat" else None
            if rails:
                req = self._input_rails(rails, req)
            out = self._routed(key, req, serverless_allowed) if req.model.startswith("route/") else self._serve(key, req, serverless_allowed)
        except GatewayError as e:
            self.refusals.append({"ts": self.clock(), "organisation_id": key["organisation_id"], "project_id": key["project_id"],
                                  "key_id": key["external_id"], "model": req.model, "code": e.code, "status": e.status})
            raise
        if rails and out.get("text"):
            from .guardrails import get_rails
            res = get_rails().check_output(rails, out["text"])
            out["text"] = res.text if res.allowed else "I can't help with that."
            out["guardrails"] = res.fired
            for i, c in enumerate(out.get("choices") or []):
                if c.get("text"):
                    r = res if i == 0 else get_rails().check_output(rails, c["text"])
                    c["text"] = r.text if r.allowed else "I can't help with that."
        return out

    def _input_rails(self, rails: dict, req: InferenceRequest) -> InferenceRequest:
        """Input rails over the user's messages: a blocked request stops here; PII is masked before the model sees it."""
        from .gateway import GatewayError
        from .guardrails import get_rails
        msgs, fired = [], []
        for m in req.messages:
            if m.get("role") == "user" and isinstance(m.get("content"), str):
                res = get_rails().check_input(rails, m["content"])
                fired += res.fired
                if not res.allowed:
                    raise GatewayError(400, "guardrail_blocked", "The request was blocked by the project's guardrails",
                                       rails=[f["rail"] for f in res.fired if f["rail"] != "pii_masking"])
                m = {**m, "content": res.text}
            msgs.append(m)
        return InferenceRequest(**{**req.__dict__, "messages": msgs})

    def _routed(self, key: dict, req: InferenceRequest, serverless_allowed: bool) -> dict:
        """A1.19: a virtual model name resolved by the project's routing rules, with a fall-back chain."""
        from .gateway import GatewayError
        name = req.model.removeprefix("route/")
        rules = self.routes.get((key["project_id"], name))
        if rules is None:
            raise GatewayError(404, "model_not_found", f"No routing rule named {name}")
        chain, matched = rules.get("default", []), None
        for i, rule in enumerate(rules.get("rules", [])):
            if rule.get("task") in (None, req.task):
                chain, matched = rule["targets"], i
                break
        ceiling = None if matched is None else rules["rules"][matched].get("max_price_per_mtok")
        attempts = []
        for target in chain:
            price = self.serverless_models.get(target, {}).get("price_output")
            if ceiling is not None and price is not None and price > ceiling:
                attempts.append({"model": target, "skipped": "over_cost_ceiling"})
                continue
            try:
                sub = InferenceRequest(**{**req.__dict__, "model": target})
                out = self._serve(key, sub, serverless_allowed)
            except GatewayError as e:
                if e.code not in RETRYABLE:
                    raise
                attempts.append({"model": target, "error": e.code})
                continue
            out["model"] = req.model
            out["route"] = {"name": name, "rule": matched, "served_by": target, "attempts": attempts}
            return out
        raise GatewayError(503, "routes_exhausted", f"No target of route {name} could serve the request", attempts=attempts)

    def _resolve(self, key: dict, req: InferenceRequest, serverless_allowed: bool) -> Target:
        from .gateway import GatewayError
        org, project, model = key["organisation_id"], key["project_id"], req.model
        batch = req.batch_id
        if model in self.adapters:                                 # A1.21: "<endpoint model>:<adapter>"
            a = self.adapters[model]
            if a["project_id"] != project:
                raise GatewayError(404, "model_not_found", f"No published endpoint for {model}")
            self._check_blocked(a["endpoint_id"])
            ids = self._endpoint_models(a["endpoint_id"])
            return Target(model, "chat", tool_parser_for(ids), [Lane(f"endpoint:{a['endpoint_id']}", None, "lora", a["adapter_id"],
                                                                     "dedicated.lora", "inference")],
                          reasoning_parser=reasoning_parser_for(ids), vision=is_vision(ids))
        target = self.published.get(model)
        if target is not None:
            if target["project_id"] != project:
                raise GatewayError(404, "model_not_found", f"No published endpoint for {model}")
            self._check_blocked(target["endpoint_id"])
            kind = self._endpoint_type(target["endpoint_id"])
            prefix = "serverless" if kind == "serverless" else "dedicated"
            ids = self._endpoint_models(target["endpoint_id"])
            return Target(model, "chat", tool_parser_for(ids), [Lane(f"endpoint:{target['endpoint_id']}", None, "dedicated",
                                                                     target["endpoint_id"], prefix,
                                                                     "serverless" if kind == "serverless" else "inference",
                                                                     shared=kind in ("shared", "serverless"))],
                          reasoning_parser=reasoning_parser_for(ids), vision=is_vision(ids))
        info = self.serverless_models.get(model)
        if info is None:
            raise GatewayError(404, "model_not_found", f"No published endpoint for {model}")
        lanes = []
        if batch:
            lanes.append(Lane(f"shared:{model}", TIER_THRESHOLDS["batch"], "batch", batch, f"batch.{model}", "serverless"))
        else:
            for rid, r in self.reservations.items():               # A1.18: the reservation first, then the shared pool
                if r["project_id"] == project and r["organisation_id"] == org and r["model"] == model and r["cancelled"] is None:
                    lanes.append(Lane(f"reserved:{rid}", 1.0, "reserved", rid, f"reserved.{model}", "serverless"))
            tier = "" if req.service_tier == "standard" else f".{req.service_tier}"
            lanes.append(Lane(f"shared:{model}", None, "serverless", f"serverless:{model}", f"serverless.{model}{tier}",
                              "serverless"))
        if not serverless_allowed:
            lanes = [l for l in lanes if l.kind == "reserved"]
            if not lanes:
                raise GatewayError(403, "serverless_not_enabled",
                                   "Serverless is not enabled for this key's project; sign up at POST /v1/inference/serverless/signup")
        return Target(model, info.get("type", "chat"), info.get("tool_parser") or tool_parser_for(model), lanes,
                      {"requests_per_minute": info.get("rpm"), "tokens_per_minute": info.get("tpm")},
                      reasoning_parser=info.get("reasoning_parser", reasoning_parser_for(model)),
                      vision=bool(info.get("vision", is_vision(model))))

    def _endpoint_models(self, endpoint_id: str) -> str:
        """What a deployment serves, as text the family checks read: its name and its routes' model references."""
        from .serving import get_serving
        for ep in getattr(get_serving(), "endpoints", {}).values():
            if ep["spec"].endpoint_id == endpoint_id:
                return " ".join([ep["spec"].name] + [f"{r.base_model or ''} {r.artifact_uri}" for r in ep.get("routes", [])])
        return ""

    def cache_salt(self, organisation_id: str, customer_salt: str | None = None) -> str:
        """vLLM's `cache_salt` for a request (chat_completion/protocol.py:537-549: "the prefix cache will be salted
        with the provided string to prevent an attacker to guess prompts in multi-user environments ... e.g., 43
        characters base64-encoded, corresponding to 256 bit"). HMAC-SHA256 of the organisation (and the customer's
        own salt, if sent) under the gateway's key: 43 base64url characters, never '/', '@', '\\' or NUL
        (generate/base/protocol.py:52-71). Requests of different organisations can never share prefix-cache blocks,
        whatever salt a customer sends, so cache-hit timing cannot reveal another tenant's prompts."""
        import base64
        import hmac
        import os
        key = os.getenv("GATEWAY_CACHE_SALT_KEY", "dev-cache-salt-key").encode()
        msg = organisation_id + ("\x1f" + customer_salt if customer_salt else "")
        return base64.urlsafe_b64encode(hmac.new(key, msg.encode(), hashlib.sha256).digest()).decode().rstrip("=")

    def _endpoint_type(self, endpoint_id: str) -> str:
        from .serving import get_serving
        for ep in getattr(get_serving(), "endpoints", {}).values():
            if ep["spec"].endpoint_id == endpoint_id:
                return ep["spec"].type
        return "dedicated"

    def _check_blocked(self, endpoint_id: str) -> None:
        from .gateway import GatewayError
        if endpoint_id in self.blocked:
            raise GatewayError(403, "licence_not_approved", self.blocked[endpoint_id])

    def _bucket(self, scope: str, ref: str, kind: str, per_minute: int) -> TokenBucket:
        k = (scope, ref, kind, per_minute)
        if k not in self.buckets:
            self.buckets[k] = TokenBucket(per_minute, self.clock)
        return self.buckets[k]

    def _limits(self, key: dict, target: Target) -> list[tuple[TokenBucket, str, str]]:
        """Every bucket a request draws from: (bucket, what it limits, scope label)."""
        out = []
        scopes = [("key", key["external_id"], self.policies.get(("key", key["external_id"]))),
                  ("project", key["project_id"], self.policies.get(("project", key["project_id"])))]
        if target.published_limits and all(l.kind == "serverless" for l in target.lanes):   # not for reserved throughput
            scopes.append(("published", f"{key['project_id']}:{target.model}", target.published_limits))
        for scope, ref, pol in scopes:
            if not pol:
                continue
            if pol.get("requests_per_minute"):
                out.append((self._bucket(scope, ref, "rpm", pol["requests_per_minute"]), "requests_per_minute", scope))
            if pol.get("tokens_per_minute"):
                out.append((self._bucket(scope, ref, "tpm", pol["tokens_per_minute"]), "tokens_per_minute", scope))
        return out

    def _tokens_used(self, field_: str, ref: str) -> int:
        start = _month_start(self.clock())
        return sum(r["input_tokens"] + r["cache_read_input_tokens"] + r["output_tokens"]
                   for r in self.token_records if r[field_] == ref and r["ts"] >= start)

    def _check_policy(self, key: dict, model: str) -> None:
        """A1.3: approved-model lists and monthly token budgets, per key and per project."""
        from .gateway import GatewayError
        for scope, ref, field_ in (("key", key["external_id"], "key_id"), ("project", key["project_id"], "project_id")):
            pol = self.policies.get((scope, ref)) or {}
            approved = pol.get("approved_models")
            if approved and model not in approved:
                raise GatewayError(403, "model_not_approved", f"{model} is not on the {scope}'s approved-model list",
                                   scope=scope)
            budget = pol.get("token_budget")
            if budget is not None and self._tokens_used(field_, ref) >= budget:
                raise GatewayError(429, "token_budget_exceeded", f"The {scope}'s monthly token budget of {budget} is used up",
                                   scope=scope, budget=budget)

    def _serve(self, key: dict, req: InferenceRequest, serverless_allowed: bool) -> dict:
        from .gateway import GatewayError
        target = self._resolve(key, req, serverless_allowed)
        wants = {"chat": "chat", "completion": "chat", "embeddings": "embedding", "rerank": "rerank"}[req.kind]
        if target.model_type != wants:
            raise GatewayError(400, "model_type_mismatch", f"{target.model} is a {target.model_type} model, not {wants}")
        if req.kind == "chat" and any(m.get("images") for m in req.messages) and not target.vision:
            raise GatewayError(400, "model_not_multimodal", f"{target.model} does not take image input")
        self._check_policy(key, target.model)
        toks = prompt_tokens(req) if req.kind in ("chat", "completion") else \
            [w for t in (req.inputs if req.kind == "embeddings" else [req.query, *req.documents]) for w in t.split()]
        estimate = len(toks)
        limits = [] if req.batch_id else self._limits(key, target)   # batch has its own queue, not the per-minute limits
        for bucket, what, scope in limits:
            wait = bucket.wait_for(1 if what == "requests_per_minute" else estimate)
            if wait > 0:
                raise GatewayError(429, "rate_limit_exceeded", f"{what} limit for this {scope} reached",
                                   limit=what, scope=scope, retry_after=max(1, math.ceil(wait)))
        tier = "batch" if req.batch_id else req.service_tier
        lane = None
        for candidate in target.lanes:
            threshold = candidate.threshold if candidate.threshold is not None else TIER_THRESHOLDS[tier]
            if self.pool(candidate.pool).admits(estimate, threshold):
                lane = candidate
                break
        if lane is None:
            p = self.pool(target.lanes[-1].pool)
            code = "reservation_exceeded" if target.lanes[-1].kind == "reserved" else "capacity_exceeded"
            raise GatewayError(429, code, f"{target.model} is overloaded; {tier} requests are being shed",
                               service_tier=tier, shed_order=SHED_ORDER, retry_after=p.retry_after())

        self._seq += 1
        # Tenant isolation of the prefix cache: on a lane whose engine serves more than one organisation (the shared
        # pool, reservations carved from it, batch, shared deployments) the salt is always set; elsewhere only when
        # the customer sends one, and then still bound to the organisation.
        shared = lane.shared or lane.kind in ("serverless", "reserved", "batch")
        salt = self.cache_salt(key["organisation_id"], req.cache_salt) if (shared or req.cache_salt) else None
        priority = TIER_PRIORITY.get(tier, 0) if lane.kind in ("serverless", "reserved", "batch") else 0
        req = InferenceRequest(**{**req.__dict__, "cache_salt": salt})
        out = self._engine(lane, target, req, toks, key, priority)
        n_in, n_cached, n_out = out["input_tokens"], out["cache_read_input_tokens"], out["output_tokens"]
        for bucket, what, _ in limits:
            bucket.take(1 if what == "requests_per_minute" else n_in + n_cached + n_out)
        self.pool(lane.pool).add(n_in + n_cached + n_out)
        t = mock_latency(n_in, n_cached, n_out, tier)
        ttft_ms, latency_ms = t["ttft_ms"], t["latency_ms"]
        out["timing"] = {"ttft_ms": ttft_ms, "latency_ms": latency_ms}
        self.token_records.append({"ts": self.clock(), "ttft_ms": ttft_ms, "latency_ms": latency_ms,
                                   "itl_hist": t["itl_hist"], "tpot_us": t["tpot_us"],
                                   "organisation_id": key["organisation_id"], "project_id": key["project_id"],
                                   "key_id": key["external_id"], "resource_id": lane.resource_id, "kind": lane.kind,
                                   "sku_prefix": lane.sku_prefix, "service_key": lane.service_key, "model": target.model,
                                   "service_tier": tier, "input_tokens": n_in, "cache_read_input_tokens": n_cached,
                                   "output_tokens": n_out})
        return {"id": f"{self._seq:010d}", "created": int(self.clock()), "model": req.model, "served_model": target.model,
                "kind": req.kind, "tool_parser": target.tool_parser, "reasoning_parser": target.reasoning_parser,
                "service_tier": tier, "pool": lane.kind,
                "resource_id": lane.resource_id, "route": None, **out}

    def _engine(self, lane: Lane, target: Target, req: InferenceRequest, toks: list[str], key: dict, priority: int = 0) -> dict:
        """The serving engine behind the lane. The mock engine (MockServing) keeps the prefix cache (A1.14), salted
        with `req.cache_salt`, and its own per-resource token counters, which the reconciliation compares with the
        ledger (A1.5, E6, P10). `priority` is vLLM's per-request priority (TIER_PRIORITY)."""
        from .serving import get_serving
        engine = get_serving()
        labels = (key["organisation_id"], key["project_id"], lane.resource_id)
        out: dict = {"text": None, "finish_reason": "stop", "embeddings": None, "scores": None, "tool_calls": None,
                     "reasoning": None, "logprobs": None, "choices": None, "engine_priority": priority}
        if req.kind in ("chat", "completion"):
            choices, n_out = [], 0
            reasoning = mock_reasoning(target.reasoning_parser, req) if req.kind == "chat" else None
            for i in range(int(req.sampling.get("n") or 1)):
                text, finish, calls = mock_reply(target.model, target.tool_parser, req, i)
                words = text.split()
                n_out += len(words) + len((reasoning or "").split())
                choices.append({"text": None if calls else text, "raw_text": text, "finish_reason": finish,
                                "tool_calls": calls, "reasoning": reasoning if req.include_reasoning else None,
                                "logprobs": None if calls else mock_logprobs(words, req.sampling)})
            first = choices[0]
            out.update(text=first["raw_text"],
                       finish_reason=first["finish_reason"], tool_calls=first["tool_calls"],
                       reasoning=first["reasoning"], logprobs=first["logprobs"], choices=choices)
            cached = engine.engine_run(lane.pool, labels, toks, n_out, cache=True, salt=req.cache_salt)
        elif req.kind == "embeddings":
            dims = int(self.serverless_models.get(target.model, {}).get("dimensions", 1024))
            out["embeddings"] = [mock_embedding(t, dims) for t in req.inputs]
            n_out, cached = 0, engine.engine_run(lane.pool, labels, toks, 0, cache=False)
        else:
            out["scores"] = [mock_rerank_score(req.query, d) for d in req.documents]
            n_out, cached = 0, engine.engine_run(lane.pool, labels, toks, 0, cache=False)
        out.update(input_tokens=len(toks) - cached, cache_read_input_tokens=cached, output_tokens=n_out)
        return out
