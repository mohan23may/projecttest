// products/deploy: the NVIDIA NIM catalogue snapshot (nim_catalogue.py), the sizing planner (planner.py), the
// Kubernetes objects for each tier (manifests.py) and the /v1/deployments routes (routes.py).
/* eslint-disable @typescript-eslint/no-explicit-any */
import * as A from "./adapters";
import { def, deny, int, iso, obj, opt, round, Router, Row, Schema, str, UNSET, uuid } from "./core";
import { keyNames, records, summarise } from "./analytics";
import { CATALOGUE_PROVENANCE, checkDeployable, SERVERLESS, servingDefaults } from "./infcatalogue";
import { reasoningParserFor, toolParserFor } from "./inference";
import * as P from "./perm";
import * as Sv from "./services";
import { byId, find, insert, where } from "./state";
import { stamp } from "./time";
import * as Chart from "./servingchart";
import { toYaml } from "./workloads";
import { sha256 } from "./hash";
import { modelArch, planKv } from "./optimiser";
import VLLM_FACTS from "../../../api/app/products/optimiser/facts/vllm.json";

const SERVICES = ["inference", "serverless"];

// ------------------------------------------------------------------ planner.py

export const GPU_MEMORY_GB: Record<string, number> = { H100: 80, H200: 141, B200: 180 };
export const GPU_SPEED: Record<string, number> = { H100: 1.0, H200: 1.3, B200: 2.2 };
const BYTES: Record<string, number> = { bf16: 2.0, fp8: 1.0, nvfp4: 0.5, mxfp4: 0.55 };
export const PLANNER_BYTES = BYTES;
const TP_SIZES = [1, 2, 4, 8];
export const PLANNER_TP_SIZES = TP_SIZES;
const GPUS_PER_NODE = 8;
// Multi-node replicas (dedicated tier): a LeaderWorkerSet of up to this many 8-GPU nodes (the chart's `multiNode`).
const MAX_NODES = 4;
export const HOURS_PER_MONTH = 730;
// manifests.gpu_memory_utilization and KV_CACHE_DTYPE: what every chart deployment renders; the KV maths use them too.
export const gpuMemoryUtilization = (tp: number) => (tp >= 4 ? 0.92 : 0.90);
export const KV_CACHE_DTYPE = "fp8";
export const LLM_TASKS = new Set(["chat", "reasoning", "vision"]);

// Python's str(Decimal): list prices carry two places ("3.50"), contract prices as given.
export const money = (n: number) => { const s = String(n); const dp = s.includes(".") ? s.split(".")[1].length : 0; return n.toFixed(Math.max(2, dp)); };
const cents = (n: number) => (Math.round((n + Number.EPSILON) * 100) / 100).toFixed(2);

function tensorParallel(params: number, gpu: string, precision: string): number | null {
  const need = params * BYTES[precision] * 1.25 + 4;
  for (const tp of TP_SIZES) if (need <= GPU_MEMORY_GB[gpu] * tp * 0.9) return tp;
  return null;
}

const nodesNeeded = (params: number, gpu: string, precision: string) =>
  Math.ceil((params * BYTES[precision] * 1.25 + 4) / (GPU_MEMORY_GB[gpu] * GPUS_PER_NODE * 0.9));

function gpuOptions(params: number, task: string, native: string | null): Row[] {
  const out: Row[] = [];
  for (const gpu of Object.keys(GPU_MEMORY_GB))
    for (const precision of native ? [native] : ["bf16", "fp8", ...(gpu === "B200" ? ["nvfp4"] : [])]) {
      const tp = tensorParallel(params, gpu, precision);
      if (tp) out.push({ gpu_type: gpu, count: tp, precision, engine: LLM_TASKS.has(task) ? "vllm" : "nim" });
    }
  const order = Object.keys(GPU_MEMORY_GB);
  return out.sort((a, b) => a.count - b.count || order.indexOf(a.gpu_type) - order.indexOf(b.gpu_type) || BYTES[b.precision] - BYTES[a.precision]);
}

export function tiersFor(modelName: string, task: string): string[] {
  const tiers = modelName in SERVERLESS ? ["serverless"] : [];
  tiers.push("dedicated");
  if (LLM_TASKS.has(task)) tiers.push("shared");
  tiers.push("bare_metal");
  return tiers;
}

const defaultPrecision = (params: number, native: string | null) => native || (params >= 30 ? "fp8" : "bf16");

export const replicaTps = (active: number, gpu: string, tp: number) =>
  2500.0 * (8.0 / Math.max(active, 0.5)) ** 0.8 * GPU_SPEED[gpu] * (tp > 1 ? 0.8 * tp : 1.0);

class PlanError extends Error {}

const SPECULATIVE_HOW: Record<string, (s: Row) => string> = { ngram: () => "n-gram lookup in the prompt (no draft model)",
  eagle3: (s) => `an EAGLE-3 draft head (${s.draft_model})`, mtp: () => "the model's own multi-token-prediction layers" };
const speculativeNote = (s: Row) => `Speculative decoding: ${SPECULATIVE_HOW[s.method](s)}, ${s.num_speculative_tokens} tokens proposed per step. ` +
  "It lowers time per output token when drafts are accepted and costs some throughput when they are not; the GPU count and price do not " +
  "change. Measure the acceptance rate (vllm:spec_decode_* metrics) before go-live.";

