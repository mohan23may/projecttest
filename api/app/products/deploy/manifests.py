"""Kubernetes objects for each deployment tier (docs/REDESIGN.md section 3, docs/SERVING.md).

vLLM-served dedicated and shared (llm-d pool) deployments use the one serving definition, the `vllm-endpoint` chart
(deploy/charts/vllm-endpoint), at the version pinned in app/config.py:
- `endpoint_values` turns a plan into the chart values for this deployment (only what differs from the chart defaults);
- `argocd_application` is what production applies: an Argo CD Application installing the pinned chart with those values;
- chart.render reproduces the chart templates, so the console can preview the objects without Helm.
Every manifest carries a `role`: `gitops` (applied: the Application and its values), `chart` (preview of what the chart
renders), `pool` (the llm-d pool's own objects) or `apply` (NIM, bare-metal and serverless tiers, as before).

Field names follow the published APIs as of December 2026: NIM Operator `apps.nvidia.com/v1alpha1` NIMCache and
NIMService; Gateway API Inference Extension `InferencePool` (`inference.networking.k8s.io/v1`) with the llm-d Router's
endpoint picker and `InferenceObjective` (`inference.networking.x-k8s.io/v1alpha2`: at GIE v1.0.0, the platform's pin,
it is GIE's own experimental API, apix/v1alpha2/zz_generated.register.go:31,34; it moved to llm-d's `llm-d.ai` group
only at GIE v1.6.2, facts/gateway.json); Argo CD `Application` with `helm.valuesObject`.
No secret value is rendered: secrets are referenced by name.
"""
import re

import yaml

from ... import config
from . import chart

# nvidia.com/gpu.product values from GPU feature discovery (the chart's gpu.product).
GPU_PRODUCT = {"H100": "NVIDIA-H100-80GB-HBM3", "H200": "NVIDIA-H200", "B200": "NVIDIA-B200"}
# Pod CPU, memory and shared memory by GPUs per pod, as in the chart's per-model templates (values/*.yaml).
POD_SIZE = {2: {"resources": {"limits": {"memory": "96Gi"}, "requests": {"cpu": "16", "memory": "64Gi"}}},
            4: {"resources": {"limits": {"memory": "320Gi"}, "requests": {"cpu": "32", "memory": "256Gi"}}, "shmSize": "64Gi"},
            8: {"resources": {"limits": {"memory": "1600Gi"}, "requests": {"cpu": "96", "memory": "1200Gi"}}, "shmSize": "128Gi"}}
STREAMER_CONCURRENCY = {4: 32, 8: 64}
MAX_MODEL_LEN = 32768
LLM_TASKS = ("chat", "reasoning", "vision")


def gpu_memory_utilization(tp: int) -> float:
    """--gpu-memory-utilization the platform renders: 0.90 below 4 GPUs per replica, 0.92 from 4. A deliberate,
    explicit headroom choice (vLLM v0.35.0's own default is 1.0 with the extensible KV cache on CUDA, else 0.92;
    docs/SERVING.md). The planner's and the optimiser's KV budget use this same value."""
    return 0.92 if tp >= 4 else 0.90


# KV cache dtype every chart deployment renders (engine.kvCacheDtype); the KV maths use it too.
KV_CACHE_DTYPE = "fp8"


MAX_IMAGES_PER_PROMPT = 4      # --limit-mm-per-prompt for vision models; the gateway's own cap (inference/sampling.py)


def model_serving_defaults(source: dict) -> dict | None:
    """{"tool_parser", "reasoning_parser", "vision"} for what a deployment serves: the catalogue's entry for the model
    (by name, NIM id or Hugging Face repository, also inside a model URI), else the model family's parsers, else None
    (an unknown family gets no parser rather than a wrong one)."""
    from ..inference.catalogue import serving_defaults
    from ...adapters.gateway_dataplane import reasoning_parser_for, tool_parser_for
    refs = [str(source.get(k) or "") for k in ("library_model", "base_model", "model_ref", "id", "name")]
    for ref in refs:
        if ref and (d := serving_defaults(ref)):
            return d
    text = " ".join(refs).lower()
    if not any(f in text for f in ("llama", "mistral", "qwen", "gpt-oss", "nemotron-3")):
        return None
    return {"tool_parser": tool_parser_for(text), "reasoning_parser": reasoning_parser_for(text), "vision": "-vl" in text}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", text.lower()).strip("-")[:50] or "model"


