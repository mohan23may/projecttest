"""Request and response formats of the data plane (A1.20): OpenAI Chat Completions, OpenAI Responses, Anthropic
Messages, embeddings and rerank, translated to and from the gateway's `InferenceRequest`.

Structured output: the reply is validated against the supplied JSON schema with `jsonschema` (the engine is expected
to constrain decoding with XGrammar or llguidance; the validation is the API layer's check). Tool calls are parsed
from the model's text by the parser of its family (`toolcalls.py`).
"""
import json

import jsonschema

from ...adapters.gateway import GatewayError, InferenceRequest
from . import toolcalls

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
    messages = []
    for m in body["messages"]:
        if not isinstance(m, dict) or "role" not in m:
            raise bad("Each message needs a role")
        content = _text(m.get("content"))
        if m.get("tool_calls"):
            content = " ".join([content] + [json.dumps(c.get("function", {})) for c in m["tool_calls"]]).strip()
        messages.append({"role": m["role"], "content": content})
    tools = [{"name": t["function"]["name"], "description": t["function"].get("description", ""),
              "parameters": t["function"].get("parameters") or {"type": "object", "properties": {}}}
             for t in body.get("tools") or [] if t.get("type") == "function"]
    choice = body.get("tool_choice", "auto")
    if isinstance(choice, dict):
        choice = {"name": (choice.get("function") or {}).get("name")}
    rf = body.get("response_format") or {}
    schema = _schema((rf.get("json_schema") or {}).get("schema")) if rf.get("type") == "json_schema" else None
    return InferenceRequest(model=body["model"], messages=messages,
                            max_tokens=int(body.get("max_completion_tokens") or body.get("max_tokens") or 256),
                            tools=tools or None, tool_choice=choice, response_schema=schema,
                            json_mode=rf.get("type") == "json_object", service_tier=tier(body.get("service_tier")),
                            task=(body.get("metadata") or {}).get("task") or task)


def finish(result: dict, req: InferenceRequest) -> dict:
    """Parses tool calls and checks structured output. Returns {"content", "tool_calls", "finish_reason"}."""
    content, calls = result["text"], []
    if req.tools:
        content, calls = toolcalls.parse(result["tool_parser"], content)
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
    calls = [{"id": f"call_{result['id']}_{i}", "name": c["name"], "arguments": c["arguments"]} for i, c in enumerate(calls)]
    reason = "tool_calls" if calls else result["finish_reason"] if result["finish_reason"] != "tool_calls" else "stop"
    return {"content": content, "tool_calls": calls, "finish_reason": reason}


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


def chat_response(r: dict, f: dict) -> dict:
    message = {"role": "assistant", "content": f["content"] if not f["tool_calls"] else f["content"]}
    if f["tool_calls"]:
        message["tool_calls"] = [{"id": c["id"], "type": "function",
                                  "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}}
                                 for c in f["tool_calls"]]
    return {"id": f"chatcmpl-{r['id']}", "object": "chat.completion", "created": r["created"], "model": r["model"],
            "choices": [{"index": 0, "message": message, "logprobs": None, "finish_reason": f["finish_reason"]}],
            "usage": _usage_openai(r), **_extras(r)}


def chat_chunks(r: dict, f: dict, include_usage: bool):
    """Server-sent events for `stream: true`: role, content word by word, tool calls, finish, usage, [DONE]."""
    base = {"id": f"chatcmpl-{r['id']}", "object": "chat.completion.chunk", "created": r["created"], "model": r["model"]}

    def event(delta: dict, finish_reason=None, **extra) -> str:
        return "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
                                      **extra}) + "\n\n"

    yield event({"role": "assistant", "content": ""})
    if f["content"] and not f["tool_calls"]:
        words = f["content"].split(" ")
        for i, w in enumerate(words):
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
    schema = _schema(fmt.get("schema")) if fmt.get("type") == "json_schema" else None
    return InferenceRequest(model=body["model"], messages=messages, max_tokens=int(body.get("max_output_tokens") or 256),
                            tools=tools or None, tool_choice=choice, response_schema=schema,
                            json_mode=fmt.get("type") == "json_object", service_tier=tier(body.get("service_tier")),
                            task=(body.get("metadata") or {}).get("task") or task)


def responses_response(r: dict, f: dict, body: dict) -> dict:
    output = []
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
                      "output_tokens": r["output_tokens"], "output_tokens_details": {"reasoning_tokens": 0},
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
    return InferenceRequest(model=body["model"], messages=messages, max_tokens=int(body["max_tokens"]),
                            tools=tools or None, tool_choice=choice, response_schema=schema,
                            service_tier=tier(body.get("service_tier")), task=task)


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
