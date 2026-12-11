"""Request and response formats of the data plane (A1.20): OpenAI Chat Completions, OpenAI Responses, Anthropic
Messages, embeddings and rerank, translated to and from the gateway's `InferenceRequest`.

Sampling, logprobs, structured outputs, reasoning and image parts are checked in `sampling.py` against vLLM v0.35.0's
own rules and passed to the engine. Structured output is constrained by the engine (`structured_outputs`, XGrammar);
a JSON reply is also validated against the schema with `jsonschema`, and a `choice` reply against the choices, as the
API layer's check. Tool calls come back parsed by the engine (vLLM `--enable-auto-tool-choice --tool-call-parser`);
the gateway's own parsers (`toolcalls.py`) read the text only when an engine returned none.
"""
import json

import jsonschema

from ...adapters.gateway import GatewayError, InferenceRequest
from . import sampling as sp, toolcalls

TIER_ALIASES = {None: "standard", "auto": "standard", "default": "standard", "standard": "standard",
                "standard_only": "standard", "priority": "priority", "scale": "priority", "flex": "background",
                "background": "background"}
ERROR_TYPES = {400: "invalid_request_error", 401: "authentication_error", 403: "permission_error", 404: "not_found_error",
               409: "invalid_request_error", 413: "request_too_large", 422: "invalid_request_error",
               429: "rate_limit_error"}


def bad(message: str, code: str = "invalid_request", status: int = 400) -> GatewayError:
    return GatewayError(status, code, message)


def tier(value) -> str:
    return TIER_ALIASES.get(value, str(value))


