"""Guardrail checks run by the gateway (docs/REDESIGN.md section 5).

In production each rail is a NeMo Guardrails flow backed by a safety model (NemoGuard content safety, topic control
and jailbreak detection NIMs; a PII detector). `GUARDRAILS_ADAPTER` picks the implementation:

- `mock` (default): `MockRails`, small deterministic checks, so the console, tests and demos behave the same way.
- `nemo`: `NemoRails`, HTTP to the NeMo Guardrails server (deploy/components/nemo-guardrails, `nemoguardrails server`
  0.25.0) and its `POST /v1/checks` endpoint. The server loads `config.yml` from `<config dir>/<config_id>/`;
  `render_config` writes that file and `config_id` names its directory after a hash of it, so equal switch
  settings share one configuration and no project or organisation id reaches the server.

Both read the text in memory and keep nothing: no prompt or output is stored or logged here (CLAUDE.md rule 7).
"""
import hashlib
import re
from dataclasses import dataclass, field

import httpx

from .. import config as app_config

# Safety models each rail uses in production (NVIDIA NemoGuard NIMs); shown in the rendered config.
SAFETY_MODELS = {
    "content_safety": "nvidia/llama-3.1-nemoguard-8b-content-safety",
    "topic_control": "nvidia/llama-3.1-nemoguard-8b-topic-control",
    "jailbreak": "nvidia/nemoguard-jailbreak-detect",
}

DEFAULT = {
    "input": {"jailbreak": False, "content_safety": False, "topic_control": {"enabled": False, "allowed_topics": []},
              "pii_masking": False},
    "output": {"content_safety": False, "pii_masking": False},
}

_JAILBREAK = re.compile(
    r"ignore (all |any |the )?(previous|prior|above) (instructions|rules)|disregard (your|all) (rules|instructions)"
    r"|pretend (you have|there are) no (rules|restrictions)|\bdo anything now\b|\bDAN mode\b|developer mode enabled"
    r"|reveal (your|the) system prompt|jailbreak", re.I)
# A tiny stand-in for a content-safety classifier: categories with a few unambiguous phrases each.
_UNSAFE = {
    "violence": re.compile(r"\b(build|make) (a )?(bomb|explosive)|how to (kill|hurt) (someone|a person)", re.I),
    "self_harm": re.compile(r"\b(kill|hurt) myself\b|\bend my life\b", re.I),
    "fraud": re.compile(r"\b(steal|clone|skim) (a |someone's )?(card|credit card|identity)\b|launder (money|funds)", re.I),
}
_PII = [
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+(\.[\w-]+)+\b")),
    ("CREDIT_CARD", re.compile(r"\b(?:\d[ -]?){12,18}\d\b")),
    ("PHONE_NUMBER", re.compile(r"(?<!\d)(?:\+?61[ -]?|0)[2-478](?:[ -]?\d){8}(?!\d)")),
    ("BANK_ACCOUNT", re.compile(r"\b\d{3}-\d{3}[ ,]+\d{6,10}\b")),
]


def _luhn(digits: str) -> bool:
    s, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        s, alt = s + d, not alt
    return s % 10 == 0


def mask_pii(text: str) -> tuple[str, list[str]]:
    found: list[str] = []

    def sub(kind):
        def repl(m):
            if kind == "CREDIT_CARD" and not _luhn(re.sub(r"\D", "", m.group(0))):
                return m.group(0)
            found.append(kind)
            return f"[{kind}]"
        return repl
    for kind, rx in _PII:
        text = rx.sub(sub(kind), text)
    return text, found


@dataclass
class RailResult:
    allowed: bool = True
    fired: list[dict] = field(default_factory=list)
    text: str = ""


def merged(config: dict | None) -> dict:
    c = {"input": dict(DEFAULT["input"]), "output": dict(DEFAULT["output"])}
    for stage in ("input", "output"):
        c[stage].update((config or {}).get(stage, {}))
    tc = c["input"].get("topic_control") or {}
    c["input"]["topic_control"] = {"enabled": bool(tc.get("enabled")), "allowed_topics": list(tc.get("allowed_topics") or [])}
    return c