function plan(o: { source: Row; tier: string; load: Row; orgId: string; gpuType: string | null; precision: string | null; speculative?: Row | null;
  engineSettings?: Row | null }): Row {
  const { source, tier, load } = o;
  if (o.speculative && (tier !== "dedicated" || (source.engine ?? "vllm") !== "vllm"))
    throw new PlanError("Speculative decoding is offered on the dedicated tier with vLLM only");
  const params = source.params_b, active = source.active_params_b || source.params_b;
  const rpm = load.requests_per_minute ?? 60, pTok = load.prompt_tokens ?? 500, oTok = load.output_tokens ?? 200;
  const notes: string[] = [];
  if (tier === "serverless") {
    const s = SERVERLESS[source.serverless_name];
    const monthRequests = rpm * 60 * HOURS_PER_MONTH;
    const cost = (monthRequests * pTok * s.price_input + monthRequests * oTok * s.price_output) / 1_000_000;
    if (rpm > s.rpm) notes.push(`${rpm} requests a minute is above the published limit of ${s.rpm}: reserve throughput or go dedicated.`);
    notes.push("Billed per token on a shared pool run by the platform; nothing to size.");
    return { tier, engine: "pool", gpu_type: null, gpu_count: 0, tensor_parallel: 0, pipeline_parallel: 0, nodes_per_replica: 0,
      gpus_per_replica: 0, replicas: 0, precision: null,
      monthly_cost: cents(cost), currency: A.CURRENCY, price_basis: `${money(s.price_input)} input / ${money(s.price_output)} output per million tokens`,
      throughput_tokens_per_second: null, notes };
  }
  let gpu = o.gpuType || "H200";
  let prec = o.precision || defaultPrecision(params, source.native_precision ?? null);
  let tp = tensorParallel(params, gpu, prec), nodes = 1;
  // Dedicated vLLM: a model larger than one node keeps the chosen GPU and precision and spans nodes (multi-node mode).
  const multi = tier === "dedicated" && (source.engine ?? "vllm") === "vllm";
  if (tp === null && multi && nodesNeeded(params, gpu, prec) <= MAX_NODES) { tp = GPUS_PER_NODE; nodes = nodesNeeded(params, gpu, prec); }
  if (tp === null) {
    for (const g of ["H200", "B200"]) {
      tp = tensorParallel(params, g, "fp8");
      if (tp === null && multi && nodesNeeded(params, g, "fp8") <= MAX_NODES) { tp = GPUS_PER_NODE; nodes = nodesNeeded(params, g, "fp8"); }
      if (tp) {
        gpu = g; prec = "fp8";
        notes.push(`The model does not fit ${o.gpuType || "the chosen GPU"} at ${o.precision || "the default precision"}; planned on ${g} at FP8 instead.`);
        break;
      }
    }
  }
  if (tp === null) throw new PlanError(multi ? `The model needs more than ${MAX_NODES} nodes of ${GPUS_PER_NODE} GPUs per replica, the multi-node limit`
    : `The model needs more than ${GPUS_PER_NODE} GPUs per replica; the dedicated tier serves it across up to ${MAX_NODES} nodes`);
  if (nodes > 1) notes.push(`Too large for one ${GPUS_PER_NODE}-GPU ${gpu} node at ${prec.toUpperCase()}: each replica is a LeaderWorkerSet ` +
    `of ${nodes} nodes, tensor parallel ${tp} inside each node and pipeline parallel ${nodes} across them (vLLM multi-node serving).`);
  let perReplica = replicaTps(active, gpu, tp);
  if (tier === "shared") {
    perReplica *= 1.3;
    notes.push("llm-d routes by prefix-cache and load, which typically lifts throughput by about a third on chat traffic with shared system prompts.");
  }
  const need = rpm * (oTok + 0.1 * pTok) / 60.0;
  const replicas = Math.max(1, Math.ceil(need / perReplica));
  const gpus = replicas * tp * nodes;
  let price: A.Price, cost: number, basis: string;
  if (tier === "bare_metal") {
    const nodes = Math.ceil(gpus / 8);
    price = A.priceFor(o.orgId, `node.${gpu}.bare_metal`);
    cost = price.unit_price * nodes * HOURS_PER_MONTH;
    notes.push(`${nodes} whole ${gpu} server${nodes > 1 ? "s" : ""} (8 GPUs each); you run the serving stack with the manifests below.`);
    basis = `${money(price.unit_price)} per node-hour`;
  } else {
    price = A.priceFor(o.orgId, `gpu.${gpu}.serving`);
    cost = price.unit_price * gpus * HOURS_PER_MONTH;
    basis = `${money(price.unit_price)} per GPU-hour`;
  }
  if (tier === "dedicated") notes.push("Single tenant: the replicas serve only this project. vLLM with --enable-lora serves your adapters on the same GPUs.");
  const layout = `tensor parallel ${tp}` + (nodes > 1 ? ` x pipeline parallel ${nodes}` : "");
  notes.push(`Weights at ${prec.toUpperCase()}: about ${(params * BYTES[prec]).toFixed(0)} GB, so ${layout} on ${gpu} ` +
    `(${GPU_MEMORY_GB[gpu]} GB each). Estimate: confirm with the engine's profile list before go-live.`);
  // KV-cache budget and concurrency (optimiser sizing at the fraction and KV dtype the chart renders). Additive.
  if (o.engineSettings && Object.keys(o.engineSettings).length && (!["dedicated", "shared"].includes(tier) || (source.engine ?? "vllm") !== "vllm"))
    throw new PlanError("Engine settings apply to dedicated and shared vLLM deployments only");
  const eng: Row = Object.fromEntries(Object.entries(o.engineSettings || {}).filter(([, v]) => v !== null && v !== undefined));
  const kvPlan = planKv(source, { gpu, precision: prec, tp, pp: nodes, load, kvDtype: eng.kv_cache_dtype ?? null });
  if (kvPlan.available) {
    const n = (x: number) => x.toLocaleString("en-US");
    notes.push(`KV cache: about ${kvPlan.kv_budget_gb.toFixed(0)} GB per replica at ${String(kvPlan.kv_cache_dtype).toUpperCase()}, ` +
      `${n(kvPlan.tokens_held)} tokens, about ${n(kvPlan.max_concurrent)} sequences of ${n(kvPlan.avg_context)} tokens at once.`);
  }
  let outSpec: Row | null = null;
  if (o.speculative) {
    const sp = o.speculative;
    outSpec = { method: sp.method, num_speculative_tokens: sp.num_speculative_tokens || 3, draft_model: sp.method !== "ngram" ? sp.draft_model ?? null : null };
    notes.push(speculativeNote(outSpec));
  }
  return { tier, engine: source.engine ?? "vllm", gpu_type: gpu, gpu_count: gpus, tensor_parallel: tp, ...(outSpec ? { speculative: outSpec } : {}), kv: kvPlan,
    ...(Object.keys(eng).length ? { engine_settings: eng } : {}),
    pipeline_parallel: nodes,
    nodes_per_replica: nodes, gpus_per_replica: tp * nodes, replicas, precision: prec,
    monthly_cost: cents(cost), currency: price.currency, price_basis: basis, throughput_tokens_per_second: Math.round(perReplica * replicas), notes };
}

// ------------------------------------------------------------------ nim_catalogue.py (MockNimCatalogue)