def _text(content) -> str:
    """Plain text of OpenAI or Anthropic content (a string or a list of parts)."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for p in content:
            if isinstance(p, str):
                out.append(p)
            elif isinstance(p, dict):
                if p.get("type") in ("text", "input_text", "output_text"):
                    out.append(str(p.get("text", "")))
                elif p.get("type") == "tool_use":
                    out.append(json.dumps({"name": p.get("name"), "arguments": p.get("input", {})}))
                elif p.get("type") == "tool_result":
                    out.append(_text(p.get("content")))
        return " ".join(out)
    return str(content)


def _schema(schema) -> dict:
    if not isinstance(schema, dict):
        raise bad("The JSON schema must be an object", "invalid_json_schema")
    try:
        jsonschema.validators.validator_for(schema).check_schema(schema)
    except jsonschema.SchemaError as e:
        raise bad(f"Invalid JSON schema: {e.message}", "invalid_json_schema") from e
    return schema


def _require(body: dict, *names: str) -> None:
    for n in names:
        if n not in body or body[n] in (None, "", []):
            raise bad(f"'{n}' is required")


# ---- OpenAI Chat Completions ----

def from_chat(body: dict, task: str | None) -> InferenceRequest:
    _require(body, "model", "messages")
    messages, n_images = [], 0
    for m in body["messages"]:
        if not isinstance(m, dict) or "role" not in m:
            raise bad("Each message needs a role")
        content = _text(m.get("content"))
        if m.get("tool_calls"):
            content = " ".join([content] + [json.dumps(c.get("function", {})) for c in m["tool_calls"]]).strip()
        msg = {"role": m["role"], "content": content}
        imgs = sp.images(m.get("content")) if m["role"] == "user" else []
        if imgs:
            msg["images"] = imgs
            n_images += len(imgs)
        messages.append(msg)
    if n_images > sp.MAX_IMAGES:
        raise bad(f"At most {sp.MAX_IMAGES} images per request")
    tools = [{"name": t["function"]["name"], "description": t["function"].get("description", ""),
              "parameters": t["function"].get("parameters") or {"type": "object", "properties": {}}}
             for t in body.get("tools") or [] if t.get("type") == "function"]
    choice = body.get("tool_choice", "auto")
    if isinstance(choice, dict):
        choice = {"name": (choice.get("function") or {}).get("name")}
    rf = body.get("response_format") or {}
    so = sp.structured(body, rf, _schema)
    if so and isinstance(choice, dict) and any(k in so for k in ("json", "regex", "choice")):
        raise bad("You can only either use constraints for structured outputs or tools, not both")
    effort, include = sp.reasoning(body)
    return InferenceRequest(model=body["model"], messages=messages,
                            max_tokens=sp.max_tokens(body, "max_completion_tokens", "max_tokens"),
                            tools=tools or None, tool_choice=choice, response_schema=(so or {}).get("json"),
                            json_mode=bool((so or {}).get("json_object")), service_tier=tier(body.get("service_tier")),
                            task=(body.get("metadata") or {}).get("task") or task, sampling=sp.sampling(body),
                            structured=so, reasoning_effort=effort, include_reasoning=include,
                            cache_salt=sp.cache_salt(body))


# ---- legacy completions (/v1/completions): raw prompts and fill-in-the-middle ----

def from_completions(body: dict, task: str | None) -> InferenceRequest:
    """vLLM's CompletionRequest (entrypoints/openai/completion/protocol.py:53-): one text prompt, an optional
    `suffix` for fill-in-the-middle, and the same sampling fields as chat. `logprobs` here is an integer (0 to 20)."""
    _require(body, "model", "prompt")
    prompt = body["prompt"]
    if isinstance(prompt, list):
        if len(prompt) != 1 or not isinstance(prompt[0], str):
            raise bad("Send one text prompt per request", "unsupported_parameter")
        prompt = prompt[0]
    if not isinstance(prompt, str):
        raise bad("prompt must be a string")
    if body.get("echo"):
        raise GatewayError(400, "unsupported_parameter", "echo is not offered")
    suffix = body.get("suffix")
    if suffix is not None and not isinstance(suffix, str):
        raise bad("suffix must be a string")
    rf = body.get("response_format") or {}
    so = sp.structured(body, rf, _schema)
    return InferenceRequest(model=body["model"], kind="completion", prompt=prompt, suffix=suffix,
                            max_tokens=sp.max_tokens(body, "max_tokens", default=16), response_schema=(so or {}).get("json"),
                            json_mode=bool((so or {}).get("json_object")), structured=so,
                            service_tier=tier(body.get("service_tier")), task=task,
                            sampling=sp.sampling(body, completion=True), cache_salt=sp.cache_salt(body))


def _completion_logprobs(lps: list[dict] | None) -> dict | None:
    if lps is None:
        return None
    offsets, at = [], 0
    for t in lps:
        offsets.append(at)
        at += len(t["token"])
    return {"tokens": [t["token"] for t in lps], "token_logprobs": [t["logprob"] for t in lps],
            "top_logprobs": [{a["token"]: a["logprob"] for a in t["top_logprobs"]} for t in lps], "text_offset": offsets}


def completion_response(r: dict, f: dict) -> dict:
    prompt = r["input_tokens"] + r["cache_read_input_tokens"]
    return {"id": f"cmpl-{r['id']}", "object": "text_completion", "created": r["created"], "model": r["model"],
            "choices": [{"index": i, "text": c["content"] or "", "logprobs": _completion_logprobs(c["logprobs"]),
                         "finish_reason": c["finish_reason"]} for i, c in enumerate(f["choices"])],
            "usage": {"prompt_tokens": prompt, "completion_tokens": r["output_tokens"], "total_tokens": prompt + r["output_tokens"],
                      "prompt_tokens_details": {"cached_tokens": r["cache_read_input_tokens"]}}, **_extras(r)}


def _finish_one(c: dict, result: dict, req: InferenceRequest, index: int) -> dict:
    content, calls = c.get("text"), list(c.get("tool_calls") or [])
    if req.tools and not calls and content:
        # Fallback: the engine returned the model's raw text (it ran without --tool-call-parser).
        content, calls = toolcalls.parse(result["tool_parser"], content)
    so = req.structured or {}
    if not calls and (req.response_schema is not None or req.json_mode):
        try:
            value = json.loads(content or "")
        except ValueError as e:
            raise GatewayError(502, "structured_output_invalid", "The reply is not valid JSON") from e
        if req.response_schema is not None:
            try:
                jsonschema.validate(value, req.response_schema)
            except jsonschema.ValidationError as e:
                raise GatewayError(502, "structured_output_invalid", f"The reply does not match the schema: {e.message}") from e
    if not calls and "choice" in so and content not in so["choice"]:
        raise GatewayError(502, "structured_output_invalid", "The reply is not one of the choices")
    suffix = "" if index == 0 else f"_{index}"
    calls = [{"id": f"call_{result['id']}{suffix}_{i}", "name": x["name"], "arguments": x["arguments"]} for i, x in enumerate(calls)]
    reason = "tool_calls" if calls else c["finish_reason"] if c["finish_reason"] != "tool_calls" else "stop"
    return {"content": content, "tool_calls": calls, "finish_reason": reason, "reasoning": c.get("reasoning"),
            "logprobs": None if calls else c.get("logprobs")}


def finish(result: dict, req: InferenceRequest) -> dict:
    """Tool calls (the engine's, or parsed from the text as a fallback) and the structured-output check, per choice.
    Returns the first choice's {"content", "tool_calls", "finish_reason", "reasoning", "logprobs"} and "choices"."""
    raw = result.get("choices") or [{"text": result["text"], "finish_reason": result["finish_reason"],
                                     "tool_calls": result.get("tool_calls"), "reasoning": result.get("reasoning"),
                                     "logprobs": result.get("logprobs")}]
    choices = [_finish_one(c, result, req, i) for i, c in enumerate(raw)]
    return {**choices[0], "choices": choices}


def _usage_openai(r: dict) -> dict:
    prompt = r["input_tokens"] + r["cache_read_input_tokens"]
    return {"prompt_tokens": prompt, "completion_tokens": r["output_tokens"], "total_tokens": prompt + r["output_tokens"],
            "prompt_tokens_details": {"cached_tokens": r["cache_read_input_tokens"]}}


def _extras(r: dict) -> dict:
    out = {"service_tier": r["service_tier"]}
    if r.get("route"):
        out["route"] = r["route"]
    if r.get("timing"):
        out["timing"] = r["timing"]          # time to first token and total latency the gateway measured (ms)
    if r.get("guardrails"):
        out["guardrails"] = [{"rail": g["rail"], "stage": g["stage"]} for g in r["guardrails"]]
    return out


def _message(c: dict) -> dict:
    message = {"role": "assistant", "content": c["content"]}
    if c.get("reasoning") is not None:
        message["reasoning"] = c["reasoning"]          # vLLM's field (chat_completion/protocol.py:112-113)
    if c["tool_calls"]:
        message["tool_calls"] = [{"id": t["id"], "type": "function",
                                  "function": {"name": t["name"], "arguments": json.dumps(t["arguments"])}}
                                 for t in c["tool_calls"]]
    return message


def chat_response(r: dict, f: dict) -> dict:
    choices = f.get("choices") or [f]
    return {"id": f"chatcmpl-{r['id']}", "object": "chat.completion", "created": r["created"], "model": r["model"],
            "choices": [{"index": i, "message": _message(c),
                         "logprobs": {"content": c["logprobs"]} if c.get("logprobs") is not None else None,
                         "finish_reason": c["finish_reason"]} for i, c in enumerate(choices)],
            "usage": _usage_openai(r), **_extras(r)}


def chat_chunks(r: dict, f: dict, include_usage: bool):
    """Server-sent events for `stream: true`: role, content word by word, tool calls, finish, usage, [DONE]."""
    base = {"id": f"chatcmpl-{r['id']}", "object": "chat.completion.chunk", "created": r["created"], "model": r["model"]}

    def event(delta: dict, finish_reason=None, **extra) -> str:
        return "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
                                      **extra}) + "\n\n"

    yield event({"role": "assistant", "content": ""})
    if f.get("reasoning"):
        words = f["reasoning"].split(" ")
        for i, w in enumerate(words):
            yield event({"reasoning": w if i == 0 else " " + w})
    if f["content"] and not f["tool_calls"]:
        words = f["content"].split(" ")
        lps = f.get("logprobs")
        for i, w in enumerate(words):
            extra = {"logprobs": {"content": [lps[i]]}} if lps and i < len(lps) else {}
            if extra:
                yield "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {"content": w if i == 0 else " " + w},
                                                                   **extra, "finish_reason": None}]}) + "\n\n"
            else:
                yield event({"content": w if i == 0 else " " + w})
    for i, c in enumerate(f["tool_calls"]):
        yield event({"tool_calls": [{"index": i, "id": c["id"], "type": "function",
                                     "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}}]})
    yield event({}, f["finish_reason"])
    if include_usage:
        yield "data: " + json.dumps({**base, "choices": [], "usage": _usage_openai(r)}) + "\n\n"
    yield "data: [DONE]\n\n"


# ---- OpenAI Responses ----

def from_responses(body: dict, task: str | None) -> InferenceRequest:
    _require(body, "model", "input")
    messages = [{"role": "system", "content": body["instructions"]}] if body.get("instructions") else []
    items = body["input"] if isinstance(body["input"], list) else [{"role": "user", "content": body["input"]}]
    for it in items:
        kind = it.get("type", "message")
        if kind == "message":
            messages.append({"role": it.get("role", "user"), "content": _text(it.get("content"))})
        elif kind == "function_call":
            messages.append({"role": "assistant", "content": json.dumps({"name": it.get("name"), "arguments": it.get("arguments")})})
        elif kind == "function_call_output":
            messages.append({"role": "tool", "content": _text(it.get("output"))})
        else:
            raise bad(f"Input item type {kind!r} is not supported")
    tools = [{"name": t["name"], "description": t.get("description", ""),
              "parameters": t.get("parameters") or {"type": "object", "properties": {}}}
             for t in body.get("tools") or [] if t.get("type") == "function"]
    choice = body.get("tool_choice", "auto")
    if isinstance(choice, dict):
        choice = {"name": choice.get("name")}
    fmt = (body.get("text") or {}).get("format") or {}
    rf = {"type": "json_schema", "json_schema": {"schema": fmt.get("schema")}} if fmt.get("type") == "json_schema" else \
        {"type": fmt.get("type")} if fmt.get("type") == "json_object" else None
    so = sp.structured(body, rf, _schema)
    effort, include = sp.reasoning(body)
    return InferenceRequest(model=body["model"], messages=messages, max_tokens=sp.max_tokens(body, "max_output_tokens"),
                            tools=tools or None, tool_choice=choice, response_schema=(so or {}).get("json"),
                            json_mode=bool((so or {}).get("json_object")), service_tier=tier(body.get("service_tier")),
                            task=(body.get("metadata") or {}).get("task") or task, structured=so,
                            sampling={k: v for k, v in sp.sampling(body).items() if k in ("temperature", "top_p", "seed")},
                            reasoning_effort=effort, include_reasoning=include, cache_salt=sp.cache_salt(body))


def responses_response(r: dict, f: dict, body: dict) -> dict:
    output = []
    if f.get("reasoning"):
        output.append({"type": "reasoning", "id": f"rs_{r['id']}", "summary": [],
                       "content": [{"type": "reasoning_text", "text": f["reasoning"]}]})
    if f["content"] and not f["tool_calls"]:
        output.append({"type": "message", "id": f"msg_{r['id']}", "status": "completed", "role": "assistant",
                       "content": [{"type": "output_text", "text": f["content"], "annotations": []}]})
    for c in f["tool_calls"]:
        output.append({"type": "function_call", "id": f"fc_{c['id']}", "call_id": c["id"], "name": c["name"],
                       "arguments": json.dumps(c["arguments"]), "status": "completed"})
    incomplete = f["finish_reason"] == "length"
    prompt = r["input_tokens"] + r["cache_read_input_tokens"]
    return {"id": f"resp_{r['id']}", "object": "response", "created_at": r["created"],
            "status": "incomplete" if incomplete else "completed",
            "incomplete_details": {"reason": "max_output_tokens"} if incomplete else None, "error": None,
            "model": r["model"], "output": output, "instructions": body.get("instructions"),
            "text": body.get("text") or {"format": {"type": "text"}},
            "store": False,      # nothing is stored: prompts and outputs are never kept (A1.20, P12)
            "usage": {"input_tokens": prompt, "input_tokens_details": {"cached_tokens": r["cache_read_input_tokens"]},
                      "output_tokens": r["output_tokens"],
                      "output_tokens_details": {"reasoning_tokens": len((f.get("reasoning") or "").split())},
                      "total_tokens": prompt + r["output_tokens"]}, **_extras(r)}


# ---- Anthropic Messages ----

def from_messages(body: dict, task: str | None) -> InferenceRequest:
    _require(body, "model", "messages", "max_tokens")
    messages = []
    system = body.get("system")
    if system:
        messages.append({"role": "system", "content": _text(system)})
    for m in body["messages"]:
        if not isinstance(m, dict) or m.get("role") not in ("user", "assistant"):
            raise bad("Each message needs a role of user or assistant")
        blocks = m.get("content") if isinstance(m.get("content"), list) else []
        role = "tool" if blocks and all(isinstance(b, dict) and b.get("type") == "tool_result" for b in blocks) else m["role"]
        messages.append({"role": role, "content": _text(m.get("content"))})
    tools = [{"name": t["name"], "description": t.get("description", ""),
              "parameters": t.get("input_schema") or {"type": "object", "properties": {}}} for t in body.get("tools") or []]
    tc = body.get("tool_choice") or {"type": "auto"}
    choice = {"auto": "auto", "any": "required", "none": "none"}.get(tc.get("type"), "auto")
    if tc.get("type") == "tool":
        choice = {"name": tc.get("name")}
    fmt = body.get("output_format") or (body.get("output_config") or {}).get("format") or {}
    schema = _schema(fmt.get("schema")) if fmt.get("type") == "json_schema" else None
    stops = body.get("stop_sequences")
    sampling = sp.sampling({"temperature": body.get("temperature"), "top_p": body.get("top_p"), "top_k": body.get("top_k"),
                            "stop": stops})
    return InferenceRequest(model=body["model"], messages=messages, max_tokens=sp.max_tokens(body, "max_tokens"),
                            tools=tools or None, tool_choice=choice, response_schema=schema,
                            service_tier=tier(body.get("service_tier")), task=task, sampling=sampling)


def messages_response(r: dict, f: dict) -> dict:
    content = []
    if f["content"] and not f["tool_calls"]:
        content.append({"type": "text", "text": f["content"]})
    for c in f["tool_calls"]:
        content.append({"type": "tool_use", "id": f"toolu_{c['id']}", "name": c["name"], "input": c["arguments"]})
    stop = {"tool_calls": "tool_use", "length": "max_tokens"}.get(f["finish_reason"], "end_turn")
    return {"id": f"msg_{r['id']}", "type": "message", "role": "assistant", "model": r["model"], "content": content,
            "stop_reason": stop, "stop_sequence": None,
            "usage": {"input_tokens": r["input_tokens"], "cache_creation_input_tokens": 0,
                      "cache_read_input_tokens": r["cache_read_input_tokens"], "output_tokens": r["output_tokens"],
                      "service_tier": r["service_tier"]}, **({"route": r["route"]} if r.get("route") else {})}


# ---- embeddings and rerank ----

def from_embeddings(body: dict) -> InferenceRequest:
    _require(body, "model", "input")
    inputs = body["input"] if isinstance(body["input"], list) else [body["input"]]
    if not all(isinstance(i, str) for i in inputs):
        raise bad("input must be a string or a list of strings")
    return InferenceRequest(model=body["model"], kind="embeddings", inputs=inputs, service_tier=tier(body.get("service_tier")))


def embeddings_response(r: dict, body: dict) -> dict:
    dims = body.get("dimensions")
    data = [{"object": "embedding", "index": i, "embedding": v[:dims] if dims else v} for i, v in enumerate(r["embeddings"])]
    n = r["input_tokens"] + r["cache_read_input_tokens"]
    return {"object": "list", "data": data, "model": r["model"], "usage": {"prompt_tokens": n, "total_tokens": n}}


def from_rerank(body: dict) -> InferenceRequest:
    _require(body, "model", "query", "documents")
    docs = [d if isinstance(d, str) else _text([d]) if isinstance(d, dict) else str(d) for d in body["documents"]]
    return InferenceRequest(model=body["model"], kind="rerank", query=str(body["query"]), documents=docs,
                            service_tier=tier(body.get("service_tier")))


def rerank_response(r: dict, body: dict) -> dict:
    order = sorted(range(len(r["scores"])), key=lambda i: (-r["scores"][i], i))
    top = body.get("top_n") or len(order)
    docs = [d if isinstance(d, str) else _text([d]) for d in body["documents"]]
    results = [{"index": i, "relevance_score": r["scores"][i],
                **({"document": {"text": docs[i]}} if body.get("return_documents") else {})} for i in order[:top]]
    return {"id": f"rerank-{r['id']}", "model": r["model"], "results": results,
            "usage": {"total_tokens": r["input_tokens"] + r["cache_read_input_tokens"]}}


# ---- errors ----

def openai_error(e: GatewayError) -> tuple[dict, dict]:
    """(body, headers) in the OpenAI error shape, with the gateway's extra fields (tier, limit, retry_after)."""
    body = {"error": {"message": e.message, "type": ERROR_TYPES.get(e.status, "api_error"), "code": e.code, "param": None,
                      **e.extra}}
    headers = {"Retry-After": str(e.extra["retry_after"])} if "retry_after" in e.extra else {}
    return body, headers


def anthropic_error(e: GatewayError) -> tuple[dict, dict]:
    body = {"type": "error", "error": {"type": ERROR_TYPES.get(e.status, "api_error"), "message": e.message,
                                       "code": e.code, **e.extra}}
    headers = {"retry-after": str(e.extra["retry_after"])} if "retry_after" in e.extra else {}
    return body, headers