def _yaml(obj) -> str:
    return yaml.safe_dump(obj, sort_keys=False, width=1000)


def _m(kind: str, name: str, text: str, role: str = "apply") -> dict:
    return {"kind": kind, "name": name, "yaml": text, "role": role}


# ---------------------------------------------------------------------------------------------------- the chart path

def autoscaling(tier: str, plan: dict) -> tuple[int, int]:
    """(min, max) replicas: the deployment's autoscaling bounds (PATCH /v1/deployments/{id}) or the tier's defaults."""
    hi = plan["replicas"]
    lo = plan.get("min_replicas")
    if lo is None:
        lo = 1 if tier == "dedicated" else hi
    return lo, hi


def endpoint_values(*, tier: str, release: str, tenant: str, source: dict, plan: dict, pool: str | None) -> dict:
    """The vllm-endpoint chart values for this deployment: only the keys that differ from the chart's values.yaml."""
    tp, nodes, prec = plan["tensor_parallel"], plan.get("nodes_per_replica") or 1, plan.get("precision") or "bf16"
    uri = source.get("model_ref") or source["name"]
    v = chart.merge(chart.DEFAULTS, {})
    v["tenant"] = tenant
    adapters = []
    if source.get("lora") and source.get("base_model"):
        adapters, uri = [{"name": _slug(source["name"]), "uri": uri}], source["base_model"]
    v["model"] = {"servedName": release, "uri": uri}
    v["gpu"] = {"product": GPU_PRODUCT[plan["gpu_type"]], "count": tp}
    v = chart.merge(v, POD_SIZE.get(tp, {}))
    v["engine"] |= {"tensorParallelSize": tp, "pipelineParallelSize": nodes, "maxModelLen": MAX_MODEL_LEN,
                    "gpuMemoryUtilization": gpu_memory_utilization(tp), "maxNumSeqs": 128 if nodes > 1 else 256,
                    "quantization": "fp8" if prec == "fp8" else "", "kvCacheDtype": KV_CACHE_DTYPE}
    # Engine settings the optimiser recommends (POST /v1/optimiser/apply, PlanIn.engine_settings), validated against the
    # pinned vLLM release's choices before they get here.
    eng = plan.get("engine_settings") or {}
    for key, chart_key in (("max_num_seqs", "maxNumSeqs"), ("max_num_batched_tokens", "maxNumBatchedTokens"),
                           ("kv_cache_dtype", "kvCacheDtype"), ("max_model_len", "maxModelLen"),
                           ("scheduling_policy", "schedulingPolicy")):
        if eng.get(key) is not None:
            v["engine"][chart_key] = eng[key]
    # The model family's tool-call and reasoning parsers (catalogue SERVING_DEFAULTS, else the family), so the engine
    # returns parsed tool calls and reasoning; image limits for vision models.
    sd = model_serving_defaults(source)
    if sd:
        if sd.get("tool_parser"):
            v["tools"] = {"autoToolChoice": True, "parser": sd["tool_parser"]}
        if sd.get("reasoning_parser"):
            v["reasoning"] = {"parser": sd["reasoning_parser"]}
    if (sd or {}).get("vision") or source.get("task") == "vision":
        v["multimodal"] = {"limitMmPerPrompt": {"image": MAX_IMAGES_PER_PROMPT}}
    # Every vLLM deployment serves the project's adapters on the same GPUs; the platform loads them at run time.
    v["lora"] |= {"enabled": True, "maxLoras": config.VLLM_MAX_LORAS, "maxLoraRank": config.VLLM_MAX_LORA_RANK,
                  "adapters": adapters, "runtimeUpdates": True}
    if str(uri).startswith("s3://"):            # weights in the model store: stream them (Run:ai Model Streamer)
        v["streamer"] |= {"enabled": True, "concurrency": STREAMER_CONCURRENCY.get(tp, 16)}
    if nodes > 1:
        v["multiNode"] = {"enabled": True, "size": nodes}
    spec = plan.get("speculative")
    if spec:                                    # dedicated tier only (planner.plan refuses the others)
        v["engine"]["speculative"] |= {"method": spec["method"], "numSpeculativeTokens": spec["num_speculative_tokens"],
                                       "draftModel": spec.get("draft_model") or ""}
    lo, hi = autoscaling(tier, plan)
    if lo == hi and lo > 0:
        v["autoscaling"]["enabled"], v["replicas"] = False, hi          # fixed size: no ScaledObject
    else:
        v["autoscaling"] |= {"minReplicas": max(lo, 1), "maxReplicas": hi, "scaleToZero": lo == 0}
        if nodes > 1:
            v["autoscaling"]["ttftP95Seconds"] = 3.0
    if pool:
        v["gateway"] |= {"backend": "inferencePool", "inferencePoolName": pool}
        v["podLabels"] = {"llm-d.ai/inference-pool": pool}
    return chart.diff(v)


