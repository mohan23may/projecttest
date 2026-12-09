// products/deploy/chart.py: the vllm-endpoint Helm chart (deploy/charts/vllm-endpoint) reproduced, so the console
// previews the objects a vLLM deployment gets, and the pinned vLLM release of app/config.py.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { Row } from "./core";

// app/config.py: the one vLLM release, its Harbor mirror, the chart version and where Argo CD installs it from.
export const VLLM_VERSION = "v0.35.0";
export const VLLM_IMAGE_REPOSITORY = "harbor.platform.example/inference/vllm-openai";
export const VLLM_IMAGE = `${VLLM_IMAGE_REPOSITORY}:${VLLM_VERSION}`;
export const VLLM_PUBLIC_IMAGE = `docker.io/vllm/vllm-openai:${VLLM_VERSION}`;
export const VLLM_CHART_VERSION = "0.2.0";
export const VLLM_CHART_REPOSITORY = "harbor.platform.example/charts";
export const ARGOCD_NAMESPACE = "argocd";
export const ARGOCD_ENDPOINT_PROJECT = "tenant-endpoints-dev";
export const CHART_NAME = "vllm-endpoint";

const clone = <T>(v: T): T => (v === undefined ? v : JSON.parse(JSON.stringify(v)));
const isMap = (v: any) => v !== null && typeof v === "object" && !Array.isArray(v);

const analysisStep = { analysis: { templates: [{ templateName: "ttft-and-errors" }],
  args: [{ name: "canary-hash", valueFrom: { podTemplateHashValue: "Latest" } }] } };
// deploy/charts/vllm-endpoint/values.yaml
export const DEFAULTS: Row = {
  tenant: "", nameOverride: "",
  model: { servedName: "", uri: "" },
  image: { repository: VLLM_IMAGE_REPOSITORY, tag: VLLM_VERSION, pullPolicy: "IfNotPresent" },
  gpu: { product: "NVIDIA-H100-80GB-HBM3", count: 1 },
  resources: { limits: { memory: "64Gi" }, requests: { cpu: "8", memory: "48Gi" } },
  shmSize: "16Gi",
  engine: { port: 8000, tensorParallelSize: 1, pipelineParallelSize: 1, maxModelLen: 8192, gpuMemoryUtilization: 0.9, maxNumSeqs: 256,
    dtype: "auto", quantization: "", kvCacheDtype: "auto", prefixCaching: true, chunkedPrefill: true, extraArgs: [] },
  lora: { enabled: false, maxLoras: 4, maxLoraRank: 16, maxCpuLoras: 32, adapters: [], runtimeUpdates: false },
  streamer: { enabled: false, concurrency: 16, s3Endpoint: "https://s3.storage.platform.example", credentialsSecret: "model-store-s3" },
  storage: { pvc: "" },
  multiNode: { enabled: false, size: 2 },
  replicas: 1,
  autoscaling: { enabled: true, minReplicas: 1, maxReplicas: 4, scaleToZero: false, pollingInterval: 15, cooldownPeriod: 300,
    prometheusAddress: "http://kube-prometheus-stack-prometheus.monitoring.svc:9090", waitingRequestsPerReplica: 8, ttftP95Seconds: 1.5 },
  gateway: { enabled: true, parentRef: { name: "platform-gateway", namespace: "platform-system", sectionName: "https-inference" },
    hostname: "", backend: "service", inferencePoolName: "", requestTimeout: "600s" },
  monitoring: { podMonitor: true, interval: "15s" },
  rollout: { enabled: false, steps: [{ setWeight: 10 }, { pause: { duration: "10m" } }, analysisStep, { setWeight: 50 },
    { pause: { duration: "10m" } }, analysisStep], analysis: { maxTtftP95Seconds: 2, maxErrorRate: 0.01 } },
  nodeSelector: {},
  tolerations: [{ key: "nvidia.com/gpu", operator: "Exists", effect: "NoSchedule" }],
  podLabels: {}, podAnnotations: {},
};

export class ChartError extends Error {}

export function merge(base: Row, over: Row): Row {
  const out = clone(base);
  for (const [k, v] of Object.entries(over || {})) out[k] = isMap(v) && isMap(out[k]) ? merge(out[k], v) : clone(v);
  return out;
}

export function diff(full: Row, base: Row = DEFAULTS): Row {
  const out: Row = {};
  for (const [k, v] of Object.entries(full)) {
    if (isMap(v) && isMap(base[k])) { const d = diff(v, base[k]); if (Object.keys(d).length) out[k] = d; }
    else if (!(k in base) || JSON.stringify(base[k]) !== JSON.stringify(v)) out[k] = clone(v);
  }
  return out;
}

