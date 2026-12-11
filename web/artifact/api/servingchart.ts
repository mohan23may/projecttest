// products/deploy/chart.py: the vllm-endpoint Helm chart (deploy/charts/vllm-endpoint) reproduced, so the console
// previews the objects a vLLM deployment gets, and the pinned vLLM release of app/config.py.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { Row } from "./core";
// The pinned engine facts the chart's choice lists come from (api/app/products/optimiser/facts; _helpers.tpl carries the
// same lists and api/tests compare them).
import VLLM_FACTS from "../../../api/app/products/optimiser/facts/vllm.json";
import SGLANG_FACTS from "../../../api/app/products/optimiser/facts/sglang.json";
import PARSER_FACTS from "../../../api/app/products/optimiser/facts/vllm_parsers.json";

// app/config.py: the one vLLM release, its Harbor mirror, the chart version and where Argo CD installs it from.
export const VLLM_VERSION = "v0.35.0";
export const VLLM_IMAGE_REPOSITORY = "harbor.platform.example/inference/vllm-openai";
export const VLLM_IMAGE = `${VLLM_IMAGE_REPOSITORY}:${VLLM_VERSION}`;
export const VLLM_PUBLIC_IMAGE = `docker.io/vllm/vllm-openai:${VLLM_VERSION}`;
export const VLLM_CHART_VERSION = "0.3.0";
export const SGLANG_VERSION = "v1.0.0";
export const SGLANG_IMAGE_REPOSITORY = "harbor.platform.example/inference/sglang";
export const VLLM_CHART_REPOSITORY = "harbor.platform.example/charts";
export const ARGOCD_NAMESPACE = "argocd";
export const ARGOCD_ENDPOINT_PROJECT = "tenant-endpoints-dev";
export const CHART_NAME = "vllm-endpoint";

