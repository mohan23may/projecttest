"""Dataset validation. Reads the file through the StorageAdapter and keeps only counts and line numbers (CLAUDE.md 7)."""
import json
from typing import Iterable

MAX_ERRORS = 20
ROLES = {"system", "user", "assistant", "tool"}


def _check(record) -> str | None:
    if not isinstance(record, dict):
        return "not a JSON object"
    if "messages" in record:
        msgs = record["messages"]
        if not isinstance(msgs, list) or not msgs:
            return "messages must be a non-empty list"
        for m in msgs:
            if not isinstance(m, dict) or m.get("role") not in ROLES or not isinstance(m.get("content"), str):
                return "each message needs a role and string content"
        if not any(m["role"] == "assistant" for m in msgs):
            return "no assistant message to learn from"
        return None
    if isinstance(record.get("prompt"), str) and isinstance(record.get("completion"), str):
        return None
    if isinstance(record.get("text"), str) and record["text"].strip():
        return None
    return "expected `messages`, `prompt` and `completion`, or `text`"


def validate_jsonl(lines: Iterable[str]) -> dict:
    rows, errors, error_count, shape = 0, [], 0, {"chat": 0, "completion": 0, "text": 0}
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
            problem = _check(record)
        except json.JSONDecodeError:
            problem = "invalid JSON"
        if problem:
            error_count += 1
            if len(errors) < MAX_ERRORS:
                errors.append({"line": number, "reason": problem})
            continue
        rows += 1
        shape["chat" if "messages" in record else "completion" if "prompt" in record else "text"] += 1
    if rows == 0 and not error_count:
        errors.append({"line": 0, "reason": "file is empty"})
        error_count = 1
    return {"valid_rows": rows, "error_count": error_count, "errors": errors, "shape": shape}
