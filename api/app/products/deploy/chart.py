"""A Python reproduction of the `vllm-endpoint` Helm chart (deploy/charts/vllm-endpoint).

The console previews the Kubernetes objects a dedicated or shared (llm-d pool) deployment gets without running Helm:
`render(release, namespace, values)` returns the same objects `helm template` renders from the chart with those values
(values are deep-merged over `DEFAULTS`, a copy of the chart's values.yaml). Production does not use this module: the
Argo CD Application installs the pinned chart version with the same values (manifests.py).

Parity is tested both ways: api/tests/test_serving_chart.py checks that `DEFAULTS` equals the chart's values.yaml and
that the image and chart versions match app/config.py, and compares `render` with golden `helm template` outputs in
api/tests/fixtures/serving/ (scripts/check-serving-parity.sh regenerates and compares them where Helm is installed).
"""
import copy
import json
from decimal import Decimal

from ... import config

CHART_NAME = "vllm-endpoint"

# deploy/charts/vllm-endpoint/values.yaml, key for key (test_chart_defaults_match_values_yaml).
DEFAULTS: dict = {
    "tenant": "",
    "nameOverride": "",
    "model": {"servedName": "", "uri": ""},
    "image": {"repository": config.VLLM_IMAGE_REPOSITORY, "tag": config.VLLM_VERSION, "pullPolicy": "IfNotPresent"},
    "gpu": {"product": "NVIDIA-H100-80GB-HBM3", "count": 1},
    "resources": {"limits": {"memory": "64Gi"}, "requests": {"cpu": "8", "memory": "48Gi"}},
    "shmSize": "16Gi",
    "engine": {"runtime": "vllm", "port": 8000, "tensorParallelSize": 1, "pipelineParallelSize": 1, "maxModelLen": 8192,
               "gpuMemoryUtilization": 0.90, "maxNumSeqs": 256, "maxNumBatchedTokens": None, "schedulingPolicy": "", "dtype": "auto", "quantization": "",
               "kvCacheDtype": "auto", "prefixCaching": True, "chunkedPrefill": True, "extraArgs": [],
               "speculative": {"method": "", "numSpeculativeTokens": 3, "draftModel": "", "promptLookupMin": 2, "promptLookupMax": 5},
               "expertParallel": {"enabled": False, "dataParallelSize": 1}},
    "sglang": {"image": {"repository": config.SGLANG_IMAGE_REPOSITORY, "tag": config.SGLANG_VERSION},
               "memFractionStatic": None, "maxRunningRequests": None, "contextLength": None},
    "reasoning": {"parser": ""},
    "tools": {"autoToolChoice": False, "parser": ""},
    "multimodal": {"limitMmPerPrompt": {}},
    "tracing": {"enabled": False, "otlpEndpoint": "http://$(HOST_IP):4317", "detailedTraces": []},
    "disaggregation": {"enabled": False, "role": "prefill", "kvConnector": "NixlConnector", "sideChannelPort": 5600,
                       "lwsVersion": "v1.1.0", "rdma": {"enabled": False, "resourceName": "rdma/rdma_shared_device_a"}},
    "lora": {"enabled": False, "maxLoras": 4, "maxLoraRank": 16, "maxCpuLoras": 32, "adapters": [], "runtimeUpdates": False},
    "streamer": {"enabled": False, "concurrency": 16, "s3Endpoint": "https://s3.storage.platform.example",
                 "credentialsSecret": "model-store-s3"},
    "storage": {"pvc": ""},
    "multiNode": {"enabled": False, "size": 2},
    "replicas": 1,
    "autoscaling": {"enabled": True, "minReplicas": 1, "maxReplicas": 4, "scaleToZero": False, "pollingInterval": 15,
                    "cooldownPeriod": 300, "prometheusAddress": "http://kube-prometheus-stack-prometheus.monitoring.svc:9090",
                    "waitingRequestsPerReplica": 8, "ttftP95Seconds": 1.5},
    "gateway": {"enabled": True, "parentRef": {"name": "platform-gateway", "namespace": "platform-system", "sectionName": "https-inference"},
                "hostname": "", "backend": "service", "inferencePoolName": "", "requestTimeout": "600s",
                "paths": ["/v1/chat/completions", "/v1/completions", "/v1/embeddings", "/v1/rerank", "/v1/models", "/v1/responses"]},
    "monitoring": {"podMonitor": True, "interval": "15s"},
    "rollout": {
        "enabled": False,
        "steps": [
            {"setWeight": 10}, {"pause": {"duration": "10m"}},
            {"analysis": {"templates": [{"templateName": "ttft-and-errors"}],
                          "args": [{"name": "canary-hash", "valueFrom": {"podTemplateHashValue": "Latest"}}]}},
            {"setWeight": 50}, {"pause": {"duration": "10m"}},
            {"analysis": {"templates": [{"templateName": "ttft-and-errors"}],
                          "args": [{"name": "canary-hash", "valueFrom": {"podTemplateHashValue": "Latest"}}]}},
        ],
        "analysis": {"maxTtftP95Seconds": 2, "maxErrorRate": 0.01},
    },
    "nodeSelector": {},
    "tolerations": [{"key": "nvidia.com/gpu", "operator": "Exists", "effect": "NoSchedule"}],
    "podLabels": {},
    "podAnnotations": {},
}