// id, publisher, model, task, tag, params (billions, total), active params (MoE) or null, context, licence, description
type Raw = [string, string, string, string, string, number, number | null, number, string, string];
export const NIM_RAW: Raw[] = [
  ["meta/llama-3.1-8b-instruct", "meta", "llama-3.1-8b-instruct", "chat", "2.0.12", 8, null, 131072,
    "NVIDIA Open Model Agreement / Llama 3.1 Community License", "Fast general chat and tool calling; the usual first model."],
  ["meta/llama-3.3-70b-instruct", "meta", "llama-3.3-70b-instruct", "chat", "2.1.6", 70, null, 131072,
    "NVIDIA Open Model Agreement / Llama 3.3 Community License", "High-quality chat, reasoning and multilingual answers."],
  ["openai/gpt-oss-120b", "openai", "gpt-oss-120b", "reasoning", "2.1.7", 117, 5.1, 131072, "Apache-2.0",
    "Open-weight reasoning model (mixture of experts) with adjustable reasoning effort."],
  ["openai/gpt-oss-20b", "openai", "gpt-oss-20b", "reasoning", "latest", 21, 3.6, 131072, "Apache-2.0",
    "Smaller open-weight reasoning model; fits one GPU."],
  ["nvidia/nemotron-3-super-120b-a12b", "nvidia", "nemotron-3-super-120b-a12b", "reasoning", "2.0.9", 120, 12, 262144,
    "NVIDIA Open Model License", "Hybrid mixture-of-experts reasoning model for agents and RAG."],
  ["nvidia/nemotron-nano-12b-v2-vl", "nvidia", "nemotron-nano-12b-v2-vl", "vision", "latest", 12, null, 131072,
    "NVIDIA Open Model License", "Vision-language model: documents, charts, images and video frames."],
  ["nvidia/llama-nemotron-embed-1b-v2", "nvidia", "llama-nemotron-embed-1b-v2", "embedding", "1.13.0", 1, null, 8192,
    "NVIDIA Open Model License", "Multilingual text embeddings for retrieval."],
  ["nvidia/llama-nemotron-embed-vl-1b-v2", "nvidia", "llama-nemotron-embed-vl-1b-v2", "embedding", "1.12.0", 1, null, 8192,
    "NVIDIA Open Model License", "Embeddings for text and page images (multimodal retrieval)."],
  ["nvidia/llama-nemotron-rerank-1b-v2", "nvidia", "llama-nemotron-rerank-1b-v2", "reranking", "1.10.0", 1, null, 8192,
    "NVIDIA Open Model License", "Reranks retrieved passages by relevance to the question."],
  ["nvidia/nemotron-page-elements-v3", "nvidia", "nemotron-page-elements-v3", "document", "latest", 0.1, null, 0,
    "NVIDIA Open Model License", "Finds tables, charts and titles on document pages."],
  ["nvidia/nemotron-table-structure-v1", "nvidia", "nemotron-table-structure-v1", "document", "latest", 0.1, null, 0,
    "NVIDIA Open Model License", "Reads the rows and columns of tables in documents."],
  ["nvidia/nemotron-ocr-v1", "nvidia", "nemotron-ocr-v1", "document", "latest", 0.1, null, 0,
    "NVIDIA Open Model License", "Optical character recognition for scanned pages."],
  ["nvidia/nemotron-parse", "nvidia", "nemotron-parse", "document", "latest", 1, null, 0,
    "NVIDIA Open Model License", "Turns PDFs and scans into structured text."],
  ["nvidia/llama-3.1-nemoguard-8b-content-safety", "nvidia", "llama-3.1-nemoguard-8b-content-safety", "safety", "latest", 8, null, 8192,
    "NVIDIA Community Models License", "Content-safety classifier for gateway input and output rails."],
  ["nvidia/llama-3.1-nemotron-safety-guard-8b-v3", "nvidia", "llama-3.1-nemotron-safety-guard-8b-v3", "safety", "1.14.0", 8, null, 8192,
    "NVIDIA Community Models License", "Multilingual safety classifier with 23 categories."],
  ["nvidia/llama-3.1-nemoguard-8b-topic-control", "nvidia", "llama-3.1-nemoguard-8b-topic-control", "safety", "1.10.1", 8, null, 8192,
    "NVIDIA Community Models License", "Keeps conversations on the topics you allow."],
  ["nvidia/nemoguard-jailbreak-detect", "nvidia", "nemoguard-jailbreak-detect", "safety", "1.10.1", 0.1, null, 0,
    "NVIDIA Community Models License", "Detects attempts to override a model's instructions."],
  ["nvidia/gliner-pii", "nvidia", "gliner-pii", "safety", "latest", 0.5, null, 0,
    "NVIDIA Open Model License", "Finds and masks personal data (names, emails, card numbers) in text."],
  ["nvidia/parakeet-1-1b-rnnt-multilingual", "nvidia", "parakeet-1-1b-rnnt-multilingual", "speech", "latest", 1.1, null, 0,
    "NVIDIA AI Enterprise", "Multilingual speech recognition (HTTP 9000, gRPC 50051)."],
  ["nvidia/magpie-tts-multilingual", "nvidia", "magpie-tts-multilingual", "speech", "latest", 0.4, null, 0,
    "NVIDIA AI Enterprise", "Multilingual text to speech."],
];
const NATIVE_PRECISION: Record<string, string> = { "gpt-oss-120b": "mxfp4", "gpt-oss-20b": "mxfp4" };
const TASKS = ["chat", "reasoning", "vision", "embedding", "reranking", "document", "safety", "speech"];

function nimItem([nid, pub, model, task, tag, params, active, ctx, lic, desc]: Raw): Row {
  const native = NATIVE_PRECISION[model] ?? null;
  return { id: nid, publisher: pub, name: model, task, image: `nvcr.io/nim/${pub}/${model}:${tag}`, tag, params_b: params,
    active_params_b: active, context_length: ctx || null, licence: lic, description: desc, engine: "nim", profiles_source: "estimated",
    native_precision: native, gpus: gpuOptions(params, task, native), tiers: tiersFor(model, task) };
}
const nimItems = () => NIM_RAW.map(nimItem);
const nimGet = (id: string) => nimItems().find((i) => i.id === id);

// ------------------------------------------------------------------ manifests.py
// vLLM dedicated and shared deployments use the vllm-endpoint chart (servingchart.ts): the chart values for the
// deployment, the Argo CD Application that installs the pinned chart with them (what production applies), and the
// objects the chart renders (the preview). Every manifest has a role: gitops, chart, pool or apply.

const slug = (text: string) => text.toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 50) || "model";
const GPU_PRODUCT: Record<string, string> = { H100: "NVIDIA-H100-80GB-HBM3", H200: "NVIDIA-H200", B200: "NVIDIA-B200" };
const POD_SIZE: Record<number, Row> = {
  2: { resources: { limits: { memory: "96Gi" }, requests: { cpu: "16", memory: "64Gi" } } },
  4: { resources: { limits: { memory: "320Gi" }, requests: { cpu: "32", memory: "256Gi" } }, shmSize: "64Gi" },
  8: { resources: { limits: { memory: "1600Gi" }, requests: { cpu: "96", memory: "1200Gi" } }, shmSize: "128Gi" },
};
const STREAMER_CONCURRENCY: Record<number, number> = { 4: 32, 8: 64 };
const MAX_MODEL_LEN = 32768;
const LLM_TASK_LIST = ["chat", "reasoning", "vision"];
const m = (kind: string, name: string, yaml: string, role = "apply"): Row => ({ kind, name, yaml, role });

function autoscalingOf(tier: string, p: Row): [number, number] {
  const hi = p.replicas;
  let lo = p.min_replicas;
  if (lo === undefined || lo === null) lo = tier === "dedicated" ? 1 : hi;
  return [lo, hi];
}

export const MAX_IMAGES_PER_PROMPT = 4;   // --limit-mm-per-prompt for vision models; the gateway's own cap (sampling.ts)

// manifests.model_serving_defaults: the catalogue's parsers for the model, else the model family's, else null.
export function modelServingDefaults(source: Row): { tool_parser: string | null; reasoning_parser: string | null; vision: boolean } | null {
  const refs = ["library_model", "base_model", "model_ref", "id", "name"].map((k) => String(source[k] || ""));
  for (const ref of refs) { const d = ref ? servingDefaults(ref) : null; if (d) return d; }
  const text = refs.join(" ").toLowerCase();
  if (!["llama", "mistral", "qwen", "gpt-oss", "nemotron-3"].some((f) => text.includes(f))) return null;
  return { tool_parser: toolParserFor(text), reasoning_parser: reasoningParserFor(text), vision: text.includes("-vl") };
}

