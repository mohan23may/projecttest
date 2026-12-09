"""AssistantAdapter (docs/ASSISTANT.md), selected by ASSISTANT_ADAPTER.

- `mock` (default): deterministic and offline. Keyword classification over the workflow catalogue, the plan from
  planner.build, and fixed wording.
- `gateway`: an LLM behind the platform's own OpenAI-compatible gateway chooses the workflow and words the summary
  (or the answer to a follow-up). It may call read-only tools only. Its reply must match a schema, and every number in
  its wording must appear in the data the tools returned; otherwise, and on any other error, the mock is used. The
  plan, options and numbers always come from planner.build.

Prompts and replies are never stored or logged: the log line has the workflow id, step ids, the planner used and the
latency, nothing else.
"""
import json
import logging
import os
import re
import time
from typing import Literal, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ... import config
from . import planner
from .tools import ToolBox

log = logging.getLogger("app.assistant")


class AssistantAdapter(Protocol):
    name: str

    def plan(self, tb: ToolBox, intent: str, page: str, params: dict | None, workflow_id: str | None = None) -> dict: ...
    def ask(self, tb: ToolBox, question: str, page: str, workflow_id: str | None, step_id: str | None, params: dict | None) -> dict: ...


def _summary(plan: dict) -> str:
    done = plan["position"]["done"]
    total = plan["position"]["of"]
    nxt = next((s for s in plan["steps"] if s["id"] == plan["current_step"]), None)
    text = f"{plan['title']}: {done} of {total} steps {'is' if done == 1 else 'are'} done."
    if nxt:
        text += f" Next: {planner.lc(nxt['title'])} on {nxt['page_label']}."
    blocked = sum(s["status"] == "blocked" for s in plan["steps"])
    if blocked:
        text += f" {blocked} blocked."
    return text


class MockAssistant:
    """Rule-based and deterministic; needs no network."""
    name = "mock"

    def plan(self, tb, intent, page, params, workflow_id=None):
        wid, matched = (workflow_id, "chosen") if workflow_id else planner.classify(intent, page)
        p = planner.merge_parameters(planner.parameters(intent), params)
        out = planner.build(tb, wid, p, page)
        out.update(summary=_summary(out), planner=self.name, matched_by=matched, fallback=None)
        return out

    def ask(self, tb, question, page, workflow_id, step_id, params):
        wid = workflow_id or planner.classify(question, page)[0]
        p = planner.clean_parameters(params)
        plan = planner.build(tb, wid, p, page)
        a = planner.answer(plan, planner.question_kind(question), page, step_id)
        return {**a, "workflow_id": wid, "current_step": plan["current_step"], "position": plan["position"],
                "planner": self.name, "fallback": None, "_plan": plan}


# ------------------------------------------------------------------ gateway (LLM for classification and wording only)