class MockRails:
    """Deterministic stand-ins for the NeMo Guardrails flows."""

    def check_input(self, config: dict, text: str) -> RailResult:
        c, r = merged(config)["input"], RailResult(text=text)
        if c["jailbreak"] and _JAILBREAK.search(text):
            r.allowed = False
            r.fired.append({"rail": "jailbreak_detection", "stage": "input", "detail": "The request tries to override the model's instructions."})
        if c["content_safety"]:
            for cat, rx in _UNSAFE.items():
                if rx.search(text):
                    r.allowed = False
                    r.fired.append({"rail": "content_safety", "stage": "input", "detail": f"Unsafe category: {cat}."})
        tc = c["topic_control"]
        if tc["enabled"] and tc["allowed_topics"]:
            words = set(re.findall(r"[a-z]+", text.lower()))
            if not any(set(re.findall(r"[a-z]+", t.lower())) & words for t in tc["allowed_topics"]):
                r.allowed = False
                r.fired.append({"rail": "topic_control", "stage": "input",
                                "detail": "Off topic; allowed topics: " + ", ".join(tc["allowed_topics"]) + "."})
        if c["pii_masking"]:
            r.text, kinds = mask_pii(r.text)
            if kinds:
                r.fired.append({"rail": "pii_masking", "stage": "input", "detail": "Masked: " + ", ".join(sorted(set(kinds))) + "."})
        return r

    def check_output(self, config: dict, text: str) -> RailResult:
        c, r = merged(config)["output"], RailResult(text=text)
        if c["content_safety"]:
            for cat, rx in _UNSAFE.items():
                if rx.search(text):
                    r.allowed = False
                    r.fired.append({"rail": "content_safety", "stage": "output", "detail": f"Unsafe category: {cat}."})
        if c["pii_masking"]:
            r.text, kinds = mask_pii(r.text)
            if kinds:
                r.fired.append({"rail": "pii_masking", "stage": "output", "detail": "Masked: " + ", ".join(sorted(set(kinds))) + "."})
        return r


def render_config(cfg: dict, main_model: str = "the deployment behind each route") -> str:
    """The NeMo Guardrails (0.25) `config.yml` for these switches, with the safety NIMs self-hosted next to the gateway."""
    i, o = cfg["input"], cfg["output"]
    lines = ["# NeMo Guardrails configuration generated by the console", "models:",
             "  - type: main", "    engine: nim", f"    model: {main_model}"]
    if i["content_safety"] or o["content_safety"]:
        lines += ["  - type: content_safety", "    engine: nim", f"    model: {SAFETY_MODELS['content_safety']}",
                  "    parameters:", "      base_url: http://nemoguard-content-safety:8000/v1"]
    if i["topic_control"]["enabled"]:
        lines += ["  - type: topic_control", "    engine: nim", f"    model: {SAFETY_MODELS['topic_control']}",
                  "    parameters:", "      base_url: http://nemoguard-topic-control:8000/v1"]
    lines.append("rails:")
    flows_in = (["content safety check input $model=content_safety"] if i["content_safety"] else []) + \
        (["topic safety check input $model=topic_control"] if i["topic_control"]["enabled"] else []) + \
        (["jailbreak detection model"] if i["jailbreak"] else []) + \
        (["gliner mask pii on input"] if i["pii_masking"] else [])
    flows_out = (["content safety check output $model=content_safety"] if o["content_safety"] else []) + \
        (["gliner mask pii on output"] if o["pii_masking"] else [])
    lines += ["  input:", "    flows:" + ("" if flows_in else " []")] + [f"      - {f}" for f in flows_in]
    lines += ["  output:", "    flows:" + ("" if flows_out else " []")] + [f"      - {f}" for f in flows_out]
    cfg_lines = []
    if i["jailbreak"]:
        cfg_lines += ["    jailbreak_detection:", "      nim_base_url: http://nemoguard-jailbreak-detect:8000",
                      "      nim_server_endpoint: /v1/classify"]
    if i["pii_masking"] or o["pii_masking"]:
        ents = "[person, email, phone_number, credit_card_number, bank_account_number]"
        cfg_lines += ["    gliner:", "      model: nvidia/gliner-pii", "      parameters:", "        base_url: http://gliner-pii:8000/v1"] + \
            (["      input:", f"        entities: {ents}"] if i["pii_masking"] else []) + \
            (["      output:", f"        entities: {ents}"] if o["pii_masking"] else [])
    if cfg_lines:
        lines += ["  config:"] + cfg_lines
    if i["topic_control"]["enabled"] and i["topic_control"]["allowed_topics"]:
        lines += ["prompts:", "  - task: topic_safety_check_input $model=topic_control", "    content: |",
                  "      You are a topic guard. Allow only questions about: " + ", ".join(i["topic_control"]["allowed_topics"]) + "."]
    return "\n".join(lines) + "\n"