function endpointValues(o: { tier: string; release: string; tenant: string; source: Row; plan: Row; pool: string | null }): Row {
  const { plan: p, source } = o;
  const tp = p.tensor_parallel, nodes = p.nodes_per_replica || 1, prec = p.precision || "bf16";
  let uri = source.model_ref || source.name;
  let v = Chart.merge(Chart.DEFAULTS, {});
  v.tenant = o.tenant;
  let adapters: Row[] = [];
  if (source.lora && source.base_model) { adapters = [{ name: slug(source.name), uri }]; uri = source.base_model; }
  v.model = { servedName: o.release, uri };
  v.gpu = { product: GPU_PRODUCT[p.gpu_type], count: tp };
  v = Chart.merge(v, POD_SIZE[tp] ?? {});
  Object.assign(v.engine, { tensorParallelSize: tp, pipelineParallelSize: nodes, maxModelLen: MAX_MODEL_LEN,
    gpuMemoryUtilization: gpuMemoryUtilization(tp), maxNumSeqs: nodes > 1 ? 128 : 256, quantization: prec === "fp8" ? "fp8" : "", kvCacheDtype: "fp8" });
  const eng = p.engine_settings || {};
  for (const [key, ck] of [["max_num_seqs", "maxNumSeqs"], ["max_num_batched_tokens", "maxNumBatchedTokens"], ["kv_cache_dtype", "kvCacheDtype"],
    ["max_model_len", "maxModelLen"], ["scheduling_policy", "schedulingPolicy"]]) if (eng[key] !== undefined && eng[key] !== null) v.engine[ck] = eng[key];
  const sd = modelServingDefaults(source);
  if (sd) {
    if (sd.tool_parser) v.tools = { autoToolChoice: true, parser: sd.tool_parser };
    if (sd.reasoning_parser) v.reasoning = { parser: sd.reasoning_parser };
  }
  if (sd?.vision || source.task === "vision") v.multimodal = { limitMmPerPrompt: { image: MAX_IMAGES_PER_PROMPT } };
  Object.assign(v.lora, { enabled: true, maxLoras: A.VLLM_MAX_LORAS, maxLoraRank: A.VLLM_MAX_LORA_RANK, adapters, runtimeUpdates: true });
  if (String(uri).startsWith("s3://")) Object.assign(v.streamer, { enabled: true, concurrency: STREAMER_CONCURRENCY[tp] ?? 16 });
  if (nodes > 1) v.multiNode = { enabled: true, size: nodes };
  const spec = p.speculative;
  if (spec) Object.assign(v.engine.speculative, { method: spec.method, numSpeculativeTokens: spec.num_speculative_tokens, draftModel: spec.draft_model || "" });
  const [lo, hi] = autoscalingOf(o.tier, p);
  if (lo === hi && lo > 0) { v.autoscaling.enabled = false; v.replicas = hi; }
  else {
    Object.assign(v.autoscaling, { minReplicas: Math.max(lo, 1), maxReplicas: hi, scaleToZero: lo === 0 });
    if (nodes > 1) v.autoscaling.ttftP95Seconds = 3.0;
  }
  if (o.pool) { Object.assign(v.gateway, { backend: "inferencePool", inferencePoolName: o.pool }); v.podLabels = { "llm-d.ai/inference-pool": o.pool }; }
  return Chart.diff(v);
}

function argocdApplication(o: { release: string; namespace: string; tenant: string; cluster: string | null; values: Row }): Row {
  return {
    apiVersion: "argoproj.io/v1alpha1", kind: "Application",
    metadata: { name: `${o.namespace}-${o.release}`.slice(0, 63).replace(/-+$/, ""), namespace: Chart.ARGOCD_NAMESPACE,
      labels: { "platform.example/tenant": o.tenant, "platform.example/component": Chart.CHART_NAME },
      finalizers: ["resources-finalizer.argocd.argoproj.io"] },
    spec: {
      project: Chart.ARGOCD_ENDPOINT_PROJECT,
      source: { repoURL: Chart.VLLM_CHART_REPOSITORY, chart: Chart.CHART_NAME, targetRevision: Chart.VLLM_CHART_VERSION,
        helm: { releaseName: o.release, valuesObject: o.values } },
      destination: { name: o.cluster || "in-cluster", namespace: o.namespace },
      syncPolicy: { automated: { prune: true, selfHeal: true }, syncOptions: ["ServerSideApply=true", "SkipDryRunOnMissingResource=true"] },
    },
  };
}

type RenderIn = { tier: string; name: string; namespace: string; source: Row; plan: Row; tenant: string; cluster: string | null };

export function serving(o: RenderIn): Row | null {
  if (!["dedicated", "shared"].includes(o.tier) || (o.source.engine ?? "vllm") !== "vllm" || !o.plan.gpu_type) return null;
  const release = slug(o.name);
  const pool = o.tier === "shared" && LLM_TASK_LIST.includes(o.source.task) ? `${o.namespace}-pool` : null;
  const values = endpointValues({ tier: o.tier, release, tenant: o.tenant, source: o.source, plan: o.plan, pool });
  return { chart: Chart.CHART_NAME, chart_version: Chart.VLLM_CHART_VERSION, chart_repository: Chart.VLLM_CHART_REPOSITORY,
    vllm_version: Chart.VLLM_VERSION, image: Chart.VLLM_IMAGE, release, namespace: o.namespace, pool, values,
    application: argocdApplication({ release, namespace: o.namespace, tenant: o.tenant, cluster: o.cluster, values }),
    objects: Chart.render(release, o.namespace, values) };
}

// NIM Operator objects. Where they overlap the vLLM chart they agree with it: port 8000, the GPU product node selector
// and toleration, the tenant label and the llm-d pool label.
function nimObjects(name: string, ns: string, image: string, gpu: string, tp: number, replicas: number, precision: string, pool: string | null, tenant: string): Row[] {
  const i = image.lastIndexOf(":");
  const repo = image.slice(0, i), tag = image.slice(i + 1);
  const cache = `apiVersion: apps.nvidia.com/v1alpha1
kind: NIMCache
metadata:
  name: ${name}-cache
  namespace: ${ns}
  labels:
    platform.example/tenant: "${tenant}"
spec:
  source:
    ngc:
      modelPuller: ${image}
      pullSecret: ngc-secret
      authSecret: ngc-api-secret
      model:
        engine: vllm
        precision: ${precision}
        tensorParallelism: "${tp}"
        gpus:
          - product: ${gpu.toLowerCase()}
  storage:
    pvc:
      create: true
      size: 200Gi
      volumeAccessMode: ReadWriteOnce
`;
  const poolLabel = pool ? `
    llm-d.ai/inference-pool: ${pool}` : "";
  const service = `apiVersion: apps.nvidia.com/v1alpha1
kind: NIMService
metadata:
  name: ${name}
  namespace: ${ns}
  labels:
    platform.example/tenant: "${tenant}"
spec:
  image:
    repository: ${repo}
    tag: "${tag}"
    pullSecrets:
      - ngc-secret
  authSecret: ngc-api-secret
  storage:
    nimCache:
      name: ${name}-cache
  replicas: ${replicas}
  labels:
    platform.example/tenant: "${tenant}"${poolLabel}
  nodeSelector:
    nvidia.com/gpu.product: ${GPU_PRODUCT[gpu] ?? gpu}
  tolerations:
    - {key: nvidia.com/gpu, operator: Exists, effect: NoSchedule}
  resources:
    limits:
      nvidia.com/gpu: ${tp}
  expose:
    service:
      type: ClusterIP
      port: 8000
`;
  return [m("NIMCache", `${name}-cache`, cache), m("NIMService", name, service)];
}