class GatewayFailure(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class _PlanReply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workflow_id: str
    summary: str = Field(min_length=1, max_length=600)


class _AskReply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["page", "choose", "cost", "progress"]
    answer: str = Field(min_length=1, max_length=1200)


TOOLS = [
    ("list_quotas", "The organisation's GPU quota by GPU type and what it holds (organisation admins only).", {}),
    ("get_capacity", "Regions, their GPU pools and sovereignty eligibility, and the project's sovereignty policy.", {}),
    ("get_prices", "GPU-hour or token prices from the billing platform for the given SKUs, e.g. gpu.H200.instance_reserved.",
     {"skus": {"type": "array", "items": {"type": "string"}, "maxItems": 10}}),
    ("get_usage", "The project's GPU-hours, tokens and amounts over the last 30 days, from metering.", {}),
    ("list_datasets", "The project's datasets: name, status, rows and classification.", {}),
    ("list_clusters", "The project's managed clusters and their GPU utilisation over 7 days.", {}),
    ("get_measures", "The project's fine-tunes with MFU, goodput, cost per 1M training tokens and findings.", {}),
    ("get_slo", "Gateway latency (TTFT, ITL), goodput and the latency objectives in force, over 7 days.", {}),
]
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def _numbers(text: str) -> set[str]:
    out = set()
    for n in NUMBER.findall(text):
        n = n.replace(",", "")
        out.add(n)
        if "." in n:
            out.add(n.rstrip("0").rstrip("."))
    return out


def run_tool(tb: ToolBox, name: str, args: dict) -> dict:
    """The read-only tools the model may call. Each returns data the caller can already see in the console."""
    if name == "list_quotas":
        return {"capacity": tb.capacity(), "gap": tb.gaps.get("capacity")}
    if name == "get_capacity":
        return {"regions": tb.regions(), "sovereignty": (tb.sovereignty() or {}).get("applies")}
    if name == "get_prices":
        skus = [s for s in (args.get("skus") or []) if isinstance(s, str) and re.fullmatch(r"[a-z0-9_.-]{1,80}", s, re.I)][:10]
        return {"prices": [tb.price(s) for s in skus], "billing_mode": tb.org.billing_mode}
    if name == "get_usage":
        return {"usage": tb.usage(), "gap": tb.gaps.get("usage")}
    if name == "list_datasets":
        return {"datasets": [{k: d.get(k) for k in ("name", "status", "rows", "classification", "kind")} for d in (tb.datasets() or [])],
                "gap": tb.gaps.get("datasets")}
    if name == "list_clusters":
        u = tb.utilisation() or {}
        return {"clusters": tb.clusters(), "utilisation": [{k: r.get(k) for k in ("name", "kind", "utilisation_pct", "idle_cost", "recommendation")}
                                                          for r in u.get("resources", [])]}
    if name == "get_measures":
        return {"fine_tunes": tb.measures(), "gap": tb.gaps.get("measures")}
    if name == "get_slo":
        an = tb.gateway()
        return {"slo": an["slo"] if an else None, "totals": {k: an["totals"].get(k) for k in ("requests", "p95_ttft_ms", "p95_itl_ms", "goodput")} if an else None}
    raise GatewayFailure("unknown_tool")


class GatewayAssistant:
    """An LLM through the platform's OpenAI-compatible gateway; falls back to MockAssistant on any error."""
    name = "gateway"

    def __init__(self, transport: httpx.BaseTransport | None = None, api_key: str | None = None):
        self.transport = transport
        self.api_key = api_key
        self.mock = MockAssistant()

    def _key(self) -> str:
        key = self.api_key if self.api_key is not None else os.getenv(config.ASSISTANT_GATEWAY_KEY_ENV, "")
        if not key:
            raise GatewayFailure("no_key")
        return key

    def _chat(self, client: httpx.Client, messages: list[dict]) -> dict:
        body = {"model": config.ASSISTANT_MODEL, "messages": messages, "temperature": 0,
                "tools": [{"type": "function", "function": {"name": n, "description": d,
                                                            "parameters": {"type": "object", "properties": p, "additionalProperties": False}}}
                          for n, d, p in TOOLS],
                "tool_choice": "auto"}
        try:
            r = client.post(config.ASSISTANT_GATEWAY_URL.rstrip("/") + "/chat/completions", json=body,
                            headers={"Authorization": f"Bearer {self._key()}"})
        except httpx.HTTPError:
            raise GatewayFailure("unreachable") from None
        if r.status_code != 200:
            raise GatewayFailure(f"http_{r.status_code}")
        try:
            return r.json()["choices"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise GatewayFailure("bad_response") from None

    def _converse(self, tb: ToolBox, system: str, user: str) -> tuple[dict, str]:
        """Runs the tool loop; returns the final JSON object and the text of every tool result (for the number check)."""
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        seen = []
        with httpx.Client(timeout=config.ASSISTANT_TIMEOUT_S, transport=self.transport) as client:
            for _ in range(config.ASSISTANT_MAX_TOOL_ROUNDS + 1):
                msg = self._chat(client, messages)
                calls = msg.get("tool_calls") or []
                if not calls:
                    content = msg.get("content")
                    if not isinstance(content, str):
                        raise GatewayFailure("bad_response")
                    try:
                        obj = json.loads(content.strip().removeprefix("```json").removesuffix("```").strip())
                    except ValueError:
                        raise GatewayFailure("not_json") from None
                    if not isinstance(obj, dict):
                        raise GatewayFailure("not_json")
                    return obj, "\n".join(seen)
                messages.append({"role": "assistant", "content": msg.get("content"), "tool_calls": calls})
                for c in calls[:8]:
                    fn = (c.get("function") or {})
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except ValueError:
                        raise GatewayFailure("bad_tool_arguments") from None
                    result = json.dumps(run_tool(tb, fn.get("name", ""), args if isinstance(args, dict) else {}), default=str)[:8000]
                    seen.append(result)
                    messages.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": result})
        raise GatewayFailure("too_many_rounds")

    @staticmethod
    def _check_numbers(text: str, *sources: str) -> None:
        allowed = set()
        for s in sources:
            allowed |= _numbers(s)
        if not _numbers(text) <= allowed:
            raise GatewayFailure("invented_number")

    def plan(self, tb, intent, page, params, workflow_id=None):
        if workflow_id:            # the console re-plans a workflow already chosen: nothing for the model to classify
            return self.mock.plan(tb, intent, page, params, workflow_id)
        catalogue ="\n".join(f"- {w['id']}: {w['title']}. {w['description']}" for w in planner.CAT["workflows"])
        system = ("You help a person run an AI cloud platform. Choose the one workflow that fits their intent and write a "
                  "two-sentence summary of what they will do. Use only numbers returned by the tools; never invent prices. "
                  "You cannot change anything. Reply with JSON only: {\"workflow_id\": \"...\", \"summary\": \"...\"}.\n"
                  f"Workflows:\n{catalogue}")
        try:
            obj, seen = self._converse(tb, system, intent)
            try:
                reply = _PlanReply(**obj)
            except (ValidationError, TypeError):
                raise GatewayFailure("schema") from None
            if reply.workflow_id not in planner.WORKFLOWS:
                raise GatewayFailure("unknown_workflow")
            p = planner.merge_parameters(planner.parameters(intent), params)
            out = planner.build(tb, reply.workflow_id, p, page)
            self._check_numbers(reply.summary, seen, json.dumps(out, default=str))
            out.update(summary=reply.summary, planner=self.name, matched_by="model", fallback=None)
            return out
        except GatewayFailure as e:
            out = self.mock.plan(tb, intent, page, params)
            out["fallback"] = e.code
            return out

    def ask(self, tb, question, page, workflow_id, step_id, params):
        base = self.mock.ask(tb, question, page, workflow_id, step_id, params)
        system = ("You explain an AI cloud console to the person using it. Classify their question as page, choose, cost or "
                  "progress, and answer in at most four plain sentences using only these facts and the tools' numbers. "
                  "You cannot change anything. Reply with JSON only: {\"kind\": \"...\", \"answer\": \"...\"}.\n"
                  f"Facts: {base['answer']}")
        try:
            obj, seen = self._converse(tb, system, question)
            try:
                reply = _AskReply(**obj)
            except (ValidationError, TypeError):
                raise GatewayFailure("schema") from None
            self._check_numbers(reply.answer, seen, json.dumps(base["_plan"], default=str), base["answer"])
            if reply.kind != base["kind"]:
                a = planner.answer(base["_plan"], reply.kind, page, step_id)
                base.update(kind=a["kind"], step_id=a["step_id"], options=a["options"], citations=a["citations"])
            base.update(answer=reply.answer, planner=self.name)
            return base
        except GatewayFailure as e:
            base["fallback"] = e.code
            return base


_instance: AssistantAdapter | None = None


def get_assistant() -> AssistantAdapter:
    global _instance
    if _instance is None:
        _instance = GatewayAssistant() if config.ASSISTANT_ADAPTER == "gateway" else MockAssistant()
    return _instance


def set_assistant(a: AssistantAdapter | None) -> None:
    global _instance
    _instance = a


def timed_log(event: str, workflow_id: str, step_ids: list[str], planner_name: str, started: float) -> None:
    """The only log line: ids and latency. Never the intent, question or any reply text."""
    log.info("%s workflow_id=%s steps=%s planner=%s latency_ms=%d", event, workflow_id, ",".join(step_ids), planner_name,
             int((time.monotonic() - started) * 1000))
