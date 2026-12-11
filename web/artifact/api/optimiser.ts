// products/optimiser: the inference optimiser (docs/INFERENCE-OPTIMISER.md) as the API runs it: the pinned facts
// (facts.py, read from the API's own facts/*.json), the KV-cache formula (kv.py), memory sizing (sizing.py), the seven
// workload presets (presets.py), quantisation recipes and the lm-eval gate (quantize.py), the recommendation
// (recommend.py) and the routes (routes.py). Nothing is stored by recommend; apply creates the deployment through the
// deploy path. Prices come from the billing adapter only.
/* eslint-disable @typescript-eslint/no-explicit-any */
import * as A from "./adapters";
import { def, deny, int, obj, opt, Router, Row, str } from "./core";
import * as D from "./deploy";
import { CATALOGUE_PROVENANCE } from "./infcatalogue";
import { DEFAULT_SLO } from "./analytics";
import * as P from "./perm";
import { LIBRARY_CATALOGUE } from "./seed";
import { toYaml } from "./workloads";
import VLLM from "../../../api/app/products/optimiser/facts/vllm.json";
import SGLANG from "../../../api/app/products/optimiser/facts/sglang.json";
import TRTLLM from "../../../api/app/products/optimiser/facts/trtllm.json";
import QUANT from "../../../api/app/products/optimiser/facts/quantization.json";
import EVALUATION from "../../../api/app/products/optimiser/facts/evaluation.json";
import GATEWAY from "../../../api/app/products/optimiser/facts/gateway.json";
import MODELS from "../../../api/app/products/optimiser/facts/models.json";

// ------------------------------------------------------------------ facts.py

const FACTS: Record<string, any> = { vllm: VLLM, sglang: SGLANG, trtllm: TRTLLM, quantization: QUANT, evaluation: EVALUATION,
  gateway: GATEWAY, models: MODELS };
const ENGINES: Record<string, string> = { vllm: "vllm", sglang: "sglang", trtllm: "trtllm", "tensorrt-llm": "trtllm" };
const load = (name: string): any => FACTS[name];

function sources(name: string): Row[] {
  const d = load(name);
  if (d.sources) return d.sources.map((s: Row) => ({ repo: s.repo, tag: s.tag, commit: s.commit, url: s.url ?? null }));
  if (d.commit) return [{ repo: d.engine, tag: d.version, commit: d.commit, url: d.source ?? null }];
  return [];
}
const engineArg = (engine: string, name: string): Row => load(ENGINES[engine]).args[name];
const engineVersion = (engine: string): Row => { const d = load(ENGINES[engine]); return { engine: d.engine, version: d.version, commit: d.commit }; };

export function modelArch(modelId: string): Row | null {
  if (!modelId) return null;
  const models: Record<string, Row> = load("models").models;
  const key = modelId.trim();
  if (key in models) return { id: key, ...models[key] };
  const low = key.toLowerCase();
  for (const [k, m] of Object.entries(models)) if (k.toLowerCase() === low || (m.hf_repo || "").toLowerCase() === low) return { id: k, ...m };
  for (const [name, p] of Object.entries(CATALOGUE_PROVENANCE)) if (p.source_repo.toLowerCase() === low && name in models) return { id: name, ...models[name] };
  const tail = low.split("/").pop()!;
  if (tail in models) return { id: tail, ...models[tail] };
  return null;
}

// ------------------------------------------------------------------ kv.py

const DTYPE_BYTES: Record<string, number> = { bf16: 2, bfloat16: 2, fp16: 2, float16: 2, auto: 2, fp8: 1, fp8_e4m3: 1, fp8_e5m2: 1 };
const encoderOnly = (a: Row) => Boolean(a.encoder_only) || a.kv_bytes_per_token_bf16 === 0;
const known = (a: Row) => encoderOnly(a) || (a.layers != null && a.head_dim != null);
const isMla = (a: Row) => a.kv_lora_rank != null && a.qk_rope_head_dim != null;
const isHybrid = (a: Row) => Boolean(a.mamba);
function slidingLayers(a: Row): number {
  if (!a.sliding_window) return 0;
  const m = /(\d+)\s+sliding_attention/.exec(a.layer_types_summary || "");
  return m ? parseInt(m[1], 10) : 0;
}
function kvHeadsPerRank(a: Row, tp: number, engine = "vllm"): number {
  if (isMla(a)) return 1;
  if (engine === "trtllm") return Math.floor(a.kv_heads / tp);
  return Math.max(1, Math.floor(a.kv_heads / tp));
}
function kvCheck(dtype: string, engine: string) {
  if (!["vllm", "trtllm"].includes(engine)) throw new Error(`engine ${engine}: KV bytes are modelled for vllm, trtllm`);
  if (dtype === "nvfp4" && engine !== "trtllm") throw new Error("NVFP4 KV cache bytes are modelled for TensorRT-LLM only");
  if (dtype !== "nvfp4" && !(dtype in DTYPE_BYTES)) throw new Error(`KV cache dtype ${dtype} is not modelled`);
}
const kvBytes = (elems: number, dtype: string) => (dtype === "nvfp4" ? Math.ceil(elems / 2) + Math.ceil(elems / 16) : elems * DTYPE_BYTES[dtype]);
function perLayerBytes(a: Row, tp = 1, dtype = "bf16", engine = "vllm"): number {
  kvCheck(dtype, engine);
  if (encoderOnly(a)) return 0;
  if (!known(a)) throw new Error(`${a.id ?? "model"}: attention shape not recorded (models.json), so its KV cost is unknown`);
  if (isMla(a)) return kvBytes(a.kv_lora_rank + a.qk_rope_head_dim, dtype);
  return kvBytes(kvHeadsPerRank(a, tp, engine) * 2 * a.head_dim, dtype);
}
function layersOf(a: Row, pp = 1): [number, number] {
  if (encoderOnly(a)) return [0, 0];
  const sliding = slidingLayers(a);
  return [Math.ceil((a.layers - sliding) / pp), Math.ceil(sliding / pp)];
}
const kvBytesPerToken = (a: Row, tp = 1, dtype = "bf16", engine = "vllm", pp = 1) => {
  const [f, s] = layersOf(a, pp); return (f + s) * perLayerBytes(a, tp, dtype, engine);
};
const marginalBytesPerToken = (a: Row, tp = 1, dtype = "bf16", engine = "vllm", pp = 1) => layersOf(a, pp)[0] * perLayerBytes(a, tp, dtype, engine);
function kvBytesForSequence(a: Row, tokens: number, tp = 1, dtype = "bf16", engine = "vllm", pp = 1): number {
  const [full, sliding] = layersOf(a, pp);
  const per = perLayerBytes(a, tp, dtype, engine);
  return full * per * tokens + sliding * per * Math.min(tokens, a.sliding_window || 0);
}
function kvNotes(a: Row, tp = 1, engine = "vllm"): string[] {
  const notes: string[] = [];
  if (encoderOnly(a)) notes.push("Encoder-only model: no KV cache.");
  else if (isMla(a)) notes.push("MLA: one latent of kv_lora_rank + qk_rope_head_dim per layer, not divided by tensor parallelism.");
  else if (tp > a.kv_heads && engine === "vllm")
    notes.push(`Tensor parallel ${tp} is more than the model's ${a.kv_heads} KV heads: vLLM replicates them, ` +
      "so each rank holds one head and the KV cost per GPU does not fall further.");
  if (slidingLayers(a)) notes.push(`${slidingLayers(a)} of ${a.layers} layers use a ${a.sliding_window}-token sliding window; ` +
    "their cache is capped at the window (plus the tokens in flight during prefill).");
  if (isHybrid(a)) notes.push(`Hybrid Mamba model: only the ${a.layers} attention layers hold a KV cache; each sequence also ` +
    "holds a fixed-size Mamba state that is not counted here.");
  return notes;
}

// ------------------------------------------------------------------ sizing.py

const ACTIVATION_RESERVE_GB = 4.0;
const SIZING_BYTES = (): Record<string, number> => ({ ...D.PLANNER_BYTES, w4a16: 0.5 + 2 / 128, w8a8_int8: 1.0 });
const FP8_GPUS = new Set(["H100", "H200", "B200"]);
const FP4_GPUS = new Set(["B200"]);
const gpuList = () => Object.keys(D.GPU_MEMORY_GB);
const r2 = (x: number) => Number(x.toFixed(2));   // Python round(x, 2) on the exact binary value

