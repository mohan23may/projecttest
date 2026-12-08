"""Reward specification for reinforcement fine-tuning (GRPO): graders and their weights.

Built-in graders score one completion against the row's optional `reference`:

| type | parameters | score |
|---|---|---|
| exact_match | case_sensitive, strip | 1 if equal to the reference, else 0 (needs `reference` in the rows) |
| regex | pattern | 1 if the pattern matches (re.search), else 0 |
| json_schema | schema | 1 if the completion parses as JSON and validates against the schema, else 0 |
| numeric | tolerance, relative | 1 if the first number in the completion is within tolerance of the reference |
| llm_judge | model, rubric | 0 to 1 from a serverless model through the AI gateway, following the rubric |
| container | image (pinned by digest), timeout_seconds | the customer's grader: POST /grade {completion, reference} -> {score} |

The reward is the weighted mean of the graders' scores. `grade` implements the four deterministic graders here so
they are tested; the trainer image ships the same logic (docs/FINE-TUNING.md). An LLM judge's rubric is customer text,
so it is written to the job's folder in object storage and only its hash is kept in the database.
"""
import json
import math
import re

import jsonschema

GRADERS = ("exact_match", "regex", "json_schema", "numeric", "llm_judge", "container")
NEEDS_REFERENCE = ("exact_match", "numeric")
MAX_GRADERS = 8
DIGEST = re.compile(r"^[a-z0-9][a-z0-9.\-/:_]*@sha256:[0-9a-f]{64}$")


class RewardError(ValueError):
    pass


def validate(spec: dict | None, judge_models: set[str]) -> dict:
    """Checks a reward spec and returns it normalised (weights as floats, defaults filled). Raises RewardError."""
    if not isinstance(spec, dict) or not isinstance(spec.get("graders"), list) or not spec["graders"]:
        raise RewardError("reward needs a non-empty `graders` list")
    if len(spec["graders"]) > MAX_GRADERS:
        raise RewardError(f"at most {MAX_GRADERS} graders")
    out = []
    for i, g in enumerate(spec["graders"]):
        where = f"graders[{i}]"
        if not isinstance(g, dict) or g.get("type") not in GRADERS:
            raise RewardError(f"{where}: type must be one of {', '.join(GRADERS)}")
        w = g.get("weight", 1.0)
        if isinstance(w, bool) or not isinstance(w, (int, float)) or not 0 < w <= 10:
            raise RewardError(f"{where}: weight must be more than 0 and at most 10")
        t = g["type"]
        n = {"type": t, "weight": float(w), "name": str(g.get("name") or t)[:40]}
        if t == "exact_match":
            n.update(case_sensitive=bool(g.get("case_sensitive", False)), strip=bool(g.get("strip", True)))
        elif t == "regex":
            p = g.get("pattern")
            if not isinstance(p, str) or not 0 < len(p) <= 500:
                raise RewardError(f"{where}: pattern must be 1 to 500 characters")
            try:
                re.compile(p)
            except re.error as e:
                raise RewardError(f"{where}: pattern does not compile: {e}") from None
            n["pattern"] = p
        elif t == "json_schema":
            s = g.get("schema")
            if not isinstance(s, dict) or len(json.dumps(s)) > 20_000:
                raise RewardError(f"{where}: schema must be a JSON Schema object under 20 kB")
            try:
                jsonschema.Draft202012Validator.check_schema(s)
            except jsonschema.SchemaError as e:
                raise RewardError(f"{where}: not a valid JSON Schema: {e.message}") from None
            n["schema"] = s
        elif t == "numeric":
            tol = g.get("tolerance", 0.0)
            if isinstance(tol, bool) or not isinstance(tol, (int, float)) or tol < 0:
                raise RewardError(f"{where}: tolerance must be a number of 0 or more")
            n.update(tolerance=float(tol), relative=bool(g.get("relative", False)))
        elif t == "llm_judge":
            if g.get("model") not in judge_models:
                raise RewardError(f"{where}: model must be a serverless chat model ({', '.join(sorted(judge_models))})")
            rubric = g.get("rubric")
            if not isinstance(rubric, str) or not 10 <= len(rubric) <= 4000:
                raise RewardError(f"{where}: rubric must be 10 to 4000 characters")
            n.update(model=g["model"], rubric=rubric)
        elif t == "container":
            image = g.get("image")
            if not isinstance(image, str) or not DIGEST.match(image):
                raise RewardError(f"{where}: image must be pinned by digest (registry/name@sha256:<64 hex>)")
            timeout = g.get("timeout_seconds", 30)
            if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= 600:
                raise RewardError(f"{where}: timeout_seconds must be 1 to 600")
            n.update(image=image, timeout_seconds=timeout)
        out.append(n)
    return {"graders": out, "aggregate": "weighted_mean"}


def needs_reference(spec: dict) -> bool:
    return any(g["type"] in NEEDS_REFERENCE for g in spec["graders"])


def stored(spec: dict, rubric_uris: dict[int, tuple[str, str]]) -> dict:
    """What the database keeps: rubric text replaced by its storage URI and SHA-256."""
    out = []
    for i, g in enumerate(spec["graders"]):
        g = {k: v for k, v in g.items() if k != "rubric"}
        if i in rubric_uris:
            g["rubric_uri"], g["rubric_sha256"] = rubric_uris[i]
        out.append(g)
    return {**spec, "graders": out}


_NUMBER = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def grade(grader: dict, completion: str, reference=None) -> float:
    """Score of one deterministic grader (0 or 1). LLM-judge and container graders run in the trainer."""
    t = grader["type"]
    if t == "exact_match":
        if reference is None:
            return 0.0
        a, b = completion, str(reference)
        if grader.get("strip", True):
            a, b = a.strip(), b.strip()
        if not grader.get("case_sensitive", False):
            a, b = a.lower(), b.lower()
        return 1.0 if a == b else 0.0
    if t == "regex":
        return 1.0 if re.search(grader["pattern"], completion) else 0.0
    if t == "json_schema":
        try:
            jsonschema.validate(json.loads(completion), grader["schema"])
            return 1.0
        except (ValueError, jsonschema.ValidationError):
            return 0.0
    if t == "numeric":
        m = _NUMBER.search(completion)
        try:
            ref = float(reference)
        except (TypeError, ValueError):
            return 0.0
        if m is None:
            return 0.0
        got = float(m.group())
        tol = grader["tolerance"] * (abs(ref) if grader.get("relative") else 1)
        return 1.0 if math.isclose(got, ref, abs_tol=tol) or abs(got - ref) <= tol else 0.0
    raise ValueError(f"{t} is graded in the trainer")


def reward(spec: dict, scores: list[float]) -> float:
    weights = [g["weight"] for g in spec["graders"]]
    return sum(w * s for w, s in zip(weights, scores)) / sum(weights)
