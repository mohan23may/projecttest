"""Guardrail checks run by the gateway (docs/REDESIGN.md section 5).

In production each rail is a NeMo Guardrails flow backed by a safety model (NemoGuard content safety, topic control
and jailbreak detection NIMs; a PII detector). Here `MockRails` stands in with small deterministic checks, so the
console, tests and demos behave the same way every time. The checks read the text in memory and keep nothing.
"""
import re
from dataclasses import dataclass, field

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
    ("EMAIL_ADDRESS", re.compile(r"\b[\w.+-]+@[\w-]+(\.[\w-]+)+\b")),
    ("CREDIT_CARD", re.compile(r"\b(?:\d[ -]?){12,18}\d\b")),
    ("PHONE_NUMBER", re.compile(r"(?<!\d)(?:\+?61[ -]?|0)[2-478](?:[ -]?\d){8}(?!\d)")),
    ("AU_BSB_ACCOUNT", re.compile(r"\b\d{3}-\d{3}[ ,]+\d{6,10}\b")),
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
            return f"<{kind}>"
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


_rails = MockRails()


def get_rails() -> MockRails:
    return _rails
