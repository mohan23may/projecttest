"""Kubernetes objects for each deployment tier, rendered as YAML text (docs/REDESIGN.md section 3).

Field names follow the published APIs as of December 2026:
- NIM Operator `apps.nvidia.com/v1alpha1` NIMCache and NIMService;
- vLLM's OpenAI server flags (`--tensor-parallel-size`, `--enable-lora`, `--max-loras`);
- Gateway API Inference Extension `InferencePool` (`inference.networking.k8s.io/v1`) with the llm-d Router's endpoint
  picker, and llm-d's `InferenceObjective` (`llm-d.ai/v1alpha2`) for per-tenant priority;
- Gateway API `HTTPRoute`.
No secret value is rendered: secrets are referenced by name.
"""
import re


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", text.lower()).strip("-")[:50] or "model"


def nim_objects(name: str, ns: str, image: str, gpu: str, tp: int, replicas: int, precision: str, pool: str | None) -> list[dict]:
    repo, tag = image.rsplit(":", 1)
    cache = f"""apiVersion: apps.nvidia.com/v1alpha1
kind: NIMCache
metadata:
  name: {name}-cache
  namespace: {ns}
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
    expose = """  expose:
    service:
      type: ClusterIP
      port: 8000
"""
    labels = f"""  labels:
    llm-d.ai/inference-pool: {pool}
""" if pool else ""
    service = f"""apiVersion: apps.nvidia.com/v1alpha1
kind: NIMService
metadata:
  name: {name}
  namespace: {ns}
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
{labels}  resources:
    limits:
      nvidia.com/gpu: {tp}
{expose}"""
    return [{"kind": "NIMCache", "name": f"{name}-cache", "yaml": cache}, {"kind": "NIMService", "name": name, "yaml": service}]


def vllm_deployment(name: str, ns: str, model_ref: str, gpu: str, tp: int, replicas: int, lora: bool, pool_label: str | None) -> dict:
    labels = f"""        app: {name}""" + (f"""
        llm-d.ai/inference-pool: {pool_label}""" if pool_label else "")
    args = [model_ref, "--served-model-name", name, "--tensor-parallel-size", str(tp), "--gpu-memory-utilization", "0.90",
            "--port", "8000"] + (["--enable-lora", "--max-loras", "8", "--max-lora-rank", "64"] if lora else []) + \
        (["--enable-prefix-caching"] if pool_label else [])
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
        nvidia.com/gpu.product: {gpu}
      containers:
        - name: vllm
          image: vllm/vllm-openai:v0.34.0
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
    return {"kind": "Deployment", "name": name, "yaml": y}


def service(name: str, ns: str) -> dict:
    return {"kind": "Service", "name": name, "yaml": f"""apiVersion: v1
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
"""}


def llmd_objects(name: str, ns: str, pool: str, priority: int) -> list[dict]:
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
    objective = f"""apiVersion: llm-d.ai/v1alpha2
kind: InferenceObjective
metadata:
  name: {name}
  namespace: {ns}
spec:
  priority: {priority}
  poolRef:
    name: {pool}
"""
    route = f"""apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata:
  name: {pool}
  namespace: {ns}
spec:
  parentRefs:
    - name: inference-gateway
  rules:
    - matches:
        - path: {{type: PathPrefix, value: /v1}}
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
    return [{"kind": "InferencePool", "name": pool, "yaml": pool_y},
            {"kind": "InferenceObjective", "name": name, "yaml": objective},
            {"kind": "HTTPRoute", "name": pool, "yaml": route},
            {"kind": "HelmRelease", "name": f"{pool}-router", "yaml": helm}]


def render(*, tier: str, name: str, namespace: str, source: dict, plan: dict) -> list[dict]:
    n, ns = _slug(name), namespace
    if tier == "serverless":
        return [{"kind": "GatewayRoute", "name": n, "yaml": f"""# Nothing to deploy: the platform's shared pool serves {source['name']}.
# Call it through the gateway with your API key:
POST /v1/inference/chat/completions
{{"model": "{source.get('serverless_name') or source['name']}", "messages": [...]}}
"""}]
    gpu, tp, replicas = plan["gpu_type"], plan["tensor_parallel"], plan["replicas"]
    nim = source["kind"] == "nim" and source.get("image")
    pool = f"{ns}-pool" if tier in ("shared", "bare_metal") and source["task"] in ("chat", "reasoning", "vision") else None
    if nim:
        objs = nim_objects(n, ns, source["image"], gpu, tp, replicas, plan["precision"] or "fp8", pool)
    else:
        objs = [vllm_deployment(n, ns, source.get("model_ref") or source["name"], gpu, tp, replicas,
                                lora=source.get("kind") == "model_version" and source.get("lora", False) or tier != "bare_metal",
                                pool_label=pool),
                service(n, ns)]
    if pool:
        objs += llmd_objects(n, ns, pool, priority=10 if tier == "shared" else 0)
    return objs
