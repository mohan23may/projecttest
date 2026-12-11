// The mock systems behind the core adapters (app/adapters/*.py, MOCK mode): registry, serving, gateway, storage,
// training, evaluation, orchestration, metering and billing. Same timings and same deterministic results.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { HttpError, hexToken, iso, Row, uuid } from "./core";
import { b64, hmacSha256, randomBytes, sha256, sha256Bytes, utf8 } from "./hash";
import { ad, mclock } from "./state";

export const API_BASE = (globalThis as any).__ARTIFACT_API_URL__ ?? "https://api.cloud.example";
export const GATEWAY_URL = "https://gateway.cloud.example/v1";
export const DATASET_BUCKET = "console-datasets";
export const ARTIFACT_BUCKET = "console-artifacts";
export const DAY = 86400;

// ------------------------------------------------------------------ registry

export function registry() {
  return ad("registry", () => ({ models: {} as Record<string, any[]> }));
}
export function regCreateModel(name: string) { (registry().models[name] ??= []); }
export function regRegisterVersion(name: string, uri: string, tags: Row): number {
  const v = (registry().models[name] ??= []);
  v.push({ artifact_uri: uri, tags, stage: null });
  return v.length;
}
export function regSetStage(name: string, version: number, stage: string) {
  const v = registry().models[name] ?? [];
  if (version > 0 && version <= v.length) v[version - 1].stage = stage;
}

// ------------------------------------------------------------------ serving (MockServing)

export type ServingState = { endpoints: Record<string, any>; prefix_cache: Record<string, Set<string>>;
  counters: Map<string, Record<string, number>>; adapters: Record<string, Record<string, string>> };
export const serving = () => ad<ServingState>("serving", () => ({ endpoints: {}, prefix_cache: {}, counters: new Map(), adapters: {} }));

export function engineCount(labels: [string, string, string], nIn: number, cached: number, nOut: number) {
  const day = Math.floor(mclock() / DAY) * DAY;
  const k = JSON.stringify([...labels, day]);
  const s = serving();
  const c = s.counters.get(k) ?? { input_tokens: 0, cache_read_input_tokens: 0, output_tokens: 0 };
  c.input_tokens += nIn; c.cache_read_input_tokens += cached; c.output_tokens += nOut;
  s.counters.set(k, c);
}

export const PREFIX_BLOCK = 4;
export function engineRun(deployment: string, labels: [string, string, string], tokens: string[], nOut: number, cache = true,
  salt: string | null = null): number {
  let cached = 0;
  if (cache && tokens.length) {
    const store = (serving().prefix_cache[deployment] ??= new Set());
    let hits = true;
    let acc = salt ? "salt:" + salt + "\x1e" : "";       // a cache_salt goes into the first block's hash
    for (let end = PREFIX_BLOCK; end <= tokens.length; end += PREFIX_BLOCK) {
      acc += tokens.slice(end - PREFIX_BLOCK, end).join("\x1f") + "\x1e";
      const digest = sha256(acc);
      if (hits && store.has(digest)) cached = end;
      else { hits = false; store.add(digest); }
    }
    cached = Math.min(cached, tokens.length - 1);
  }
  engineCount(labels, tokens.length - cached, cached, nOut);
  return cached;
}

export function tokenCounters(orgId: string, start: number, end: number): Map<string, Record<string, number>> {
  const out = new Map<string, Record<string, number>>();
  for (const [k, c] of serving().counters) {
    const [org, project, resource, day] = JSON.parse(k);
    if (org !== orgId || !(start <= day && day < end)) continue;
    const key = JSON.stringify([project, resource]);
    const acc = out.get(key) ?? { input_tokens: 0, cache_read_input_tokens: 0, output_tokens: 0 };
    for (const [m, v] of Object.entries(c)) acc[m] += v;
    out.set(key, acc);
  }
  return out;
}

export function servingCreate(spec: Row): string {
  const id = "svc-" + hexToken(6);
  serving().endpoints[id] = { spec, routes: [], deleted: false, created: mclock(), deleted_at: null };
  return id;
}
export function servingSetRoutes(id: string, routes: Row[]) {
  if (routes.reduce((n, r) => n + r.traffic_percent, 0) !== 100) throw new Error("Routes must total 100 percent");
  serving().endpoints[id].routes = routes;
}
export function servingStatus(id: string): { state: string; replicas: number } {
  const ep = serving().endpoints[id];
  if (!ep || ep.deleted) return { state: "failed", replicas: 0 };
  return { state: "ready", replicas: ep.spec.min_replicas };
}
// Autoscaling bounds for an endpoint (programme A1.16); min 0 means scale to zero when idle.
export function servingScale(id: string, minReplicas: number, maxReplicas: number) {
  const s = serving() as Row;
  (s.calls ??= []).push(["scale", id, minReplicas, maxReplicas]);
}
export function servingDelete(id: string) {
  const ep = serving().endpoints[id];
  if (ep) { ep.deleted = true; ep.deleted_at = mclock(); }
}
export const VLLM_MAX_LORAS = 8, VLLM_MAX_LORA_RANK = 64;
export class LoraLimitError extends Error {}
export function loadAdapter(id: string, name: string, uri: string) {
  const ep = serving().endpoints[id];
  if (!ep || ep.deleted) throw new Error("deployment not found");
  const held = serving().adapters[id] ?? {};
  const max = (serving() as any).max_loras ?? VLLM_MAX_LORAS;
  if (!(name in held) && Object.keys(held).length >= max)
    throw new LoraLimitError(`${Object.keys(held).length} adapters are loaded; the deployment holds at most ${max}`);
  (serving().adapters[id] ??= {})[name] = uri;
}
export function unloadAdapter(id: string, name: string) { delete (serving().adapters[id] ?? {})[name]; }
export function loadedAdapters(id: string): Record<string, string> { return { ...(serving().adapters[id] ?? {}) }; }