// Bare metal: a plain Deployment the customer applies on their own servers, with the same pinned vLLM release.
function vllmDeployment(name: string, ns: string, modelRef: string, gpu: string, tp: number, replicas: number, lora: boolean, poolLabel: string | null): Row {
  const labels = `        app: ${name}` + (poolLabel ? `
        llm-d.ai/inference-pool: ${poolLabel}` : "");
  const args = [modelRef, "--served-model-name", name, "--tensor-parallel-size", String(tp), "--gpu-memory-utilization", "0.90",
    "--port", "8000", ...(lora ? ["--enable-lora", "--max-loras", String(A.VLLM_MAX_LORAS), "--max-lora-rank", String(A.VLLM_MAX_LORA_RANK)] : [])];
  const argLines = args.map((a) => `            - "${a}"`).join("\n");
  const y = `apiVersion: apps/v1
kind: Deployment
metadata:
  name: ${name}
  namespace: ${ns}
spec:
  replicas: ${replicas}
  selector:
    matchLabels:
      app: ${name}
  template:
    metadata:
      labels:
${labels}
    spec:
      nodeSelector:
        nvidia.com/gpu.product: ${GPU_PRODUCT[gpu] ?? gpu}
      containers:
        - name: vllm
          image: ${Chart.VLLM_PUBLIC_IMAGE}
          command: ["vllm", "serve"]
          args:
${argLines}
          ports:
            - containerPort: 8000
          readinessProbe:
            httpGet: {path: /health, port: 8000}
          resources:
            limits:
              nvidia.com/gpu: ${tp}
          volumeMounts:
            - {name: shm, mountPath: /dev/shm}
      volumes:
        - name: shm
          emptyDir: {medium: Memory, sizeLimit: 16Gi}
`;
  return m("Deployment", name, y);
}

const service = (name: string, ns: string): Row => m("Service", name, `apiVersion: v1
kind: Service
metadata:
  name: ${name}
  namespace: ${ns}
spec:
  selector:
    app: ${name}
  ports:
    - port: 8000
      targetPort: 8000
`);

function llmdObjects(name: string, ns: string, pool: string, priority: number, route = true, role = "apply"): Row[] {
  const poolY = `apiVersion: inference.networking.k8s.io/v1
kind: InferencePool
metadata:
  name: ${pool}
  namespace: ${ns}
spec:
  selector:
    matchLabels:
      llm-d.ai/inference-pool: ${pool}
  targetPorts:
    - number: 8000
  endpointPickerRef:
    name: ${pool}-epp
    port:
      number: 9002
    failureMode: FailOpen
`;
  const objective = `apiVersion: inference.networking.x-k8s.io/v1alpha2
kind: InferenceObjective
metadata:
  name: ${name}
  namespace: ${ns}
spec:
  priority: ${priority}
  poolRef:
    name: ${pool}
`;
  const routeY = `apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata:
  name: ${pool}
  namespace: ${ns}
spec:
  parentRefs:
    - name: inference-gateway
  rules:
    - matches:
        - path: {type: Exact, value: /v1/chat/completions}
        - path: {type: Exact, value: /v1/completions}
        - path: {type: Exact, value: /v1/embeddings}
        - path: {type: Exact, value: /v1/rerank}
        - path: {type: Exact, value: /v1/models}
        - path: {type: Exact, value: /v1/responses}
      backendRefs:
        - group: inference.networking.k8s.io
          kind: InferencePool
          name: ${pool}
`;
  const helm = `# The llm-d Router (Envoy proxy + endpoint picker) for this pool, in gateway mode.
# Start from llm-d's "Optimized Baseline" well-lit path (prefix-cache- and load-aware scoring) and point the
# router at InferencePool ${pool}; the chart's values.yaml lists the keys for your llm-d release.
helm install ${pool}-router oci://ghcr.io/llm-d/charts/llm-d-router-gateway \\
  --namespace ${ns} -f router-values.yaml
`;
  return [m("InferencePool", pool, poolY, role), m("InferenceObjective", name, objective, role),
    ...(route ? [m("HTTPRoute", pool, routeY, role)] : []), m("HelmRelease", `${pool}-router`, helm, role)];
}

// The manifests list of a chart-based deployment: the Application and its values, then the chart's objects.
function fromServing(s: Row): Row[] {
  const app = s.application;
  const out = [m("Application", app.metadata.name, toYaml([app]), "gitops"), m("Values", `${s.release}-values.yaml`, toYaml([s.values]), "gitops"),
    ...s.objects.map((o: Row) => m(o.kind, o.metadata.name, toYaml([o]), "chart"))];
  if (s.pool) out.push(...llmdObjects(s.release, s.namespace, s.pool, 10, false, "pool"));
  return out;
}

function render(o: RenderIn): Row[] {
  const n = slug(o.name), ns = o.namespace, { tier, source, plan: p } = o;
  if (tier === "serverless")
    return [m("GatewayRoute", n, `# Nothing to deploy: the platform's shared pool serves ${source.name}.
# Call it through the gateway with your API key:
POST /v1/inference/chat/completions
{"model": "${source.serverless_name || source.name}", "messages": [...]}
`)];
  const s = serving(o);
  if (s) return fromServing(s);
  const gpu = p.gpu_type, tp = p.tensor_parallel, replicas = p.replicas;
  const nim = source.kind === "nim" && source.image;
  const pool = ["shared", "bare_metal"].includes(tier) && LLM_TASK_LIST.includes(source.task) ? `${ns}-pool` : null;
  let objs: Row[];
  if (nim) objs = nimObjects(n, ns, source.image, gpu, tp, replicas, p.precision || "fp8", pool, o.tenant);
  else objs = [vllmDeployment(n, ns, source.model_ref || source.name, gpu, tp, replicas,
    (source.kind === "model_version" && Boolean(source.lora)) || tier !== "bare_metal", pool), service(n, ns)];
  if (pool) objs.push(...llmdObjects(n, ns, pool, tier === "shared" ? 10 : 0));
  return objs;
}

// ------------------------------------------------------------------ routes.py

