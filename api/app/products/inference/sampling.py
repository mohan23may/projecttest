"""Sampling, logprobs, structured outputs, reasoning and multimodal fields of a data-plane request, checked the way
the pinned engine checks them (vLLM v0.35.0, commit 4cc0dd4c), so a request vLLM would refuse is refused here with a
400 before it is metered, and every field vLLM honours reaches it.

Bounds and their source in vLLM (paths under vllm/):
| Field | Rule | Source |
|---|---|---|
| temperature | finite, 0 to 2 | sampling_params.py:691-708 |
| top_p | above 0, at most 1 | sampling_params.py:709-713 |
| top_k | integer; 0 or -1 disable it, else at least 1 | sampling_params.py:716-723 |
| min_p | 0 to 1 | sampling_params.py:724-725 |
| presence_penalty, frequency_penalty | -2 to 2 | sampling_params.py:673-680 |
| repetition_penalty | finite, above 0 | sampling_params.py:681-690 |
| seed | int64 | entrypoints/openai/chat_completion/protocol.py:280 |
| stop | a string or at most 4 strings (VLLM_MAX_STOP_STRINGS), none empty | entrypoints/generate/base/protocol.py:25-27; envs.py:116; sampling_params.py:770-771 |
| logit_bias | token id -> bias, clamped to -100..100 | sampling_params.py:499-524 |
| n | at least 1; 1 under greedy sampling (temperature 0) | sampling_params.py:804-808 |
| logprobs, top_logprobs | top_logprobs needs logprobs; at most --max-logprobs (20) | chat_completion/protocol.py:949-962; config/model.py:308 |
| max_completion_tokens | wins over max_tokens; at least 1 | chat_completion/protocol.py:716-718; sampling_params.py:726-730 |
| reasoning_effort | none, minimal, low, medium, high, xhigh, max | renderers/params.py:28; chat_completion/protocol.py:294-305 |
| include_reasoning | boolean, default true | chat_completion/protocol.py:306 |
| structured_outputs | exactly one of json, regex, choice, grammar, json_object, structural_tag; not with a named tool_choice | sampling_params.py:102-141; chat_completion/protocol.py:966-1006 |
| response_format | json_schema -> structured_outputs.json, json_object -> json_object, structural_tag -> structural_tag, overriding structured_outputs | generate/base/protocol.py:197-227 |
| cache_salt | 1 to 128 characters, no '@', '/', '\\' or NUL | generate/base/protocol.py:52-71 |

Platform choices on top (labelled as such): `n` at most 8; logit_bias at most 300 entries; size caps on structured
output constraints (MAX_* below), because XGrammar compiles them on the engine's CPU for every new constraint;
`guided_*` fields are refused, because v0.35.0 ignores them and returns unconstrained output
(entrypoints/serve/engine/protocol.py:20-33,60-70); `priority` is set by the gateway from the service tier, not by
the client; at most MAX_IMAGES images per request (the chart's --limit-mm-per-prompt for vision models).
"""
import json
import math

from ...adapters.gateway import GatewayError

INT64 = (-(2 ** 63), 2 ** 63 - 1)
MAX_STOP = 4
MAX_LOGPROBS = 20
MAX_N = 8                       # platform choice
MAX_LOGIT_BIAS = 300            # platform choice
REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
STRUCTURED_KINDS = ("json", "regex", "choice", "grammar", "json_object", "structural_tag")
MAX_SCHEMA_BYTES = 64 * 1024    # platform choice: JSON schema, grammar or structural tag, serialised
MAX_REGEX_CHARS = 4096          # platform choice
MAX_CHOICES = 256               # platform choice
MAX_CHOICE_CHARS = 1024         # platform choice
MAX_IMAGES = 4                  # platform choice; the chart renders --limit-mm-per-prompt '{"image": 4}' for vision models
MAX_IMAGE_URL_CHARS = 20 * 1024 * 1024   # platform choice: a base64 data URL of about 15 MB
REMOVED_GUIDED = ("guided_json", "guided_regex", "guided_choice", "guided_grammar", "guided_decoding_backend",
                  "guided_whitespace_pattern")


def bad(message: str, param: str | None = None, code: str = "invalid_request") -> GatewayError:
    return GatewayError(400, code, message, **({"param": param} if param else {}))


def _num(body: dict, name: str, lo: float | None = None, hi: float | None = None, lo_open: bool = False) -> float | None:
    v = body.get(name)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise bad(f"{name} must be a finite number", name)
    if lo is not None and (v <= lo if lo_open else v < lo):
        raise bad(f"{name} must be {'above' if lo_open else 'at least'} {lo:g}, got {v}", name)
    if hi is not None and v > hi:
        raise bad(f"{name} must be at most {hi:g}, got {v}", name)
    return v