class ChartError(ValueError):
    """What `helm template` stops with (a `required` or `fail` in the chart)."""


def _facts(name: str) -> dict:
    from ..optimiser import facts
    return facts.load(name)


# Choice lists the chart checks, from the pinned engine sources (api/app/products/optimiser/facts). _helpers.tpl carries
# the same lists; test_chart_choice_lists_match_the_facts compares them.
def vllm_quantization_methods() -> list[str]:
    return list(_facts("vllm")["quantization_methods"])


def vllm_lora_ranks() -> list[int]:
    return list(_facts("vllm")["args"]["max_lora_rank"]["choices"])


def vllm_tool_parsers() -> list[str]:
    return list(_facts("vllm_parsers")["tool_call_parsers"]["names"])


def vllm_reasoning_parsers() -> list[str]:
    return list(_facts("vllm_parsers")["reasoning_parsers"]["names"])


def vllm_scheduling_policies() -> list[str]:
    return list(_facts("vllm")["args"]["scheduling_policy"]["choices"])


# The customer API the HTTPRoute forwards (gateway.paths may list only these). vLLM's admin routes, notably
# /v1/load_lora_adapter and /v1/unload_lora_adapter (vllm/entrypoints/serve/lora/api_router.py:63,81-82), are never
# forwarded.
CUSTOMER_PATHS = ("/v1/chat/completions", "/v1/completions", "/v1/embeddings", "/v1/rerank", "/v1/models", "/v1/responses")


def sglang_quantization_methods() -> list[str]:
    return list(_facts("sglang")["args"]["quantization"]["choices"])


def sglang_kv_cache_dtypes() -> list[str]:
    return list(_facts("sglang")["args"]["kv_cache_dtype"]["choices"])


def _flag(arg) -> str:
    """An extra argument as argparse matches it: the option name before any `=`, underscores as dashes (vLLM's
    FlexibleArgumentParser accepts both)."""
    return go(arg).split("=", 1)[0].replace("_", "-")