def argocd_application(*, release: str, namespace: str, tenant: str, cluster: str | None, values: dict) -> dict:
    """What production applies: an Argo CD Application that installs the pinned chart version with these values."""
    return {
        "apiVersion": "argoproj.io/v1alpha1", "kind": "Application",
        "metadata": {"name": f"{namespace}-{release}"[:63].rstrip("-"), "namespace": config.ARGOCD_NAMESPACE,
                     "labels": {"platform.example/tenant": tenant, "platform.example/component": chart.CHART_NAME},
                     "finalizers": ["resources-finalizer.argocd.argoproj.io"]},
        "spec": {
            "project": config.ARGOCD_ENDPOINT_PROJECT,
            "source": {"repoURL": config.VLLM_CHART_REPOSITORY, "chart": chart.CHART_NAME,
                       "targetRevision": config.VLLM_CHART_VERSION,
                       "helm": {"releaseName": release, "valuesObject": values}},
            "destination": {"name": cluster or "in-cluster", "namespace": namespace},
            "syncPolicy": {"automated": {"prune": True, "selfHeal": True},
                           "syncOptions": ["ServerSideApply=true", "SkipDryRunOnMissingResource=true"]},
        },
    }


def serving(*, tier: str, name: str, namespace: str, tenant: str, cluster: str | None, source: dict, plan: dict) -> dict | None:
    """The chart-based serving definition of a vLLM dedicated or shared deployment, or None for the other tiers."""
    if tier not in ("dedicated", "shared") or source.get("engine", "vllm") != "vllm" or not plan.get("gpu_type"):
        return None
    release = _slug(name)
    pool = f"{namespace}-pool" if tier == "shared" and source["task"] in LLM_TASKS else None
    values = endpoint_values(tier=tier, release=release, tenant=tenant, source=source, plan=plan, pool=pool)
    return {"chart": chart.CHART_NAME, "chart_version": config.VLLM_CHART_VERSION, "chart_repository": config.VLLM_CHART_REPOSITORY,
            "vllm_version": config.VLLM_VERSION, "image": config.VLLM_IMAGE, "release": release, "namespace": namespace,
            "pool": pool, "values": values,
            "application": argocd_application(release=release, namespace=namespace, tenant=tenant, cluster=cluster, values=values),
            "objects": chart.render(release, namespace, values)}


# ---------------------------------------------------------------------------------------------------- NIM, llm-d, bare metal

