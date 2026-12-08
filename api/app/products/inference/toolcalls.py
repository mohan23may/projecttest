"""Tool-call parsers per model family (A1.20), as vLLM's `--tool-call-parser` options do it: the model writes tool
calls as text in its own format, and the API layer turns that text into structured tool calls.

- `hermes` (Qwen and others): `<tool_call>{"name": ..., "arguments": {...}}</tool_call>`, one block per call.
- `llama3_json` (Llama 3.1 and later): the whole reply is `{"name": ..., "parameters": {...}}` (optionally after
  `<|python_tag|>`).
- `mistral`: `[TOOL_CALLS]` followed by a JSON list of `{"name", "arguments"}`.

Text that does not parse is returned as plain content, never half-parsed.
"""
import json
import re

PARSERS = ("hermes", "llama3_json", "mistral")
_HERMES = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.DOTALL)


def _call(obj) -> dict | None:
    if not isinstance(obj, dict) or not isinstance(obj.get("name"), str):
        return None
    args = obj.get("arguments", obj.get("parameters", {}))
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return None
    return {"name": obj["name"], "arguments": args if isinstance(args, dict) else {}}


def parse(parser: str, text: str | None) -> tuple[str | None, list[dict]]:
    """(remaining content or None, [{"name", "arguments": dict}])."""
    if not text:
        return text, []
    try:
        if parser == "hermes":
            blocks = _HERMES.findall(text)
            calls = [_call(json.loads(b)) for b in blocks]
            if blocks and all(calls):
                rest = _HERMES.sub("", text).strip()
                return rest or None, calls
        elif parser == "llama3_json":
            body = text.strip().removeprefix("<|python_tag|>").strip()
            if body.startswith("{"):
                call = _call(json.loads(body))
                if call and ("parameters" in json.loads(body) or "arguments" in json.loads(body)):
                    return None, [call]
        elif parser == "mistral":
            if "[TOOL_CALLS]" in text:
                before, _, after = text.partition("[TOOL_CALLS]")
                items = json.loads(after.strip())
                calls = [_call(i) for i in (items if isinstance(items, list) else [items])]
                if calls and all(calls):
                    return before.strip() or None, calls
    except ValueError:
        pass
    return text, []