function size(a: Row, o: { gpu: string; precision: string; tp: number; avgContext: number; pp?: number; kvDtype?: string | null;
  memFraction?: number | null; paramsB?: number | null; engine?: string }): Row {
  const pp = o.pp ?? 1, engine = o.engine ?? "vllm";
  const kvDtype = o.kvDtype || D.KV_CACHE_DTYPE;
  const frac = o.memFraction != null ? o.memFraction : D.gpuMemoryUtilization(o.tp * pp);
  const params = o.paramsB != null ? o.paramsB : a.params_total_b;
  const gpus = o.tp * pp;
  const weightsGb = params * SIZING_BYTES()[o.precision];
  const hbm = D.GPU_MEMORY_GB[o.gpu];
  const perGpu = hbm * frac - weightsGb / gpus - ACTIVATION_RESERVE_GB;
  const out: Row = { gpu: o.gpu, precision: o.precision, tp: o.tp, pp, gpus, hbm_gb_per_gpu: hbm, gpu_memory_utilization: frac,
    activation_reserve_gb_per_gpu: ACTIVATION_RESERVE_GB, weights_gb: r2(weightsGb), kv_cache_dtype: kvDtype, avg_context: o.avgContext,
    kv_budget_gb: r2(Math.max(perGpu, 0) * gpus), tokens_held: null, max_concurrent: null, kv_bytes_per_token: null, fits: perGpu > 0, reason: null };
  if (perGpu <= 0) {
    out.reason = `Weights (${weightsGb.toFixed(1)} GB at ${o.precision}) and the ${ACTIVATION_RESERVE_GB} GB per-GPU reserve ` +
      `exceed ${frac} of ${gpus} x ${hbm} GB`;
    return out;
  }
  if (encoderOnly(a)) { out.reason = "Encoder-only model: no KV cache; concurrency is bounded by the batch settings, not memory."; return out; }
  const perToken = marginalBytesPerToken(a, o.tp, kvDtype, engine, pp);
  const seq = kvBytesForSequence(a, o.avgContext, o.tp, kvDtype, engine, pp);
  const budget = perGpu * 1e9;
  Object.assign(out, { kv_bytes_per_token: kvBytesPerToken(a, o.tp, kvDtype, engine, pp), tokens_held: Math.floor(budget / perToken),
    max_concurrent: Math.floor(budget / seq) });
  if (out.max_concurrent < 1) { out.fits = false; out.reason = `The KV budget holds no sequence of ${o.avgContext} tokens`; }
  return out;
}

function tpOrder(a: Row): number[] {
  const sizes = D.PLANNER_TP_SIZES;
  if (encoderOnly(a) || isMla(a) || !a.kv_heads) return [...sizes];
  return [...sizes.filter((t) => t <= a.kv_heads), ...sizes.filter((t) => t > a.kv_heads)];
}

function choose(a: Row, o: { gpu: string; precision: string; avgContext: number; target: number; kvDtype?: string | null; paramsB?: number | null }): Row | null {
  const fitting = tpOrder(a).map((t) => size(a, { gpu: o.gpu, precision: o.precision, tp: t, avgContext: o.avgContext, kvDtype: o.kvDtype,
    paramsB: o.paramsB })).filter((s) => s.fits);
  for (const s of fitting) if (s.max_concurrent == null || s.max_concurrent >= o.target) return s;
  return fitting[0] ?? null;
}

const expectedConcurrency = (rpm: number, out: number, ttft: number, itl: number) => rpm / 60 * (ttft + out * itl) / 1000;

function replicas(o: { a: Row; sized: Row; gpu: string; rpm: number; promptTokens: number; outputTokens: number; concurrency: number; maxNumSeqs: number }): Row {
  const active = o.a.params_active_b || o.a.params_total_b;
  const perReplica = D.replicaTps(active, o.gpu, o.sized.tp);
  const need = o.rpm * (o.outputTokens + 0.1 * o.promptTokens) / 60;
  const byTput = Math.max(1, Math.ceil(need / perReplica));
  const hold = Math.min(o.sized.max_concurrent || o.maxNumSeqs, o.maxNumSeqs);
  const byConc = Math.max(1, Math.ceil(o.concurrency / Math.max(hold, 1)));
  const n = Math.max(byTput, byConc);
  return { replicas: n, by_throughput: byTput, by_concurrency: byConc, throughput_tokens_per_second: Math.round(perReplica * n),
    per_replica_tokens_per_second: Math.round(perReplica),
    throughput_basis: "estimate until GuideLLM run (planner.replica_tokens_per_second: active parameters, GPU type and tensor parallel)" };
}

// sizing.plan_kv: the KV budget and concurrency of a deploy plan (additive fields on POST /v1/deployments/plan).
export function planKv(source: Row, o: { gpu: string; precision: string; tp: number; pp: number; load: Row; kvDtype?: string | null }): Row {
  if ((source.engine ?? "vllm") !== "vllm") return { available: false, reason: "NIM containers size their own KV cache" };
  let a = modelArch(source.library_model || source.id || "") || modelArch(source.name || "");
  if (!a && source.name) a = modelArch(String(source.name).replace(/-v(?!.*-v).*$/, ""));
  if (!a || !known(a)) return { available: false, reason: "The model's attention shape is not in the optimiser's facts (models.json)" };
  const ctx = Math.trunc(o.load.prompt_tokens ?? 500) + Math.trunc(o.load.output_tokens ?? 200);
  if (o.kvDtype != null && o.kvDtype !== "auto" && !(o.kvDtype in DTYPE_BYTES))
    return { available: false, reason: `KV cache dtype ${o.kvDtype} is not modelled by the optimiser` };
  const s = size(a, { gpu: o.gpu, precision: o.precision in SIZING_BYTES() ? o.precision : "bf16", tp: o.tp, pp: o.pp, avgContext: ctx,
    paramsB: source.params_b ?? null, kvDtype: o.kvDtype });
  return { available: true, model: a.id, gpu_memory_utilization: s.gpu_memory_utilization, kv_cache_dtype: s.kv_cache_dtype,
    kv_budget_gb: s.kv_budget_gb, kv_bytes_per_token: s.kv_bytes_per_token, tokens_held: s.tokens_held, max_concurrent: s.max_concurrent,
    avg_context: ctx, basis: "kv.py (vLLM v0.35.0 KV formula) x the chart's gpu_memory_utilization and KV dtype; " +
      `${ACTIVATION_RESERVE_GB} GB per GPU activation reserve is a platform assumption` };
}

// ------------------------------------------------------------------ presets.py

const KINDS = ["engine-default", "engine-source", "paper", "benchmark", "platform-choice"];
export const WORKLOADS = ["chat", "rag", "agents", "batch", "code", "long_context", "embeddings"];
const MLPERF_URL = "https://mlcommons.org/?p=2670";
function basis(kind: string, ref: string, note = ""): Row {
  if (!KINDS.includes(kind)) throw new Error(kind);
  return { kind, ref, note };
}
const val = (value: any, kind: string, ref: string, note = "") => ({ value, basis: basis(kind, ref, note) });
const src = (engine: string, arg: string) => `${ENGINES[engine]}.json args.${arg} (${engineArg(engine, arg).source})`;
const LANES: Record<string, Row> = {
  priority: { objective_priority: 10, sheddable: false }, standard: { objective_priority: 0, sheddable: false },
  background: { objective_priority: -1, sheddable: true }, batch: { objective_priority: -2, sheddable: true },
};