def nim_objects(name: str, ns: str, image: str, gpu: str, tp: int, replicas: int, precision: str, pool: str | None,
                tenant: str) -> list[dict]:
    """NIM Operator objects. Where they overlap the vLLM chart they agree with it: port 8000, the GPU product node
    selector and toleration, the tenant label and the llm-d pool label."""
    repo, tag = image.rsplit(":", 1)
    cache = f"""apiVersion: apps.nvidia.com/v1alpha1
kind: NIMCache
metadata:
  name: {name}-cache
  namespace: {ns}
  labels:
    platform.example/tenant: "{tenant}"
spec:
  source:
    ngc:
      modelPuller: {image}
      pullSecret: ngc-secret
      authSecret: ngc-api-secret
      model:
        engine: vllm
        precision: {precision}
        tensorParallelism: "{tp}"
        gpus:
          - product: {gpu.lower()}
  storage:
    pvc:
      create: true
      size: 200Gi
      volumeAccessMode: ReadWriteOnce
"""
    pool_label = f"""
    llm-d.ai/inference-pool: {pool}""" if pool else ""
    service = f"""apiVersion: apps.nvidia.com/v1alpha1
kind: NIMService
metadata:
  name: {name}
  namespace: {ns}
  labels:
    platform.example/tenant: "{tenant}"
spec:
  image:
    repository: {repo}
    tag: "{tag}"
    pullSecrets:
      - ngc-secret
  authSecret: ngc-api-secret
  storage:
    nimCache:
      name: {name}-cache
  replicas: {replicas}
  labels:
    platform.example/tenant: "{tenant}"{pool_label}
  nodeSelector:
    nvidia.com/gpu.product: {GPU_PRODUCT.get(gpu, gpu)}
  tolerations:
    - {{key: nvidia.com/gpu, operator: Exists, effect: NoSchedule}}
  resources:
    limits:
      nvidia.com/gpu: {tp}
  expose:
    service:
      type: ClusterIP
      port: 8000
"""
    return [_m("NIMCache", f"{name}-cache", cache), _m("NIMService", name, service)]


def vllm_deployment(name: str, ns: str, model_ref: str, gpu: str, tp: int, replicas: int, lora: bool, pool_label: str | None) -> dict:
    """Bare metal: a plain Deployment the customer applies on their own servers, with the same pinned vLLM release."""
    labels = f"""        app: {name}""" + (f"""
        llm-d.ai/inference-pool: {pool_label}""" if pool_label else "")
    args = [model_ref, "--served-model-name", name, "--tensor-parallel-size", str(tp), "--gpu-memory-utilization", "0.90",
            "--port", "8000"] + (["--enable-lora", "--max-loras", str(config.VLLM_MAX_LORAS), "--max-lora-rank",
                                  str(config.VLLM_MAX_LORA_RANK)] if lora else [])
    arg_lines = "\n".join(f"            - \"{a}\"" for a in args)
    y = f"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: {name}
  namespace: {ns}
spec:
  replicas: {replicas}
  selector:
    matchLabels:
      app: {name}
  template:
    metadata:
      labels:
{labels}
    spec:
      nodeSelector:
        nvidia.com/gpu.product: {GPU_PRODUCT.get(gpu, gpu)}
      containers:
        - name: vllm
          image: {config.VLLM_PUBLIC_IMAGE}
          command: ["vllm", "serve"]
          args:
{arg_lines}
          ports:
            - containerPort: 8000
          readinessProbe:
            httpGet: {{path: /health, port: 8000}}
          resources:
            limits:
              nvidia.com/gpu: {tp}
          volumeMounts:
            - {{name: shm, mountPath: /dev/shm}}
      volumes:
        - name: shm
          emptyDir: {{medium: Memory, sizeLimit: 16Gi}}
"""
    return _m("Deployment", name, y)


def service(name: str, ns: str) -> dict:
    return _m("Service", name, f"""apiVersion: v1
kind: Service
metadata:
  name: {name}
  namespace: {ns}
spec:
  selector:
    app: {name}
  ports:
    - port: 8000
      targetPort: 8000
""")


def llmd_objects(name: str, ns: str, pool: str, priority: int, route: bool = True, role: str = "apply") -> list[dict]:
    pool_y = f"""apiVersion: inference.networking.k8s.io/v1
kind: InferencePool
metadata:
  name: {pool}
  namespace: {ns}
