"""Dataset validation. Reads the file through the StorageAdapter and keeps only counts and line numbers (CLAUDE.md 7).

One validator per dataset kind (docs/FINE-TUNING.md, "Dataset formats"); every kind is JSON Lines:

- `chat` (format `jsonl`): `messages` with at least one assistant turn, or `prompt` and `completion`, or `text`.
- `preference` (DPO): `prompt` (string) or `messages` (the conversation so far), plus `chosen` and `rejected` replies,
  each a string or an assistant message; the two must differ.
- `prompts` (RFT and distillation): `prompt` or `messages` ending in a user turn; optional `reference` (string or
  number) that graders such as exact match and numeric tolerance compare against.
- `text` (continued pre-training): `text`, a non-empty string.
- `multimodal` (vision-language SFT): `messages` whose content is a string or a list of parts
  (`{"type": "text", "text": ...}` and `{"type": "image", "image": "s3://..."}`), with at least one image and one
  assistant turn. Image URIs must be under the project's own prefix and end in .png, .jpg, .jpeg or .webp; when a
  storage adapter is given, up to MAX_IMAGE_CHECKS of them are checked to exist.

Token counts are estimates (characters / 4), enough for sizing and the cost estimate; the trainer tokenises for real.
"""
import json
from typing import Callable, Iterable

MAX_ERRORS = 20
MAX_IMAGE_CHECKS = 200
MAX_IMAGES_PER_ROW = 8
ROLES = {"system", "user", "assistant", "tool"}
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp")
KINDS = ("chat", "preference", "prompts", "text", "multimodal")
FORMAT_KIND = {"jsonl": "chat", "documents": "chat", "preference": "preference", "prompts": "prompts", "text": "text",
               "multimodal": "multimodal"}


def tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


def _messages(msgs, need_assistant: bool) -> str | None:
    if not isinstance(msgs, list) or not msgs:
        return "messages must be a non-empty list"
    for m in msgs:
        if not isinstance(m, dict) or m.get("role") not in ROLES or not isinstance(m.get("content"), str):
            return "each message needs a role and string content"
    if need_assistant and not any(m["role"] == "assistant" for m in msgs):
        return "no assistant message to learn from"
    return None


def _msg_tokens(msgs) -> int:
    return sum(tokens(m["content"]) for m in msgs)


def _chat(record) -> tuple[str | None, int, str]:
    if "messages" in record:
        problem = _messages(record["messages"], True)
        return problem, 0 if problem else _msg_tokens(record["messages"]), "chat"
    if isinstance(record.get("prompt"), str) and isinstance(record.get("completion"), str):
        return None, tokens(record["prompt"]) + tokens(record["completion"]), "completion"
    if isinstance(record.get("text"), str) and record["text"].strip():
        return None, tokens(record["text"]), "text"
    return "expected `messages`, `prompt` and `completion`, or `text`", 0, ""


def _reply(v) -> str | None:
    if isinstance(v, str):
        return v if v.strip() else None
    if isinstance(v, dict) and v.get("role") == "assistant" and isinstance(v.get("content"), str) and v["content"].strip():
        return v["content"]
    return None


def _context(record) -> tuple[str | None, int]:
    """The prompt side of a preference or prompts row: (problem, tokens)."""
    if isinstance(record.get("prompt"), str):
        return (None, tokens(record["prompt"])) if record["prompt"].strip() else ("prompt is empty", 0)
    if "messages" in record:
        problem = _messages(record["messages"], False)
        if problem:
            return problem, 0
        return None, _msg_tokens(record["messages"])
    return "expected `prompt` or `messages`", 0


def _preference(record) -> tuple[str | None, int, str]:
    problem, n = _context(record)
    if problem:
        return problem, 0, ""
    chosen, rejected = _reply(record.get("chosen")), _reply(record.get("rejected"))
    if chosen is None or rejected is None:
        return "`chosen` and `rejected` must each be a non-empty string or an assistant message", 0, ""
    if chosen == rejected:
        return "`chosen` and `rejected` are the same", 0, ""
    return None, n + tokens(chosen) + tokens(rejected), "pair"