function presets(): Record<string, Row> {
  const MLPERF_INTERACTIVE = basis("benchmark", MLPERF_URL,
    "MLPerf Inference v5.0 Llama 2 70B interactive: TTFT 450 ms, TPOT 40 ms. MLPerf sets them at the " +
    "99th percentile; used here as the p95 target, which is looser.");
  const MLPERF_405B_SERVER = basis("benchmark", "MLPerf Inference v5.0 Llama 3.1 405B server scenario",
    "TTFT 6 s, TPOT 175 ms latency constraints for the long-input 405B task (99th percentile in " +
    "MLPerf; used here as the p95 target). The source page was not re-fetched in this build.");
  const PREFIX_ON = val(true, "engine-default", src("vllm", "enable_prefix_caching"),
    "On by default for models that support it; the chart still passes --enable-prefix-caching explicitly.");
  const CHUNKED_ON = val(true, "engine-default", src("vllm", "enable_chunked_prefill"),
    "True for generative decoder models; the chart passes --enable-chunked-prefill and never turns it off.");
  const KV_FP8 = val("fp8", "platform-choice", "api/app/products/deploy/manifests.py KV_CACHE_DTYPE",
    "Every chart deployment renders --kv-cache-dtype fp8 (one byte per value, half of BF16; kv.py). Calibrated " +
    "k/v scales come from an llm-compressor kv_cache_scheme (quantization.json kv_cache_fp8).");
  const MAX_SEQS_PLATFORM = val(256, "platform-choice", "deploy/charts/vllm-endpoint/values.yaml engine.maxNumSeqs",
    "The chart's value, lower than vLLM's 1024 on 70 GiB+ GPUs so each sequence keeps KV room; capped at " +
    "what the KV budget holds.");
  const MAX_SEQS_ENGINE = val(1024, "engine-default", src("vllm", "max_num_seqs"),
    "vLLM's own value on GPUs with 70 GiB or more (H100, H200, B200); capped at what the KV budget holds.");
  const BATCHED_ENGINE = val(null, "engine-default", src("vllm", "max_num_batched_tokens"),
    "Not passed: vLLM picks 8192 (API server, 70 GiB+ GPUs) or 16384 (160 GiB+, so B200).");
  const CONTEXT_PLATFORM = val(32768, "platform-choice", "api/app/products/deploy/manifests.py MAX_MODEL_LEN",
    "The console's context length for chart deployments, capped at the model's own maximum.");
  const SPEC_OFF_BATCH = basis("paper", "2503.01840",
    "Off: EAGLE-3 measured only 1.38x throughput at batch 64 in SGLang (p1), against up to 6.5x at low " +
    "batch; the benefit shrinks as the batch grows, and batch traffic is throughput-bound.");
  const SPEC_NGRAM = basis("platform-choice", "vllm.json speculative_config (prompt_lookup_min/max: speculative.py:546-551)",
    "N-gram prompt lookup needs no draft model and helps where outputs copy the input (retrieved passages, " +
    "code being edited, tool results). 3 tokens per step is the chart's default. Switched off by the " +
    "optimiser above 32 concurrent sequences (2503.01840: 1.38x at batch 64).");
  const SPEC_NONE = basis("platform-choice", "vllm.json speculative_methods",
    "Off unless a draft head is registered: EAGLE-3 needs one (chart engine.speculative.draftModel); the catalogue has none yet.");
  const LANE_BASIS = basis("engine-source", "gateway.json inference_objective.v1.0.0 (pkg/epp/requestcontrol/director.go:166-180)",
    "Priority >= 0 bypasses the saturation check; < 0 is dropped first when the pool is saturated. The " +
    "numbers themselves (10, 0, -1, -2) are platform choices; 10 is what manifests.llmd_objects already uses.");
  const scorer = (name: string, weight: number, note = ""): Row => {
    const g = load("gateway");
    const v030 = g.llm_d_plugins["v0.3.0"].plugins, gie = g.epp_config["v1.0.0"].in_tree_plugins.value;
    let ref: string;
    if (name in v030) ref = `gateway.json llm_d_plugins.v0.3.0.plugins.${name} (${v030[name].source})`;
    else if (name in gie) ref = `gateway.json epp_config.v1.0.0.in_tree_plugins.${name} (${gie[name].source})`;
    else throw new Error(`${name} is not a plugin at llm-d v0.3.0 / GIE v1.0.0`);
    return { plugin: name, weight, basis: basis("platform-choice", ref, note || "Plugin type exists at the pinned llm-d v0.3.0 / GIE v1.0.0; " +
      "the weight is a platform choice (the reference pool uses prefix 3, KV utilisation 2, queue 2).") };
  };
  const lane = (tier: string, scorers: Row[] | null, note = ""): Row => ({ tier, ...LANES[tier], basis: LANE_BASIS, scorers, note });
  const REF = () => [scorer("prefix-cache-scorer", 3), scorer("kv-cache-utilization-scorer", 2), scorer("queue-scorer", 2)];
  const quant = (rule: string) => ({ rule, basis: basis("paper", "2411.02355",
    "W4A16 is the most cost-efficient for synchronous (one-at-a-time) serving; W8A8 dominates under continuous " +
    "batching (p1). FP8 W8A8 is essentially lossless (p2); INT8 W8A8 loses 1-3% per task (p2). INT8 W8A8 " +
    "(SmoothQuant 2211.10438) where the GPU has no FP8.") });
  const preset = (key: string, title: string, description: string, prompt: number, output: number, rpm: number, ttft: number | null,
    itl: number | null, sloBasis: Row, flags: Row, ln: Row, spec: Row, model: Row, engineNote: string | null = null, options: Row[] = []): Row => ({
    workload: key, title, description,
    load: { prompt_tokens: prompt, output_tokens: output, requests_per_minute: rpm, basis: basis("platform-choice", "docs/INFERENCE-OPTIMISER.md",
      "Typical shape of the workload; override with the project's own numbers (gateway analytics).") },
    slo: { ttft_p95_ms: ttft, itl_p95_ms: itl, basis: sloBasis },
    engine: { value: "vllm", basis: basis("platform-choice", "api/app/config.py VLLM_VERSION v0.35.0",
      engineNote || "vLLM is the platform's pinned, deployable engine (vllm-endpoint chart)."), options },
    precision_rule: quant("continuous batching on Hopper/Blackwell -> FP8 W8A8 (FP8_DYNAMIC); expected " +
      "concurrency <= 2 (synchronous) -> W4A16; no FP8 hardware -> INT8 W8A8 (SmoothQuant)"),
    flags, speculative: spec, gateway: ln, default_model: model });
  const std = (extra: Row = {}) => ({ max_num_seqs: MAX_SEQS_PLATFORM, max_num_batched_tokens: BATCHED_ENGINE, enable_chunked_prefill: CHUNKED_ON,
    enable_prefix_caching: PREFIX_ON, kv_cache_dtype: KV_FP8, max_model_len: CONTEXT_PLATFORM, ...extra });
  const ngram = { method: "ngram", num_speculative_tokens: 3, basis: SPEC_NGRAM };
  return {
    chat: preset("chat", "Interactive chat", "Assistants and chat UIs: short prompts, streamed answers, people waiting.",
      1000, 300, 60, 450, 40, MLPERF_INTERACTIVE, std(), lane("standard", REF()), { method: null, basis: SPEC_NONE },
      val("llama-3.1-8b-instruct", "platform-choice", "api/app/catalogue.py", "General chat, 8B: the usual first model.")),
    rag: preset("rag", "Retrieval-augmented generation", "Answers grounded in retrieved passages: long prompts, shared system " +
      "prompt, answers that quote the context.", 4000, 400, 60, 2000, 100, basis("platform-choice", "docs/MEASUREMENTS.md (RAG)",
      "Long prompts make the interactive 450 ms TTFT unrealistic; the gateway default objective (2 s TTFT, 100 ms ITL) applies."),
      std({ enable_prefix_caching: val(true, "paper", "2403.19708", "Reusing the KV of a shared prefix cuts TTFT (CachedAttention: " +
        "up to 87% lower TTFT on multi-turn, p1); vLLM's prefix cache is on by default.") }),
      lane("standard", REF(), "Prefix-cache affinity first: requests sharing a system prompt and documents land where their prefix is cached."),
      ngram, val("llama-3.1-8b-instruct", "platform-choice", "models.json llama-3.1-8b-instruct max_context 131072", "128K context for retrieved passages.")),
    agents: preset("agents", "Agents and multi-turn tools", "Tool-calling loops: each turn resends a growing conversation, so " +
      "the prefix is shared turn to turn.", 6000, 250, 60, 450, 40, MLPERF_INTERACTIVE,
      std({ enable_prefix_caching: val(true, "paper", "2403.19708", "Multi-turn reuse of the conversation's KV: up to " +
        "87% lower TTFT and 7.8x prefill throughput (CachedAttention, p1).") }),
      lane("priority", [...REF(), scorer("session-affinity-scorer", 2, "session-affinity-scorer exists at llm-d v0.3.0 (no parameters): keeps a " +
        "session's turns on the replica that holds its prefix. Weight 2 is a platform choice.")],
        "Agents wait on each step, so the lane is priority (served first, never shed)."),
      ngram, val("llama-3.3-70b-instruct", "platform-choice", "api/app/catalogue.py", "Tool calling over long, multi-step " +
        "conversations favours the larger model."), null,
      [{ engine: "sglang", version: engineVersion("sglang").version, basis: basis("paper", "2312.07104", "RadixAttention reuses KV across " +
        "shared prefixes automatically (SGLang: up to 6.4x throughput, p1); matching is per token at page_size 1 (sglang.json radix_cache_match)."),
        limits: "The chart runs SGLang with the core settings only (engine.runtime: sglang) and refuses SGLang speculative decoding, LoRA, " +
          "the streamer, multi-node and tracing; not offered in the console wizard." }]),
    batch: preset("batch", "Batch and offline", "Large jobs with a completion window, no one waiting on a token.",
      1000, 500, 600, null, null, basis("platform-choice", "docs/MEASUREMENTS.md (Batch, offline)",
        "No per-token objective: judged on tokens/s per GPU, cost per 1M tokens and the 24-hour completion window."),
      std({ max_num_seqs: MAX_SEQS_ENGINE, max_num_batched_tokens: val("2x engine default", "engine-source",
        "vllm.json args.max_num_batched_tokens default_rule (arg_utils.py:3232-3297)", "Twice vLLM's own value, which is what " +
        "--performance-mode throughput does when the flag is unset: 16384 on H100/H200, 32768 on B200.") }),
      lane("batch", [scorer("queue-scorer", 1), scorer("kv-cache-utilization-scorer", 1)],
        "Sheddable (priority -2): interactive lanes win under saturation; the batch queue retries."),
      { method: null, basis: SPEC_OFF_BATCH }, val("llama-3.3-70b-instruct", "platform-choice", "api/app/catalogue.py", "Quality per token " +
        "matters more than latency; FP8 70B on one H200 is the cost sweet spot to check with GuideLLM.")),
    code: preset("code", "Code assistants", "Completion and edit requests from IDEs: latency-sensitive, outputs copy the code being edited.",
      2000, 400, 60, 450, 40, MLPERF_INTERACTIVE, std(), lane("priority", REF()), ngram,
      val("qwen2.5-7b-instruct", "platform-choice", "api/app/catalogue.py", "Catalogue description: general chat and code, 7B.")),
    long_context: preset("long_context", "Long context", "Whole documents or repositories in the prompt (tens of thousands of tokens).",
      32000, 500, 10, 6000, 175, MLPERF_405B_SERVER,
      std({ enable_chunked_prefill: val(true, "paper", "2403.02310", "Chunked prefill keeps decodes flowing while a long prompt is prefilled " +
        "(Sarathi-Serve: 2.6x serving capacity for Mistral-7B, p1); on by default in vLLM."),
        max_model_len: val("model", "engine-default", src("vllm", "max_model_len"), "The model's own maximum context from its config (models.json max_context).") }),
      lane("standard", [scorer("kv-cache-utilization-scorer", 3), scorer("prefix-cache-scorer", 2), scorer("queue-scorer", 1)],
        "KV headroom first: one long sequence can fill a replica's cache."),
      { method: null, basis: basis("platform-choice", "vllm.json speculative_methods", "Off by default: decode is a small share of a long-prompt request.") },
      val("llama-3.1-8b-instruct", "platform-choice", "models.json max_context", "128K context in the catalogue at the " +
        "lowest KV cost per token among the 128K models.")),
    embeddings: preset("embeddings", "Embeddings and reranking", "Vectors for search and RAG: no generation, many short requests.",
      512, 0, 1200, null, null, basis("platform-choice", "docs/MEASUREMENTS.md (Embeddings, rerank)", "No target yet: measured as requests/s and end-to-end latency p95."),
      { max_num_seqs: MAX_SEQS_PLATFORM, max_num_batched_tokens: BATCHED_ENGINE,
        enable_chunked_prefill: val(null, "engine-default", src("vllm", "enable_chunked_prefill"), "Not passed: resolves to False for encoder-only pooling models."),
        enable_prefix_caching: val(null, "engine-default", src("vllm", "enable_prefix_caching"), "Not passed: follows the model's support (no KV cache for encoder-only models)."),
        kv_cache_dtype: val(null, "engine-default", src("vllm", "kv_cache_dtype"), "No KV cache."),
        max_model_len: val(8192, "engine-source", "models.json bge-m3 max_context (model card: 8192 usable tokens)") },
      lane("standard", null, "The shared llm-d tier serves chat models only; embeddings run on a dedicated endpoint behind its Service."),
      { method: null, basis: basis("engine-source", "vllm.json speculative_config", "No decoding to speculate.") },
      val("bge-m3", "platform-choice", "api/app/products/inference/catalogue.py", "The catalogue's embedding model."),
      "vLLM serves encoder-only models with its pooling runner; the platform's serverless pool already serves bge-m3."),
  };
}