// A value as Go's text/template prints it (Helm reads numbers as float64: 3.0 prints 3, 1000000 prints 1e+06).
export function go(v: any): string {
  if (typeof v === "boolean") return v ? "true" : "false";
  if (typeof v === "number") {
    if (v === 0) return "0";
    const [m, e] = v.toExponential().split("e");
    const exp = Number(e), digits = m.replace("-", "").replace(".", ""), neg = v < 0 ? "-" : "";
    if (exp < -4 || exp >= 6) return `${neg}${digits[0]}${digits.length > 1 ? "." + digits.slice(1) : ""}e${exp < 0 ? "-" : "+"}${String(Math.abs(exp)).padStart(2, "0")}`;
    if (exp >= 0) return neg + digits.slice(0, exp + 1).padEnd(exp + 1, "0") + (digits.length > exp + 1 ? "." + digits.slice(exp + 1) : "");
    return `${neg}0.${"0".repeat(-exp - 1)}${digits}`;
  }
  return v === null || v === undefined ? "" : String(v);
}
const goStr = (s: string) => `"${s.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"`;

class Ctx {
  fullname: string; served: string; chart: string;
  constructor(public release: string, public ns: string, public v: Row) {
    if (!v.tenant) throw new ChartError("tenant is required (organisation id, F.7)");
    if (!v.model.servedName) throw new ChartError("model.servedName is required");
    this.fullname = String(v.nameOverride || release).slice(0, 50).replace(/-+$/, "");
    this.served = v.model.servedName;
    this.chart = `${CHART_NAME}-${VLLM_CHART_VERSION}`;
  }
  selectorLabels(): Row { return { "app.kubernetes.io/name": "vllm", "app.kubernetes.io/instance": this.fullname }; }
  labels(): Row {
    return { ...this.selectorLabels(), "app.kubernetes.io/managed-by": "Helm", "helm.sh/chart": this.chart,
      "platform.example/tenant": String(this.v.tenant), "platform.example/model": this.served };
  }
  args(): string[] {
    const v = this.v, e = v.engine;
    if (!v.model.uri) throw new ChartError("model.uri is required");
    const a = [String(v.model.uri), `--served-model-name=${this.served}`, "--host=0.0.0.0", `--port=${go(e.port)}`,
      `--tensor-parallel-size=${go(e.tensorParallelSize)}`, `--pipeline-parallel-size=${go(e.pipelineParallelSize)}`,
      `--max-model-len=${go(e.maxModelLen)}`, `--gpu-memory-utilization=${go(e.gpuMemoryUtilization)}`, `--max-num-seqs=${go(e.maxNumSeqs)}`,
      `--dtype=${go(e.dtype)}`, `--kv-cache-dtype=${go(e.kvCacheDtype)}`];
    if (e.quantization) a.push(`--quantization=${go(e.quantization)}`);
    a.push(e.prefixCaching ? "--enable-prefix-caching" : "--no-enable-prefix-caching");
    a.push(e.chunkedPrefill ? "--enable-chunked-prefill" : "--no-enable-chunked-prefill");
    const l = v.lora;
    if (l.enabled) {
      a.push("--enable-lora", `--max-loras=${go(l.maxLoras)}`, `--max-lora-rank=${go(l.maxLoraRank)}`, `--max-cpu-loras=${go(l.maxCpuLoras)}`);
      for (const ad of l.adapters || []) a.push(`--lora-modules=${go(ad.name)}=${go(ad.uri)}`);
    }
    if (v.streamer.enabled) a.push("--load-format=runai_streamer", `--model-loader-extra-config={"concurrency":${go(v.streamer.concurrency)}}`);
    if ((e.extraArgs || []).includes("--enable-log-requests")) throw new ChartError("engine.extraArgs must not turn on --enable-log-requests: prompts are never logged");
    for (const x of e.extraArgs || []) a.push(go(x));
    return a;
  }
  env(): Row[] {
    const v = this.v;
    const out: Row[] = [{ name: "VLLM_NO_USAGE_STATS", value: "1" }, { name: "HF_HUB_OFFLINE", value: "1" }];
    if (v.lora.enabled && v.lora.runtimeUpdates) out.push({ name: "VLLM_ALLOW_RUNTIME_LORA_UPDATING", value: "True" });
    if (v.streamer.enabled) out.push({ name: "AWS_ENDPOINT_URL", value: String(v.streamer.s3Endpoint) },
      { name: "RUNAI_STREAMER_S3_USE_VIRTUAL_ADDRESSING", value: "0" }, { name: "AWS_EC2_METADATA_DISABLED", value: "true" });
    return out;
  }
  common(): Row {
    const c: Row = { env: this.env() };
    if (this.v.streamer.enabled) c.envFrom = [{ secretRef: { name: this.v.streamer.credentialsSecret } }];
    return c;
  }
  resources(): Row {
    const n = go(this.v.gpu.count);
    return { limits: { ...clone(this.v.resources.limits || {}), "nvidia.com/gpu": n }, requests: { ...clone(this.v.resources.requests || {}), "nvidia.com/gpu": n } };
  }
  security(): Row { return { allowPrivilegeEscalation: false, capabilities: { drop: ["ALL"] } }; }
  mounts(): Row[] {
    const m: Row[] = [{ name: "dshm", mountPath: "/dev/shm" }];
    if (this.v.storage.pvc) m.push({ name: "models", mountPath: "/models", readOnly: true });
    return m;
  }
  volumes(): Row[] {
    const vols: Row[] = [{ name: "dshm", emptyDir: { medium: "Memory", sizeLimit: this.v.shmSize } }];
    if (this.v.storage.pvc) vols.push({ name: "models", persistentVolumeClaim: { claimName: this.v.storage.pvc, readOnly: true } });
    return vols;
  }
  scheduling(): Row {
    const out: Row = { nodeSelector: { "nvidia.com/gpu.product": this.v.gpu.product, ...clone(this.v.nodeSelector || {}) } };
    if ((this.v.tolerations || []).length) out.tolerations = clone(this.v.tolerations);
    return out;
  }
  probes(): Row {
    return { startupProbe: { httpGet: { path: "/health", port: "http" }, periodSeconds: 10, failureThreshold: 180 },
      readinessProbe: { httpGet: { path: "/health", port: "http" }, periodSeconds: 5 },
      livenessProbe: { httpGet: { path: "/health", port: "http" }, periodSeconds: 15, failureThreshold: 4 } };
  }
  image(): string { return `${this.v.image.repository}:${this.v.image.tag}`; }
  podTemplate(): Row {
    const v = this.v;
    const meta: Row = { labels: { ...this.labels(), ...clone(v.podLabels || {}) } };
    if (Object.keys(v.podAnnotations || {}).length) meta.annotations = clone(v.podAnnotations);
    const container = { name: "vllm", image: this.image(), imagePullPolicy: v.image.pullPolicy, command: ["vllm", "serve"], args: this.args(),
      ...this.common(), ports: [{ name: "http", containerPort: v.engine.port }], ...this.probes(), resources: this.resources(),
      securityContext: this.security(), volumeMounts: this.mounts() };
    return { metadata: meta, spec: { ...this.scheduling(), terminationGracePeriodSeconds: 120, containers: [container], volumes: this.volumes() } };
  }
  scaleTarget(): Row {
    const [apiVersion, kind] = this.v.multiNode.enabled ? ["leaderworkerset.x-k8s.io/v1", "LeaderWorkerSet"]
      : this.v.rollout.enabled ? ["argoproj.io/v1alpha1", "Rollout"] : ["apps/v1", "Deployment"];
    return { apiVersion, kind, name: this.fullname };
  }
  selector(): string { return `namespace=${goStr(this.ns)},model_name=${goStr(this.served)}`; }
}