def _prompts(record) -> tuple[str | None, int, str]:
    problem, n = _context(record)
    if problem:
        return problem, 0, ""
    if "messages" in record and record["messages"][-1]["role"] != "user":
        return "the last message must be the user's turn to answer", 0, ""
    ref = record.get("reference")
    if ref is not None and (isinstance(ref, bool) or not isinstance(ref, (str, int, float))):
        return "`reference` must be a string or a number", 0, ""
    return None, n, "with_reference" if ref is not None else "without_reference"


def _text(record) -> tuple[str | None, int, str]:
    if isinstance(record.get("text"), str) and record["text"].strip():
        return None, tokens(record["text"]), "text"
    return "expected `text`, a non-empty string", 0, ""


def _multimodal(prefix: str | None):
    def check(record) -> tuple[str | None, int, str]:
        msgs = record.get("messages")
        if not isinstance(msgs, list) or not msgs:
            return "messages must be a non-empty list", 0, ""
        n, images = 0, []
        for m in msgs:
            if not isinstance(m, dict) or m.get("role") not in ROLES:
                return "each message needs a role", 0, ""
            c = m.get("content")
            if isinstance(c, str):
                n += tokens(c)
                continue
            if not isinstance(c, list) or not c:
                return "content must be a string or a non-empty list of parts", 0, ""
            for part in c:
                if not isinstance(part, dict):
                    return "each content part must be an object", 0, ""
                if part.get("type") == "text" and isinstance(part.get("text"), str):
                    n += tokens(part["text"])
                elif part.get("type") == "image" and isinstance(part.get("image"), str):
                    images.append(part["image"])
                else:
                    return "parts are {type: text, text} or {type: image, image: uri}", 0, ""
        if not any(m["role"] == "assistant" for m in msgs):
            return "no assistant message to learn from", 0, ""
        if not images:
            return "no image in the conversation", 0, ""
        if len(images) > MAX_IMAGES_PER_ROW:
            return f"more than {MAX_IMAGES_PER_ROW} images", 0, ""
        for uri in images:
            if not uri.lower().endswith(IMAGE_EXTENSIONS):
                return f"images must be {', '.join(IMAGE_EXTENSIONS)}", 0, ""
            if prefix is not None and (not uri.startswith(prefix) or ".." in uri):
                return "image URIs must be under the project's own storage prefix", 0, ""
        record["_images"] = images
        return None, n + 256 * len(images), "images"     # an image costs about 256 tokens after the vision tower
    return check


def validate_jsonl(lines: Iterable[str], kind: str = "chat", prefix: str | None = None,
                   exists: Callable[[str], bool] | None = None) -> dict:
    """Counts, token estimate and the first MAX_ERRORS problems by line number. Never returns row content."""
    check = {"chat": _chat, "preference": _preference, "prompts": _prompts, "text": _text,
             "multimodal": _multimodal(prefix)}[kind]
    rows, errors, error_count, token_total, longest = 0, [], 0, 0, 0
    shape: dict[str, int] = {"chat": 0, "completion": 0, "text": 0} if kind == "chat" else {}
    seen_images: list[str] = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
            if not isinstance(record, dict):
                problem, n, bucket = "not a JSON object", 0, ""
            else:
                problem, n, bucket = check(record)
        except json.JSONDecodeError:
            problem, n, bucket = "invalid JSON", 0, ""
        if problem:
            error_count += 1
            if len(errors) < MAX_ERRORS:
                errors.append({"line": number, "reason": problem})
            continue
        if kind == "multimodal" and exists is not None:
            missing = None
            for uri in record["_images"]:
                if uri in seen_images or len(seen_images) >= MAX_IMAGE_CHECKS:
                    continue
                seen_images.append(uri)
                if not exists(uri):
                    missing = uri
            if missing:
                error_count += 1
                if len(errors) < MAX_ERRORS:
                    errors.append({"line": number, "reason": "an image is not in storage"})
                continue
        rows += 1
        token_total += n
        longest = max(longest, n)
        shape[bucket] = shape.get(bucket, 0) + 1
    if rows == 0 and not error_count:
        errors.append({"line": 0, "reason": "file is empty"})
        error_count = 1
    return {"kind": kind, "valid_rows": rows, "error_count": error_count, "errors": errors, "shape": shape,
            "token_estimate": token_total, "max_row_tokens": longest,
            "avg_row_tokens": round(token_total / rows, 1) if rows else 0}