// ------------------------------------------------------------------ gateway (MockGateway, control part)

export class GatewayError extends Error {
  constructor(public status: number, public code: string, message: string, public extra: Row = {}) { super(message); }
}

export type GatewayState = { keys: Record<string, any>; published: Record<string, any>; requests: Row[]; seen: Set<string>;
  [k: string]: any };
export const gateway = () => ad<GatewayState>("gateway", () => ({ keys: {}, published: {}, requests: [], seen: new Set() }));

const words = (s: string) => s.split(/\s+/).filter(Boolean);
export const ntokens = (s: string) => Math.max(1, words(s).length);

function urlsafe(bytes: Uint8Array): string {
  return b64(bytes).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function gwCreateKey(orgId: string, projectId: string, _name: string, scopes: string[]) {
  const secret = "sk-mock-" + urlsafe(randomBytes(24));
  const external_id = "key-" + hexToken(6);
  gateway().keys[external_id] = { hash: sha256(secret), organisation_id: orgId, project_id: projectId, scopes: [...scopes], revoked: false };
  return { external_id, secret };
}
export function gwRevokeKey(id: string) { const k = gateway().keys[id]; if (k) k.revoked = true; }
export function gwPublish(endpointId: string, url: string, modelName: string, orgId: string, projectId: string) {
  gateway().published[modelName] = { endpoint_id: endpointId, url, organisation_id: orgId, project_id: projectId };
}
export function gwUnpublish(endpointId: string) {
  const g = gateway();
  for (const [n, p] of Object.entries(g.published)) if (p.endpoint_id === endpointId) delete g.published[n];
  for (const [n, a] of Object.entries(g.adapters ?? {})) if ((a as any).endpoint_id === endpointId) delete g.adapters[n];
}

export function gwChat(modelName: string, messages: Row[]) {
  const g = gateway();
  if (!(modelName in g.published)) throw new GatewayError(404, "model_not_found", `No published endpoint for ${modelName}`);
  const prompt = messages.map((m) => String(m?.content ?? "")).join(" ");
  const reply = `Mock reply from ${modelName}.`;
  const target = g.published[modelName];
  const digest = sha256(prompt);
  const cached = g.seen.has(digest) ? ntokens(prompt) : 0;
  g.seen.add(digest);
  g.requests.push({ ts: mclock(), endpoint_id: target.endpoint_id, organisation_id: target.organisation_id,
    project_id: target.project_id, input_tokens: ntokens(prompt) - cached, cache_read_input_tokens: cached,
    output_tokens: ntokens(reply) });
  engineCount([target.organisation_id, target.project_id, target.endpoint_id], ntokens(prompt) - cached, cached, ntokens(reply));
  return { id: "chatcmpl-mock-" + hexToken(4), object: "chat.completion", model: modelName,
    choices: [{ index: 0, message: { role: "assistant", content: reply }, finish_reason: "stop" }],
    usage: { prompt_tokens: ntokens(prompt), completion_tokens: ntokens(reply), total_tokens: ntokens(prompt) + ntokens(reply) } };
}

// ------------------------------------------------------------------ storage (MockStorage)

export const storage = () => ad("storage", () => ({ objects: {} as Record<string, Uint8Array>, key: randomBytes(32) }));
export function storageSign(uri: string, expires: number): string { return hmacSha256(storage().key, `${uri}:${expires}`); }
export function uploadUrl(uri: string, seconds = 3600) {
  const expires = Math.floor(Date.now() / 1000) + seconds;
  const path = uri.replace(/^s3:\/\//, "");
  return { uri, url: `${API_BASE}/v1/dev/storage/${path}?expires=${expires}&signature=${storageSign(uri, expires)}`, expires_at: expires };
}
export const storagePut = (uri: string, data: Uint8Array) => { storage().objects[uri] = data; };
export const storageBytes = (uri: string): Uint8Array | undefined => storage().objects[uri];
export const storageSize = (uri: string): number | null => { const d = storage().objects[uri]; return d ? d.length : null; };

// ------------------------------------------------------------------ training (MockTraining: queued 2 s, running 8 s)

export const TRAIN_QUEUED = 2, TRAIN_RUNNING = 8;
export const training = () => ad("training", () => ({ jobs: {} as Record<string, any> }));
export const TERMINAL = ["succeeded", "failed", "cancelled"];

export function trainSubmit(spec: Row): string {
  const id = "train-" + hexToken(6);
  training().jobs[id] = { spec, submitted: mclock(), cancelled_at: null, fail: false, running: TRAIN_RUNNING };
  return id;
}

function trainPhase(j: Row): [string, number, number | null, number | null] {
  const now = j.cancelled_at || mclock();
  const start = j.submitted + TRAIN_QUEUED;
  const end = start + (j.running ?? TRAIN_RUNNING);
  if (now < start) return ["queued", now, null, null];
  if (now < end) return ["running", now, start, null];
  return ["done", now, start, end];
}

export type JobStatus = { state: string; gpu_seconds: number; artifact_uri: string | null; message: string | null;
  started_at: number | null; finished_at: number | null; metrics: Row };
const js = (state: string, o: Partial<JobStatus> = {}): JobStatus =>
  ({ state, gpu_seconds: 0, artifact_uri: null, message: null, started_at: null, finished_at: null, metrics: {}, ...o });

export function trainStatus(id: string): JobStatus {
  const j = training().jobs[id];
  if (!j) return js("failed", { message: "Unknown job" });
  const [phase, now, start, end] = trainPhase(j);
  const gpus = j.spec.gpu_count;
  if (j.cancelled_at !== null)
    return js("cancelled", { gpu_seconds: start ? Math.trunc((now - start) * gpus) : 0, started_at: start, finished_at: now });
  if (phase === "queued") return js("queued");
  if (phase === "running") return js("running", { gpu_seconds: Math.trunc((now - start!) * gpus), started_at: start,
    metrics: { step: trainStep(j), total_steps: trainTotal(j) } });
  const seconds = Math.trunc((j.running ?? TRAIN_RUNNING) * gpus);
  if (j.fail) return js("failed", { gpu_seconds: seconds, message: "Mock failure: loss diverged", started_at: start, finished_at: end });
  const pts = trainMetrics(id);
  const final = pts.length ? pts[pts.length - 1].loss : 0.42;
  return js("succeeded", { gpu_seconds: seconds, artifact_uri: j.spec.output_uri, started_at: start, finished_at: end,
    metrics: { final_loss: final, step: trainTotal(j), total_steps: trainTotal(j) } });
}

export function trainCancel(id: string) {
  const j = training().jobs[id];
  if (j && j.cancelled_at === null) j.cancelled_at = mclock();
}

// ---- monitoring (adapters/training.py mock_point, MockTraining.metrics and checkpoints): numbers only

export const METRIC_KEYS = ["epoch", "loss", "eval_loss", "learning_rate", "grad_norm", "tokens_per_second", "reward_mean", "reward_std",
  "reward_margin", "reward_accuracy", "kl", "step_time_s", "startup_s", "checkpoint_save_s", "restart_s"];
const noise = (jobId: string, step: number, key: string) => parseInt(sha256(`${jobId}:${step}:${key}`).slice(0, 6), 16) / 0xffffff - 0.5;
const rnd = (x: number, d: number) => Math.round(x * 10 ** d) / 10 ** d;
const g4 = (x: number) => Number(x.toPrecision(4));

export function mockPoint(spec: Row, step: number, total: number, withEval: boolean): Row {
  const x = step / Math.max(total, 1);
  const hp = spec.hyperparams ?? {};
  const lr0 = Number(hp.learning_rate ?? 2e-4), warm = Math.max(Number(hp.warmup_ratio ?? 0.1), 1e-9);
  const lr = lr0 * (x < warm ? x / warm : 0.5 * (1 + Math.cos(Math.PI * (x - warm) / (1 - warm))));
  const n = (k: string, a: number) => a * noise(spec.seed || spec.job_id, step, k);
  const p: Row = { step, epoch: rnd(x * Number(hp.epochs ?? 1), 3), learning_rate: g4(lr), grad_norm: rnd(0.35 + 1.1 * Math.exp(-5 * x) + n("g", 0.12), 4) };
  if (spec.objective === "dpo") {
    p.loss = rnd(0.25 + 0.443 * Math.exp(-3.2 * x) + n("l", 0.04), 4);
    p.reward_margin = rnd(3.1 * (1 - Math.exp(-3 * x)) + n("m", 0.25), 4);
    p.reward_accuracy = rnd(Math.min(1, 0.5 + 0.42 * (1 - Math.exp(-4 * x)) + n("a", 0.04)), 4);
  } else if (spec.objective === "rft") {
    p.loss = rnd(0.002 + n("l", 0.01), 5);
    p.reward_mean = rnd(0.21 + 0.53 * (1 - Math.exp(-2.6 * x)) + n("r", 0.05), 4);
    p.reward_std = rnd(0.32 - 0.12 * x + n("s", 0.03), 4);
    p.kl = rnd(0.001 + 0.028 * x + n("k", 0.002), 5);
  } else {
    const [a, b] = spec.objective === "pretrain" ? [2.6, 1.55] : [1.95, 0.52];
    p.loss = rnd(b + (a - b) * Math.exp(-4 * x) + n("l", 0.06), 4);
  }
  if (withEval && spec.objective !== "rft") p.eval_loss = rnd(p.loss + 0.05 + 0.12 * x ** 3 + n("e", 0.01), 4);
  return p;
}

export const checkpointBytes = (spec: Row) =>
  spec.method === "lora" ? Number((spec.hyperparams ?? {}).lora_rank ?? 16) * 2_621_440 : Math.trunc((spec.params_b || 8) * 2e9);

// adapters/training.py mock_timeline: start-up, checkpoint saves, one restart for long runs on 8+ GPUs, and the steps.
const saveSeconds = (spec: Row) => checkpointBytes(spec) / 1.5e9 + 4.0;

export function mockTimeline(spec: Row, total: number, running: number): Row {
  const first = spec.resume_step ?? 0;
  const steps = Math.max(total - first, 1);
  const every = Number((spec.hyperparams ?? {}).checkpoint_every_steps ?? 100);
  let saves = 0;
  for (let s = every; s <= total; s += every) if (s > first) saves++;
  let startup = Math.min(600.0, 0.05 * running);
  let save = saveSeconds(spec);
  const restartAt = spec.gpu_count >= 8 && steps >= 20 ? first + Math.floor((steps * 3) / 5) : null;
  const lost = restartAt !== null ? restartAt - Math.max(first, Math.floor(restartAt / every) * every) : 0;
  let restartFixed = restartAt !== null ? 0.5 * startup : 0.0;
  const fixed = startup + saves * save + restartFixed;
  const k = fixed > 0 ? Math.min(1.0, (0.5 * running) / fixed) : 1.0;
  startup *= k; save *= k; restartFixed *= k;
  let stepTime = Math.max(running - startup - saves * save - restartFixed, 1e-6) / (steps + lost);
  if (spec.training_seconds && total) {
    // A run as long as its estimate: steps at the sizing throughput (within 5% either way), and start-up takes the rest.
    const st = (spec.training_seconds / total) * (1 + 0.1 * noise(spec.seed || spec.job_id, 0, "mfu"));
    const rest = running - st * (steps + lost) - saveSeconds(spec) * saves - (restartAt !== null ? 60.0 : 0.0);
    if (rest >= 1.0) {
      stepTime = st; save = saveSeconds(spec); startup = rest;
      restartFixed = restartAt !== null ? 60.0 : 0.0;
    }
  }
  const hp = spec.hyperparams ?? {};
  const perStep = spec.training_tokens && total ? spec.training_tokens / total
    : Math.floor((Number(hp.batch_size ?? 16) * Math.min(Number(hp.max_seq_length ?? 2048), 1024)) / 2);
  return { startup_s: startup, save_s: save, step_time_s: stepTime, tokens_per_step: perStep, every, restart_at: restartAt,
    restart_s: restartFixed + lost * stepTime };
}

function mockTiming(spec: Row, step: number, t: Row, firstLogged: boolean): Row {
  const st = t.step_time_s * (1 + 0.06 * noise(spec.seed || spec.job_id, step, "st"));
  const out: Row = { step_time_s: rnd(st, 3), tokens_per_second: rnd(t.tokens_per_step / st, 1) };
  if (firstLogged) out.startup_s = rnd(t.startup_s, 1);
  if (step % t.every === 0) out.checkpoint_save_s = rnd(t.save_s, 1);
  if (step === t.restart_at) out.restart_s = rnd(t.restart_s, 1);
  return out;
}

export function trainSubmittedAt(id: string): number | null {
  const j = training().jobs[id];
  return j ? j.submitted : null;
}

const trainTotal = (j: Row) => Math.max(j.spec.total_steps || 10, (j.spec.resume_step ?? 0) + 1);
function trainStep(j: Row): number {
  const [phase, now, start] = trainPhase(j);
  const total = trainTotal(j), first = j.spec.resume_step ?? 0;
  if (phase === "queued" || start === null) return first;
  if (phase === "done" && !j.cancelled_at) return j.fail ? first + Math.floor((total - first) * 2 / 3) : total;
  const frac = Math.min(1, (now - start) / Math.max(j.running ?? TRAIN_RUNNING, 1e-9));
  return first + Math.trunc((total - first) * frac);
}
const withEval = (spec: Row) => !!(spec.validation_uri || spec.validation_split);

export function trainMetrics(id: string): Row[] {
  const j = training().jobs[id];
  if (!j) return [];
  const spec = j.spec, total = trainTotal(j), step = trainStep(j), first = spec.resume_step ?? 0;
  const every = Math.max(1, Math.floor(total / 60));
  const ckpt = Number((spec.hyperparams ?? {}).checkpoint_every_steps ?? 100);
  const t = mockTimeline(spec, total, j.running ?? TRAIN_RUNNING);
  const out: Row[] = [];
  for (let s = first + 1; s <= step; s++)
    if (s % every === 0 || s % ckpt === 0 || s === total || s === t.restart_at)
      out.push({ ...mockPoint(spec, s, total, withEval(spec) && (s % ckpt === 0 || s === total)), ...mockTiming(spec, s, t, out.length === 0) });
  return out;
}

export function trainCheckpoints(id: string): Row[] {
  const j = training().jobs[id];
  if (!j) return [];
  const spec = j.spec, total = trainTotal(j), step = trainStep(j);
  const every = Number((spec.hyperparams ?? {}).checkpoint_every_steps ?? 100);
  const steps: number[] = [];
  for (let s = every; s <= step; s += every) if (s > (spec.resume_step ?? 0)) steps.push(s);
  if (step === total && trainStatus(id).state === "succeeded" && !steps.includes(total)) steps.push(total);
  const base = spec.run_dir || spec.output_uri.slice(0, spec.output_uri.lastIndexOf("/"));
  const size = checkpointBytes(spec);
  return steps.map((s) => ({ step: s, uri: `${base}/checkpoints/checkpoint-${s}`, size_bytes: size,
    eval_loss: mockPoint(spec, s, total, withEval(spec)).eval_loss ?? null }));
}

export function trainLogs(id: string): string[] {
  const j = training().jobs[id];
  if (!j) return [];
  const spec = j.spec;
  const out = [`job ${spec.job_id}: ${spec.method} on ${spec.base_model}, ${spec.gpu_count} x ${spec.gpu_type}`, "queued, waiting for GPUs"];
  const st = trainStatus(id);
  if (st.state === "queued") return out;
  const total = trainTotal(j);
  if (spec.objective === "distillation") out.push(`teacher ${spec.teacher_model}: answering the prompts through the AI gateway batch API`);
  if (spec.resume_from) out.push(`resuming from ${spec.resume_from} at step ${spec.resume_step}`);
  const saved = new Map(trainCheckpoints(id).map((c) => [c.step, c.uri]));
  for (const p of trainMetrics(id)) {
    const extra = ["eval_loss", "reward_mean", "reward_margin"].filter((k) => k in p).map((k) => ` ${k} ${p[k]}`).join("");
    out.push(`step ${p.step}/${total} loss ${p.loss.toFixed(3)} lr ${Number(p.learning_rate.toPrecision(3))}${extra}`);
    if (saved.has(p.step)) { out.push(`checkpoint saved at step ${p.step}: ${saved.get(p.step)}`); saved.delete(p.step); }
  }
  if (st.state !== "running") out.push(`finished: ${st.state}` + (st.message ? ` (${st.message})` : ""));
  return out;
}

// ------------------------------------------------------------------ evaluation (MockEval: queued 1 s, running 4 s)

export const SUITES: Record<string, string[]> = { general: ["mmlu", "arc_challenge", "hellaswag"], reasoning: ["gsm8k"],
  truthfulness: ["truthfulqa_mc2"] };
export const EVAL_QUEUED = 1, EVAL_RUNNING = 4;
export const evals = () => ad("eval", () => ({ jobs: {} as Record<string, any>, lead: 0.02 }));

const r4 = (x: number) => Math.round(x * 10000) / 10000;
export function evalScore(task: string, uri: string): number {
  const h = parseInt(sha256(`${task}:${uri}`).slice(0, 8), 16);
  return r4(0.45 + (h % 300) / 1000);
}
export function evalSubmit(spec: Row): string {
  const id = "eval-" + hexToken(6);
  evals().jobs[id] = { spec, submitted: mclock(), lead: evals().lead, fail: false };
  return id;
}
export function evalStatus(id: string): { state: string; results: Row; message: string | null; started_at: number | null; finished_at: number | null } {
  const j = evals().jobs[id];
  const st = (state: string, o: Row = {}) => ({ state, results: {}, message: null, started_at: null, finished_at: null, ...o });
  if (!j) return st("failed", { message: "Unknown evaluation" });
  const now = mclock(), start = j.submitted + EVAL_QUEUED, end = start + EVAL_RUNNING;
  if (now < start) return st("queued");
  if (now < end) return st("running", { started_at: start });
  if (j.fail) return st("failed", { message: "Mock failure: harness crashed", started_at: start, finished_at: end });
  const baseline: Row = {}, candidate: Row = {};
  for (const t of j.spec.tasks) baseline[t] = evalScore(t, j.spec.baseline.artifact_uri);
  for (const [t, s] of Object.entries(baseline)) candidate[t] = r4(Math.min(1, Math.max(0, (s as number) + j.lead)));
  return st("succeeded", { results: { candidate, baseline }, started_at: start, finished_at: end });
}

export function judgeSubmit(spec: Row): string {
  const id = "judge-" + hexToken(6);
  evals().jobs[id] = { spec, submitted: mclock(), lead: evals().lead, fail: false, judge: true };
  return id;
}
export function judgeStatus(id: string) {
  const j = evals().jobs[id];
  const st = (state: string, o: Row = {}) => ({ state, results: {} as Row, message: null as string | null, started_at: null, finished_at: null, ...o });
  if (!j) return st("failed", { message: "Unknown judge run" });
  const now = mclock(), start = j.submitted + EVAL_QUEUED, end = start + EVAL_RUNNING;
  if (now < start) return st("queued");
  if (now < end) return st("running", { started_at: start });
  if (j.fail) return st("failed", { message: "Mock failure: judge unavailable", started_at: start, finished_at: end });
  const spec = j.spec, n = spec.max_prompts ?? 200;
  const h = parseInt(sha256(`${spec.candidate.artifact_uri}:${spec.judge_model}`).slice(0, 6), 16);
  const share = Math.min(0.95, Math.max(0.05, 0.5 + j.lead * 6 + (h % 100) / 1000));
  const ties = Math.trunc(n * 0.08);
  const wins = Math.round((n - ties) * share);
  const losses = n - ties - wins;
  return st("succeeded", { results: { n, wins, losses, ties, win_rate: r4((wins + ties / 2) / n), judge_model: spec.judge_model,
    position_swapped: true }, started_at: start, finished_at: end });
}

// ------------------------------------------------------------------ weights sources (adapters/weights.py MockHub)

export const hub = () => ad("hub", () => ({ repos: {} as Record<string, Record<string, Uint8Array>> }));
export function hubPut(repo: string, revision: string, files: Record<string, Uint8Array>) { hub().repos[`${repo}@${revision}`] = { ...files }; }
export function hubList(repo: string, revision: string): Row[] | null {
  const files = hub().repos[`${repo}@${revision}`];
  if (!files) return null;
  return Object.entries(files).map(([path, d]) => ({ path, size: d.length, sha256: path.endsWith(".safetensors") ? sha256(d) : null }));
}
export const hubRead = (repo: string, revision: string, path: string): Uint8Array | undefined => hub().repos[`${repo}@${revision}`]?.[path];

// ------------------------------------------------------------------ orchestration (MockOrchestration)

export const orch = () => ad("orchestration", () => ({ bare_metal: {} as Record<string, any> }));

// uuid5 (DNS namespace) for the Rafay ids the mock makes up.
function uuid5hex(name: string): string {
  const ns = new Uint8Array([0x6b, 0xa7, 0xb8, 0x10, 0x9d, 0xad, 0x11, 0xd1, 0x80, 0xb4, 0x00, 0xc0, 0x4f, 0xd4, 0x30, 0xc8]);
  const data = utf8(name);
  const buf = new Uint8Array(ns.length + data.length);
  buf.set(ns); buf.set(data, ns.length);
  // uuid5 uses SHA-1; the mock only needs a stable id, so SHA-256 stands in (ids are opaque to every client).
  const h = sha256Bytes(buf).slice(0, 16);
  h[6] = (h[6] & 0x0f) | 0x50; h[8] = (h[8] & 0x3f) | 0x80;
  return Array.from(h, (x) => x.toString(16).padStart(2, "0")).join("");
}
export const orchCreateOrg = (name: string) => "rafay-org-" + uuid5hex(name).slice(0, 8);
export const orchCreateProject = (orgId: string, name: string) => "rafay-proj-" + uuid5hex(`${orgId}/${name}`).slice(0, 8);
export const orchCreateCluster = (orgId: string, name: string) => "rafay-cluster-" + uuid5hex(`${orgId}/${name}`).slice(0, 8);

export function orchAllocate(orgId: string, projectId: string, allocationId: string, gpuType: string, nodes: number,
                             hostIds: string[] | null, term = "on_demand"): string {
  const external = "rafay-bm-" + allocationId.slice(0, 8);
  const hosts = hostIds ?? Array.from({ length: nodes }, (_, i) => `${allocationId.slice(0, 8)}-node-${i}`);
  const now = mclock();
  orch().bare_metal[external] ??= { organisation_id: orgId, project_id: projectId, allocation_id: allocationId, gpu_type: gpuType,
    term, accepted_at: null, released_at: null, hosts: hosts.map((h) => ({ host_id: h, start: now, end: null })) };
  return external;
}
export function orchAccept(external: string, acceptedAt: number) {
  const a = orch().bare_metal[external];
  if (a && a.accepted_at === null) a.accepted_at = acceptedAt;
}
export function orchReplaceHost(external: string, oldId: string, newId: string | null) {
  const a = orch().bare_metal[external];
  if (!a) return;
  const now = mclock();
  for (const h of a.hosts) if (h.host_id === oldId && h.end === null) h.end = now;
  if (newId && !a.hosts.some((h: Row) => h.host_id === newId && h.end === null)) a.hosts.push({ host_id: newId, start: now, end: null });
}
export function orchRelease(external: string) {
  const a = orch().bare_metal[external];
  if (a && a.released_at === null) {
    const now = (a.released_at = mclock());
    for (const h of a.hosts) if (h.end === null) h.end = now;
  }
}

// ------------------------------------------------------------------ metering (MockMetering)

export type UsageLine = { organisation_id: string; project_id: string; service_key: string; resource_id: string; meter: string;
  quantity: number; unit: string; sku: string; ts_start: number; ts_end: number; event_id?: string };

export function usageLine(org: string, project: string, service: string, resource: string, meter: string, quantity: number,
                          unit: string, sku: string, a: number, b: number): UsageLine {
  return { organisation_id: org, project_id: project, service_key: service, resource_id: resource, meter, quantity, unit, sku,
    ts_start: a, ts_end: b };
}

export function eventKey(l: UsageLine): string {
  if (l.event_id) return l.event_id;
  const raw = [l.organisation_id, l.project_id, l.resource_id, l.meter, l.sku, pyIso(l.ts_start)].join("|");
  return "ue_" + sha256(raw).slice(0, 32);
}

// datetime.fromtimestamp(t, utc).isoformat(): microseconds only when not zero.
export function pyIso(t: number): string {
  const whole = Math.floor(t);
  const micro = Math.round((t - whole) * 1e6);
  const base = new Date(whole * 1000).toISOString().slice(0, 19);
  return micro ? `${base}.${String(micro).padStart(6, "0")}+00:00` : `${base}+00:00`;
}

export function splitByDay(a: number, b: number, start: number, end: number): [number, number][] {
  a = Math.max(a, start); b = Math.min(b, end);
  const out: [number, number][] = [];
  while (a < b) {
    const midnight = (Math.floor(a / DAY) + 1) * DAY;
    out.push([a, Math.min(b, midnight)]);
    a = Math.min(b, midnight);
  }
  return out;
}

type Source = (org: string, start: number, end: number) => UsageLine[];
export const COMPUTE_SOURCES: Source[] = [];
export const TOKEN_SOURCES: Source[] = [];

export function computeUsage(orgId: string, s: number, e: number): { lines: UsageLine[]; as_of: number } {
  const lines: UsageLine[] = [];
  for (const ep of Object.values(serving().endpoints)) {
    const spec = ep.spec;
    if (spec.organisation_id !== orgId || spec.type === "serverless") continue;
    const stop = ep.deleted_at || mclock();
    const gpus = spec.min_replicas * spec.gpus_per_replica;
    for (const [a, b] of splitByDay(ep.created, stop, s, e))
      if (gpus) lines.push(usageLine(orgId, spec.project_id, "inference", spec.endpoint_id, "gpu_seconds", (b - a) * gpus,
        "GPU-seconds", `gpu.${spec.gpu_type}.serving`, a, b));
  }
  for (const [id, job] of Object.entries(training().jobs)) {
    const spec = job.spec;
    if (spec.organisation_id !== orgId) continue;
    const st = trainStatus(id);
    if (st.started_at === null) continue;
    const stop = st.finished_at || mclock();
    for (const [a, b] of splitByDay(st.started_at, stop, s, e))
      lines.push(usageLine(orgId, spec.project_id, "models", spec.job_id, "gpu_seconds", (b - a) * spec.gpu_count, "GPU-seconds",
        `gpu.${spec.gpu_type}.training`, a, b));
  }
  for (const src of COMPUTE_SOURCES) lines.push(...src(orgId, s, e));
  return { lines, as_of: mclock() };
}

export function tokenUsage(orgId: string, s: number, e: number): { lines: UsageLine[]; as_of: number } {
  const types: Record<string, string> = {};
  for (const ep of Object.values(serving().endpoints)) types[ep.spec.endpoint_id] = ep.spec.type;
  const sums = new Map<string, number>();
  for (const r of gateway().requests) {
    if (r.organisation_id !== orgId || !(s <= r.ts && r.ts < e)) continue;
    const day = Math.floor(r.ts / DAY) * DAY;
    for (const m of ["input_tokens", "cache_read_input_tokens", "output_tokens"]) {
      if (!r[m]) continue;
      const k = JSON.stringify([r.project_id, r.endpoint_id, day, m]);
      sums.set(k, (sums.get(k) ?? 0) + r[m]);
    }
  }
  const lines: UsageLine[] = [];
  for (const k of Array.from(sums.keys()).sort()) {
    const [project, endpoint, day, meter] = JSON.parse(k);
    const kind = types[endpoint] === "serverless" ? "serverless" : "dedicated";
    const service = kind === "serverless" ? "serverless" : "inference";
    lines.push(usageLine(orgId, project, service, endpoint, meter, sums.get(k)!, "tokens", `${kind}.${meter}`,
      Math.max(day, s), Math.min(day + DAY, e)));
  }
  for (const src of TOKEN_SOURCES) lines.push(...src(orgId, s, e));
  return { lines, as_of: mclock() };
}

// ------------------------------------------------------------------ billing (MockBilling, with the products' prices)

export const MOCK_PRICES: Record<string, [string, number, number]> = {
  "serverless.input_tokens": ["1M tokens", 0.20, 1_000_000],
  "serverless.cache_read_input_tokens": ["1M tokens", 0.05, 1_000_000],
  "serverless.output_tokens": ["1M tokens", 0.60, 1_000_000],
  "dedicated.input_tokens": ["1M tokens", 0, 1_000_000],
  "dedicated.cache_read_input_tokens": ["1M tokens", 0, 1_000_000],
  "dedicated.output_tokens": ["1M tokens", 0, 1_000_000],
};
export const MOCK_GPU_HOUR: Record<string, number> = { H200: 3.5, H100: 2.6, B200: 5.0 };
export const MOCK_NODE_HOUR: Record<string, number> = { H200: 26, H100: 19, B200: 38 };
export const GPU_TYPES = ["H200", "H100", "B200"];
export const CURRENCY = "USD";

export type Price = { sku: string; pricing_unit: string; unit_price: number; units_per_pricing_unit: number; currency: string;
  organisation_id: string | null; meter: string; valid_from: number | null; valid_to: number | null };

export function meterOf(sku: string): string {
  if (sku.startsWith("gpu.")) return "gpu_seconds";
  if (sku.startsWith("node.")) return "node_seconds";
  return sku.includes(".") ? sku.split(".").slice(1).join(".") : sku;
}

export const billing = () => ad("billing", () => ({ contract: {} as Record<string, [number, number]>, extraSkus: [] as string[] }));

// Extra list prices and SKUs added by product packages (inference usage.register_prices, platform install_billing).
export const EXTRA_LIST_SKUS: (() => string[])[] = [];
export const LIST_PRICE_HOOKS: ((sku: string) => Price | null)[] = [];

export function listPrice(sku: string): Price {
  for (const h of LIST_PRICE_HOOKS) { const p = h(sku); if (p) return p; }
  const meter = meterOf(sku);
  const P = (unit: string, price: number, per: number): Price =>
    ({ sku, pricing_unit: unit, unit_price: price, units_per_pricing_unit: per, currency: CURRENCY, organisation_id: null, meter,
      valid_from: null, valid_to: null });
  if (sku in MOCK_PRICES) { const [u, p, per] = MOCK_PRICES[sku]; return P(u, p, per); }
  if (sku.startsWith("gpu.")) return P("GPU-hour", MOCK_GPU_HOUR[sku.split(".")[1]] ?? 3.0, 3600);
  if (sku.startsWith("node.")) return P("node-hour", MOCK_NODE_HOUR[sku.split(".")[1]] ?? 22.0, 3600);
  return P("unit", 0, 1);
}

export function listSkus(): string[] {
  const skus = [...Object.keys(MOCK_PRICES), ...GPU_TYPES.flatMap((g) => ["serving", "training"].map((u) => `gpu.${g}.${u}`)),
    ...GPU_TYPES.map((g) => `node.${g}.bare_metal`)];
  for (const f of EXTRA_LIST_SKUS) for (const s of f()) if (!skus.includes(s)) skus.push(s);
  return skus;
}

export function prices(orgId: string | null): Price[] {
  if (orgId === null) return listSkus().map(listPrice);
  return Object.keys(billing().contract).map((k) => JSON.parse(k)).filter(([o]) => o === orgId).map(([o, s]) => priceFor(o, s));
}

export function setContractPrice(orgId: string, sku: string, price: number, validFrom: number | null = null) {
  billing().contract[JSON.stringify([orgId, sku])] = [price, validFrom ?? Date.now() / 1000];
}

export function priceFor(orgId: string, sku: string): Price {
  const base = listPrice(sku);
  const o = billing().contract[JSON.stringify([orgId, sku])];
  if (!o) return base;
  return { ...base, unit_price: o[0], organisation_id: orgId, valid_from: o[1] };
}

export const q6 = (x: number) => Math.round(x * 1e6) / 1e6;

export type Rated = { line: UsageLine; pricing_quantity: number; price: Price; amount: number; event_id: string };
export function ratedLines(orgId: string, start: number, end: number): Rated[] {
  const lines = [...computeUsage(orgId, start, end).lines, ...tokenUsage(orgId, start, end).lines];
  const out = new Map<string, Rated>();
  for (const line of lines) {
    const price = priceFor(orgId, line.sku);
    const qty = line.quantity / price.units_per_pricing_unit;
    const key = eventKey(line);
    out.set(key, { line, pricing_quantity: qty, price, amount: q6(qty * price.unit_price), event_id: key });
  }
  return Array.from(out.values());
}

export function failNotFound(): never {
  throw new HttpError(404, { detail: "Not Found" });
}

export const newId = uuid;
export const isoOrNull = iso;