export const vllmQuantizationMethods = (): string[] => [...(VLLM_FACTS as any).quantization_methods];
export const vllmLoraRanks = (): number[] => [...(VLLM_FACTS as any).args.max_lora_rank.choices];
export const vllmToolParsers = (): string[] => [...(PARSER_FACTS as any).tool_call_parsers.names];
export const vllmReasoningParsers = (): string[] => [...(PARSER_FACTS as any).reasoning_parsers.names];
export const vllmSchedulingPolicies = (): string[] => [...(VLLM_FACTS as any).args.scheduling_policy.choices];
export const sglangQuantizationMethods = (): string[] => [...(SGLANG_FACTS as any).args.quantization.choices];
export const sglangKvCacheDtypes = (): string[] => [...(SGLANG_FACTS as any).args.kv_cache_dtype.choices];
// The customer API the HTTPRoute forwards (gateway.paths may list only these). vLLM's admin routes, notably
// /v1/load_lora_adapter and /v1/unload_lora_adapter (vllm/entrypoints/serve/lora/api_router.py:63,81-82), are never forwarded.
export const CUSTOMER_PATHS = ["/v1/chat/completions", "/v1/completions", "/v1/embeddings", "/v1/rerank", "/v1/models", "/v1/responses"];
// An extra argument as argparse matches it: the option name before any `=`, underscores as dashes.
const flag = (x: any): string => go(x).split("=")[0].replace(/_/g, "-");
const isWhole = (x: any): boolean => typeof x === "number" && Number.isInteger(x);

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
  engine: { runtime: "vllm", port: 8000, tensorParallelSize: 1, pipelineParallelSize: 1, maxModelLen: 8192, gpuMemoryUtilization: 0.9, maxNumSeqs: 256, maxNumBatchedTokens: null, schedulingPolicy: "",
    dtype: "auto", quantization: "", kvCacheDtype: "auto", prefixCaching: true, chunkedPrefill: true, extraArgs: [],
    speculative: { method: "", numSpeculativeTokens: 3, draftModel: "", promptLookupMin: 2, promptLookupMax: 5 },
    expertParallel: { enabled: false, dataParallelSize: 1 } },
  sglang: { image: { repository: SGLANG_IMAGE_REPOSITORY, tag: SGLANG_VERSION }, memFractionStatic: null, maxRunningRequests: null, contextLength: null },
  reasoning: { parser: "" },
  tools: { autoToolChoice: false, parser: "" },
  multimodal: { limitMmPerPrompt: {} },
  tracing: { enabled: false, otlpEndpoint: "http://$(HOST_IP):4317", detailedTraces: [] },
  disaggregation: { enabled: false, role: "prefill", kvConnector: "NixlConnector", sideChannelPort: 5600, lwsVersion: "v1.1.0",
    rdma: { enabled: false, resourceName: "rdma/rdma_shared_device_a" } },
  lora: { enabled: false, maxLoras: 4, maxLoraRank: 16, maxCpuLoras: 32, adapters: [], runtimeUpdates: false },
  streamer: { enabled: false, concurrency: 16, s3Endpoint: "https://s3.storage.platform.example", credentialsSecret: "model-store-s3" },
  storage: { pvc: "" },
  multiNode: { enabled: false, size: 2 },
  replicas: 1,
  autoscaling: { enabled: true, minReplicas: 1, maxReplicas: 4, scaleToZero: false, pollingInterval: 15, cooldownPeriod: 300,
    prometheusAddress: "http://kube-prometheus-stack-prometheus.monitoring.svc:9090", waitingRequestsPerReplica: 8, ttftP95Seconds: 1.5 },
  gateway: { enabled: true, parentRef: { name: "platform-gateway", namespace: "platform-system", sectionName: "https-inference" },
    hostname: "", backend: "service", inferencePoolName: "", requestTimeout: "600s",
    paths: [...CUSTOMER_PATHS] },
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
// Sprig's toJson (Go encoding/json): keys sorted, no spaces, <, > and & escaped.
export function goJson(v: any): string {
  const sort = (x: any): any => isMap(x) ? Object.fromEntries(Object.keys(x).sort().map((k) => [k, sort(x[k])])) : Array.isArray(x) ? x.map(sort) : x;
  return JSON.stringify(sort(v)).replace(/</g, "\\u003c").replace(/>/g, "\\u003e").replace(/&/g, "\\u0026");
}
function semverAtLeast(version: string, min: number[]): boolean {
  const parts = String(version).replace(/^v/, "").split("-")[0].split(".");
  const nums = [...parts, "0", "0"].slice(0, 3).map((x) => { if (!/^\d+$/.test(x)) throw new ChartError(`disaggregation.lwsVersion '${version}' is not a version`); return Number(x); });
  for (let i = 0; i < 3; i++) if (nums[i] !== min[i]) return nums[i] > min[i];
  return true;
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
  hostname(): string { return this.v.gateway.hostname || `${this.fullname}.inference.platform.example`; }
  runtime(): string {
    const r = this.v.engine.runtime || "vllm";
    if (r !== "vllm" && r !== "sglang") throw new ChartError("engine.runtime must be vllm or sglang");
    return r;
  }
  queueMetric(): string { return this.runtime() === "sglang" ? "sglang:num_queue_reqs" : "vllm:num_requests_waiting"; }
  ttftMetric(): string { return `${this.runtime()}:time_to_first_token_seconds_bucket`; }
  validate(): void {
    const v = this.v, e = v.engine, d = v.disaggregation;
    if (this.runtime() === "sglang" && (v.lora.enabled || v.streamer.enabled || v.multiNode.enabled || e.speculative.method
      || e.expertParallel.enabled || d.enabled || v.tracing.enabled || v.reasoning.parser || v.tools.autoToolChoice || v.tools.parser
      || Object.keys(v.multimodal.limitMmPerPrompt || {}).length || e.schedulingPolicy))
      throw new ChartError("engine.runtime sglang maps only the core engine settings: LoRA, the model streamer, multi-node, " +
        "speculative decoding, expert parallel, P/D disaggregation, tracing, the reasoning and tool " +
        "parsers, multimodal limits and the scheduling policy need engine.runtime vllm");
    const sp = e.speculative;
    if (sp.method) {
      if (!["ngram", "eagle3", "mtp"].includes(sp.method)) throw new ChartError("engine.speculative.method must be ngram, eagle3 or mtp");
      if (sp.method === "eagle3" && !sp.draftModel) throw new ChartError("engine.speculative.draftModel is required for eagle3");
    }
    for (const t of v.tracing.detailedTraces || []) if (!["model", "worker", "all"].includes(t)) throw new ChartError("tracing.detailedTraces takes model, worker or all");
    if (d.enabled) {
      if (!["prefill", "decode"].includes(d.role)) throw new ChartError("disaggregation.role must be prefill or decode");
      if (d.kvConnector !== "NixlConnector") throw new ChartError("disaggregation.kvConnector: only NixlConnector is supported");
      if (!d.rdma.enabled) throw new ChartError("disaggregation needs RDMA between prefill and decode nodes: set disaggregation.rdma.enabled on " +
        "clusters with the network operator's RDMA device plugin");
      if (!semverAtLeast(d.lwsVersion, [0, 11, 1])) throw new ChartError("disaggregation needs LeaderWorkerSet 0.11.1 or later on the cluster (disaggregation.lwsVersion)");
      if (v.rollout.enabled) throw new ChartError("rollout.enabled does not apply to a P/D disaggregated endpoint");
    }
  }
  args(): string[] { return this.runtime() === "sglang" ? this.sglangArgs() : this.vllmArgs(); }
  // SGLang v1.0.0. --context-length, --mem-fraction-static and --max-running-requests are passed only when the
  // SGLang-specific value is set (sglang.contextLength, sglang.memFractionStatic, sglang.maxRunningRequests).
  sglangArgs(): string[] {
    const v = this.v, e = v.engine, sg = v.sglang;
    if (!v.model.uri) throw new ChartError("model.uri is required");
    const a = [`--model-path=${v.model.uri}`, `--served-model-name=${this.served}`, "--host=0.0.0.0", `--port=${go(e.port)}`,
      `--tp-size=${go(e.tensorParallelSize)}`, `--pp-size=${go(e.pipelineParallelSize)}`];
    if (sg.contextLength) a.push(`--context-length=${go(sg.contextLength)}`);
    if (sg.memFractionStatic) a.push(`--mem-fraction-static=${go(sg.memFractionStatic)}`);
    if (sg.maxRunningRequests) a.push(`--max-running-requests=${go(sg.maxRunningRequests)}`);
    const kv = e.kvCacheDtype === "fp8" ? "fp8_e4m3" : go(e.kvCacheDtype);
    if (!sglangKvCacheDtypes().includes(kv)) throw new ChartError("engine.kvCacheDtype is not an SGLang v1.0.0 --kv-cache-dtype choice");
    a.push(`--dtype=${go(e.dtype)}`, `--kv-cache-dtype=${kv}`);
    if (e.quantization) {
      if (!sglangQuantizationMethods().includes(go(e.quantization))) throw new ChartError("engine.quantization is not an SGLang v1.0.0 --quantization choice");
      a.push(`--quantization=${go(e.quantization)}`);
    }
    if (!e.prefixCaching) a.push("--disable-radix-cache");
    if (!e.chunkedPrefill) a.push("--chunked-prefill-size=-1");
    a.push("--enable-metrics");
    const extra = e.extraArgs || [];
    if (extra.some((x: any) => flag(x).startsWith("--log-req") || flag(x).startsWith("--enable-log-req")))
      throw new ChartError("engine.extraArgs must not turn on request logging: prompts are never logged");
    return [...a, ...extra.map(go)];
  }
  vllmArgs(): string[] {
    const v = this.v, e = v.engine;
    if (!v.model.uri) throw new ChartError("model.uri is required");
    const a = [String(v.model.uri), `--served-model-name=${this.served}`, "--host=0.0.0.0", `--port=${go(e.port)}`,
      `--tensor-parallel-size=${go(e.tensorParallelSize)}`, `--pipeline-parallel-size=${go(e.pipelineParallelSize)}`,
      `--max-model-len=${go(e.maxModelLen)}`, `--gpu-memory-utilization=${go(e.gpuMemoryUtilization)}`, `--max-num-seqs=${go(e.maxNumSeqs)}`];
    if (e.maxNumBatchedTokens) a.push(`--max-num-batched-tokens=${go(e.maxNumBatchedTokens)}`);
    a.push(`--dtype=${go(e.dtype)}`, `--kv-cache-dtype=${go(e.kvCacheDtype)}`);
    if (e.quantization) {
      if (!vllmQuantizationMethods().includes(go(e.quantization)))
        throw new ChartError("engine.quantization is not a vLLM v0.35.0 --quantization method (a compressed-tensors " +
          "checkpoint needs none: vLLM reads it from the checkpoint)");
      a.push(`--quantization=${go(e.quantization)}`);
    }
    a.push(e.prefixCaching ? "--enable-prefix-caching" : "--no-enable-prefix-caching");
    // Only ever turned on explicitly (vLLM v0.35.0 arg_utils.py:3120-3129).
    if (e.chunkedPrefill) a.push("--enable-chunked-prefill");
    const l = v.lora;
    if (l.enabled) {
      if (!isWhole(l.maxLoraRank) || !vllmLoraRanks().includes(l.maxLoraRank))
        throw new ChartError("lora.maxLoraRank must be one of vLLM's --max-lora-rank choices: 1, 8, 16, 32, 64, 128, 256, 320, 512");
      a.push("--enable-lora", `--max-loras=${go(l.maxLoras)}`, `--max-lora-rank=${go(l.maxLoraRank)}`, `--max-cpu-loras=${go(l.maxCpuLoras)}`);
      for (const ad of l.adapters || []) a.push(`--lora-modules=${go(ad.name)}=${go(ad.uri)}`);
    }
    if (v.streamer.enabled) a.push("--load-format=runai_streamer", `--model-loader-extra-config={"concurrency":${go(v.streamer.concurrency)}}`);
    const sp = e.speculative;
    if (sp.method) {
      const sc: Row = { method: sp.method, num_speculative_tokens: sp.numSpeculativeTokens };
      if (sp.method === "eagle3" || (sp.method === "mtp" && sp.draftModel)) sc.model = sp.draftModel;
      if (sp.method === "ngram") Object.assign(sc, { prompt_lookup_min: sp.promptLookupMin, prompt_lookup_max: sp.promptLookupMax });
      a.push("--speculative-config=" + goJson(sc));
    }
    if (e.expertParallel.enabled) a.push("--enable-expert-parallel", `--data-parallel-size=${go(e.expertParallel.dataParallelSize)}`);
    const d = v.disaggregation;
    if (d.enabled) a.push("--kv-transfer-config=" + goJson({ kv_connector: d.kvConnector, kv_role: d.role === "prefill" ? "kv_producer" : "kv_consumer" }));
    const t = v.tracing;
    if (t.enabled) {
      if (!t.otlpEndpoint) throw new ChartError("tracing.otlpEndpoint is required");
      a.push(`--otlp-traces-endpoint=${go(t.otlpEndpoint)}`);
      if ((t.detailedTraces || []).length) a.push("--collect-detailed-traces", ...t.detailedTraces.map(go));
    }
    if (e.schedulingPolicy) {
      if (!vllmSchedulingPolicies().includes(go(e.schedulingPolicy))) throw new ChartError("engine.schedulingPolicy must be fcfs or priority (vllm/config/scheduler.py:20)");
      a.push(`--scheduling-policy=${go(e.schedulingPolicy)}`);
    }
    if (v.reasoning.parser) {
      if (!vllmReasoningParsers().includes(go(v.reasoning.parser))) throw new ChartError("reasoning.parser is not a vLLM v0.35.0 --reasoning-parser");
      a.push(`--reasoning-parser=${go(v.reasoning.parser)}`);
    }
    const tl = v.tools;
    if (tl.autoToolChoice) {
      if (!tl.parser) throw new ChartError("tools.autoToolChoice needs tools.parser (--tool-call-parser)");
      a.push("--enable-auto-tool-choice");
    }
    if (tl.parser) {
      if (!vllmToolParsers().includes(go(tl.parser))) throw new ChartError("tools.parser is not a vLLM v0.35.0 --tool-call-parser");
      a.push(`--tool-call-parser=${go(tl.parser)}`);
    }
    const mm = v.multimodal.limitMmPerPrompt || {};
    if (Object.keys(mm).length) {
      if (Object.keys(mm).some((k) => !["image", "video", "audio"].includes(k))) throw new ChartError("multimodal.limitMmPerPrompt takes image, video and audio");
      a.push("--limit-mm-per-prompt=" + goJson(mm));
    }
    if ((e.extraArgs || []).some((x: any) => flag(x).startsWith("--enable-log-"))) throw new ChartError("engine.extraArgs must not turn on --enable-log-requests: prompts are never logged");
    for (const x of e.extraArgs || []) a.push(go(x));
    return a;
  }
  env(): Row[] {
    const v = this.v;
    const out: Row[] = [{ name: "HF_HUB_OFFLINE", value: "1" }];
    if (this.runtime() === "vllm") out.push({ name: "VLLM_NO_USAGE_STATS", value: "1" });
    if (v.lora.enabled && v.lora.runtimeUpdates) out.push({ name: "VLLM_ALLOW_RUNTIME_LORA_UPDATING", value: "True" });
    if (v.streamer.enabled) out.push({ name: "AWS_ENDPOINT_URL", value: String(v.streamer.s3Endpoint) },
      { name: "RUNAI_STREAMER_S3_USE_VIRTUAL_ADDRESSING", value: "0" }, { name: "AWS_EC2_METADATA_DISABLED", value: "true" });
    if (v.tracing.enabled) out.push({ name: "HOST_IP", valueFrom: { fieldRef: { fieldPath: "status.hostIP" } } },
      { name: "OTEL_SERVICE_NAME", value: this.fullname }, { name: "OTEL_EXPORTER_OTLP_TRACES_PROTOCOL", value: "grpc" });
    if (v.disaggregation.enabled) out.push({ name: "VLLM_NIXL_SIDE_CHANNEL_HOST", valueFrom: { fieldRef: { fieldPath: "status.podIP" } } },
      { name: "VLLM_NIXL_SIDE_CHANNEL_PORT", value: go(v.disaggregation.sideChannelPort) });
    return out;
  }
  ports(): Row[] {
    const p: Row[] = [{ name: "http", containerPort: this.v.engine.port }];
    if (this.v.disaggregation.enabled) p.push({ name: "nixl", containerPort: this.v.disaggregation.sideChannelPort });
    return p;
  }
  roleLabels(): Row { const d = this.v.disaggregation; return d.enabled ? { "llm-d.ai/role": String(d.role) } : {}; }
  common(): Row {
    const c: Row = { env: this.env() };
    if (this.v.streamer.enabled) c.envFrom = [{ secretRef: { name: this.v.streamer.credentialsSecret } }];
    return c;
  }
  resources(): Row {
    const n = go(this.v.gpu.count);
    const rdma: Row = this.v.disaggregation.enabled ? { [this.v.disaggregation.rdma.resourceName]: "1" } : {};
    return { limits: { ...clone(this.v.resources.limits || {}), "nvidia.com/gpu": n, ...rdma },
      requests: { ...clone(this.v.resources.requests || {}), "nvidia.com/gpu": n, ...rdma } };
  }
  security(): Row {
    const caps: Row = { drop: ["ALL"] };
    if (this.v.disaggregation.enabled) caps.add = ["IPC_LOCK"];
    return { allowPrivilegeEscalation: false, capabilities: caps };
  }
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
  image(): string { const img = this.runtime() === "sglang" ? this.v.sglang.image : this.v.image; return `${img.repository}:${img.tag}`; }
  command(): string[] { return [this.runtime(), "serve"]; }
  podTemplate(): Row {
    const v = this.v;
    const meta: Row = { labels: { ...this.labels(), ...clone(v.podLabels || {}), ...this.roleLabels() } };
    if (Object.keys(v.podAnnotations || {}).length) meta.annotations = clone(v.podAnnotations);
    const container = { name: this.runtime(), image: this.image(), imagePullPolicy: v.image.pullPolicy, command: this.command(), args: this.args(),
      ...this.common(), ports: this.ports(), ...this.probes(), resources: this.resources(),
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
  c.validate();
  const e = v.engine;
  const dp = e.expertParallel.enabled ? Math.trunc(Number(e.expertParallel.dataParallelSize)) : 1;
  const tpPpDp = Math.trunc(Number(e.tensorParallelSize)) * Math.trunc(Number(e.pipelineParallelSize)) * dp;
  if (v.multiNode.enabled && v.rollout.enabled)
    throw new ChartError("rollout.enabled works with single-node endpoints only; multi-node endpoints use LeaderWorkerSet rolling updates");
  const spec: Row = {};
  if (!v.autoscaling.enabled) spec.replicas = v.replicas;
  if (!v.multiNode.enabled) {
    if (e.expertParallel.enabled && tpPpDp !== Math.trunc(Number(v.gpu.count)))
      throw new ChartError("expert parallel: engine.tensorParallelSize x engine.pipelineParallelSize x engine.expertParallel.dataParallelSize must equal gpu.count");
    const rollout = v.rollout.enabled;
    spec.revisionHistoryLimit = 5; spec.selector = { matchLabels: c.selectorLabels() };
    spec.strategy = rollout ? { canary: { stableService: `${c.fullname}-stable`, canaryService: `${c.fullname}-canary`,
      trafficRouting: { plugins: { "argoproj-labs/gatewayAPI": { httpRoute: c.fullname, namespace: c.ns } } }, steps: clone(v.rollout.steps) } }
      : { type: "RollingUpdate", rollingUpdate: { maxSurge: 1, maxUnavailable: 0 } };
    spec.template = c.podTemplate();
    return { apiVersion: rollout ? "argoproj.io/v1alpha1" : "apps/v1", kind: rollout ? "Rollout" : "Deployment",
      metadata: { name: c.fullname, labels: c.labels() }, spec };
  }
  if (tpPpDp !== Math.trunc(Number(v.gpu.count)) * Math.trunc(Number(v.multiNode.size)))
    throw new ChartError("multi-node: engine.tensorParallelSize x engine.pipelineParallelSize (x engine.expertParallel.dataParallelSize) " +
      "must equal gpu.count x multiNode.size");
  const launch = ["--nnodes=$(LWS_GROUP_SIZE)", "--node-rank=$(LWS_WORKER_INDEX)", "--master-addr=$(LWS_LEADER_ADDRESS)"];
  const common = { image: c.image(), imagePullPolicy: v.image.pullPolicy, command: c.command() };
  const leader = { name: "vllm-leader", ...common, args: [...c.args(), ...launch], ...c.common(), ports: c.ports(),
    ...c.probes(), resources: c.resources(), securityContext: c.security(), volumeMounts: c.mounts() };
  const worker = { name: "vllm-worker", ...common, args: [...c.args(), ...launch, "--headless"], ...c.common(), resources: c.resources(),
    securityContext: c.security(), volumeMounts: c.mounts() };
  const podSpec = (ctr: Row) => ({ ...c.scheduling(), terminationGracePeriodSeconds: 120, containers: [ctr], volumes: c.volumes() });
  Object.assign(spec, {
    startupPolicy: "LeaderCreated",
    rolloutStrategy: { type: "RollingUpdate", rollingUpdateConfiguration: { maxUnavailable: 0, maxSurge: 1 } },
    leaderWorkerTemplate: { size: v.multiNode.size, restartPolicy: "RecreateGroupOnPodRestart",
      leaderTemplate: { metadata: { labels: { ...c.labels(), ...clone(v.podLabels || {}), ...c.roleLabels(), role: "leader" } }, spec: podSpec(leader) },
      workerTemplate: { metadata: { labels: { ...c.labels(), ...c.roleLabels(), role: "worker" } }, spec: podSpec(worker) } },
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
      query: `sum(${c.queueMetric()}{${sel}}) or vector(0)`, threshold: go(a.waitingRequestsPerReplica), activationThreshold: "0" } },
    { type: "prometheus", name: "ttft-p95", metricType: "Value", metadata: { serverAddress: prom,
      query: `histogram_quantile(0.95, sum by (le) (rate(${c.ttftMetric()}{${sel}}[2m]))) or vector(0)`,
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
  const paths: any[] = g.paths || [];
  for (const p of paths) if (!CUSTOMER_PATHS.includes(go(p))) throw new ChartError("gateway.paths takes only the customer API paths: " + CUSTOMER_PATHS.join(", "));
  if (!paths.length) throw new ChartError("gateway.paths must list at least one path");
  return { apiVersion: "gateway.networking.k8s.io/v1", kind: "HTTPRoute", metadata: { name: c.fullname, labels: c.labels() },
    spec: { parentRefs: [parent], hostnames: [c.hostname()],
      rules: [{ matches: paths.map((p: any) => ({ path: { type: "Exact", value: go(p) } })), timeouts: { request: g.requestTimeout }, backendRefs: backends }] } };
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
          query: `histogram_quantile(0.95, sum by (le) (rate(${c.ttftMetric()}{${sel},rollouts_pod_template_hash="{{args.canary-hash}}"}[2m])))` } } },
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