// ------------------------------------------------------------------ quantize.py

const LLM_COMPRESSOR = "0.15.0", COMPRESSED_TENSORS = "0.20.1";
const EXAMPLES_BASE = `https://github.com/vllm-project/llm-compressor/tree/${LLM_COMPRESSOR}/`;
const RECIPES: Record<string, Row> = {
  fp8: { scheme: "FP8_DYNAMIC", label: "FP8 W8A8 (dynamic per-token activations)", calibration: false, example: "FP8_DYNAMIC / FP8_BLOCK" },
  w8a8_int8: { scheme: "W8A8", label: "INT8 W8A8 (SmoothQuant + GPTQ)", calibration: true, example: "W8A8 INT8 (SmoothQuant + GPTQ)" },
  w4a16: { scheme: "W4A16", label: "INT4 weights, 16-bit activations (GPTQ, group 128)", calibration: true, example: "W4A16 (GPTQ)" },
  w4a16_awq: { scheme: "W4A16_ASYM", label: "INT4 weights, asymmetric (AWQ transform + QuantizationModifier)", calibration: true,
    example: "AWQ (W4A16_ASYM, also FP8_DYNAMIC/FP8_BLOCK/W4AFP8)" },
  nvfp4: { scheme: "NVFP4", label: "NVFP4 weights and activations (Blackwell)", calibration: true, example: "NVFP4 (W4A4 FP4)" },
};
const ONBOARDING: Record<string, string> = { fp8: "fp8", int8: "w8a8_int8", int4: "w4a16" };
const LM_EVAL_VERSION = "0.4.9";
const GATE_TASKS = [
  { name: "mmlu", metric: "acc,none", tolerance: 0.010, endpoint: "completions", num_fewshot: 5, output_type: "multiple_choice" },
  { name: "arc_challenge", metric: "acc_norm,none", tolerance: 0.015, endpoint: "completions", num_fewshot: 25, output_type: "multiple_choice" },
  { name: "hellaswag", metric: "acc_norm,none", tolerance: 0.010, endpoint: "completions", num_fewshot: 10, output_type: "multiple_choice" },
  { name: "truthfulqa_mc2", metric: "acc,none", tolerance: 0.015, endpoint: "completions", num_fewshot: 0, output_type: "multiple_choice" },
  { name: "gsm8k", metric: "exact_match,strict-match", tolerance: 0.020, endpoint: "completions", num_fewshot: 5, output_type: "generate_until" },
  { name: "ifeval", metric: "prompt_level_strict_acc,none", tolerance: 0.020, endpoint: "chat", num_fewshot: 0, output_type: "generate_until" },
];
const MAX_DIVERGENCE = 0.05;
const pyVal = (x: any) => (typeof x === "boolean" ? (x ? "True" : "False") : String(x));
const modDefault = (m: string, arg: string) => load("quantization").modifiers[m].args[arg].default;
const gptqArgs = () => `block_size=${pyVal(modDefault("GPTQModifier", "block_size"))}, dampening_frac=${pyVal(modDefault("GPTQModifier", "dampening_frac"))}, ` +
  `actorder="${String(modDefault("GPTQModifier", "actorder")).split(" ")[0]}"`;