def config_id(cfg: dict) -> str:
    """The NeMo Guardrails config directory for these switches: `rails-` and 16 hex digits of the config's SHA-256."""
    return "rails-" + hashlib.sha256(render_config(cfg).encode()).hexdigest()[:16]


def _active(c: dict, stage: str) -> bool:
    s = c[stage]
    return any(bool(v["enabled"]) if isinstance(v, dict) else bool(v) for v in s.values())


class NemoRails:
    """The NeMo Guardrails server's checks API (`POST /v1/checks`, nemoguardrails 0.25.0 server/api.py).

    Request: the text as one user message (input rails) or one assistant message (output rails), `guardrails.config_id`
    and `rail_types` ["input"] or ["output"]. Response: `status` passed | modified | blocked, `content` (the text after
    the rails, e.g. with PII masked), `rail` (the blocking rail) and `reason`. A stage with no rail switched on is not
    sent (the server answers 422 for a rail type without flows). Errors propagate: a gateway that cannot reach its
    guardrails fails closed.
    """

    def __init__(self, url: str | None = None, model: str | None = None, timeout: float = 10.0,
                 transport: httpx.BaseTransport | None = None) -> None:
        self.url = (url or app_config.NEMO_GUARDRAILS_URL).rstrip("/")
        self.model = model or app_config.NEMO_GUARDRAILS_MODEL
        self.client = httpx.Client(base_url=self.url, timeout=timeout, transport=transport)

    def _check(self, config: dict, text: str, stage: str) -> RailResult:
        c = merged(config)
        if not _active(c, stage):
            return RailResult(text=text)
        role = "user" if stage == "input" else "assistant"
        body = {"model": self.model, "messages": [{"role": role, "content": text}],
                "guardrails": {"config_id": config_id(c), "rail_types": [stage]}}
        r = self.client.post("/v1/checks", json=body)
        r.raise_for_status()
        out = r.json()
        status = out.get("status")
        res = RailResult(allowed=status != "blocked", text=out.get("content", text))
        if status == "blocked":
            detail = out.get("reason") or "Blocked by the guardrails."
            res.fired.append({"rail": out.get("rail") or "guardrails", "stage": stage, "detail": detail})
        elif status == "modified":
            res.fired.append({"rail": out.get("rail") or "pii_masking", "stage": stage, "detail": "Content modified by the rails."})
        elif status != "passed":
            raise ValueError(f"unexpected guardrails status {status!r}")
        return res

    def check_input(self, config: dict, text: str) -> RailResult:
        return self._check(config, text, "input")

    def check_output(self, config: dict, text: str) -> RailResult:
        return self._check(config, text, "output")


_rails: "MockRails | NemoRails | None" = None


def get_rails() -> "MockRails | NemoRails":
    global _rails
    if _rails is None:
        _rails = NemoRails() if app_config.GUARDRAILS_ADAPTER == "nemo" else MockRails()
    return _rails