const SourceIn = obj({ kind: str({ pattern: "^(nim|model_version|hf)$" }), id: str({ min: 1, max: 200 }) });
const LoadIn = obj({
  requests_per_minute: def(int({ ge: 1, le: 1_000_000 }), 60),
  prompt_tokens: def(int({ ge: 1, le: 1_000_000 }), 500),
  output_tokens: def(int({ ge: 1, le: 100_000 }), 200),
});
// Speculative decoding on a dedicated vLLM deployment (chart engine.speculative, vLLM --speculative-config).
const SpeculativeIn = obj({
  method: str({ pattern: "^(ngram|eagle3|mtp)$" }),
  num_speculative_tokens: def(int({ ge: 1, le: 8 }), 3),
  draft_model: opt(str({ min: 3, max: 300, pattern: "^[A-Za-z0-9][\\w./:-]*$" })),
}, { forbid: true });
// EngineSettingsIn._kv_choice: a field validator, reported as pydantic reports a ValueError.
const VLLM_KV_DTYPES: string[] = (VLLM_FACTS as any).args.kv_cache_dtype.choices;
const kvDtypeSchema: Schema = (v, loc, errs) => {
  const out = str({ max: 32 })(v, loc, errs);
  if (typeof out === "string" && !VLLM_KV_DTYPES.includes(out)) {
    errs.push({ type: "value_error", loc, msg: "Value error, kv_cache_dtype must be one of vLLM v0.35.0's --kv-cache-dtype choices", input: v, ctx: { error: {} } });
    return UNSET;
  }
  return out;
};
// vLLM engine settings for a dedicated or shared deployment (the optimiser's recommended flags), rendered through the
// chart. Lower bounds and choices are vLLM v0.35.0's (optimiser facts vllm.json); upper bounds are platform limits.
const EngineSettingsIn = obj({
  max_num_seqs: opt(int({ ge: 1, le: 4096 })),
  max_num_batched_tokens: opt(int({ ge: 1, le: 524_288 })),
  kv_cache_dtype: opt(kvDtypeSchema),
  max_model_len: opt(int({ ge: 1, le: 524_288 })),
  // --scheduling-policy (vllm/config/scheduler.py:20): priority lets the gateway's per-request priority order the queue.
  scheduling_policy: opt(str({ pattern: "^(fcfs|priority)$" })),
}, { forbid: true });

const planFields = {
  project_id: opt(str()),
  source: SourceIn,
  tier: str({ pattern: "^(serverless|dedicated|shared|bare_metal)$" }),
  load: { s: LoadIn, factory: () => ({ requests_per_minute: 60, prompt_tokens: 500, output_tokens: 200 }) },
  gpu_type: opt(str({ pattern: "^(H100|H200|B200)$" })),
  precision: opt(str({ pattern: "^(bf16|fp8|nvfp4|mxfp4)$" })),
  speculative: opt(SpeculativeIn),
  engine_settings: opt(EngineSettingsIn),
};
const PlanIn = obj(planFields);
const CreateIn = obj({ ...planFields, name: str({ min: 2, max: 40, pattern: "^[a-z0-9][a-z0-9-]*$" }) });

export function paramsFrom(text: string, dflt = 8.0): number {
  const m = /(\d+(?:\.\d+)?)\s*[bB]\b/.exec(text.replace(/-/g, " ").replace(/_/g, " "));
  return m ? parseFloat(m[1]) : dflt;
}

export function catalogueVersion(name: string): Row | undefined {
  const ids = new Set(where("models", (m) => m.source === "catalogue" && m.name === name && m.organisation_id == null).map((m) => m.id));
  return where("model_versions", (v) => ids.has(v.model_id)).sort((a, b) => b.version - a.version)[0];
}

function resolveSource(project: Row, s: Row): [Row, Row | undefined] {
  if (s.kind === "nim") {
    const item = nimGet(s.id);
    if (!item) deny("not_found", "NIM not found in the catalogue", 404);
    const version = catalogueVersion(item.name);
    return [{ kind: "nim", id: item.id, name: item.name, task: item.task, image: item.image, params_b: item.params_b,
      active_params_b: item.active_params_b, engine: "nim", native_precision: item.native_precision,
      serverless_name: item.name in SERVERLESS ? item.name : null, tiers: item.tiers }, version];
  }
  if (s.kind === "model_version") {
    const version = Sv.getVersion(project, s.id);
    if (!version) deny("not_found", "Model version not found", 404);
    const model = byId("models", version.model_id)!;
    const params = paramsFrom(`${model.base_model || ""} ${model.name}`);
    const serverless = model.source === "catalogue" && model.name in SERVERLESS ? model.name : null;
    return [{ kind: "model_version", id: version.id, name: `${model.name}-v${version.version}`, task: "chat", model_ref: version.artifact_uri,
      params_b: params, active_params_b: null, engine: "vllm", lora: version.kind === "lora", base_model: model.base_model,
      serverless_name: serverless, tiers: tiersFor(serverless || "", "chat") }, version];
  }
  if (!/^[\w.-]+\/[\w.-]+$/.test(s.id)) deny("invalid_request", "A Hugging Face source is <organisation>/<repository>", 422);
  // An open model from the library already has an approved version in the model registry: the deployment serves it.
  const library = libraryName(s.id);
  const version = library ? catalogueVersion(library) : undefined;
  return [{ kind: "hf", id: s.id, name: s.id.split("/")[1].toLowerCase(), task: "chat", model_ref: s.id, params_b: paramsFrom(s.id),
    active_params_b: null, engine: "vllm", serverless_name: null, tiers: ["dedicated", "shared", "bare_metal"], library_model: library,
    model_version_id: version ? version.id : null }, version];
}

export function libraryName(repo: string): string | null {
  return Object.entries(CATALOGUE_PROVENANCE).find(([, p]) => p.source_repo.toLowerCase() === repo.toLowerCase())?.[0] ?? null;
}

const namespaceOf = (project: Row) => find("project_clusters", (pc) => pc.project_id === project.id)?.namespace || slug(project.name);

function projectGpu(project: Row): string | null {
  for (const pc of where("project_clusters", (x) => x.project_id === project.id)) {
    const c = byId("clusters", pc.cluster_id);
    if (c && c.organisation_id === project.organisation_id && c.status === "ready") return c.gpu_type;
  }
  return null;
}

// The Argo CD destination: the cluster the project's namespace is on.
function clusterName(project: Row): string | null {
  for (const pc of where("project_clusters", (x) => x.project_id === project.id)) {
    const c = byId("clusters", pc.cluster_id);
    if (c && c.organisation_id === project.organisation_id) return c.name;
  }
  return null;
}

// The manifests and, for vLLM dedicated and shared deployments, the chart-based serving definition.
function renderAll(project: Row, tier: string, name: string, source: Row, p: Row): [Row[], Row | null] {
  const kw = { tier, name, namespace: namespaceOf(project), source, plan: p, tenant: project.organisation_id, cluster: clusterName(project) };
  const s = serving(kw);
  let summary: Row | null = null;
  if (s) { const { application: _a, objects: _o, ...rest } = s; void _a; void _o; summary = rest; }
  return [render(kw), summary];
}