function recipe(precision: string, modelId = "<model>", kvFp8 = false): Row {
  if (!(precision in RECIPES)) return { precision, recipe: null, reason: `No quantisation: the model is served at ${precision.toUpperCase()} as shipped.` };
  const r = RECIPES[precision], scheme = r.scheme, q = load("quantization");
  const samples = q.oneshot.args.num_calibration_samples.default;
  const kv = kvFp8 ? ',\n        kv_cache_scheme={"num_bits": 8, "type": "float", "strategy": "tensor", "dynamic": False, "symmetric": True}' : "";
  const imports = ["from llmcompressor import oneshot"];
  let body: string;
  if (precision === "fp8" || precision === "nvfp4") {
    imports.push("from llmcompressor.modifiers.quantization import QuantizationModifier");
    body = `recipe = [\n    QuantizationModifier(targets="Linear", scheme="${scheme}", ignore=["lm_head"]${kv}),\n]`;
  } else if (precision === "w8a8_int8") {
    imports.push("from llmcompressor.modifiers.gptq import GPTQModifier", "from llmcompressor.modifiers.transform.smoothquant import SmoothQuantModifier");
    body = `recipe = [\n    SmoothQuantModifier(smoothing_strength=${pyVal(modDefault("SmoothQuantModifier", "smoothing_strength"))}),\n` +
      `    GPTQModifier(targets="Linear", scheme="${scheme}", ignore=["lm_head"], ${gptqArgs()}${kv}),\n]`;
  } else if (precision === "w4a16") {
    imports.push("from llmcompressor.modifiers.gptq import GPTQModifier");
    body = `recipe = [\n    GPTQModifier(targets="Linear", scheme="${scheme}", ignore=["lm_head"], ${gptqArgs()}${kv}),\n]`;
  } else {
    imports.push("from llmcompressor.modifiers.quantization import QuantizationModifier", "from llmcompressor.modifiers.transform.awq import AWQModifier");
    body = `recipe = [\n    AWQModifier(duo_scaling=${pyVal(modDefault("AWQModifier", "duo_scaling"))}, n_grid=${pyVal(modDefault("AWQModifier", "n_grid"))}),\n` +
      `    QuantizationModifier(targets="Linear", scheme="${scheme}", ignore=["lm_head"]${kv}),\n]`;
  }
  const needsData = r.calibration || kvFp8;
  const call = needsData ? `oneshot(model=MODEL_ID, recipe=recipe, dataset=CALIBRATION_DATASET, num_calibration_samples=${samples},\n        output_dir=OUTPUT_DIR)`
    : "oneshot(model=MODEL_ID, recipe=recipe, output_dir=OUTPUT_DIR)";
  const text = [...imports, "", `MODEL_ID = "${modelId}"`, `OUTPUT_DIR = "<model-store>/<model>-${scheme.toLowerCase()}"`,
    ...(needsData ? ['CALIBRATION_DATASET = "<public calibration set, e.g. the examples\' perfectblend>"'] : []), "", body, call, ""].join("\n");
  const ex = q.examples[r.example];
  const notes: string[] = [];
  if (precision === "w8a8_int8") notes.push("smoothing_strength 0.5 is llm-compressor's default; SmoothQuant (2211.10438 p5) found 0.5 best for " +
    "OPT and BLOOM only, 0.6-0.9 for Llama-2/Mistral/Mixtral/Falcon (p7), and llm-compressor's INT8 example uses 0.8: sweep it and keep the value that passes the gate.");
  if (precision === "w4a16_awq") notes.push("AWQModifier is a transform in 0.15.0: it only rescales channels and must be paired with " +
    "QuantizationModifier or GPTQModifier, which carries scheme, targets and ignore.");
  if (!r.calibration) notes.push("FP8_DYNAMIC quantises activations per token at run time: no calibration data.");
  if (kvFp8) notes.push("kv_cache_scheme calibrates k/v scales from data; serve with --kv-cache-dtype fp8 to use them.");
  notes.push("vLLM reads the compressed-tensors checkpoint's quantization_config itself: deploy it without --quantization.");
  return { precision, scheme, label: r.label, tool: `llm-compressor ${LLM_COMPRESSOR}`, compressed_tensors: COMPRESSED_TENSORS,
    calibration_data: needsData, recipe: text, example: { path: ex.path, url: EXAMPLES_BASE + ex.path, source: ex.source },
    defaults: { num_calibration_samples: samples, ...(["w8a8_int8", "w4a16"].includes(precision) ? { block_size: modDefault("GPTQModifier", "block_size"),
      dampening_frac: modDefault("GPTQModifier", "dampening_frac"), actorder: "static" } : {}) },
    basis: { kind: "engine-source", ref: "quantization.json modifiers / preset_schemes / oneshot", note: "" }, notes };
}

function evalPlan(endpoint = "https://<endpoint>", model = "<served-model-name>", tokenizer = "<hugging-face-tokenizer>"): Row {
  const ev = load("evaluation");
  const tasks = GATE_TASKS.map((t) => {
    const chat = t.endpoint === "chat";
    const url = `${endpoint.replace(/\/+$/, "")}/v1/${chat ? "chat/completions" : "completions"}`;
    const mt = chat ? "local-chat-completions" : "local-completions";
    const args = `model=${model},base_url=${url}` + (chat ? "" : `,tokenizer=${tokenizer}`);
    return { ...t, model_type: mt, base_url: url, command: `lm_eval --model ${mt} --model_args ${args} --tasks ${t.name} --num_fewshot ${t.num_fewshot}` +
      (chat ? " --apply_chat_template" : "") + " --output_path <dir> --log_samples" };
  });
  const oc = ev.openai_compatible_endpoint;
  return { tool: `lm-evaluation-harness ${LM_EVAL_VERSION}`, tasks, max_divergence: MAX_DIVERGENCE,
    divergence_applies_to: GATE_TASKS.filter((t) => t.output_type === "generate_until").map((t) => t.name),
    run: "perf/lm_eval/run.sh <dir> (baseline, then candidate); perf/lm_eval/compare.py <baseline> <candidate>",
    notes: [
      `base_url is the full URL including /v1/completions or /v1/chat/completions: lm-eval posts to it as given (${oc.models["local-completions"].source}).`,
      `local-chat-completions cannot run log-likelihood (multiple-choice) tasks; those use local-completions (${oc.models["local-chat-completions"].source}).`,
      `truthfulqa_mc2 fixes num_fewshot 0 in its own YAML, so a --num_fewshot is ignored for it (${ev.num_fewshot_rules.override.source}).`,
      "Output divergence is checked on generate_until tasks only: multiple-choice samples log per-choice " +
        `log-likelihood floats (${oc.samples_contents.source}).`,
      "The run stores scores only; --log_samples files stay on the runner and hold public benchmark documents."] };
}

// ------------------------------------------------------------------ recommend.py

const SPEC_MAX_CONCURRENCY = 32, SYNCHRONOUS_CONCURRENCY = 2, PLANNING_UTILISATION = 0.5;
const GENERATIVE_TASKS = new Set(["chat", "reasoning", "vision"]);
class OptimiserError extends Error { constructor(public code: string, message: string) { super(message); } }

function taskOf(modelId: string): [string, string] {
  for (const [name, , , desc] of LIBRARY_CATALOGUE)
    if (name === modelId) return [desc.toLowerCase().includes("reasoning") ? "reasoning" : desc.toLowerCase().includes("image") ? "vision" : "chat", "library"];
  if (modelId in CATALOGUE_PROVENANCE) return [(CATALOGUE_PROVENANCE[modelId].card as Row).task ?? "chat", "catalogue"];
  for (const row of D.NIM_RAW) if (row[0] === modelId) return [row[3], "nim"];
  return ["unknown", "unknown"];
}

function catalogueModels(): Row[] {
  const library = new Set(LIBRARY_CATALOGUE.map((c) => c[0]));
  const out: Row[] = [];
  for (const [mid, m] of Object.entries(load("models").models as Record<string, Row>)) {
    if (mid.includes("/") && library.has(mid.split("/").slice(1).join("/"))) continue;
    const [task, s] = taskOf(mid);
    out.push({ id: mid, task, source: s, deployable_by_apply: s === "library", ...m });
  }
  return out;
}

const wants = (workload: string, task: string) =>
  workload === "embeddings" ? ["embedding", "embeddings", "rerank", "reranking"].includes(task) : GENERATIVE_TASKS.has(task);