def _int(body: dict, name: str, lo: int | None = None, hi: int | None = None) -> int | None:
    v = body.get(name)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or float(v) != int(v):
        raise bad(f"{name} must be an integer", name)
    v = int(v)
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        raise bad(f"{name} must be between {lo} and {hi}, got {v}", name)
    return v


def sampling(body: dict, *, completion: bool = False) -> dict:
    """The vLLM SamplingParams fields the request set, checked. Fields left out stay out: the engine applies the
    model's generation config, then its own defaults (chat_completion/protocol.py:737-752)."""
    for g in REMOVED_GUIDED:
        if g in body:
            raise bad(f"{g} was removed from vLLM and would be ignored; use structured_outputs or response_format", g,
                      "unsupported_parameter")
    if "priority" in body:
        raise bad("priority is set by the gateway from service_tier", "priority", "unsupported_parameter")
    out: dict = {}
    if (t := _num(body, "temperature", 0, 2)) is not None:
        out["temperature"] = t
    if (p := _num(body, "top_p", 0, 1, lo_open=True)) is not None:
        out["top_p"] = p
    if (k := _int(body, "top_k", -1, None)) is not None:
        out["top_k"] = k
    if (m := _num(body, "min_p", 0, 1)) is not None:
        out["min_p"] = m
    for name in ("presence_penalty", "frequency_penalty"):
        if (v := _num(body, name, -2, 2)) is not None:
            out[name] = v
    if (r := _num(body, "repetition_penalty", 0, None, lo_open=True)) is not None:
        out["repetition_penalty"] = r
    if (s := _int(body, "seed", *INT64)) is not None:
        out["seed"] = s
    stop = body.get("stop")
    if stop is not None and stop != []:
        stops = [stop] if isinstance(stop, str) else stop
        if not isinstance(stops, list) or not all(isinstance(x, str) for x in stops):
            raise bad("stop must be a string or a list of strings", "stop")
        if len(stops) > MAX_STOP:
            raise bad(f"stop takes at most {MAX_STOP} strings", "stop")
        if any(not x for x in stops):
            raise bad("stop cannot contain an empty string", "stop")
        out["stop"] = stops
    lb = body.get("logit_bias")
    if lb is not None:
        if not isinstance(lb, dict):
            raise bad("logit_bias must map token ids to numbers", "logit_bias")
        if len(lb) > MAX_LOGIT_BIAS:
            raise bad(f"logit_bias takes at most {MAX_LOGIT_BIAS} entries", "logit_bias")
        clean = {}
        for tok, bias in lb.items():
            try:
                tid = int(tok)
            except (TypeError, ValueError):
                raise bad(f"logit_bias key {tok!r} is not a token id", "logit_bias") from None
            if tid < 0 or isinstance(bias, bool) or not isinstance(bias, (int, float)) or not math.isfinite(bias):
                raise bad("logit_bias maps non-negative token ids to finite numbers", "logit_bias")
            clean[str(tid)] = max(-100.0, min(100.0, float(bias)))
        if clean:
            out["logit_bias"] = clean
    if (n := _int(body, "n", 1, MAX_N)) is not None:
        if n > 1 and out.get("temperature", 1.0) < 1e-5:
            raise bad(f"n must be 1 when using greedy sampling, got {n}", "n")
        if n > 1 and body.get("stream"):
            raise bad("n above 1 is offered without streaming", "n", "unsupported_parameter")
        out["n"] = n
    if completion:
        if (lp := _int(body, "logprobs", 0, MAX_LOGPROBS)) is not None:
            out["logprobs"], out["top_logprobs"] = True, lp
        return out
    logprobs = body.get("logprobs")
    if logprobs is not None and not isinstance(logprobs, bool):
        raise bad("logprobs must be true or false", "logprobs")
    top = _int(body, "top_logprobs", 0, MAX_LOGPROBS)
    if top and not logprobs:
        raise bad("when using top_logprobs, logprobs must be set to true", "top_logprobs")
    if logprobs:
        out["logprobs"], out["top_logprobs"] = True, top or 0
    return out


def max_tokens(body: dict, *names: str, default: int = 256) -> int:
    for n in names:
        if body.get(n) is not None:
            return _int(body, n, 1, None)
    return default


def reasoning(body: dict) -> tuple[str | None, bool]:
    effort = body.get("reasoning_effort")
    if isinstance(body.get("reasoning"), dict) and effort is None:     # Responses: {"reasoning": {"effort": ...}}
        effort = body["reasoning"].get("effort")
    if effort is not None and effort not in REASONING_EFFORTS:
        raise bad(f"reasoning_effort must be one of {list(REASONING_EFFORTS)}", "reasoning_effort")
    inc = body.get("include_reasoning", True)
    if not isinstance(inc, bool):
        raise bad("include_reasoning must be true or false", "include_reasoning")
    return effort, inc