function workload(c: Ctx): Row {
  const v = c.v;
  if (v.multiNode.enabled && v.rollout.enabled)
    throw new ChartError("rollout.enabled works with single-node endpoints only; multi-node endpoints use LeaderWorkerSet rolling updates");
  const spec: Row = {};
  if (!v.autoscaling.enabled) spec.replicas = v.replicas;
  if (!v.multiNode.enabled) {
    const rollout = v.rollout.enabled;
    spec.revisionHistoryLimit = 5; spec.selector = { matchLabels: c.selectorLabels() };
    spec.strategy = rollout ? { canary: { stableService: `${c.fullname}-stable`, canaryService: `${c.fullname}-canary`,
      trafficRouting: { plugins: { "argoproj-labs/gatewayAPI": { httpRoute: c.fullname, namespace: c.ns } } }, steps: clone(v.rollout.steps) } }
      : { type: "RollingUpdate", rollingUpdate: { maxSurge: 1, maxUnavailable: 0 } };
    spec.template = c.podTemplate();
    return { apiVersion: rollout ? "argoproj.io/v1alpha1" : "apps/v1", kind: rollout ? "Rollout" : "Deployment",
      metadata: { name: c.fullname, labels: c.labels() }, spec };
  }
  const e = v.engine;
  if (e.tensorParallelSize * e.pipelineParallelSize !== v.gpu.count * v.multiNode.size)
    throw new ChartError("multi-node: engine.tensorParallelSize x engine.pipelineParallelSize must equal gpu.count x multiNode.size");
  const launch = ["--nnodes=$(LWS_GROUP_SIZE)", "--node-rank=$(LWS_WORKER_INDEX)", "--master-addr=$(LWS_LEADER_ADDRESS)"];
  const common = { image: c.image(), imagePullPolicy: v.image.pullPolicy, command: ["vllm", "serve"] };
  const leader = { name: "vllm-leader", ...common, args: [...c.args(), ...launch], ...c.common(), ports: [{ name: "http", containerPort: e.port }],
    ...c.probes(), resources: c.resources(), securityContext: c.security(), volumeMounts: c.mounts() };
  const worker = { name: "vllm-worker", ...common, args: [...c.args(), ...launch, "--headless"], ...c.common(), resources: c.resources(),
    securityContext: c.security(), volumeMounts: c.mounts() };
  const podSpec = (ctr: Row) => ({ ...c.scheduling(), terminationGracePeriodSeconds: 120, containers: [ctr], volumes: c.volumes() });
  Object.assign(spec, {
    startupPolicy: "LeaderCreated",
    rolloutStrategy: { type: "RollingUpdate", rollingUpdateConfiguration: { maxUnavailable: 0, maxSurge: 1 } },
    leaderWorkerTemplate: { size: v.multiNode.size, restartPolicy: "RecreateGroupOnPodRestart",
      leaderTemplate: { metadata: { labels: { ...c.labels(), ...clone(v.podLabels || {}), role: "leader" } }, spec: podSpec(leader) },
      workerTemplate: { metadata: { labels: { ...c.labels(), role: "worker" } }, spec: podSpec(worker) } },
  });
  return { apiVersion: "leaderworkerset.x-k8s.io/v1", kind: "LeaderWorkerSet", metadata: { name: c.fullname, labels: c.labels() }, spec };
}

