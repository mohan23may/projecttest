"""No tracing or logging setting captures prompts or outputs (CLAUDE.md rule 7; docs/SERVING.md, Tracing).

Covers every place a request's text could leave the serving path: the vLLM chart's tracing flags and environment,
the Envoy AI Gateway's tracing environment, the OpenTelemetry collector's trace and log pipelines, Jaeger's inputs,
the NeMo Guardrails server's flags and the SGLang runtime's request logging.
"""
import pathlib
import re

import pytest
import yaml
from app.products.deploy import chart

ROOT = pathlib.Path(__file__).resolve().parents[2]
COMP = ROOT / "deploy/components"
BASE = {"tenant": "t", "model": {"servedName": "m", "uri": "s3://m"}}
# Span attributes (OpenTelemetry GenAI and OpenInference conventions) that carry message text.
CONTENT_ATTRIBUTES = {"gen_ai.prompt", "gen_ai.completion", "gen_ai.input.messages", "gen_ai.output.messages",
                      "gen_ai.system_instructions", "llm.prompts", "input.value", "output.value"}


def _yaml(path: pathlib.Path):
    return yaml.safe_load(path.read_text())


def _env(values: dict) -> dict:
    return {e["name"]: e.get("value") for e in values["extProc"]["extraEnvVars"]}


def test_vllm_tracing_is_off_by_default_and_exports_only_request_metadata():
    defaults = _yaml(ROOT / "deploy/charts/vllm-endpoint/values.yaml")
    assert defaults["tracing"]["enabled"] is False and defaults["tracing"]["detailedTraces"] == []
    for detailed in ([], ["model"], ["worker"], ["all"]):
        objs = chart.render("r", "ns", chart.merge(BASE, {"tracing": {"enabled": True, "detailedTraces": detailed}}))
        c = objs[0]["spec"]["template"]["spec"]["containers"][0]
        args = " ".join(c["args"])
        # vLLM v0.35.0: --collect-detailed-traces takes model | worker | all (module timings, no text); the request
        # span (llm_request) records latencies, token counts, sampling parameters and the request id only.
        assert "--enable-log-requests" not in args and "--enable-log-outputs" not in args
        env = {e["name"]: e.get("value") for e in c["env"]}
        assert not any("CAPTURE" in k or "LOG_REQUEST" in k for k in env)
        assert env["OTEL_EXPORTER_OTLP_TRACES_PROTOCOL"] == "grpc"
    for bad in (["prompts"], ["outputs"]):
        with pytest.raises(chart.ChartError):
            chart.render("r", "ns", chart.merge(BASE, {"tracing": {"enabled": True, "detailedTraces": bad}}))


def test_no_chart_values_file_turns_on_request_logging():
    for f in (ROOT / "deploy/charts/vllm-endpoint/values").glob("*.yaml"):
        extra = ((_yaml(f) or {}).get("engine") or {}).get("extraArgs") or []
        assert not {"--enable-log-requests", "--enable-log-outputs", "--log-requests"} & set(extra), f.name
    for flag in ("--enable-log-requests", "--log-requests"):
        with pytest.raises(chart.ChartError, match="never logged"):
            chart.render("r", "ns", chart.merge(BASE, {"engine": {"runtime": "sglang", "extraArgs": [flag]}}))


def test_ai_gateway_tracing_hides_message_content():
    env = _env(_yaml(COMP / "ai-gateway/values.yaml"))
    assert env["AI_GATEWAY_TRACING_SEMCONV"] == "gen_ai"
    assert env["OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"] == "false"
    assert env["OPENINFERENCE_HIDE_INPUTS"] == "true" and env["OPENINFERENCE_HIDE_OUTPUTS"] == "true"
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"].startswith("http://opentelemetry-collector."), \
        "gateway spans go through the collector's no-prompts processor, not straight to Jaeger"


def test_collector_drops_content_attributes_on_every_text_pipeline():
    v = _yaml(COMP / "opentelemetry-collector/values.yaml")
    proc = v["config"]["processors"]["attributes/no-prompts"]["actions"]
    deleted = {a["key"] for a in proc if a.get("action") == "delete" and "key" in a}
    assert CONTENT_ATTRIBUTES <= deleted
    pipes = v["config"]["service"]["pipelines"]
    for name in ("traces", "logs"):
        p = pipes[name]["processors"]
        assert "attributes/no-prompts" in p and p.index("attributes/no-prompts") < p.index("batch"), name
    assert pipes["traces"]["exporters"] == ["otlp_grpc/jaeger"]
    assert v["config"]["exporters"]["otlp_grpc/jaeger"]["endpoint"] == "jaeger.monitoring.svc:4317"


def test_only_the_collector_sends_to_jaeger():
    """Jaeger stores what the collector forwards: no other component or endpoint exports to it directly."""
    hits = []
    for f in list(COMP.rglob("*.yaml")) + list((ROOT / "deploy/charts").rglob("*.yaml")):
        if "opentelemetry-collector" in f.parts or "jaeger" in f.parts:
            continue
        if re.search(r"jaeger[.\w-]*:(4317|4318|14250|14268)", f.read_text()):
            hits.append(str(f.relative_to(ROOT)))
    assert hits == []
    chart_defaults = _yaml(ROOT / "deploy/charts/vllm-endpoint/values.yaml")
    assert chart_defaults["tracing"]["otlpEndpoint"] == "http://$(HOST_IP):4317"      # the node's collector agent


def test_nothing_in_deploy_opts_into_message_capture():
    pattern = re.compile(r"(CAPTURE_MESSAGE_CONTENT|HIDE_INPUTS|HIDE_OUTPUTS)\W+value:\s*\"?(\w+)", re.S)
    for f in (ROOT / "deploy").rglob("*.yaml"):
        text = f.read_text()
        for m in pattern.finditer(text):
            want = "false" if m.group(1) == "CAPTURE_MESSAGE_CONTENT" else "true"
            assert m.group(2).lower() == want, f"{f.relative_to(ROOT)}: {m.group(1)}={m.group(2)}"
        if "templates" in f.parts:
            continue                    # the chart's own guards name the flags they refuse
        code = "\n".join(re.sub(r"(^|\s)#.*$", "", line) for line in text.splitlines())
        assert not re.search(r"--(enable-)?log-requests|--enable-log-outputs", code), f.relative_to(ROOT)


def test_guardrails_server_is_not_verbose():
    for doc in yaml.safe_load_all((COMP / "nemo-guardrails/manifests/deployment.yaml").read_text()):
        if doc["kind"] == "Deployment":
            for c in doc["spec"]["template"]["spec"]["containers"]:
                assert "--verbose" not in c.get("args", []) + c.get("command", [])