def cache_salt(body: dict) -> str | None:
    salt = body.get("cache_salt")
    if salt is None:
        return None
    if not isinstance(salt, str) or not salt or len(salt) > 128 or any(c in salt for c in "@/\\\x00"):
        raise bad("cache_salt must be 1 to 128 characters and must not contain '@', '/', '\\' or NUL", "cache_salt")
    return salt


def _size(value) -> int:
    return len(value.encode()) if isinstance(value, str) else len(json.dumps(value).encode())


def structured(body: dict, response_format: dict | None, schema_check) -> dict | None:
    """vLLM's structured_outputs for the request: the `structured_outputs` field with `response_format` applied over
    it, as generate/base/protocol.py:197-227 does. Returns {kind: value} with one kind, or None."""
    so = body.get("structured_outputs")
    out: dict = {}
    if so is not None:
        if not isinstance(so, dict):
            raise bad("structured_outputs must be an object", "structured_outputs")
        unknown = set(so) - set(STRUCTURED_KINDS) - {"disable_any_whitespace", "disable_additional_properties",
                                                     "whitespace_pattern"}
        if unknown:
            raise bad(f"structured_outputs does not take {sorted(unknown)}", "structured_outputs")
        out = {k: so[k] for k in STRUCTURED_KINDS if so.get(k) is not None}
        for opt in ("disable_any_whitespace", "disable_additional_properties"):
            if opt in so:
                if not isinstance(so[opt], bool):
                    raise bad(f"structured_outputs.{opt} must be true or false", "structured_outputs")
                out[opt] = so[opt]
        if so.get("whitespace_pattern") is not None:
            out["whitespace_pattern"] = str(so["whitespace_pattern"])[:MAX_REGEX_CHARS]
    rf = response_format or {}
    if rf.get("type") in ("json_schema", "json_object", "structural_tag"):
        for k in STRUCTURED_KINDS:
            out.pop(k, None)
        if rf["type"] == "json_schema":
            js = rf.get("json_schema")
            if not isinstance(js, dict):
                raise bad("When response_format type is 'json_schema', the 'json_schema' field must be provided",
                          "response_format")
            out["json"] = js.get("schema")
        elif rf["type"] == "json_object":
            out["json_object"] = True
        else:
            out["structural_tag"] = json.dumps({k: v for k, v in rf.items()})
    kinds = [k for k in STRUCTURED_KINDS if k in out]
    if not kinds:
        return None
    if len(kinds) > 1:
        raise bad(f"You can only use one kind of structured outputs constraint, got {kinds}", "structured_outputs")
    k = kinds[0]
    v = out[k]
    if k == "json":
        if isinstance(v, str):
            try:
                v = json.loads(v)
            except ValueError:
                raise bad("structured_outputs.json is not valid JSON", "structured_outputs") from None
        if _size(v) > MAX_SCHEMA_BYTES:
            raise bad(f"The JSON schema is larger than {MAX_SCHEMA_BYTES // 1024} KiB", "structured_outputs")
        out["json"] = schema_check(v)
    elif k == "json_object":
        if v is not True:
            raise bad("structured_outputs.json_object must be true", "structured_outputs")
    elif k == "regex":
        if not isinstance(v, str) or not v or len(v) > MAX_REGEX_CHARS:
            raise bad(f"structured_outputs.regex must be a string of 1 to {MAX_REGEX_CHARS} characters", "structured_outputs")
    elif k == "choice":
        if not isinstance(v, list) or not v or len(v) > MAX_CHOICES or \
                not all(isinstance(c, str) and 0 < len(c) <= MAX_CHOICE_CHARS for c in v):
            raise bad(f"structured_outputs.choice must list 1 to {MAX_CHOICES} non-empty strings of at most "
                      f"{MAX_CHOICE_CHARS} characters", "structured_outputs")
    elif k in ("grammar", "structural_tag"):
        if not isinstance(v, str) or not v or _size(v) > MAX_SCHEMA_BYTES:
            raise bad(f"structured_outputs.{k} must be a string of at most {MAX_SCHEMA_BYTES // 1024} KiB", "structured_outputs")
    return out


def images(content) -> list[str]:
    """The image URLs of an OpenAI content list (`image_url` parts): https URLs or base64 data URLs. Passed to the
    engine with the request and never kept."""
    if not isinstance(content, list):
        return []
    urls = []
    for p in content:
        if isinstance(p, dict) and p.get("type") == "image_url":
            iu = p.get("image_url")
            url = iu.get("url") if isinstance(iu, dict) else iu
            if not isinstance(url, str) or not (url.startswith("https://") or url.startswith("data:image/")):
                raise bad("image_url.url must be an https URL or a data:image/... URL", "messages")
            if len(url) > MAX_IMAGE_URL_CHARS:
                raise bad("An image is larger than the request limit", "messages")
            urls.append(url)
        elif isinstance(p, dict) and p.get("type") in ("input_audio", "video_url", "audio_url", "file"):
            raise bad(f"Content parts of type {p['type']!r} are not offered", "messages", "unsupported_parameter")
    return urls