function makePlan(project: Row, body: Row, name: string): [Row, Row, Row | undefined] {
  const [source, version] = resolveSource(project, body.source);
  if (!source.tiers.includes(body.tier)) {
    const why: Row = { serverless: "is not offered on the serverless pool", shared: "is not a chat model, so it does not run on an llm-d pool" };
    deny("tier_not_available", `${source.name} ${why[body.tier] ?? "cannot run on this tier"}`, 422);
  }
  const gpu = body.gpu_type || projectGpu(project);
  const spec = body.speculative || null;
  if (spec) {
    if (body.tier !== "dedicated" || (source.engine ?? "vllm") !== "vllm")
      deny("speculative_not_available", "Speculative decoding is offered on the dedicated tier with vLLM only", 422);
    if (spec.method === "eagle3" && !spec.draft_model) deny("invalid_request", "EAGLE-3 speculative decoding needs a draft model", 422);
    if (spec.method === "ngram" && spec.draft_model) deny("invalid_request", "N-gram speculative decoding uses no draft model", 422);
  }
  const eng: Row | null = body.engine_settings ? Object.fromEntries(Object.entries(body.engine_settings).filter(([, v]) => v !== null)) : null;
  if (eng && Object.keys(eng).length) {
    if (!["dedicated", "shared"].includes(body.tier) || (source.engine ?? "vllm") !== "vllm")
      deny("engine_settings_not_available", "Engine settings apply to dedicated and shared vLLM deployments only", 422);
    const arch = modelArch(source.library_model || source.id || "") || modelArch(String(source.name || "").replace(/-v(?!.*-v).*$/, ""));
    if (eng.max_model_len && arch?.max_context && eng.max_model_len > arch.max_context)
      deny("invalid_request", `max_model_len is above the model's context (${arch.max_context})`, 422);
  }
  let p: Row;
  try {
    p = plan({ source, tier: body.tier, load: body.load, orgId: project.organisation_id, gpuType: gpu, precision: body.precision, speculative: spec,
      engineSettings: eng });
  } catch (e) {
    if (e instanceof PlanError) deny("too_large", e.message, 422);
    throw e;
  }
  [p.manifests, p.serving] = renderAll(project, body.tier, name, source, p);
  return [source, p, version];
}

function projectIdOf(pid: string | null, body: Row): string {
  const id = pid || body.project_id;
  if (!id) deny("invalid_request", "project_id is required", 422);
  return id;
}

function deploymentOut(d: Row): Row {
  const endpoint = d.endpoint_id ? byId("endpoints", d.endpoint_id) : undefined;
  const project = byId("projects", d.project_id)!;
  const out: Row = { id: d.id, name: d.name, tier: d.tier, status: d.status, source: d.source, plan: d.plan, endpoint_id: d.endpoint_id,
    allocation_id: d.allocation_id, created_by: d.created_by, created_at: iso(d.created_at) };
  if (endpoint) {
    out.status = endpoint.status === "deleted" ? "deleted" : endpoint.status;
    out.model = endpoint.model_name;
  } else if (d.tier === "serverless") out.model = d.source.serverless_name ?? null;
  [out.manifests, out.serving] = renderAll(project, d.tier, d.name, d.source, d.plan);
  return out;
}

function load(user: Row, project: Row, id: string): Row {
  const d = find("deployments", (x) => x.id === id && x.organisation_id === user.organisation_id && x.project_id === project.id && x.status !== "deleted");
  if (!d) deny("not_found", "Deployment not found", 404);
  return d;
}

// POST /v1/deployments (also the optimiser's apply, which recomputes its recommendation and creates it this way).
export function createDeployment(user: Row, pid0: string | null, body: Row): Row {
  const pid = projectIdOf(pid0, body);
  const project = P.require(user, pid, "create", body.tier === "serverless" ? "serverless" : "inference");
  if (where("deployments", (d) => d.organisation_id === project.organisation_id && d.project_id === project.id && d.name === body.name &&
    d.status !== "deleted").length) deny("already_exists", "A deployment with this name exists in the project", 409);
  const [source, p, version] = makePlan(project, body, body.name);
  if (source.kind === "hf" && body.tier !== "bare_metal" && !version)
    deny("register_first", `${source.id} is not in the model library. Register it in the model registry first ` +
      "(Model registry, Onboarding); then deploy the registered version", 422);
  const { manifests: _m, serving: _s, ...planOut } = p; void _m; void _s;
  const d: Row = { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, name: body.name, tier: body.tier,
    source, plan: planOut, endpoint_id: null, allocation_id: null, status: "provisioning", created_by: user.email, created_at: stamp(), deleted_at: null };
  if (body.tier === "serverless") d.status = "ready";
  else if (body.tier === "bare_metal") {
    const alloc = find("bare_metal_allocations", (a) => a.organisation_id === project.organisation_id && a.project_id === project.id &&
      a.status === "allocated" && a.gpu_type === planOut.gpu_type);
    if (!alloc) deny("no_bare_metal", `The project has no allocated ${planOut.gpu_type} bare-metal servers. Order them under ` +
      "Compute, Bare metal, then come back", 409);
    d.allocation_id = alloc.id; d.status = "manifests_ready";
  } else {
    const spec = { name: body.name, type: "dedicated", gpu_type: planOut.gpu_type, gpus_per_replica: planOut.gpus_per_replica || planOut.tensor_parallel,
      min_replicas: body.tier === "dedicated" ? 1 : planOut.replicas, max_replicas: planOut.replicas,
      engine: source.engine === "nim" ? "nim" : "vllm", routing: body.tier === "shared" ? "llm-d" : null };
    let endpoint: Row;
    try {
      endpoint = Sv.createEndpoint(project, user, spec);
      if (version) {
        const model = byId("models", version.model_id)!;
        checkDeployable(model);
        Sv.deploy(endpoint, version, model, Sv.settingsFor(project), "replace", null, user.email);
      }
    } catch (x) { return Sv.raise(x); }
    d.endpoint_id = endpoint.id; d.status = endpoint.status;
  }
  insert("deployments", d);
  P.audit(user, "deployment.create", d.id, { after: { name: d.name, tier: d.tier, source: source.id,
    model_version_id: version ? version.id : null, gpu_type: planOut.gpu_type,
    gpu_count: planOut.gpu_count } });
  return deploymentOut(d);
}