def _is_whole(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and float(x).is_integer()


def merge(base: dict, over: dict) -> dict:
    """Helm's values merge: maps merge recursively, anything else (lists included) replaces."""
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


def diff(full: dict, base: dict | None = None) -> dict:
    """The keys of `full` that differ from the chart defaults: what a values file needs to set."""
    base = DEFAULTS if base is None else base
    out = {}
    for k, v in full.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            d = diff(v, base[k])
            if d:
                out[k] = d
        elif k not in base or base[k] != v or type(base[k]) is not type(v):
            out[k] = copy.deepcopy(v)
    return out


def go(v) -> str:
    """A value as Go's text/template prints it. Helm reads every number in values as float64, so 3.0 prints as 3 and
    1000000 as 1e+06."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        f = float(v)
        if f == 0:
            return "0"
        sign, digits, exp = Decimal(repr(f)).normalize().as_tuple()
        ds, neg = "".join(map(str, digits)), "-" if sign else ""
        e = len(ds) + exp - 1                      # decimal exponent of the first digit
        if e < -4 or e >= 6:                       # strconv 'g', shortest: %e outside [-4, 6)
            return f"{neg}{ds[0]}{'.' + ds[1:] if len(ds) > 1 else ''}e{'-' if e < 0 else '+'}{abs(e):02d}"
        if e >= 0:
            return neg + ds[: e + 1].ljust(e + 1, "0") + ("." + ds[e + 1:] if len(ds) > e + 1 else "")
        return f"{neg}0.{'0' * (-e - 1)}{ds}"
    return "" if v is None else str(v)


def _gojson(v) -> str:
    """Sprig's toJson (Go encoding/json): keys sorted, no spaces, float64 numbers, <, > and & escaped."""
    def norm(x):
        if isinstance(x, bool) or x is None or isinstance(x, str):
            return x
        if isinstance(x, (int, float)):
            f = float(x)
            return int(f) if f.is_integer() and abs(f) < 1e21 else f
        if isinstance(x, dict):
            return {k: norm(val) for k, val in x.items()}
        return [norm(i) for i in x]
    out = json.dumps(norm(v), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return out.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _semver_at_least(version: str, minimum: tuple[int, int, int]) -> bool:
    """semverCompare ">=x.y.z" for plain release versions (a leading v is allowed)."""
    parts = str(version).lstrip("v").split("-")[0].split(".")
    try:
        nums = tuple(int(x) for x in (parts + ["0", "0"])[:3])
    except ValueError:
        raise ChartError(f"disaggregation.lwsVersion {version!r} is not a version")
    return nums >= minimum


def _gostr(s: str) -> str:
    """printf "%q" for the plain strings used in label selectors."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


# ---------------------------------------------------------------------------------------------------- _helpers.tpl

class _Ctx:
    def __init__(self, release: str, namespace: str, values: dict):
        self.release, self.ns, self.v = release, namespace, values
        if not values.get("tenant"):
            raise ChartError("tenant is required (organisation id, F.7)")
        if not values["model"].get("servedName"):
            raise ChartError("model.servedName is required")
        name = values.get("nameOverride") or release
        self.fullname = name[:50].rstrip("-")
        self.served = values["model"]["servedName"]
        self.chart = f"{CHART_NAME}-{config.VLLM_CHART_VERSION}"

    def selector_labels(self) -> dict:
        return {"app.kubernetes.io/name": "vllm", "app.kubernetes.io/instance": self.fullname}

    def labels(self) -> dict:
        return {**self.selector_labels(), "app.kubernetes.io/managed-by": "Helm", "helm.sh/chart": self.chart,
                "platform.example/tenant": str(self.v["tenant"]), "platform.example/model": self.served}

    def hostname(self) -> str:
        return self.v["gateway"]["hostname"] or f"{self.fullname}.inference.platform.example"

    def runtime(self) -> str:
        r = self.v["engine"].get("runtime") or "vllm"
        if r not in ("vllm", "sglang"):
            raise ChartError("engine.runtime must be vllm or sglang")
        return r

    def queue_metric(self) -> str:
        return "sglang:num_queue_reqs" if self.runtime() == "sglang" else "vllm:num_requests_waiting"

    def ttft_metric(self) -> str:
        return f"{self.runtime()}:time_to_first_token_seconds_bucket"

    def validate(self) -> None:
        v, e, d = self.v, self.v["engine"], self.v["disaggregation"]
        if self.runtime() == "sglang" and (v["lora"]["enabled"] or v["streamer"]["enabled"] or v["multiNode"]["enabled"]
                                           or e["speculative"]["method"] or e["expertParallel"]["enabled"] or d["enabled"]
                                           or v["tracing"]["enabled"] or v["reasoning"]["parser"] or v["tools"]["autoToolChoice"]
                                           or v["tools"]["parser"] or v["multimodal"]["limitMmPerPrompt"]
                                           or e.get("schedulingPolicy")):
            raise ChartError("engine.runtime sglang maps only the core engine settings: LoRA, the model streamer, multi-node, "
                             "speculative decoding, expert parallel, P/D disaggregation, tracing, the reasoning and tool "
                             "parsers, multimodal limits and the scheduling policy need engine.runtime vllm")
        sp = e["speculative"]
        if sp["method"]:
            if sp["method"] not in ("ngram", "eagle3", "mtp"):
                raise ChartError("engine.speculative.method must be ngram, eagle3 or mtp")
            if sp["method"] == "eagle3" and not sp["draftModel"]:
                raise ChartError("engine.speculative.draftModel is required for eagle3")
        for t in v["tracing"]["detailedTraces"] or []:
            if t not in ("model", "worker", "all"):
                raise ChartError("tracing.detailedTraces takes model, worker or all")
        if d["enabled"]:
            if d["role"] not in ("prefill", "decode"):
                raise ChartError("disaggregation.role must be prefill or decode")
            if d["kvConnector"] != "NixlConnector":
                raise ChartError("disaggregation.kvConnector: only NixlConnector is supported")
            if not d["rdma"]["enabled"]:
                raise ChartError("disaggregation needs RDMA between prefill and decode nodes: set disaggregation.rdma.enabled on "
                                 "clusters with the network operator's RDMA device plugin")
            if not _semver_at_least(d["lwsVersion"], (0, 11, 1)):
                raise ChartError("disaggregation needs LeaderWorkerSet 0.11.1 or later on the cluster (disaggregation.lwsVersion)")
            if v["rollout"]["enabled"]:
                raise ChartError("rollout.enabled does not apply to a P/D disaggregated endpoint")

    def args(self) -> list[str]:
        return self.sglang_args() if self.runtime() == "sglang" else self.vllm_args()

    def sglang_args(self) -> list[str]:
        """SGLang v1.0.0. --context-length, --mem-fraction-static and --max-running-requests are passed only when the
        SGLang-specific value is set (sglang.contextLength, sglang.memFractionStatic, sglang.maxRunningRequests); else
        SGLang works them out itself. vLLM's gpuMemoryUtilization is not mapped: SGLang's fraction covers weights and
        KV pool only and its default is computed from the GPU (sglang facts mem_fraction_static)."""
        v, e, sg = self.v, self.v["engine"], self.v["sglang"]
        if not v["model"].get("uri"):
            raise ChartError("model.uri is required")
        a = [f"--model-path={v['model']['uri']}", f"--served-model-name={self.served}", "--host=0.0.0.0", f"--port={go(e['port'])}",
             f"--tp-size={go(e['tensorParallelSize'])}", f"--pp-size={go(e['pipelineParallelSize'])}"]
        if sg.get("contextLength"):
            a.append(f"--context-length={go(sg['contextLength'])}")
        if sg.get("memFractionStatic"):
            a.append(f"--mem-fraction-static={go(sg['memFractionStatic'])}")
        if sg.get("maxRunningRequests"):
            a.append(f"--max-running-requests={go(sg['maxRunningRequests'])}")
        kv = "fp8_e4m3" if e["kvCacheDtype"] == "fp8" else go(e["kvCacheDtype"])
        if kv not in sglang_kv_cache_dtypes():
            raise ChartError("engine.kvCacheDtype is not an SGLang v1.0.0 --kv-cache-dtype choice")
        a += [f"--dtype={go(e['dtype'])}", f"--kv-cache-dtype={kv}"]
        if e["quantization"]:
            if go(e["quantization"]) not in sglang_quantization_methods():
                raise ChartError("engine.quantization is not an SGLang v1.0.0 --quantization choice")
            a.append(f"--quantization={go(e['quantization'])}")
        if not e["prefixCaching"]:
            a.append("--disable-radix-cache")
        if not e["chunkedPrefill"]:
            a.append("--chunked-prefill-size=-1")
        a.append("--enable-metrics")
        extra = e["extraArgs"] or []
        # SGLang's --log-requests logs inputs and outputs; argparse accepts any unambiguous abbreviation of it.
        if any(_flag(x).startswith(("--log-req", "--enable-log-req")) for x in extra):
            raise ChartError("engine.extraArgs must not turn on request logging: prompts are never logged")
        return a + [go(x) for x in extra]

    def vllm_args(self) -> list[str]:
        v, e = self.v, self.v["engine"]
        if not v["model"].get("uri"):
            raise ChartError("model.uri is required")
        a = [str(v["model"]["uri"]), f"--served-model-name={self.served}", "--host=0.0.0.0", f"--port={go(e['port'])}",
             f"--tensor-parallel-size={go(e['tensorParallelSize'])}", f"--pipeline-parallel-size={go(e['pipelineParallelSize'])}",
             f"--max-model-len={go(e['maxModelLen'])}", f"--gpu-memory-utilization={go(e['gpuMemoryUtilization'])}",
             f"--max-num-seqs={go(e['maxNumSeqs'])}"]
        if e.get("maxNumBatchedTokens"):
            a.append(f"--max-num-batched-tokens={go(e['maxNumBatchedTokens'])}")
        a += [f"--dtype={go(e['dtype'])}", f"--kv-cache-dtype={go(e['kvCacheDtype'])}"]
        if e["quantization"]:
            if go(e["quantization"]) not in vllm_quantization_methods():
                raise ChartError("engine.quantization is not a vLLM v0.35.0 --quantization method (a compressed-tensors "
                                 "checkpoint needs none: vLLM reads it from the checkpoint)")
            a.append(f"--quantization={go(e['quantization'])}")
        a.append("--enable-prefix-caching" if e["prefixCaching"] else "--no-enable-prefix-caching")
        # Only ever turned on explicitly: vLLM v0.35.0 warns that disabling chunked prefill on a model that supports it
        # is not supported (arg_utils.py:3120-3129), and leaves it at the model's own default when the flag is absent.
        if e["chunkedPrefill"]:
            a.append("--enable-chunked-prefill")
        lora = v["lora"]
        if lora["enabled"]:
            r = lora["maxLoraRank"]
            if not _is_whole(r) or int(r) not in vllm_lora_ranks():
                raise ChartError("lora.maxLoraRank must be one of vLLM's --max-lora-rank choices: 1, 8, 16, 32, 64, 128, 256, 320, 512")
            a += ["--enable-lora", f"--max-loras={go(lora['maxLoras'])}", f"--max-lora-rank={go(lora['maxLoraRank'])}",
                  f"--max-cpu-loras={go(lora['maxCpuLoras'])}"]
            a += [f"--lora-modules={go(ad['name'])}={go(ad['uri'])}" for ad in lora["adapters"] or []]
        if v["streamer"]["enabled"]:
            a += ["--load-format=runai_streamer", '--model-loader-extra-config={"concurrency":' + go(v["streamer"]["concurrency"]) + "}"]
        sp = e["speculative"]
        if sp["method"]:
            sc = {"method": sp["method"], "num_speculative_tokens": sp["numSpeculativeTokens"]}
            if sp["method"] == "eagle3" or (sp["method"] == "mtp" and sp["draftModel"]):
                sc["model"] = sp["draftModel"]
            if sp["method"] == "ngram":
                sc |= {"prompt_lookup_min": sp["promptLookupMin"], "prompt_lookup_max": sp["promptLookupMax"]}
            a.append("--speculative-config=" + _gojson(sc))
        if e["expertParallel"]["enabled"]:
            a += ["--enable-expert-parallel", f"--data-parallel-size={go(e['expertParallel']['dataParallelSize'])}"]
        d = v["disaggregation"]
        if d["enabled"]:
            a.append("--kv-transfer-config=" + _gojson({"kv_connector": d["kvConnector"],
                                                        "kv_role": "kv_producer" if d["role"] == "prefill" else "kv_consumer"}))
        t = v["tracing"]
        if t["enabled"]:
            if not t["otlpEndpoint"]:
                raise ChartError("tracing.otlpEndpoint is required")
            a.append(f"--otlp-traces-endpoint={go(t['otlpEndpoint'])}")
            if t["detailedTraces"]:
                a += ["--collect-detailed-traces", *[go(x) for x in t["detailedTraces"]]]
        if e.get("schedulingPolicy"):
            if go(e["schedulingPolicy"]) not in vllm_scheduling_policies():
                raise ChartError("engine.schedulingPolicy must be fcfs or priority (vllm/config/scheduler.py:20)")
            a.append(f"--scheduling-policy={go(e['schedulingPolicy'])}")
        if v["reasoning"]["parser"]:
            if go(v["reasoning"]["parser"]) not in vllm_reasoning_parsers():
                raise ChartError("reasoning.parser is not a vLLM v0.35.0 --reasoning-parser")
            a.append(f"--reasoning-parser={go(v['reasoning']['parser'])}")
        tl = v["tools"]
        if tl["autoToolChoice"]:
            if not tl["parser"]:
                raise ChartError("tools.autoToolChoice needs tools.parser (--tool-call-parser)")
            a.append("--enable-auto-tool-choice")
        if tl["parser"]:
            if go(tl["parser"]) not in vllm_tool_parsers():
                raise ChartError("tools.parser is not a vLLM v0.35.0 --tool-call-parser")
            a.append(f"--tool-call-parser={go(tl['parser'])}")
        mm = v["multimodal"]["limitMmPerPrompt"]
        if mm:
            if any(k not in ("image", "video", "audio") for k in mm):
                raise ChartError("multimodal.limitMmPerPrompt takes image, video and audio")
            a.append("--limit-mm-per-prompt=" + _gojson(mm))
        # argparse (FlexibleArgumentParser) accepts abbreviations and underscores: --enable-log- already means
        # --enable-log-requests, the only vLLM option that starts so.
        if any(_flag(x).startswith("--enable-log-") for x in e["extraArgs"] or []):
            raise ChartError("engine.extraArgs must not turn on --enable-log-requests: prompts are never logged")
        a += [go(x) for x in e["extraArgs"] or []]
        return a

    def env(self) -> list[dict]:
        v = self.v
        out = [{"name": "HF_HUB_OFFLINE", "value": "1"}]
        if self.runtime() == "vllm":
            out.append({"name": "VLLM_NO_USAGE_STATS", "value": "1"})
        if v["lora"]["enabled"] and v["lora"]["runtimeUpdates"]:
            out.append({"name": "VLLM_ALLOW_RUNTIME_LORA_UPDATING", "value": "True"})
        if v["streamer"]["enabled"]:
            out += [{"name": "AWS_ENDPOINT_URL", "value": str(v["streamer"]["s3Endpoint"])},
                    {"name": "RUNAI_STREAMER_S3_USE_VIRTUAL_ADDRESSING", "value": "0"},
                    {"name": "AWS_EC2_METADATA_DISABLED", "value": "true"}]
        if v["tracing"]["enabled"]:
            out += [{"name": "HOST_IP", "valueFrom": {"fieldRef": {"fieldPath": "status.hostIP"}}},
                    {"name": "OTEL_SERVICE_NAME", "value": self.fullname},
                    {"name": "OTEL_EXPORTER_OTLP_TRACES_PROTOCOL", "value": "grpc"}]
        if v["disaggregation"]["enabled"]:
            out += [{"name": "VLLM_NIXL_SIDE_CHANNEL_HOST", "valueFrom": {"fieldRef": {"fieldPath": "status.podIP"}}},
                    {"name": "VLLM_NIXL_SIDE_CHANNEL_PORT", "value": go(v["disaggregation"]["sideChannelPort"])}]
        return out

    def ports(self) -> list[dict]:
        p = [{"name": "http", "containerPort": self.v["engine"]["port"]}]
        if self.v["disaggregation"]["enabled"]:
            p.append({"name": "nixl", "containerPort": self.v["disaggregation"]["sideChannelPort"]})
        return p

    def role_labels(self) -> dict:
        d = self.v["disaggregation"]
        return {"llm-d.ai/role": str(d["role"])} if d["enabled"] else {}

    def container_common(self) -> dict:
        v = self.v
        c: dict = {"env": self.env()}
        if v["streamer"]["enabled"]:
            c["envFrom"] = [{"secretRef": {"name": v["streamer"]["credentialsSecret"]}}]
        return c

    def resources(self) -> dict:
        n = go(self.v["gpu"]["count"])
        rdma = {self.v["disaggregation"]["rdma"]["resourceName"]: "1"} if self.v["disaggregation"]["enabled"] else {}
        return {"limits": {**copy.deepcopy(self.v["resources"]["limits"] or {}), "nvidia.com/gpu": n, **rdma},
                "requests": {**copy.deepcopy(self.v["resources"]["requests"] or {}), "nvidia.com/gpu": n, **rdma}}

    def security(self) -> dict:
        caps: dict = {"drop": ["ALL"]}
        if self.v["disaggregation"]["enabled"]:
            caps["add"] = ["IPC_LOCK"]
        return {"allowPrivilegeEscalation": False, "capabilities": caps}

    def volume_mounts(self) -> list[dict]:
        m = [{"name": "dshm", "mountPath": "/dev/shm"}]
        if self.v["storage"]["pvc"]:
            m.append({"name": "models", "mountPath": "/models", "readOnly": True})
        return m

    def volumes(self) -> list[dict]:
        vols = [{"name": "dshm", "emptyDir": {"medium": "Memory", "sizeLimit": self.v["shmSize"]}}]
        if self.v["storage"]["pvc"]:
            vols.append({"name": "models", "persistentVolumeClaim": {"claimName": self.v["storage"]["pvc"], "readOnly": True}})
        return vols

    def scheduling(self) -> dict:
        out: dict = {"nodeSelector": {"nvidia.com/gpu.product": self.v["gpu"]["product"], **copy.deepcopy(self.v["nodeSelector"] or {})}}
        if self.v["tolerations"]:
            out["tolerations"] = copy.deepcopy(self.v["tolerations"])
        return out

    @staticmethod
    def probes() -> dict:
        return {"startupProbe": {"httpGet": {"path": "/health", "port": "http"}, "periodSeconds": 10, "failureThreshold": 180},
                "readinessProbe": {"httpGet": {"path": "/health", "port": "http"}, "periodSeconds": 5},
                "livenessProbe": {"httpGet": {"path": "/health", "port": "http"}, "periodSeconds": 15, "failureThreshold": 4}}

    def image(self) -> str:
        img = self.v["sglang"]["image"] if self.runtime() == "sglang" else self.v["image"]
        return f"{img['repository']}:{img['tag']}"

    def command(self) -> list[str]:
        return [self.runtime(), "serve"]

    def pod_template(self) -> dict:
        v = self.v
        meta: dict = {"labels": {**self.labels(), **copy.deepcopy(v["podLabels"] or {}), **self.role_labels()}}
        if v["podAnnotations"]:
            meta["annotations"] = copy.deepcopy(v["podAnnotations"])
        container = {"name": self.runtime(), "image": self.image(), "imagePullPolicy": v["image"]["pullPolicy"],
                     "command": self.command(), "args": self.args(), **self.container_common(),
                     "ports": self.ports(), **self.probes(),
                     "resources": self.resources(), "securityContext": self.security(), "volumeMounts": self.volume_mounts()}
        return {"metadata": meta, "spec": {**self.scheduling(), "terminationGracePeriodSeconds": 120,
                                           "containers": [container], "volumes": self.volumes()}}

    def scale_target(self) -> dict:
        if self.v["multiNode"]["enabled"]:
            api, kind = "leaderworkerset.x-k8s.io/v1", "LeaderWorkerSet"
        elif self.v["rollout"]["enabled"]:
            api, kind = "argoproj.io/v1alpha1", "Rollout"
        else:
            api, kind = "apps/v1", "Deployment"
        return {"apiVersion": api, "kind": kind, "name": self.fullname}

    def selector(self) -> str:
        return f"namespace={_gostr(self.ns)},model_name={_gostr(self.served)}"


# ---------------------------------------------------------------------------------------------------- templates

def _workload(c: _Ctx) -> dict:
    v = c.v
    c.validate()
    e = v["engine"]
    dp = float(e["expertParallel"]["dataParallelSize"]) if e["expertParallel"]["enabled"] else 1.0
    tp_pp_dp = float(int(e["tensorParallelSize"])) * float(int(e["pipelineParallelSize"])) * float(int(dp))
    if v["multiNode"]["enabled"] and v["rollout"]["enabled"]:
        raise ChartError("rollout.enabled works with single-node endpoints only; multi-node endpoints use LeaderWorkerSet rolling updates")
    spec: dict = {}
    if not v["autoscaling"]["enabled"]:
        spec["replicas"] = v["replicas"]
    if not v["multiNode"]["enabled"]:
        if e["expertParallel"]["enabled"] and tp_pp_dp != float(int(v["gpu"]["count"])):
            raise ChartError("expert parallel: engine.tensorParallelSize x engine.pipelineParallelSize x "
                             "engine.expertParallel.dataParallelSize must equal gpu.count")
        rollout = v["rollout"]["enabled"]
        spec |= {"revisionHistoryLimit": 5, "selector": {"matchLabels": c.selector_labels()}}
        if rollout:
            spec["strategy"] = {"canary": {
                "stableService": f"{c.fullname}-stable", "canaryService": f"{c.fullname}-canary",
                "trafficRouting": {"plugins": {"argoproj-labs/gatewayAPI": {"httpRoute": c.fullname, "namespace": c.ns}}},
                "steps": copy.deepcopy(v["rollout"]["steps"])}}
        else:
            spec["strategy"] = {"type": "RollingUpdate", "rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0}}
        spec["template"] = c.pod_template()
        return {"apiVersion": "argoproj.io/v1alpha1" if rollout else "apps/v1", "kind": "Rollout" if rollout else "Deployment",
                "metadata": {"name": c.fullname, "labels": c.labels()}, "spec": spec}
    if tp_pp_dp != float(int(v["gpu"]["count"])) * float(int(v["multiNode"]["size"])):
        raise ChartError("multi-node: engine.tensorParallelSize x engine.pipelineParallelSize (x engine.expertParallel.dataParallelSize) "
                         "must equal gpu.count x multiNode.size")
    launch = ["--nnodes=$(LWS_GROUP_SIZE)", "--node-rank=$(LWS_WORKER_INDEX)", "--master-addr=$(LWS_LEADER_ADDRESS)"]
    common = {"image": c.image(), "imagePullPolicy": v["image"]["pullPolicy"], "command": c.command()}
    leader = {"name": "vllm-leader", **common, "args": c.args() + launch, **c.container_common(),
              "ports": c.ports(), **c.probes(), "resources": c.resources(),
              "securityContext": c.security(), "volumeMounts": c.volume_mounts()}
    worker = {"name": "vllm-worker", **common, "args": c.args() + launch + ["--headless"], **c.container_common(),
              "resources": c.resources(), "securityContext": c.security(), "volumeMounts": c.volume_mounts()}
    pod_spec = lambda ctr: {**c.scheduling(), "terminationGracePeriodSeconds": 120, "containers": [ctr], "volumes": c.volumes()}
    spec |= {
        "startupPolicy": "LeaderCreated",
        "rolloutStrategy": {"type": "RollingUpdate", "rollingUpdateConfiguration": {"maxUnavailable": 0, "maxSurge": 1}},
        "leaderWorkerTemplate": {
            "size": v["multiNode"]["size"], "restartPolicy": "RecreateGroupOnPodRestart",
            "leaderTemplate": {"metadata": {"labels": {**c.labels(), **copy.deepcopy(v["podLabels"] or {}), **c.role_labels(),
                                                       "role": "leader"}},
                               "spec": pod_spec(leader)},
            "workerTemplate": {"metadata": {"labels": {**c.labels(), **c.role_labels(), "role": "worker"}}, "spec": pod_spec(worker)},
        }}
    return {"apiVersion": "leaderworkerset.x-k8s.io/v1", "kind": "LeaderWorkerSet",
            "metadata": {"name": c.fullname, "labels": c.labels()}, "spec": spec}


def _services(c: _Ctx) -> list[dict]:
    names = [f"{c.fullname}-stable", f"{c.fullname}-canary"] if c.v["rollout"]["enabled"] else [c.fullname]
    sel = c.selector_labels() | ({"role": "leader"} if c.v["multiNode"]["enabled"] else {})
    return [{"apiVersion": "v1", "kind": "Service", "metadata": {"name": n, "labels": c.labels()},
             "spec": {"type": "ClusterIP", "selector": dict(sel), "ports": [{"name": "http", "port": 80, "targetPort": "http"}]}}
            for n in names]


def _scaled_object(c: _Ctx) -> dict | None:
    a = c.v["autoscaling"]
    if not a["enabled"]:
        return None
    sel, prom = c.selector(), a["prometheusAddress"]
    triggers = [
        {"type": "prometheus", "name": "waiting-requests", "metricType": "AverageValue", "metadata": {
            "serverAddress": prom, "query": f"sum({c.queue_metric()}{{{sel}}}) or vector(0)",
            "threshold": go(a["waitingRequestsPerReplica"]), "activationThreshold": "0"}},
        {"type": "prometheus", "name": "ttft-p95", "metricType": "Value", "metadata": {
            "serverAddress": prom,
            "query": f"histogram_quantile(0.95, sum by (le) (rate({c.ttft_metric()}{{{sel}}}[2m]))) or vector(0)",
            "threshold": go(a["ttftP95Seconds"]), "activationThreshold": go(a["ttftP95Seconds"])}},
    ]
    if a["scaleToZero"]:
        cluster = f'envoy_cluster_name=~"httproute/{c.ns}/{c.fullname}/.*"'
        triggers.append({"type": "prometheus", "name": "gateway-requests", "metricType": "AverageValue", "metadata": {
            "serverAddress": prom,
            "query": f"sum(rate(envoy_cluster_upstream_rq_total{{{cluster}}}[2m])) + "
                     f"sum(rate(envoy_cluster_upstream_cx_none_healthy{{{cluster}}}[2m])) or vector(0)",
            "threshold": "5", "activationThreshold": "0"}})
    return {"apiVersion": "keda.sh/v1alpha1", "kind": "ScaledObject", "metadata": {"name": c.fullname, "labels": c.labels()},
            "spec": {"scaleTargetRef": c.scale_target(), "minReplicaCount": 0 if a["scaleToZero"] else a["minReplicas"],
                     "maxReplicaCount": a["maxReplicas"], "pollingInterval": a["pollingInterval"], "cooldownPeriod": a["cooldownPeriod"],
                     "advanced": {"horizontalPodAutoscalerConfig": {"behavior": {
                         "scaleUp": {"stabilizationWindowSeconds": 0, "policies": [{"type": "Pods", "value": 2, "periodSeconds": 60}]},
                         "scaleDown": {"stabilizationWindowSeconds": 600, "policies": [{"type": "Pods", "value": 1, "periodSeconds": 300}]}}}},
                     "triggers": triggers}}


def _http_route(c: _Ctx) -> dict | None:
    g = c.v["gateway"]
    if not g["enabled"]:
        return None
    parent = {"group": "gateway.networking.k8s.io", "kind": "Gateway", "name": g["parentRef"]["name"],
              "namespace": g["parentRef"]["namespace"]}
    if g["parentRef"].get("sectionName"):
        parent["sectionName"] = g["parentRef"]["sectionName"]
    if g["backend"] == "inferencePool":
        if not g["inferencePoolName"]:
            raise ChartError("gateway.inferencePoolName is required for backend inferencePool")
        backends = [{"group": "inference.networking.k8s.io", "kind": "InferencePool", "name": g["inferencePoolName"]}]
    elif c.v["rollout"]["enabled"]:
        backends = [{"name": f"{c.fullname}-stable", "port": 80, "weight": 100}, {"name": f"{c.fullname}-canary", "port": 80, "weight": 0}]
    elif g["backend"] == "service":
        backends = [{"name": c.fullname, "port": 80}]
    else:
        raise ChartError("gateway.backend must be service or inferencePool")
    paths = g.get("paths") or []
    for path in paths:
        if go(path) not in CUSTOMER_PATHS:
            raise ChartError("gateway.paths takes only the customer API paths: " + ", ".join(CUSTOMER_PATHS))
    if not paths:
        raise ChartError("gateway.paths must list at least one path")
    return {"apiVersion": "gateway.networking.k8s.io/v1", "kind": "HTTPRoute", "metadata": {"name": c.fullname, "labels": c.labels()},
            "spec": {"parentRefs": [parent], "hostnames": [c.hostname()], "rules": [{
                "matches": [{"path": {"type": "Exact", "value": go(p)}} for p in paths],
                "timeouts": {"request": g["requestTimeout"]}, "backendRefs": backends}]}}


def _pod_monitor(c: _Ctx) -> dict | None:
    m = c.v["monitoring"]
    if not m["podMonitor"]:
        return None
    return {"apiVersion": "monitoring.coreos.com/v1", "kind": "PodMonitor", "metadata": {"name": c.fullname, "labels": c.labels()},
            "spec": {"selector": {"matchLabels": c.selector_labels()},
                     "podMetricsEndpoints": [{"port": "http", "path": "/metrics", "interval": m["interval"]}],
                     "podTargetLabels": ["platform.example/tenant", "rollouts-pod-template-hash"]}}


def _analysis_template(c: _Ctx) -> dict | None:
    r = c.v["rollout"]
    if not r["enabled"]:
        return None
    sel, prom = c.selector(), c.v["autoscaling"]["prometheusAddress"]
    backend = f'envoy_cluster_name=~"httproute/{c.ns}/{c.fullname}/rule/0/backend/1"'
    return {"apiVersion": "argoproj.io/v1alpha1", "kind": "AnalysisTemplate",
            "metadata": {"name": "ttft-and-errors", "labels": c.labels()},
            "spec": {"args": [{"name": "canary-hash"}], "metrics": [
                {"name": "ttft-p95", "interval": "1m", "count": 5, "failureLimit": 1,
                 "successCondition": f"result[0] <= {go(r['analysis']['maxTtftP95Seconds'])}",
                 "provider": {"prometheus": {"address": prom, "query":
                     f"histogram_quantile(0.95, sum by (le) (rate({c.ttft_metric()}{{{sel},"
                     f'rollouts_pod_template_hash="{{{{args.canary-hash}}}}"}}[2m])))'}}},
                {"name": "error-rate", "interval": "1m", "count": 5, "failureLimit": 1,
                 "successCondition": f"result[0] <= {go(r['analysis']['maxErrorRate'])}",
                 "provider": {"prometheus": {"address": prom, "query":
                     f'sum(rate(envoy_cluster_upstream_rq_xx{{envoy_response_code_class="5",{backend}}}[2m])) '
                     f"/ clamp_min(sum(rate(envoy_cluster_upstream_rq_total{{{backend}}}[2m])), 1)"}}}]}}


def render(release: str, namespace: str, overrides: dict) -> list[dict]:
    """The objects `helm template <release> deploy/charts/vllm-endpoint -n <namespace> -f <overrides>` renders."""
    c = _Ctx(release, namespace, merge(DEFAULTS, overrides))
    objs = [_workload(c), *_services(c), _scaled_object(c), _http_route(c), _pod_monitor(c), _analysis_template(c)]
    return [o for o in objs if o is not None]