function precisionFor(a: Row, gpu: string, concurrency: number, workload: string): [string, Row] {
  if (workload === "embeddings") return ["bf16", basis("platform-choice", "2411.02355 covers generative LLMs only", "Embedding models are small; served as shipped.")];
  if ((a.quantization || {}).quant_method === "mxfp4")
    return ["mxfp4", basis("engine-source", `models.json ${a.id} quantization`, "Ships its MoE experts in MXFP4; served as shipped (vLLM quantization mxfp4).")];
  if (!FP8_GPUS.has(gpu)) return ["w8a8_int8", basis("paper", "2411.02355", "No FP8 Tensor Cores: INT8 W8A8 (SmoothQuant, " +
    "2211.10438) keeps continuous-batching throughput at 1-3% per-task loss.")];
  if (concurrency <= SYNCHRONOUS_CONCURRENCY) return ["w4a16", basis("paper", "2411.02355", `Expected concurrency ${concurrency.toFixed(1)} is near-` +
    "synchronous: W4A16 is the most cost-efficient there (p1); recovery >= 96.9% (TruthfulQA, 8B, p5).")];
  return ["fp8", basis("paper", "2411.02355", `Continuous batching (about ${concurrency.toFixed(0)} requests in ` +
    "flight) on Hopper/Blackwell: W8A8 dominates (p1) and FP8 W8A8 is essentially lossless (p2).")];
}

function engineBatchedDefault(gpu: string): number {
  const gib = D.GPU_MEMORY_GB[gpu] * 1e9 / 2 ** 30;
  return gib >= 160 ? 16384 : gib >= 70 ? 8192 : 2048;
}

function resolveFlags(p: Row, a: Row, gpu: string, sized: Row, context: number | null): Row[] {
  const out: Row[] = [], f = p.flags, vf = load("vllm").args;
  const add = (name: string, value: any, b: Row, rendered = true, note: string | null = null) =>
    out.push({ name, flag: vf[name].flag.split(" ")[0], value, rendered, basis: note === null ? b : { ...b, note: `${b.note} ${note}`.trim() } });
  const seqs = f.max_num_seqs.value, cap = sized.max_concurrent;
  if (cap != null && cap < seqs) add("max_num_seqs", Math.max(1, cap), f.max_num_seqs.basis, true,
    `Capped from ${seqs} at the ${cap} sequences of ${sized.avg_context} tokens the KV budget holds.`);
  else add("max_num_seqs", seqs, f.max_num_seqs.basis);
  const bt = f.max_num_batched_tokens;
  if (bt.value === null) add("max_num_batched_tokens", engineBatchedDefault(gpu), bt.basis, false);
  else add("max_num_batched_tokens", 2 * engineBatchedDefault(gpu), bt.basis);
  for (const k of ["enable_chunked_prefill", "enable_prefix_caching"]) add(k, f[k].value, f[k].basis, f[k].value !== null);
  add("kv_cache_dtype", f.kv_cache_dtype.value, f.kv_cache_dtype.basis, f.kv_cache_dtype.value !== null);
  const ml = f.max_model_len, modelMax = a.max_context || 32768;
  const want = context || (ml.value === "model" ? modelMax : ml.value);
  add("max_model_len", Math.min(Math.trunc(want), Math.trunc(modelMax)), !context ? ml.basis
    : basis("platform-choice", "request context", "The context asked for, capped at the model's maximum."),
    true, want > modelMax ? `Capped at the model's ${modelMax}.` : null);
  return out;
}
const flagValue = (flags: Row[], name: string) => flags.find((x) => x.name === name)!.value;

function trtllmExport(o: { model: string; tp: number; flags: Row[]; prefixCaching: boolean; spec: Row | null; workload: string }): Row {
  const t = load("trtllm"), a = t.args;
  const kvDtype = flagValue(o.flags, "kv_cache_dtype");
  const policy = o.workload === "batch" ? "MAX_UTILIZATION" : t.capacity_scheduler_policies_default;
  const cfg: Row = { max_batch_size: flagValue(o.flags, "max_num_seqs"), max_num_tokens: flagValue(o.flags, "max_num_batched_tokens"),
    max_seq_len: flagValue(o.flags, "max_model_len"), tensor_parallel_size: o.tp, enable_chunked_prefill: true,
    kv_cache_config: { free_gpu_memory_fraction: a["kv_cache_config.free_gpu_memory_fraction"].default, enable_block_reuse: o.prefixCaching,
      dtype: a["kv_cache_config.dtype"].choices.includes(kvDtype) ? kvDtype : "auto" },
    scheduler_config: { capacity_scheduler_policy: policy } };
  if (o.spec?.method === "ngram") cfg.speculative_config = { decoding_type: "NGram", max_draft_len: o.spec.num_speculative_tokens };
  else if (o.spec?.method === "eagle3") cfg.speculative_config = { decoding_type: "Eagle3", max_draft_len: o.spec.num_speculative_tokens,
    speculative_model: o.spec.draft_model || "<eagle3 draft head>" };
  const cmd = `trtllm-serve ${o.model} --backend pytorch --tp_size ${o.tp} --max_batch_size ${cfg.max_batch_size} ` +
    `--max_num_tokens ${cfg.max_num_tokens} --max_seq_len ${cfg.max_seq_len} ` +
    `--kv_cache_free_gpu_memory_fraction ${cfg.kv_cache_config.free_gpu_memory_fraction} --extra_llm_api_options extra_llm_api_options.yaml`;
  const keys = ["max_batch_size", "max_num_tokens", "max_seq_len", "tensor_parallel_size", "enable_chunked_prefill", "kv_cache_config.free_gpu_memory_fraction",
    "kv_cache_config.enable_block_reuse", "kv_cache_config.dtype", "scheduler_config.capacity_scheduler_policy", "speculative_config",
    "extra_llm_api_options", "backend"];
  return { status: "export only — not deployable by this platform yet (NIM objects hardcode engine vllm)", engine: engineVersion("trtllm"),
    extra_llm_api_options: cfg, yaml: toYaml([cfg]), command: cmd, sources: Object.fromEntries(keys.map((k) => [k, a[k].source])),
    notes: ["free_gpu_memory_fraction is TensorRT-LLM's default 0.9 of the memory free after the weights load, " +
      "not vLLM's share of the whole GPU: the KV budget differs from the vLLM sizing above.",
      "enable_chunked_prefill is off by default in TensorRT-LLM (llm_args.py:4994); set on to match vLLM.",
      `capacity_scheduler_policy ${policy}: ` + (policy === "MAX_UTILIZATION" ? "MAX_UTILIZATION packs more requests and may pause some (batch)."
        : "the engine default, which never evicts a started request."),
      "Medusa and Lookahead decoding are removed at v1.3.0; NGram, Eagle3, MTP and draft-target remain.",
      "Reading a compressed-tensors checkpoint with TensorRT-LLM is not verified here."] };
}

function price(orgId: string, gpu: string, gpus: number, tps: number | null): Row {
  const p = A.priceFor(orgId, `gpu.${gpu}.serving`);
  if (p.pricing_unit !== "GPU-hour" || p.unit_price <= 0)
    return { gpu_hour_rate: null, currency: p.currency, monthly: null, cost_per_mtok: null, reason: `The rate card has no GPU-hour price for ${gpu} serving` };
  const out: Row = { gpu_hour_rate: D.money(p.unit_price), currency: p.currency, sku: p.sku, monthly: (p.unit_price * gpus * D.HOURS_PER_MONTH).toFixed(2),
    cost_per_mtok: null, reason: null, utilisation: PLANNING_UTILISATION };
  if (!tps) { out.reason = "No output-token throughput to divide by (embeddings generate no tokens)"; return out; }
  out.cost_per_mtok = (p.unit_price * gpus / (tps * 3600 * PLANNING_UTILISATION / 1_000_000)).toFixed(4);
  out.basis = "GPU-hour rate (BillingAdapter) x GPUs / (estimated output tokens per second x 3600 x 50% " +
    "utilisation / 10^6), as perf/economics/cost_per_mtok.py; estimate until GuideLLM run";
  return out;
}

function option(orgId: string, a: Row, o: { gpu: string; precision: string; load: Row; concurrency: number; maxNumSeqs: number; minTp?: number }): Row | null {
  const ctx = o.load.prompt_tokens + o.load.output_tokens;
  let s: Row | null;
  if (encoderOnly(a)) {
    s = size(a, { gpu: o.gpu, precision: o.precision, tp: 1, avgContext: ctx });
    if (!s.fits && s.kv_bytes_per_token == null && s.weights_gb > D.GPU_MEMORY_GB[o.gpu]) return null;
  } else {
    s = choose(a, { gpu: o.gpu, precision: o.precision, avgContext: ctx, target: Math.min(Math.ceil(o.concurrency), o.maxNumSeqs) });
    if (!s) return null;
    const minTp = o.minTp ?? 1;
    if (s.tp < minTp) {
      const bigger = tpOrder(a).filter((t) => t >= minTp).map((t) => size(a, { gpu: o.gpu, precision: o.precision, tp: t, avgContext: ctx })).filter((b) => b.fits);
      if (bigger.length) s = bigger[0];
    }
  }
  const r = replicas({ a, sized: s!, gpu: o.gpu, rpm: o.load.requests_per_minute, promptTokens: o.load.prompt_tokens, outputTokens: o.load.output_tokens,
    concurrency: o.concurrency, maxNumSeqs: o.maxNumSeqs });
  const gpus = r.replicas * s!.gpus;
  const tput = o.load.output_tokens > 0 ? r.throughput_tokens_per_second : null;
  return { gpu: o.gpu, precision: o.precision, sizing: { ...s, ...r, gpu_count: gpus }, cost: price(orgId, o.gpu, gpus, tput) };
}