export function register(R: Router) {
  R.get("/v1/inference/nim-catalogue", (r) => {
    P.currentUser(r);
    const task = r.q("task", str(), null); const q = r.q("q", str({ max: 80 }), null); r.check();
    let items = nimItems();
    if (task) items = items.filter((i) => i.task === task);
    if (q) {
      const words = q.toLowerCase().split(/\s+/).filter(Boolean);
      items = items.filter((i) => words.every((w: string) => `${i.id} ${i.description} ${i.task}`.toLowerCase().includes(w)));
    }
    const counts: Record<string, number> = Object.fromEntries(TASKS.map((t) => [t, 0]));
    for (const i of nimItems()) counts[i.task] += 1;
    return { items, tasks: TASKS.map((t) => ({ key: t, count: counts[t] })) };
  });

  R.post("/v1/deployments/plan", (r) => {
    const user = P.currentUser(r); const pid = r.q("project_id", str(), null); const body = r.body(PlanIn); r.check();
    const [project] = P.requireAny(user, projectIdOf(pid, body), "read", SERVICES);
    const [source, p] = makePlan(project, body, body.source.id.split("/").pop());
    return { ...p, source: { kind: source.kind, id: source.id, name: source.name, task: source.task, engine: source.engine } };
  });

  R.post("/v1/deployments", (r) => {
    const user = P.currentUser(r); const pid0 = r.q("project_id", str(), null); const body = r.body(CreateIn); r.check();
    return createDeployment(user, pid0, body);
  }, 201);


  R.get("/v1/deployments", (r) => {
    const user = P.currentUser(r); const pid = r.q("project_id"); r.check();
    const [project] = P.requireAny(user, pid, "read", SERVICES);
    const rows = where("deployments", (d) => d.organisation_id === user.organisation_id && d.project_id === project.id && d.status !== "deleted")
      .sort((a, b) => b.created_at - a.created_at);
    return { items: rows.map(deploymentOut) };
  });

  R.get("/v1/deployments/{deployment_id}", (r) => {
    const user = P.currentUser(r); const pid = r.q("project_id"); r.check();
    const [project] = P.requireAny(user, pid, "read", SERVICES);
    return deploymentOut(load(user, project, r.params.deployment_id));
  });

  R.del("/v1/deployments/{deployment_id}", (r) => {
    const user = P.currentUser(r); const pid = r.q("project_id"); r.check();
    const [project] = P.requireAny(user, pid, "create", SERVICES);
    const d = load(user, project, r.params.deployment_id);
    if (d.endpoint_id) {
      const e = byId("endpoints", d.endpoint_id);
      if (e && e.status !== "deleted") Sv.deleteEndpoint(e);
    }
    d.status = "deleted"; d.deleted_at = stamp();
    P.audit(user, "deployment.delete", d.id, { before: { tier: d.tier }, after: { status: "deleted" } });
  }, 204);

  registerScaling(R);
}

// ---- metrics and autoscaling ----

// MockTelemetry.token_latency: a fixed inter-token latency per endpoint, p50 12 to 30 ms, p95 1.7 times that.
const pyRound = (x: number) => { const f = Math.floor(x); return x - f === 0.5 ? (f % 2 === 0 ? f : f + 1) : Math.round(x); };
function tokenLatency(namespace: string, model: string): Row {
  const p50 = pyRound(12 + 18 * (parseInt(sha256(["itl", namespace, model].join("|")).slice(0, 8), 16) / 0xffffffff));
  return { itl_p50_ms: p50, itl_p95_ms: pyRound(p50 * 1.7) };
}

// telemetry.SPEC_METRICS (vLLM v0.35.0 vllm/v1/spec_decode/metrics.py:200-208; Prometheus adds _total to counters).
export const SPEC_METRICS = { accepted: "vllm:spec_decode_num_accepted_tokens_total", draft_tokens: "vllm:spec_decode_num_draft_tokens_total",
  drafts: "vllm:spec_decode_num_drafts_total" };
// MockTelemetry.spec_decode: 3 draft tokens per draft, 40% to 75% of them accepted.
function specDecode(namespace: string, model: string): Row | null {
  const drafts = 100_000;
  const h = parseInt(sha256(["spec", namespace, model].join("|")).slice(0, 8), 16) / 0xffffffff;
  const accepted = pyRound(drafts * 3 * (0.40 + 0.35 * h));
  return { acceptance_rate: round(accepted / (drafts * 3), 4), mean_acceptance_length: round(1 + accepted / drafts, 3),
    draft_tokens: drafts * 3, accepted_tokens: accepted };
}

const ScaleIn = obj({ min_replicas: int({ ge: 0, le: 64 }), max_replicas: int({ ge: 1, le: 64 }) }, { forbid: true });

function registerScaling(R: Router) {
  // Requests, tokens, latency and cache hits for one deployment, from the gateway's per-request counts.
  R.get("/v1/deployments/{deployment_id}/metrics", (r) => {
    const user = P.currentUser(r); const pid = r.q("project_id"); const days = r.q("days", int({ ge: 1, le: 90 }), 7); r.check();
    const [project] = P.requireAny(user, pid, "read", SERVICES);
    const d = load(user, project, r.params.deployment_id);
    let [recs] = records(project, days, user.organisation_id);
    if (d.endpoint_id) recs = recs.filter((x) => x.resource_id === d.endpoint_id);
    else recs = recs.filter((x) => x.model === (d.source.serverless_name || d.source.name));
    const out = summarise(recs, [], keyNames(project));
    const endpoint = d.endpoint_id ? byId("endpoints", d.endpoint_id) : undefined;
    const hours = days * 24;
    const tokens = out.totals.output_tokens;
    const gpuHours = endpoint ? endpoint.max_replicas * endpoint.gpus_per_replica * hours : 0;
    out.efficiency = { output_tokens_per_gpu_hour: gpuHours ? round(tokens / gpuHours, 1) : null, gpu_hours_in_window: gpuHours };
    // Time per output token from the engine's histogram (adapters/telemetry.py MockTelemetry.token_latency).
    const [, s] = renderAll(project, d.tier, d.name, d.source, d.plan);
    out.engine_latency = s ? { metric: "vllm:inter_token_latency_seconds", ...tokenLatency(s.namespace, s.release) } : null;
    // Speculative decoding acceptance (vLLM's spec_decode counters), only for deployments that use it.
    const sd = s && d.plan?.speculative ? specDecode(s.namespace, s.release) : null;
    out.speculative = sd ? { method: d.plan.speculative.method ?? null, metrics: Object.values(SPEC_METRICS), ...sd } : null;
    return { days, deployment_id: d.id, ...out };
  });

  // Autoscaling bounds (programme A1.16). min_replicas 0 scales to zero when idle; the quota counts max_replicas.
  R.patch("/v1/deployments/{deployment_id}", (r) => {
    const user = P.currentUser(r); const pid = r.q("project_id"); const body = r.body(ScaleIn); r.check();
    const project = P.require(user, pid, "create", "inference");
    const d = load(user, project, r.params.deployment_id);
    if (!d.endpoint_id) deny("not_scalable", "Only dedicated and shared deployments have replicas", 422);
    if (body.min_replicas > body.max_replicas) deny("invalid_request", "min_replicas is more than max_replicas", 422);
    const e = byId("endpoints", d.endpoint_id)!;
    const extra = (body.max_replicas - e.max_replicas) * e.gpus_per_replica;
    if (extra > 0 && Sv.gpusInUse(project) + extra > project.gpu_quota)
      deny("quota_exceeded", "The new maximum needs more GPUs than the project has left", 403);
    const before = { min_replicas: e.min_replicas, max_replicas: e.max_replicas };
    e.min_replicas = body.min_replicas; e.max_replicas = body.max_replicas;
    A.servingScale(e.external_id, body.min_replicas, body.max_replicas);
    d.plan = { ...d.plan, replicas: body.max_replicas, min_replicas: body.min_replicas, gpu_count: body.max_replicas * e.gpus_per_replica };
    P.audit(user, "deployment.scale", d.id, { before, after: { min_replicas: body.min_replicas, max_replicas: body.max_replicas } });
    return deploymentOut(d);
  });
}

export function init() {
  Sv.RESOURCE_NAMES.push(["deployments", "deployment"]);
}
