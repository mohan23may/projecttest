"""Model onboarding pipeline (A1.22): licence gate, quantise, benchmark, quality gate, parser tests, canary release.

Each step is recorded on the run with its outcome and numbers; the first failure stops the pipeline and later steps
are recorded as `not_run`. The heavy steps (LLM Compressor quantisation, GuideLLM benchmark, lm-evaluation-harness
quality comparison, A1.12 and A1.13) run through `OnboardingTools`; the mock returns fixed, deterministic numbers.
They need GPUs and model weights, so the real adapter (Kubernetes jobs on the GPU staging cluster) is not built here.
The canary uses the console's own canary flow (`services/lifecycle.deploy`, strategy `canary`).
"""
import hashlib
from datetime import datetime, timezone
from typing import Protocol

from sqlalchemy.orm import Session

from ... import config, models
from ...adapters.gateway_dataplane import format_tool_call, tool_parser_for
from ...services import lifecycle, registry as reg
from . import toolcalls
from .catalogue import licence_status

STEPS = ["licence_gate", "quantise", "benchmark", "quality_gate", "parser_tests", "canary_release"]
# Mock score drop per quantisation scheme (unquantised score minus quantised score).
MOCK_DELTA = {"none": 0.0, "fp8": 0.004, "int8": 0.008, "int4": 0.02}


class OnboardingTools(Protocol):
    def quantise(self, artifact_uri: str, scheme: str) -> dict: ...
    def benchmark(self, artifact_uri: str, gpu_type: str) -> dict: ...
    def evaluate(self, baseline_uri: str, candidate_uri: str, scheme: str) -> dict: ...


def recipe_for(scheme: str, artifact_uri: str) -> dict:
    """The exact llm-compressor recipe a quantisation choice runs (app/products/optimiser/quantize.py): fp8 ->
    FP8_DYNAMIC, int8 -> W8A8 (SmoothQuant + GPTQ), int4 -> W4A16 (GPTQ). The real job runs it on the GPU staging
    cluster; the mock only records it."""
    if scheme == "none":
        return {"preset_scheme": None, "recipe": None}
    from ..optimiser import quantize
    r = quantize.recipe(quantize.ONBOARDING[scheme], artifact_uri)
    return {"preset_scheme": r["scheme"], "recipe": r["recipe"], "llm_compressor_version": quantize.LLM_COMPRESSOR,
            "example": r["example"]["path"]}


class MockOnboardingTools:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def quantise(self, artifact_uri, scheme):
        self.calls.append(("quantise", artifact_uri, scheme))
        uri = artifact_uri if scheme == "none" else f"{artifact_uri.rstrip('/')}-{scheme}"
        out = {"artifact_uri": uri, "scheme": scheme, "tool": "llm-compressor (mock)",
               "size_ratio": {"none": 1.0, "fp8": 0.5, "int8": 0.5, "int4": 0.27}[scheme]}
        return out | recipe_for(scheme, artifact_uri)

    def benchmark(self, artifact_uri, gpu_type):
        self.calls.append(("benchmark", artifact_uri, gpu_type))
        h = int(hashlib.sha256(artifact_uri.encode()).hexdigest()[:4], 16)
        return {"tool": "guidellm (mock)", "gpu_type": gpu_type, "output_tokens_per_second_per_gpu": 2000 + h % 1000,
                "time_to_first_token_ms_p50": 80 + h % 40, "time_to_first_token_ms_p95": 160 + h % 80}

    def evaluate(self, baseline_uri, candidate_uri, scheme):
        self.calls.append(("evaluate", baseline_uri, candidate_uri))
        base = 0.700
        return {"tool": "lm-evaluation-harness (mock)", "suite": "general", "baseline_score": base,
                "candidate_score": round(base - MOCK_DELTA[scheme], 6)}


class NotBuiltOnboardingTools:
    def __getattr__(self, name):
        raise NotImplementedError("Onboarding jobs run on the GPU staging cluster; waits for GPU hardware and the cluster blueprint")


_instance = None


def get_tools() -> OnboardingTools:
    global _instance
    if _instance is None:
        _instance = MockOnboardingTools() if config.ONBOARDING_ADAPTER == "mock" else NotBuiltOnboardingTools()
    return _instance


def reset() -> None:
    global _instance
    _instance = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class StepFailed(Exception):
    def __init__(self, code: str, message: str, detail: dict | None = None) -> None:
        super().__init__(message)
        self.code, self.message, self.detail = code, message, detail or {}