function services(c: Ctx): Row[] {
  const names = c.v.rollout.enabled ? [`${c.fullname}-stable`, `${c.fullname}-canary`] : [c.fullname];
  const sel = { ...c.selectorLabels(), ...(c.v.multiNode.enabled ? { role: "leader" } : {}) };
  return names.map((n) => ({ apiVersion: "v1", kind: "Service", metadata: { name: n, labels: c.labels() },
    spec: { type: "ClusterIP", selector: { ...sel }, ports: [{ name: "http", port: 80, targetPort: "http" }] } }));
}

function scaledObject(c: Ctx): Row | null {
  const a = c.v.autoscaling;
  if (!a.enabled) return null;
  const sel = c.selector(), prom = a.prometheusAddress;
  const triggers: Row[] = [
    { type: "prometheus", name: "waiting-requests", metricType: "AverageValue", metadata: { serverAddress: prom,
      query: `sum(vllm:num_requests_waiting{${sel}}) or vector(0)`, threshold: go(a.waitingRequestsPerReplica), activationThreshold: "0" } },
    { type: "prometheus", name: "ttft-p95", metricType: "Value", metadata: { serverAddress: prom,
      query: `histogram_quantile(0.95, sum by (le) (rate(vllm:time_to_first_token_seconds_bucket{${sel}}[2m]))) or vector(0)`,
      threshold: go(a.ttftP95Seconds), activationThreshold: go(a.ttftP95Seconds) } },
  ];
  if (a.scaleToZero) {
    const cl = `envoy_cluster_name=~"httproute/${c.ns}/${c.fullname}/.*"`;
    triggers.push({ type: "prometheus", name: "gateway-requests", metricType: "AverageValue", metadata: { serverAddress: prom,
      query: `sum(rate(envoy_cluster_upstream_rq_total{${cl}}[2m])) + sum(rate(envoy_cluster_upstream_cx_none_healthy{${cl}}[2m])) or vector(0)`,
      threshold: "5", activationThreshold: "0" } });
  }
  return { apiVersion: "keda.sh/v1alpha1", kind: "ScaledObject", metadata: { name: c.fullname, labels: c.labels() },
    spec: { scaleTargetRef: c.scaleTarget(), minReplicaCount: a.scaleToZero ? 0 : a.minReplicas, maxReplicaCount: a.maxReplicas,
      pollingInterval: a.pollingInterval, cooldownPeriod: a.cooldownPeriod,
      advanced: { horizontalPodAutoscalerConfig: { behavior: {
        scaleUp: { stabilizationWindowSeconds: 0, policies: [{ type: "Pods", value: 2, periodSeconds: 60 }] },
        scaleDown: { stabilizationWindowSeconds: 600, policies: [{ type: "Pods", value: 1, periodSeconds: 300 }] } } } },
      triggers } };
}