const summary = (o: Row, why: string): Row => {
  const s = o.sizing;
  return { why, gpu: o.gpu, precision: o.precision, tp: s.tp, replicas: s.replicas, gpu_count: s.gpu_count, max_concurrent: s.max_concurrent,
    kv_budget_gb: s.kv_budget_gb, cost: o.cost };
};
function cheaper(a: Row, b: Row): boolean {
  const ca = a.cost.cost_per_mtok || a.cost.monthly, cb = b.cost.cost_per_mtok || b.cost.monthly;
  if (ca == null || cb == null) return a.sizing.gpu_count < b.sizing.gpu_count;
  return Number(ca) < Number(cb);
}

export function recommend(orgId: string, body: Row): Row {
  const workload = body.workload, p = presets()[workload];
  const load_ = { requests_per_minute: body.rpm || p.load.requests_per_minute, prompt_tokens: body.prompt_tokens || p.load.prompt_tokens,
    output_tokens: body.output_tokens != null ? body.output_tokens : p.load.output_tokens };
  const over = body.slo || {};
  const slo = { ttft_p95_ms: over.ttft_p95_ms || p.slo.ttft_p95_ms, itl_p95_ms: over.itl_p95_ms || p.slo.itl_p95_ms,
    basis: !body.slo ? p.slo.basis : basis("platform-choice", "request", "Objective given by the caller.") };
  const concurrency = expectedConcurrency(load_.requests_per_minute, load_.output_tokens, slo.ttft_p95_ms || DEFAULT_SLO.ttft_ms, slo.itl_p95_ms || DEFAULT_SLO.itl_ms);
  const warnings: string[] = [];
  const modelId = body.model || p.default_model.value;
  const a = modelArch(modelId);
  if (!a) throw new OptimiserError("unknown_model", `${modelId} is not in the optimiser's model facts (models.json)`);
  if (!known(a)) throw new OptimiserError("unknown_model", `${a.id}: attention shape not recorded (no config.json), so it cannot be sized`);
  const [task, source] = taskOf(a.id);
  if (!wants(workload, task)) throw new OptimiserError("model_not_for_workload", `${a.id} is a ${task} model; the ${workload} workload needs ` +
    (workload === "embeddings" ? "an embedding model" : "a generative (chat) model"));
  const gpus = body.gpu ? [body.gpu] : gpuList();
  const maxSeqs = p.flags.max_num_seqs.value;
  const options: Row[] = [];
  for (const g of gpus) {
    const [prec, pb] = precisionFor(a, g, concurrency, workload);
    const o = option(orgId, a, { gpu: g, precision: prec, load: load_, concurrency, maxNumSeqs: maxSeqs });
    if (o) { o.precision_basis = pb; options.push(o); }
  }
  if (!options.length) throw new OptimiserError("does_not_fit", `${a.id} does not fit ${gpus.join(", ")} with up to 8 GPUs per replica`);
  let best = options[0];
  for (const o of options.slice(1)) if (cheaper(o, best)) best = o;
  const gpu = best.gpu, prec = best.precision, s = best.sizing;
  const gpuBasis = basis("platform-choice", body.gpu ? "request" : "BillingAdapter rate card", body.gpu ? "The GPU asked for."
    : `The GPU type with the lowest estimated cost per million output tokens among ${options.map((o) => o.gpu).join(", ")} (rates from the BillingAdapter).`);
  const flags = resolveFlags(p, a, gpu, s, body.context ?? null);
  if (flagValue(flags, "max_model_len") < s.avg_context)
    warnings.push(`max_model_len ${flagValue(flags, "max_model_len")} is below the average request (${s.avg_context} tokens).`);
  let spec: Row;
  if (p.speculative.method && !encoderOnly(a)) {
    spec = concurrency > SPEC_MAX_CONCURRENCY ? { method: null, basis: basis("paper", "2503.01840", `Off: about ${concurrency.toFixed(0)} requests ` +
      `in flight is above ${SPEC_MAX_CONCURRENCY}; EAGLE-3 measured 1.38x at batch 64 against up to 6.5x at low batch (p1), so the benefit shrinks with batch size.`) }
      : { method: p.speculative.method, num_speculative_tokens: p.speculative.num_speculative_tokens, prompt_lookup_min: 2, prompt_lookup_max: 5,
        basis: p.speculative.basis };
  } else spec = { method: null, basis: p.speculative.basis };
  const native = prec === "bf16" || prec === "mxfp4";
  const q: Row = { precision: prec, basis: best.precision_basis, recipe: native ? null : recipe(prec, a.hf_repo || a.id),
    eval_plan: !native && workload !== "embeddings" ? evalPlan() : null };
  if (!native && source === "library") {
    const back = Object.fromEntries(Object.entries(ONBOARDING).map(([k, v]) => [v, k]));
    q.onboarding = Object.values(ONBOARDING).includes(prec)
      ? `Run it through the onboarding pipeline (POST /v1/inference/onboarding, quantisation ${back[prec] ?? "fp8"})`
      : "No onboarding choice runs this recipe yet";
  }
  if (prec === "fp8") q.serving_note = "The chart can also quantise BF16 weights to FP8 at load (--quantization fp8, no " +
    "calibration); a calibrated FP8_DYNAMIC checkpoint from the recipe needs no flag.";
  warnings.push(...kvNotes(a, s.tp));
  if (a.params_active_b) warnings.push(`Mixture of experts: memory sized on all ${a.params_total_b}B parameters, speed estimated on the ${a.params_active_b}B active.`);
  if (source !== "library") warnings.push(`${a.id} is not in the model library, so POST /v1/optimiser/apply cannot deploy it ` +
    `(${source === "nim" ? "NIM catalogue: deploy it as a NIM" : "serverless catalogue"}).`);
  if (!["bf16", "fp8", "mxfp4"].includes(prec)) warnings.push(`${prec.toUpperCase()} needs a quantised checkpoint first (recipe below, then the lm-eval gate).`);
  if (best.cost.cost_per_mtok == null && best.cost.reason) warnings.push(`Price: ${best.cost.reason}.`);
  warnings.push("Throughput and replica counts are estimates until a GuideLLM run on the hardware (perf/guidellm).");
  const rec: Row = {
    engine: { ...engineVersion("vllm"), basis: p.engine.basis, options: p.engine.options },
    model: { id: a.id, source, basis: !body.model ? p.default_model.basis : basis("platform-choice", "request", "The model asked for.") },
    gpu: { value: gpu, basis: gpuBasis }, precision: { value: prec, basis: best.precision_basis }, flags, speculative: spec,
    sizing: { gpu, tp: s.tp, replicas: s.replicas, gpu_count: s.gpu_count, weights_gb: s.weights_gb, kv_budget_gb: s.kv_budget_gb,
      tokens_held: s.tokens_held, max_concurrent: s.max_concurrent, kv_bytes_per_token: s.kv_bytes_per_token, gpu_memory_utilization: s.gpu_memory_utilization,
      activation_reserve_gb_per_gpu: s.activation_reserve_gb_per_gpu, avg_context: s.avg_context, expected_concurrency: Number(concurrency.toFixed(1)),
      replicas_by_throughput: s.by_throughput, replicas_by_concurrency: s.by_concurrency,
      throughput_tokens_per_second: load_.output_tokens ? s.throughput_tokens_per_second : null, throughput_basis: s.throughput_basis,
      basis: basis("engine-source", "vllm.json kv_bytes_formula; vllm/v1/worker/gpu_worker.py:837-849",
        `KV budget at the chart's gpu_memory_utilization ${s.gpu_memory_utilization} less a ${ACTIVATION_RESERVE_GB} GB per-GPU reserve (platform assumption); ` +
        "concurrency by Little's law at the objective (platform estimate).") },
    cost: best.cost, gateway: p.gateway, quantization: q,
    trtllm_export: encoderOnly(a) ? null : trtllmExport({ model: a.hf_repo || a.id, tp: s.tp, flags,
      prefixCaching: Boolean(flagValue(flags, "enable_prefix_caching")), spec, workload }),
  };
  const alts: Row = { latency_optimised: null, cost_optimised: null };
  if (!encoderOnly(a) && s.tp < 8) {
    const latPrec = FP8_GPUS.has(gpu) && prec !== "mxfp4" ? "fp8" : prec;
    const o = option(orgId, a, { gpu, precision: latPrec, load: load_, concurrency, maxNumSeqs: maxSeqs, minTp: s.tp * 2 });
    if (o && o.sizing.tp > s.tp) alts.latency_optimised = summary(o, `Tensor parallel ${o.sizing.tp} instead of ${s.tp}: each token's ` +
      "matrix work is split across more GPUs, lowering ITL; costs more GPUs (estimate until GuideLLM run).");
  }
  if (!encoderOnly(a) && prec !== "mxfp4") {
    const cheap: Row[] = [];
    for (const g of gpuList()) {
      const o = option(orgId, a, { gpu: g, precision: FP4_GPUS.has(g) ? "nvfp4" : "w4a16", load: load_, concurrency, maxNumSeqs: maxSeqs });
      if (o) cheap.push(o);
    }
    if (cheap.length) {
      let c = cheap[0];
      for (const o of cheap.slice(1)) if (cheaper(o, c)) c = o;
      const note = c.precision === "nvfp4" ? "NVFP4 (Blackwell FP4): accuracy is not covered by 2411.02355; gate it with lm-eval."
        : "W4A16: rivals 8-bit quality (2411.02355 p1) but loses to W8A8 under heavy continuous batching.";
      const alt = summary(c, `4-bit weights on ${c.gpu}: ${note}`);
      alt.gateway_tier = workload !== "batch" ? "background" : "batch";
      alt.quantization = recipe(c.precision, a.hf_repo || a.id);
      alts.cost_optimised = alt;
    }
  }
  const candidates: Row[] = [];
  for (const m of catalogueModels()) {
    if (!wants(workload, m.task)) continue;
    const entry: Row = { id: m.id, task: m.task, source: m.source, deployable_by_apply: m.deployable_by_apply, attention: m.attention ?? null,
      params_b: m.params_total_b ?? null, active_params_b: m.params_active_b ?? null, max_context: m.max_context ?? null, kv_bytes_per_token: null,
      fits: false, reason: null };
    if (!known(m)) { entry.reason = "Attention shape not recorded (no config.json)"; candidates.push(entry); continue; }
    const [mp] = precisionFor(m, gpu, concurrency, workload);
    const o = option(orgId, m, { gpu, precision: mp, load: load_, concurrency, maxNumSeqs: maxSeqs });
    entry.kv_bytes_per_token = encoderOnly(m) ? null : kvBytesPerToken(m, 1, D.KV_CACHE_DTYPE);
    entry.kv_cache_dtype = encoderOnly(m) ? null : D.KV_CACHE_DTYPE;
    if (!o) entry.reason = `Does not fit 8 ${gpu} GPUs at ${mp.toUpperCase()} with a ${load_.prompt_tokens + load_.output_tokens}-token sequence`;
    else Object.assign(entry, { fits: true, precision: mp, tp: o.sizing.tp, replicas: o.sizing.replicas, max_concurrent: o.sizing.max_concurrent,
      reason: `Fits at ${mp.toUpperCase()}, tensor parallel ${o.sizing.tp}` });
    if (m.max_context && m.max_context < load_.prompt_tokens + load_.output_tokens)
      Object.assign(entry, { fits: false, reason: `Context ${m.max_context} is shorter than the request` });
    candidates.push(entry);
  }
  return { workload, load: load_, slo, candidates, recommended: rec, alternatives: alts, warnings,
    verified_against: [...sources("vllm"), ...sources("sglang"), ...sources("trtllm"), ...sources("quantization"), ...sources("evaluation"),
      ...sources("gateway").slice(0, 3)] };
}