spec:
  selector:
    matchLabels:
      llm-d.ai/inference-pool: {pool}
  targetPorts:
    - number: 8000
  endpointPickerRef:
    name: {pool}-epp
    port:
      number: 9002
    failureMode: FailOpen
"""
    objective = f"""apiVersion: inference.networking.x-k8s.io/v1alpha2
kind: InferenceObjective
metadata:
  name: {name}
  namespace: {ns}
spec:
  priority: {priority}
  poolRef:
    name: {pool}
"""
    route_y = f"""apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata:
  name: {pool}
  namespace: {ns}
spec:
  parentRefs:
    - name: inference-gateway
  rules:
    - matches:
        - path: {{type: Exact, value: /v1/chat/completions}}
        - path: {{type: Exact, value: /v1/completions}}
        - path: {{type: Exact, value: /v1/embeddings}}
        - path: {{type: Exact, value: /v1/rerank}}
        - path: {{type: Exact, value: /v1/models}}
        - path: {{type: Exact, value: /v1/responses}}
      backendRefs:
        - group: inference.networking.k8s.io
          kind: InferencePool
          name: {pool}
"""
    helm = f"""# The llm-d Router (Envoy proxy + endpoint picker) for this pool, in gateway mode.
# Start from llm-d's "Optimized Baseline" well-lit path (prefix-cache- and load-aware scoring) and point the
# router at InferencePool {pool}; the chart's values.yaml lists the keys for your llm-d release.
helm install {pool}-router oci://ghcr.io/llm-d/charts/llm-d-router-gateway \\
  --namespace {ns} -f router-values.yaml
"""
    out = [_m("InferencePool", pool, pool_y, role), _m("InferenceObjective", name, objective, role)]
    if route:
        out.append(_m("HTTPRoute", pool, route_y, role))
    return out + [_m("HelmRelease", f"{pool}-router", helm, role)]


def from_serving(s: dict) -> list[dict]:
    """The manifests list of a chart-based deployment: the Application and its values, then the chart's objects."""
    app = s["application"]
    out = [_m("Application", app["metadata"]["name"], _yaml(app), "gitops"),
           _m("Values", f"{s['release']}-values.yaml", _yaml(s["values"]), "gitops")]
    out += [_m(o["kind"], o["metadata"]["name"], _yaml(o), "chart") for o in s["objects"]]
    if s["pool"]:
        out += llmd_objects(s["release"], s["namespace"], s["pool"], priority=10, route=False, role="pool")
    return out


def render(*, tier: str, name: str, namespace: str, source: dict, plan: dict, tenant: str = "",
           cluster: str | None = None) -> list[dict]:
    n, ns = _slug(name), namespace
    if tier == "serverless":
        return [_m("GatewayRoute", n, f"""# Nothing to deploy: the platform's shared pool serves {source['name']}.
# Call it through the gateway with your API key:
POST /v1/inference/chat/completions
{{"model": "{source.get('serverless_name') or source['name']}", "messages": [...]}}
""")]
    s = serving(tier=tier, name=name, namespace=ns, tenant=tenant, cluster=cluster, source=source, plan=plan)
    if s is not None:
        return from_serving(s)
    gpu, tp, replicas = plan["gpu_type"], plan["tensor_parallel"], plan["replicas"]
    nim = source["kind"] == "nim" and source.get("image")
    pool = f"{ns}-pool" if tier in ("shared", "bare_metal") and source["task"] in LLM_TASKS else None
    if nim:
        objs = nim_objects(n, ns, source["image"], gpu, tp, replicas, plan["precision"] or "fp8", pool, tenant)
    else:
        objs = [vllm_deployment(n, ns, source.get("model_ref") or source["name"], gpu, tp, replicas,
                                lora=source.get("kind") == "model_version" and source.get("lora", False) or tier != "bare_metal",
                                pool_label=pool),
                service(n, ns)]
    if pool:
        objs += llmd_objects(n, ns, pool, priority=10 if tier == "shared" else 0)
    return objs