def parser_tests(parser: str) -> dict:
    """Round-trips tool calls in the model family's own format through the parser the gateway will use."""
    cases = [("get_weather", {"city": "Sydney", "unit": "celsius"}), ("lookup", {"ids": [1, 2], "exact": True}), ("ping", {})]
    results = []
    for name, args in cases:
        _, calls = toolcalls.parse(parser, format_tool_call(parser, name, args))
        results.append(calls == [{"name": name, "arguments": args}])
    plain_ok = toolcalls.parse(parser, "No tool needed.")[1] == []
    return {"parser": parser, "cases": len(cases) + 1, "passed": sum(results) + int(plain_ok)}


def run(db: Session, gateway, serving, project: models.Project, actor: str, version: models.ModelVersion,
        endpoint: models.Endpoint, quantisation: str, gpu_type: str, tolerance: float, canary_percent: int,
        min_tokens_per_second: float | None, run_row) -> None:
    """Runs every step in order, recording each on `run_row.steps`."""
    tools = get_tools()
    model = db.get(models.Model, version.model_id)
    parser = tool_parser_for(model.base_model or model.name)
    state: dict = {}

    def licence_gate():
        st = licence_status(db, model)
        if not st["approved"]:
            raise StepFailed("licence_not_approved", f"{model.name}: licence {st['licence_id']!r} is not approved", st)
        return st

    def quantise():
        out = tools.quantise(version.artifact_uri, quantisation)
        if quantisation == "none":
            state["candidate"] = version
        else:   # the quantised variant becomes a new candidate version of the same model, with lineage in its URI
            state["candidate"] = reg.register_version(db, _registry(), model, actor, artifact_uri=out["artifact_uri"],
                                                      kind=version.kind)
        run_row.candidate_version_id = state["candidate"].id
        return {**out, "candidate_version_id": state["candidate"].id}

    def benchmark():
        out = tools.benchmark(state["candidate"].artifact_uri, gpu_type)
        if min_tokens_per_second is not None and out["output_tokens_per_second_per_gpu"] < min_tokens_per_second:
            raise StepFailed("below_throughput_target", "Throughput is below the target sheet", out)
        return out

    def quality_gate():
        out = tools.evaluate(version.artifact_uri, state["candidate"].artifact_uri, quantisation)
        delta = round(out["baseline_score"] - out["candidate_score"], 6)
        out = {**out, "delta": delta, "tolerance": tolerance}
        if delta > tolerance:
            raise StepFailed("quality_gate_failed", f"Score dropped by {delta}, more than the tolerance {tolerance}", out)
        cand = state["candidate"]
        if cand.id != version.id and cand.stage == "candidate":
            cand.stage = "approved"         # A1.13: an optimised model ships only after this pass
            out["approved_version_id"] = cand.id
        return out

    def parser_step():
        out = parser_tests(parser)
        if out["passed"] != out["cases"]:
            raise StepFailed("parser_tests_failed", f"{out['cases'] - out['passed']} parser cases failed", out)
        return out

    def canary():
        cand = state["candidate"]
        try:
            lifecycle.deploy(db, serving, gateway, endpoint, cand, model, lifecycle.settings_for(db, project), "canary",
                             canary_percent, actor)
        except lifecycle.LifecycleError as e:
            raise StepFailed(e.code, e.message) from e
        return {"endpoint_id": endpoint.id, "version_id": cand.id, "traffic_percent": canary_percent}

    steps = dict(zip(STEPS, [licence_gate, quantise, benchmark, quality_gate, parser_step, canary]))
    record: list[dict] = []
    failed = False
    for name in STEPS:
        if failed:
            record.append({"step": name, "status": "not_run"})
            continue
        started = _now()
        try:
            detail = steps[name]()
            record.append({"step": name, "status": "passed", "started_at": started, "finished_at": _now(), "detail": detail})
        except StepFailed as e:
            failed = True
            record.append({"step": name, "status": "failed", "started_at": started, "finished_at": _now(),
                           "error": {"code": e.code, "message": e.message}, "detail": e.detail})
    run_row.steps = record
    run_row.status = "failed" if failed else "succeeded"
    run_row.finished_at = datetime.now(timezone.utc)


def _registry():
    from ...adapters.registry import get_registry
    return get_registry()