function httpRoute(c: Ctx): Row | null {
  const g = c.v.gateway;
  if (!g.enabled) return null;
  const parent: Row = { group: "gateway.networking.k8s.io", kind: "Gateway", name: g.parentRef.name, namespace: g.parentRef.namespace };
  if (g.parentRef.sectionName) parent.sectionName = g.parentRef.sectionName;
  let backends: Row[];
  if (g.backend === "inferencePool") {
    if (!g.inferencePoolName) throw new ChartError("gateway.inferencePoolName is required for backend inferencePool");
    backends = [{ group: "inference.networking.k8s.io", kind: "InferencePool", name: g.inferencePoolName }];
  } else if (c.v.rollout.enabled) backends = [{ name: `${c.fullname}-stable`, port: 80, weight: 100 }, { name: `${c.fullname}-canary`, port: 80, weight: 0 }];
  else if (g.backend === "service") backends = [{ name: c.fullname, port: 80 }];
  else throw new ChartError("gateway.backend must be service or inferencePool");
  return { apiVersion: "gateway.networking.k8s.io/v1", kind: "HTTPRoute", metadata: { name: c.fullname, labels: c.labels() },
    spec: { parentRefs: [parent], hostnames: [g.hostname || `${c.fullname}.inference.platform.example`],
      rules: [{ matches: [{ path: { type: "PathPrefix", value: "/v1" } }], timeouts: { request: g.requestTimeout }, backendRefs: backends }] } };
}

function podMonitor(c: Ctx): Row | null {
  const m = c.v.monitoring;
  if (!m.podMonitor) return null;
  return { apiVersion: "monitoring.coreos.com/v1", kind: "PodMonitor", metadata: { name: c.fullname, labels: c.labels() },
    spec: { selector: { matchLabels: c.selectorLabels() }, podMetricsEndpoints: [{ port: "http", path: "/metrics", interval: m.interval }],
      podTargetLabels: ["platform.example/tenant", "rollouts-pod-template-hash"] } };
}

function analysisTemplate(c: Ctx): Row | null {
  const r = c.v.rollout;
  if (!r.enabled) return null;
  const sel = c.selector(), prom = c.v.autoscaling.prometheusAddress;
  const be = `envoy_cluster_name=~"httproute/${c.ns}/${c.fullname}/rule/0/backend/1"`;
  return { apiVersion: "argoproj.io/v1alpha1", kind: "AnalysisTemplate", metadata: { name: "ttft-and-errors", labels: c.labels() },
    spec: { args: [{ name: "canary-hash" }], metrics: [
      { name: "ttft-p95", interval: "1m", count: 5, failureLimit: 1, successCondition: `result[0] <= ${go(r.analysis.maxTtftP95Seconds)}`,
        provider: { prometheus: { address: prom,
          query: `histogram_quantile(0.95, sum by (le) (rate(vllm:time_to_first_token_seconds_bucket{${sel},rollouts_pod_template_hash="{{args.canary-hash}}"}[2m])))` } } },
      { name: "error-rate", interval: "1m", count: 5, failureLimit: 1, successCondition: `result[0] <= ${go(r.analysis.maxErrorRate)}`,
        provider: { prometheus: { address: prom,
          query: `sum(rate(envoy_cluster_upstream_rq_xx{envoy_response_code_class="5",${be}}[2m])) / clamp_min(sum(rate(envoy_cluster_upstream_rq_total{${be}}[2m])), 1)` } } },
    ] } };
}

// The objects `helm template <release> deploy/charts/vllm-endpoint -n <namespace> -f <overrides>` renders.
export function render(release: string, namespace: string, overrides: Row): Row[] {
  const c = new Ctx(release, namespace, merge(DEFAULTS, overrides));
  return [workload(c), ...services(c), scaledObject(c), httpRoute(c), podMonitor(c), analysisTemplate(c)].filter((o): o is Row => o !== null);
}