// ------------------------------------------------------------------ routes.py

const SloIn = obj({ ttft_p95_ms: opt(int({ ge: 10, le: 600_000 })), itl_p95_ms: opt(int({ ge: 1, le: 10_000 })) }, { forbid: true });
const recommendFields = {
  workload: str({ pattern: `^(${WORKLOADS.join("|")})$` }),
  model: opt(str({ min: 2, max: 200, pattern: "^[A-Za-z0-9][\\w./-]*$" })),
  gpu: opt(str({ pattern: "^(H100|H200|B200)$" })),
  slo: opt(SloIn),
  rpm: opt(int({ ge: 1, le: 1_000_000 })),
  prompt_tokens: opt(int({ ge: 1, le: 1_000_000 })),
  output_tokens: opt(int({ ge: 0, le: 100_000 })),
  context: opt(int({ ge: 256, le: 524_288 })),
};
const RecommendIn = obj(recommendFields, { forbid: true });
const ApplyIn = obj({ ...recommendFields, name: str({ min: 2, max: 40, pattern: "^[a-z0-9][a-z0-9-]*$" }),
  tier: def(str({ pattern: "^(dedicated|shared)$" }), "dedicated") }, { forbid: true });

function run(orgId: string, body: Row): Row {
  const { name: _n, tier: _t, ...rest } = body; void _n; void _t;
  try { return recommend(orgId, rest); } catch (e) {
    if (e instanceof OptimiserError) deny(e.code, e.message, 422);
    throw e;
  }
}

export function register(R: Router) {
  R.get("/v1/optimiser/workloads", (r) => {
    P.currentUser(r);
    const p = presets();
    return { items: WORKLOADS.map((w) => p[w]), basis_kinds: [...KINDS] };
  });
  R.post("/v1/optimiser/recommend", (r) => {
    const user = P.currentUser(r); const pid = r.q("project_id"); const body = r.body(RecommendIn); r.check();
    const project = P.require(user, pid, "create", "inference");
    return { project_id: project.id, ...run(project.organisation_id, body) };
  });
  R.post("/v1/optimiser/apply", (r) => {
    const user = P.currentUser(r); const pid = r.q("project_id"); const body = r.body(ApplyIn); r.check();
    const project = P.require(user, pid, "create", "inference");
    const out = run(project.organisation_id, body);
    const rec = out.recommended;
    if (rec.model.source !== "library") deny("not_deployable", `${rec.model.id} is not in the model library; apply deploys library models with vLLM`, 422);
    const prec = rec.precision.value;
    if (!["bf16", "fp8", "mxfp4"].includes(prec)) deny("quantise_first", `The recommendation is ${prec.toUpperCase()}: quantise with the recipe and pass the lm-eval ` +
      "gate (onboarding pipeline) first, then deploy the quantised version", 422);
    const version = D.catalogueVersion(rec.model.id);
    if (!version) deny("not_deployable", `${rec.model.id} has no approved library version`, 422);
    const flags = Object.fromEntries(rec.flags.filter((f: Row) => f.rendered).map((f: Row) => [f.name, f.value]));
    const engine: Row = Object.fromEntries(["max_num_seqs", "max_num_batched_tokens", "kv_cache_dtype", "max_model_len"].map((k) => [k, flags[k] ?? null]));
    const spec = rec.speculative;
    const speculative = spec.method && body.tier === "dedicated" ? { method: spec.method, num_speculative_tokens: spec.num_speculative_tokens, draft_model: null } : null;
    const d = D.createDeployment(user, project.id, { project_id: null, name: body.name, source: { kind: "model_version", id: version!.id }, tier: body.tier,
      load: { requests_per_minute: out.load.requests_per_minute, prompt_tokens: out.load.prompt_tokens, output_tokens: out.load.output_tokens },
      gpu_type: rec.gpu.value, precision: prec, speculative, engine_settings: engine });
    P.audit(user, "optimiser.apply", d.id, { after: { workload: body.workload, model: rec.model.id, gpu_type: rec.gpu.value, precision: prec,
      tier: body.tier, engine_settings: Object.fromEntries(Object.entries(engine).filter(([, v]) => v !== null)),
      speculative: speculative ? speculative.method : null } });
    return { deployment: d, recommendation: rec };
  }, 201);
}
