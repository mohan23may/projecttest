// products/inference: the gateway's data plane as the mock plays it (adapters/gateway_dataplane.py), request formats,
// the mock batch system, onboarding, token usage sources and prices, and the control, operator and data-plane routes.
/* eslint-disable @typescript-eslint/no-explicit-any */
import * as A from "./adapters";
import { any as anyS, bool, deny, dict, HttpError, int, iso, json, list, MAX_LIMIT, noContent, num, obj, opt, def, page, parseTime,
  plain, Req, Reply, Router, Row, round, Schema, sortedStrings, str, uuid, hexToken } from "./core";
import { b64, fromHex, hmacSha256, sha256, sha256Bytes, utf8 } from "./hash";
import * as Sp from "./sampling";
import { CACHED_FRACTION, BATCH_MULTIPLIER, CATALOGUE_PROVENANCE, catalogueEntry, checkDeployable, LifecycleError, licenceStatus,
  publishedServerless, RESERVED_PER_KTPM_HOUR, SERVERLESS, serverlessEntry, TIER_MULTIPLIER } from "./infcatalogue";
export { reasoningParserFor, toolParserFor };
import * as P from "./perm";
import * as Sv from "./services";
import { loadEndpoint } from "./routes_core";
import { byId, find, insert, mclock, remove, where } from "./state";
import { stamp } from "./time";
import * as Rails from "./guardrails";
import { approvedTiers } from "./commercial";
import * as Pv from "./providers";

const SERVICES = ["inference", "serverless"];
const RESERVABLE_SHARE = 0.5;
const BATCH_START_SECONDS = 60;
const MAX_FILE_BYTES = 100 * 1024 * 1024;
const GwErr = A.GatewayError;

// ------------------------------------------------------------------ the gateway's data plane

const TIER_THRESHOLDS: Record<string, number> = { priority: 1.0, standard: 0.8, background: 0.5, batch: 0.5 };
const SHED_ORDER = ["batch", "background", "standard", "priority"];
const TIERS = ["standard", "priority", "background"];
const DEFAULT_ENDPOINT_TPM = 600_000;
const WINDOW = 60;
const RETRYABLE = new Set(["capacity_exceeded", "reservation_exceeded", "model_not_found", "model_unavailable", "licence_not_approved",
  "model_not_approved", "rate_limit_exceeded", "serverless_not_enabled", "runtime_error"]);

// vLLM's per-request priority from the service tier, only on lanes whose engine runs --scheduling-policy priority.
const TIER_PRIORITY: Record<string, number> = { priority: -10, standard: 0, background: 10, batch: 20 };
const MOCK_IMAGE_TOKENS = 64;

type InfReq = { model: string; kind: string; messages: Row[]; max_tokens: number; tools: Row[] | null; tool_choice: any;
  response_schema: Row | null; json_mode: boolean; service_tier: string; task: string | null; inputs: string[]; query: string;
  documents: string[]; batch_id: string | null; sampling: Row; structured: Row | null; reasoning_effort: string | null;
  include_reasoning: boolean; cache_salt: string | null; prompt: string | null; suffix: string | null };
const mkReq = (o: Partial<InfReq> & { model: string }): InfReq => ({ kind: "chat", messages: [], max_tokens: 256, tools: null, tool_choice: "auto",
  response_schema: null, json_mode: false, service_tier: "standard", task: null, inputs: [], query: "", documents: [], batch_id: null,
  sampling: {}, structured: null, reasoning_effort: null, include_reasoning: true, cache_salt: null, prompt: null, suffix: null, ...o });
type Lane = { pool: string; threshold: number | null; kind: string; resource_id: string; sku_prefix: string; service_key: string; shared?: boolean };
type Target = { model: string; model_type: string; tool_parser: string; lanes: Lane[]; published_limits: Row | null;
  reasoning_parser: string | null; vision: boolean };

const now = () => mclock();

// Python's round(): halves go to the even neighbour.
function pyRound(x: number): number {
  const f = Math.floor(x), d = x - f;
  if (d === 0.5) return f % 2 === 0 ? f : f + 1;
  return Math.round(x);
}

// Upper bounds (ms) of the gateway's inter-token latency histogram; one overflow bucket follows (gateway_dataplane.py).
export const ITL_BUCKETS_MS = [2, 4, 6, 8, 10, 12, 14, 16, 20, 25, 30, 40, 50, 75, 100, 150, 200, 300, 500, 1000];
const itlBucket = (gap: number) => { const i = ITL_BUCKETS_MS.findIndex((b) => gap <= b); return i < 0 ? ITL_BUCKETS_MS.length : i; };

// Deterministic timings for the mock engine, shaped like vLLM's request metrics (gateway_dataplane.py mock_latency): time
// to first token grows with uncached prompt tokens; each later token follows an inter-token gap of about 11 ms with a
// longer stall now and then; end-to-end is the first token plus the gaps; TPOT is (end-to-end - TTFT) / (tokens - 1).
export function mockLatency(nIn: number, nCached: number, nOut: number, tier: string): { ttft_ms: number; latency_ms: number; itl_hist: number[] | null; tpot_us: number | null } {
  const factor = ({ priority: 0.85, standard: 1.0, background: 1.6, batch: 2.0 } as Record<string, number>)[tier] ?? 1.0;
  const ttft = (45 + 0.08 * nIn + 0.01 * nCached) * factor;
  const base = 11 * factor;
  const hist = new Array(ITL_BUCKETS_MS.length + 1).fill(0);
  let decode = 0.0;
  for (let i = 1; i < nOut; i++) {
    let gap = base * (0.85 + 0.03 * ((i * 7 + nIn) % 11));
    if ((i + nIn) % 23 === 0) gap *= 4;
    decode += gap;
    hist[itlBucket(gap)] += 1;
  }
  const ttftMs = pyRound(ttft), latencyMs = pyRound(ttft + decode);
  const tpotUs = nOut > 1 ? Math.floor(((latencyMs - ttftMs) * 1000) / (nOut - 1)) : null;
  return { ttft_ms: ttftMs, latency_ms: latencyMs, itl_hist: nOut > 1 ? hist : null, tpot_us: tpotUs };
}

export function dp() {
  const g = A.gateway();
  if (!g.token_records) Object.assign(g, { token_records: [], policies: {}, buckets: {}, serverless_models: {}, pools: {}, pool_capacity: {},
    reservations: {}, routes: {}, adapters: g.adapters ?? {}, blocked: {}, refusals: [], seq: 0 });
  g.refusals ??= [];
  if (!Object.keys(g.serverless_models).length) g.serverless_models = structuredClone(publishedServerless());
  return g;
}

function bucketWait(b: Row, n: number) {
  const t = now();
  b.tokens = Math.min(b.capacity, b.tokens + (t - b.ts) * b.capacity / 60); b.ts = t;
  const need = Math.min(n, b.capacity) - b.tokens;
  return need <= 0 ? 0 : need * 60 / b.capacity;
}
function bucketTake(b: Row, n: number) { bucketWait(b, 0); b.tokens -= n; }

function capacity(pool: string): number {
  const g = dp();
  if (pool in g.pool_capacity) return g.pool_capacity[pool];
  if (pool.startsWith("shared:")) { const m = pool.slice(7); return Math.max(0, Math.trunc(g.serverless_models[m]?.pool_tpm ?? 0) - reservedTpm(m)); }
  if (pool.startsWith("reserved:")) { const r = g.reservations[pool.slice(9)]; return r && r.cancelled === null ? r.tpm : 0; }
  return DEFAULT_ENDPOINT_TPM;
}
function poolOf(name: string): Row {
  const g = dp();
  const p = (g.pools[name] ??= { events: [] as [number, number][] });
  p.capacity = capacity(name);
  return p;
}
function poolUsed(p: Row) { const cut = now() - WINDOW; p.events = p.events.filter((e: [number, number]) => e[0] > cut); return p.events.reduce((n: number, e: [number, number]) => n + e[1], 0); }
const poolAdmits = (p: Row, est: number, th: number) => p.capacity > 0 && poolUsed(p) + est <= th * p.capacity;
function poolRetryAfter(p: Row) { poolUsed(p); return p.events.length ? Math.max(1, Math.ceil(p.events[0][0] + WINDOW - now())) : 1; }

export const reservedTpm = (model: string) => Object.values(dp().reservations as Record<string, Row>).filter((r) => r.model === model && r.cancelled === null).reduce((n, r) => n + r.tpm, 0);

function toolParserFor(model: string) {
  const m = model.toLowerCase();
  if (m.includes("gpt-oss")) return "openai";
  if (m.includes("nemotron-3") || m.includes("nemotron3")) return "qwen3_coder";
  if (m.includes("llama")) return "llama3_json";
  if (m.includes("mistral")) return "mistral";
  return "hermes";
}
function reasoningParserFor(model: string): string | null {
  const m = model.toLowerCase();
  if (m.includes("gpt-oss")) return "openai_gptoss";
  if (m.includes("nemotron-3") || m.includes("nemotron3")) return "nemotron_v3";
  return null;
}
const isVision = (model: string) => { const m = model.toLowerCase(); return m.includes("-vl") || m.includes("vision"); };
const unit = (t: string) => parseInt(sha256(t).slice(0, 8), 16) / 2 ** 32;
// A number as the API's mock echoes it (Python repr of round(x, 6), or an integer).
const gnum = (v: any) => (typeof v === "boolean" ? String(v) : Number.isInteger(v) ? String(v) : String(Math.round(v * 1e6) / 1e6));
const SAMPLING_ECHO = ["temperature", "top_p", "top_k", "min_p", "seed", "presence_penalty", "frequency_penalty", "repetition_penalty"];
const pyRound4 = (x: number) => Math.round(x * 1e4) / 1e4;
function mockLogprobs(words: string[], sampling: Row): Row[] | null {
  if (!sampling.logprobs) return null;
  const temp = Number(sampling.temperature ?? 1), k = Math.trunc(sampling.top_logprobs ?? 0);
  return words.map((w, i) => {
    const tok = i === 0 ? w : " " + w;
    const lp = -pyRound4(unit(`${w}\x1f${i}\x1f${sampling.seed ?? ""}`) * (0.05 + temp));
    const alts: Row[] = [{ token: tok, logprob: lp, bytes: [...utf8(tok)] }];
    for (let j = 1; j < k; j++) { const alt = `${tok}~${j}`; alts.push({ token: alt, logprob: pyRound4(lp - j - unit(alt)), bytes: [...utf8(alt)] }); }
    return { token: tok, logprob: lp, bytes: [...utf8(tok)], top_logprobs: alts.slice(0, k) };
  });
}

function instanceFromSchema(schema: any, depth = 0): any {
  if (!schema || typeof schema !== "object" || Array.isArray(schema) || depth > 8) return null;
  if ("const" in schema) return schema.const;
  if (schema.enum?.length) return schema.enum[0];
  for (const k of ["anyOf", "oneOf", "allOf"]) if (schema[k]?.length) return instanceFromSchema(schema[k][0], depth + 1);
  let t = schema.type ?? ("properties" in schema ? "object" : "string");
  if (Array.isArray(t)) t = t.find((x: string) => x !== "null") ?? "null";
  if (t === "object") return Object.fromEntries(Object.entries(schema.properties ?? {}).map(([k, v]) => [k, instanceFromSchema(v, depth + 1)]));
  if (t === "array") return Array.from({ length: Math.max(1, Math.trunc(schema.minItems ?? 1)) }, () => instanceFromSchema(schema.items ?? {}, depth + 1));
  if (t === "integer") return Math.trunc(schema.minimum ?? 0);
  if (t === "number") return Number(schema.minimum ?? 0);
  if (t === "boolean") return true;
  if (t === "null") return null;
  const s = ({ date: "2026-01-01", "date-time": "2026-01-01T00:00:00Z", email: "user@example.com", uri: "https://example.com" } as Row)[schema.format] ?? "mock";
  return s.padEnd(Math.trunc(schema.minLength ?? 0), "x");
}

const pyJson = (v: any) => JSON.stringify(v).replace(/":/g, '": ').replace(/,"/g, ', "');   // json.dumps default spacing (approximate)

function formatToolCall(parser: string, name: string, args: Row) {
  if (parser === "llama3_json") return pyJson({ name, parameters: args });
  if (parser === "mistral") return "[TOOL_CALLS]" + pyJson([{ name, arguments: args }]);
  return "<tool_call>\n" + pyJson({ name, arguments: args }) + "\n</tool_call>";
}

function structuredReply(model: string, so: Row): string {
  if ("json" in so) return pyJson(instanceFromSchema(so.json));
  if (so.json_object) return pyJson({ reply: `Mock reply from ${model}.` });
  if ("choice" in so) return String(so.choice[0]);
  return "mock";
}
const words = (t: string) => t.split(/\s+/).filter(Boolean);
function mockReply(model: string, parser: string, req: InfReq, index = 0): [string, string, Row[] | null] {
  if (req.kind === "chat" && req.tools && req.tool_choice !== "none") {
    const forced = req.tool_choice && typeof req.tool_choice === "object" ? req.tool_choice.name : null;
    const last = req.messages.length ? req.messages[req.messages.length - 1].role : "user";
    if (forced || req.tool_choice === "required" || last === "user") {
      const tool = req.tools.find((t) => t.name === forced) ?? req.tools[0];
      const args = instanceFromSchema(tool.parameters ?? { type: "object", properties: {} }) ?? {};
      return [formatToolCall(parser, tool.name, args), "tool_calls", [{ name: tool.name, arguments: args }]];
    }
  }
  if (req.structured !== null) return [structuredReply(model, req.structured), "stop", null];
  if (req.response_schema !== null) return [pyJson(instanceFromSchema(req.response_schema)), "stop", null];
  if (req.json_mode) return [pyJson({ reply: `Mock reply from ${model}.` }), "stop", null];
  let w: string[];
  if (req.kind === "completion") {
    const received = words(req.prompt ?? "").length + words(req.suffix ?? "").length;
    w = `Mock completion from ${model} (${received} words received).`.split(" ");
  } else {
    const received = req.messages.reduce((n, m) => n + words(String(m.content ?? "")).length, 0);
    w = `Mock reply from ${model} (${received} words received).`.split(" ");
  }
  const echo = SAMPLING_ECHO.filter((k) => k in req.sampling).map((k) => `${k}=${gnum(req.sampling[k])}`);
  if (echo.length) w.push(...("[" + echo.join(", ") + "]").split(" "));
  if (index) w.push(`(choice ${index + 1})`);
  let text = w.join(" ");
  const stops: string[] = req.sampling.stop ?? [];
  const cuts = stops.filter((st) => text.includes(st)).map((st) => text.indexOf(st));
  if (cuts.length) text = text.slice(0, Math.min(...cuts)).trimEnd();
  const ws = words(text);
  if (ws.length > req.max_tokens) return [ws.slice(0, req.max_tokens).join(" "), "length", null];
  return [text, "stop", null];
}
function mockReasoning(parser: string | null, req: InfReq): string | null {
  if (!parser || req.reasoning_effort == null || req.reasoning_effort === "none") return null;
  const received = req.messages.reduce((n, m) => n + words(String(m.content ?? "")).length, 0) || words(req.prompt ?? "").length;
  return `Thinking at ${req.reasoning_effort} effort about ${received} words.`;
}

function mockEmbedding(text: string, dims: number): number[] {
  const vals: number[] = [];
  let block = 0, buf: Uint8Array = new Uint8Array(0), off = 0;
  for (let i = 0; i < dims; i++) {
    if (off + 2 > buf.length) { buf = sha256Bytes(`${block++}|${text}`); off = 0; }
    let v = (buf[off] << 8) | buf[off + 1]; off += 2;
    if (v >= 32768) v -= 65536;
    vals.push(v / 32768);
  }
  const norm = Math.sqrt(vals.reduce((n, v) => n + v * v, 0)) || 1;
  return vals.map((v) => round(v / norm, 6));
}

function mockRerankScore(query: string, doc: string) {
  const norm = (s: string) => new Set(s.split(/\s+/).filter(Boolean).map((w) => w.replace(/^[.,!?]+|[.,!?]+$/g, "").toLowerCase()));
  const q = norm(query), d = norm(doc);
  if (!q.size) return 0;
  let n = 0; for (const w of q) if (d.has(w)) n++;
  return round(n / q.size, 6);
}

const sortKeys = (v: any): any => (Array.isArray(v) ? v.map(sortKeys) : v && typeof v === "object" ? Object.fromEntries(sortedStrings(Object.keys(v)).map((k) => [k, sortKeys(v[k])])) : v);

function promptTokens(req: InfReq): string[] {
  const toks: string[] = [];
  if (req.kind === "completion") {
    toks.push(...words(req.prompt ?? ""));
    if (req.suffix) { toks.push("<suffix>"); toks.push(...words(req.suffix)); }
    return toks;
  }
  for (const m of req.messages) {
    toks.push(`<${m.role ?? "user"}>`); toks.push(...String(m.content ?? "").split(/\s+/).filter(Boolean));
    for (const img of m.images ?? []) { const d = sha256(String(img)).slice(0, 12); for (let i = 0; i < MOCK_IMAGE_TOKENS; i++) toks.push(`<img:${d}:${i}>`); }
  }
  if (req.tools) toks.push(...pyJson(sortKeys(req.tools)).split(/\s+/).filter(Boolean));
  if (req.response_schema !== null) toks.push(...pyJson(sortKeys(req.response_schema)).split(/\s+/).filter(Boolean));
  return toks;
}

const monthStart = (ts: number) => { const d = new Date(ts * 1000); return Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1) / 1000; };

function authenticate(bearer: string): Row {
  const g = dp();
  const digest = sha256(bearer || "");
  for (const [ext, k] of Object.entries(g.keys as Record<string, Row>))
    if (k.hash === digest) { if (k.revoked) break; return { ...k, external_id: ext }; }
  throw new GwErr(401, "invalid_api_key", "Invalid or revoked API key");
}
function keyInfo(ext: string): Row {
  const k = dp().keys[ext];
  if (!k || k.revoked) throw new GwErr(401, "invalid_api_key", "Invalid or revoked API key");
  return { ...k, external_id: ext };
}

function inferForKey(key: Row, req: InfReq, serverlessAllowed: boolean): Row {
  if (!key.scopes.includes("inference")) throw new GwErr(403, "scope_not_allowed", "Key does not allow inference");
  if (!TIERS.includes(req.service_tier)) throw new GwErr(400, "invalid_service_tier", `service_tier must be one of ['standard', 'priority', 'background']`);
  let rails: Row | null = null, out: Row;
  try {
    rails = req.kind === "chat" ? guardrailsFor(key.project_id) : null;
    if (rails) req = inputRails(rails, req);
    out = req.model.startsWith("route/") ? routed(key, req, serverlessAllowed) : serve(key, req, serverlessAllowed);
  } catch (e) {
    if (e instanceof GwErr) dp().refusals.push({ ts: now(), organisation_id: key.organisation_id, project_id: key.project_id,
      key_id: key.external_id, model: req.model, code: e.code, status: e.status });
    throw e;
  }
  if (rails && out.text) {
    const res = Rails.checkOutput(rails, out.text);
    out.text = res.allowed ? res.text : "I can't help with that.";
    out.guardrails = res.fired;
    (out.choices ?? []).forEach((c: Row, i: number) => {
      if (!c.text) return;
      const r = i === 0 ? res : Rails.checkOutput(rails as Row, c.text);
      c.text = r.allowed ? r.text : "I can't help with that.";
    });
  }
  return out;
}

// The project's rail switches as pushed by the console (set_guardrails; products/gateway).
export function guardrailsFor(projectId: string): Row | null {
  const g = dp();
  return (g.guardrails ??= {})[projectId] ?? null;
}
export function setGuardrails(projectId: string, config: Row | null) {
  const g = dp();
  g.guardrails ??= {};
  if (config === null) delete g.guardrails[projectId]; else g.guardrails[projectId] = config;
}

// Input rails over the user's messages: a blocked request stops here; PII is masked before the model sees it.
function inputRails(rails: Row, req: InfReq): InfReq {
  const msgs: Row[] = [];
  let fired: Row[] = [];
  for (let m of req.messages) {
    if (m.role === "user" && typeof m.content === "string") {
      const res = Rails.checkInput(rails, m.content);
      fired = fired.concat(res.fired);
      if (!res.allowed) throw new GwErr(400, "guardrail_blocked", "The request was blocked by the project's guardrails",
        { rails: res.fired.filter((f) => f.rail !== "pii_masking").map((f) => f.rail) });
      m = { ...m, content: res.text };
    }
    msgs.push(m);
  }
  return { ...req, messages: msgs };
}

function routed(key: Row, req: InfReq, allowed: boolean): Row {
  const g = dp();
  const name = req.model.slice(6);
  const rules = g.routes[`${key.project_id}|${name}`];
  if (!rules) throw new GwErr(404, "model_not_found", `No routing rule named ${name}`);
  let chain: string[] = rules.default ?? [], matched: number | null = null;
  (rules.rules ?? []).some((rule: Row, i: number) => { if (rule.task == null || rule.task === req.task) { chain = rule.targets; matched = i; return true; } return false; });
  const ceiling = matched === null ? null : rules.rules[matched].max_price_per_mtok ?? null;
  const attempts: Row[] = [];
  for (const target of chain) {
    const price = g.serverless_models[target]?.price_output;
    if (ceiling !== null && price != null && price > ceiling) { attempts.push({ model: target, skipped: "over_cost_ceiling" }); continue; }
    let out: Row;
    try { out = serve(key, { ...req, model: target }, allowed); } catch (e) {
      if (!(e instanceof GwErr) || !RETRYABLE.has(e.code)) throw e;
      attempts.push({ model: target, error: e.code }); continue;
    }
    out.model = req.model;
    out.route = { name, rule: matched, served_by: target, attempts };
    return out;
  }
  throw new GwErr(503, "routes_exhausted", `No target of route ${name} could serve the request`, { attempts });
}

function endpointModels(endpointId: string): string {
  for (const ep of Object.values(A.serving().endpoints) as Row[])
    if (ep.spec.endpoint_id === endpointId) return [ep.spec.name, ...(ep.routes ?? []).map((r: Row) => `${r.base_model ?? ""} ${r.artifact_uri}`)].join(" ");
  return "";
}
// vLLM's cache_salt for a request: HMAC-SHA256 of the organisation (and the customer's own salt) under the gateway's
// key, 43 base64url characters (gateway_dataplane.py cache_salt).
export function cacheSaltFor(orgId: string, customer: string | null = null): string {
  const mac = hmacSha256("dev-cache-salt-key", orgId + (customer ? "\x1f" + customer : ""));
  return b64(fromHex(mac)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
function endpointType(endpointId: string) {
  for (const ep of Object.values(A.serving().endpoints)) if (ep.spec.endpoint_id === endpointId) return ep.spec.type;
  return "dedicated";
}
function checkBlocked(endpointId: string) {
  const g = dp();
  if (endpointId in g.blocked) throw new GwErr(403, "licence_not_approved", g.blocked[endpointId]);
}

function resolve(key: Row, req: InfReq, allowed: boolean): Target {
  const g = dp();
  const org = key.organisation_id, project = key.project_id, model = req.model;
  if (model in g.adapters) {
    const a = g.adapters[model];
    if (a.project_id !== project) throw new GwErr(404, "model_not_found", `No published endpoint for ${model}`);
    checkBlocked(a.endpoint_id);
    const ids = endpointModels(a.endpoint_id);
    return { model, model_type: "chat", tool_parser: toolParserFor(ids), published_limits: null, reasoning_parser: reasoningParserFor(ids), vision: isVision(ids),
      lanes: [{ pool: `endpoint:${a.endpoint_id}`, threshold: null, kind: "lora", resource_id: a.adapter_id, sku_prefix: "dedicated.lora", service_key: "inference" }] };
  }
  const target = g.published[model];
  if (target) {
    if (target.project_id !== project) throw new GwErr(404, "model_not_found", `No published endpoint for ${model}`);
    checkBlocked(target.endpoint_id);
    const kind = endpointType(target.endpoint_id);
    const ids = endpointModels(target.endpoint_id);
    return { model, model_type: "chat", tool_parser: toolParserFor(ids), published_limits: null, reasoning_parser: reasoningParserFor(ids), vision: isVision(ids),
      lanes: [{ pool: `endpoint:${target.endpoint_id}`, threshold: null, kind: "dedicated", resource_id: target.endpoint_id,
        sku_prefix: kind === "serverless" ? "serverless" : "dedicated", service_key: kind === "serverless" ? "serverless" : "inference",
        shared: kind === "shared" || kind === "serverless" }] };
  }
  const info = g.serverless_models[model];
  if (!info) throw new GwErr(404, "model_not_found", `No published endpoint for ${model}`);
  let lanes: Lane[] = [];
  if (req.batch_id) lanes.push({ pool: `shared:${model}`, threshold: TIER_THRESHOLDS.batch, kind: "batch", resource_id: req.batch_id, sku_prefix: `batch.${model}`, service_key: "serverless" });
  else {
    for (const [rid, r] of Object.entries(g.reservations as Record<string, Row>))
      if (r.project_id === project && r.organisation_id === org && r.model === model && r.cancelled === null)
        lanes.push({ pool: `reserved:${rid}`, threshold: 1.0, kind: "reserved", resource_id: rid, sku_prefix: `reserved.${model}`, service_key: "serverless" });
    const tier = req.service_tier === "standard" ? "" : `.${req.service_tier}`;
    lanes.push({ pool: `shared:${model}`, threshold: null, kind: "serverless", resource_id: `serverless:${model}`, sku_prefix: `serverless.${model}${tier}`, service_key: "serverless" });
  }
  if (!allowed) {
    lanes = lanes.filter((l) => l.kind === "reserved");
    if (!lanes.length) throw new GwErr(403, "serverless_not_enabled", "Serverless is not enabled for this key's project; sign up at POST /v1/inference/serverless/signup");
  }
  return { model, model_type: info.type ?? "chat", tool_parser: info.tool_parser || toolParserFor(model), lanes,
    published_limits: { requests_per_minute: info.rpm, tokens_per_minute: info.tpm },
    reasoning_parser: "reasoning_parser" in info ? info.reasoning_parser : reasoningParserFor(model), vision: !!(info.vision ?? isVision(model)) };
}

function bucket(scope: string, ref: string, kind: string, perMinute: number): Row {
  const g = dp();
  const k = `${scope}|${ref}|${kind}|${perMinute}`;
  return (g.buckets[k] ??= { capacity: perMinute, tokens: perMinute, ts: now() });
}

function limitsFor(key: Row, target: Target): [Row, string, string][] {
  const g = dp();
  const out: [Row, string, string][] = [];
  const scopes: [string, string, Row | undefined][] = [["key", key.external_id, g.policies[`key|${key.external_id}`]],
    ["project", key.project_id, g.policies[`project|${key.project_id}`]]];
  if (target.published_limits && target.lanes.every((l) => l.kind === "serverless")) scopes.push(["published", `${key.project_id}:${target.model}`, target.published_limits]);
  for (const [scope, ref, pol] of scopes) {
    if (!pol) continue;
    if (pol.requests_per_minute) out.push([bucket(scope, ref, "rpm", pol.requests_per_minute), "requests_per_minute", scope]);
    if (pol.tokens_per_minute) out.push([bucket(scope, ref, "tpm", pol.tokens_per_minute), "tokens_per_minute", scope]);
  }
  return out;
}

function tokensUsed(field: string, ref: string) {
  const start = monthStart(now());
  return (dp().token_records as Row[]).filter((r) => r[field] === ref && r.ts >= start)
    .reduce((n, r) => n + r.input_tokens + r.cache_read_input_tokens + r.output_tokens, 0);
}

function checkPolicy(key: Row, model: string) {
  const g = dp();
  for (const [scope, ref, field] of [["key", key.external_id, "key_id"], ["project", key.project_id, "project_id"]]) {
    const pol = g.policies[`${scope}|${ref}`] ?? {};
    if (pol.approved_models?.length && !pol.approved_models.includes(model))
      throw new GwErr(403, "model_not_approved", `${model} is not on the ${scope}'s approved-model list`, { scope });
    if (pol.token_budget != null && tokensUsed(field, ref) >= pol.token_budget)
      throw new GwErr(429, "token_budget_exceeded", `The ${scope}'s monthly token budget of ${pol.token_budget} is used up`, { scope, budget: pol.token_budget });
  }
}

function serve(key: Row, req: InfReq, allowed: boolean): Row {
  const g = dp();
  const target = resolve(key, req, allowed);
  const wants = ({ chat: "chat", completion: "chat", embeddings: "embedding", rerank: "rerank" } as Row)[req.kind];
  if (target.model_type !== wants) throw new GwErr(400, "model_type_mismatch", `${target.model} is a ${target.model_type} model, not ${wants}`);
  if (req.kind === "chat" && req.messages.some((m) => m.images?.length) && !target.vision)
    throw new GwErr(400, "model_not_multimodal", `${target.model} does not take image input`);
  checkPolicy(key, target.model);
  const toks = req.kind === "chat" || req.kind === "completion" ? promptTokens(req)
    : (req.kind === "embeddings" ? req.inputs : [req.query, ...req.documents]).flatMap((t) => t.split(/\s+/).filter(Boolean));
  const estimate = toks.length;
  const limits = req.batch_id ? [] : limitsFor(key, target);
  for (const [b, what, scope] of limits) {
    const wait = bucketWait(b, what === "requests_per_minute" ? 1 : estimate);
    if (wait > 0) throw new GwErr(429, "rate_limit_exceeded", `${what} limit for this ${scope} reached`, { limit: what, scope, retry_after: Math.max(1, Math.ceil(wait)) });
  }
  const tier = req.batch_id ? "batch" : req.service_tier;
  const lane = target.lanes.find((c) => poolAdmits(poolOf(c.pool), estimate, c.threshold ?? TIER_THRESHOLDS[tier]));
  if (!lane) {
    const last = target.lanes[target.lanes.length - 1];
    throw new GwErr(429, last.kind === "reserved" ? "reservation_exceeded" : "capacity_exceeded", `${target.model} is overloaded; ${tier} requests are being shed`,
      { service_tier: tier, shed_order: SHED_ORDER, retry_after: poolRetryAfter(poolOf(last.pool)) });
  }
  g.seq++;
  const shared = !!lane.shared || ["serverless", "reserved", "batch"].includes(lane.kind);
  const salt = shared || req.cache_salt ? cacheSaltFor(key.organisation_id, req.cache_salt) : null;
  const priority = ["serverless", "reserved", "batch"].includes(lane.kind) ? TIER_PRIORITY[tier] ?? 0 : 0;
  const out = engine(lane, target, { ...req, cache_salt: salt }, toks, key, priority);
  const total = out.input_tokens + out.cache_read_input_tokens + out.output_tokens;
  for (const [b, what] of limits) bucketTake(b, what === "requests_per_minute" ? 1 : total);
  poolOf(lane.pool).events.push([now(), total]);
  const tm = mockLatency(out.input_tokens, out.cache_read_input_tokens, out.output_tokens, tier);
  const ttftMs = tm.ttft_ms, latencyMs = tm.latency_ms;
  out.timing = { ttft_ms: ttftMs, latency_ms: latencyMs };
  g.token_records.push({ ts: now(), ttft_ms: ttftMs, latency_ms: latencyMs, itl_hist: tm.itl_hist, tpot_us: tm.tpot_us, organisation_id: key.organisation_id, project_id: key.project_id, key_id: key.external_id, resource_id: lane.resource_id,
    kind: lane.kind, sku_prefix: lane.sku_prefix, service_key: lane.service_key, model: target.model, service_tier: tier,
    input_tokens: out.input_tokens, cache_read_input_tokens: out.cache_read_input_tokens, output_tokens: out.output_tokens });
  return { id: String(g.seq).padStart(10, "0"), created: Math.trunc(now()), model: req.model, served_model: target.model, kind: req.kind,
    tool_parser: target.tool_parser, reasoning_parser: target.reasoning_parser, service_tier: tier, pool: lane.kind, resource_id: lane.resource_id, route: null, ...out };
}

function engine(lane: Lane, target: Target, req: InfReq, toks: string[], key: Row, priority = 0): Row {
  const labels: [string, string, string] = [key.organisation_id, key.project_id, lane.resource_id];
  const out: Row = { text: null, finish_reason: "stop", embeddings: null, scores: null, tool_calls: null, reasoning: null, logprobs: null,
    choices: null, engine_priority: priority };
  let nOut = 0, cached = 0;
  if (req.kind === "chat" || req.kind === "completion") {
    const reasoning = req.kind === "chat" ? mockReasoning(target.reasoning_parser, req) : null;
    const choices: Row[] = [];
    for (let i = 0; i < Math.trunc(req.sampling.n ?? 1); i++) {
      const [text, finish, calls] = mockReply(target.model, target.tool_parser, req, i);
      const ws = words(text);
      nOut += ws.length + words(reasoning ?? "").length;
      choices.push({ text: calls ? null : text, raw_text: text, finish_reason: finish, tool_calls: calls,
        reasoning: req.include_reasoning ? reasoning : null, logprobs: calls ? null : mockLogprobs(ws, req.sampling) });
    }
    const first = choices[0];
    Object.assign(out, { text: first.raw_text, finish_reason: first.finish_reason, tool_calls: first.tool_calls, reasoning: first.reasoning,
      logprobs: first.logprobs, choices });
    cached = A.engineRun(lane.pool, labels, toks, nOut, true, req.cache_salt);
  } else if (req.kind === "embeddings") {
    const dims = Math.trunc(dp().serverless_models[target.model]?.dimensions ?? 1024);
    out.embeddings = req.inputs.map((t) => mockEmbedding(t, dims));
    cached = A.engineRun(lane.pool, labels, toks, 0, false);
  } else {
    out.scores = req.documents.map((d) => mockRerankScore(req.query, d));
    cached = A.engineRun(lane.pool, labels, toks, 0, false);
  }
  return { ...out, input_tokens: toks.length - cached, cache_read_input_tokens: cached, output_tokens: nOut };
}

// ------------------------------------------------------------------ formats (OpenAI, Anthropic)

const TIER_ALIASES: Row = { auto: "standard", default: "standard", standard: "standard", standard_only: "standard", priority: "priority",
  scale: "priority", flex: "background", background: "background" };
const tierOf = (v: any) => (v == null ? "standard" : TIER_ALIASES[v] ?? String(v));
const ERROR_TYPES: Record<number, string> = { 400: "invalid_request_error", 401: "authentication_error", 403: "permission_error",
  404: "not_found_error", 409: "invalid_request_error", 413: "request_too_large", 422: "invalid_request_error", 429: "rate_limit_error" };
const bad = (message: string, code = "invalid_request", status = 400) => new GwErr(status, code, message);

function text(content: any): string {
  if (content == null) return "";
  if (typeof content === "string") return content;
  if (Array.isArray(content)) return content.map((p) => {
    if (typeof p === "string") return p;
    if (p && typeof p === "object") {
      if (["text", "input_text", "output_text"].includes(p.type)) return String(p.text ?? "");
      if (p.type === "tool_use") return pyJson({ name: p.name, arguments: p.input ?? {} });
      if (p.type === "tool_result") return text(p.content);
    }
    return null;
  }).filter((x) => x !== null).join(" ");
  return String(content);
}
function schemaOf(s: any) { if (!s || typeof s !== "object" || Array.isArray(s)) throw bad("The JSON schema must be an object", "invalid_json_schema"); return s; }
function requireFields(body: Row, ...names: string[]) {
  for (const n of names) if (!(n in body) || body[n] === null || body[n] === "" || (Array.isArray(body[n]) && !body[n].length)) throw bad(`'${n}' is required`);
}

function fromChat(body: Row, task: string | null): InfReq {
  requireFields(body, "model", "messages");
  let nImages = 0;
  const messages = (body.messages as any[]).map((m) => {
    if (!m || typeof m !== "object" || !("role" in m)) throw bad("Each message needs a role");
    let content = text(m.content);
    if (m.tool_calls?.length) content = [content, ...m.tool_calls.map((c: Row) => pyJson(c.function ?? {}))].join(" ").trim();
    const msg: Row = { role: m.role, content };
    const imgs = m.role === "user" ? Sp.images(m.content) : [];
    if (imgs.length) { msg.images = imgs; nImages += imgs.length; }
    return msg;
  });
  if (nImages > Sp.MAX_IMAGES) throw bad(`At most ${Sp.MAX_IMAGES} images per request`);
  const tools = (body.tools ?? []).filter((t: Row) => t.type === "function").map((t: Row) => ({ name: t.function.name, description: t.function.description ?? "",
    parameters: t.function.parameters ?? { type: "object", properties: {} } }));
  let choice = body.tool_choice ?? "auto";
  if (choice && typeof choice === "object") choice = { name: choice.function?.name };
  const rf = body.response_format ?? {};
  const so = Sp.structured(body, rf, schemaOf);
  if (so && choice && typeof choice === "object" && ["json", "regex", "choice"].some((k) => k in so))
    throw bad("You can only either use constraints for structured outputs or tools, not both");
  const [effort, include] = Sp.reasoning(body);
  return mkReq({ model: body.model, messages, max_tokens: Sp.maxTokens(body, ["max_completion_tokens", "max_tokens"]), tools: tools.length ? tools : null,
    tool_choice: choice, response_schema: so?.json ?? null, json_mode: !!so?.json_object,
    service_tier: tierOf(body.service_tier), task: body.metadata?.task || task, sampling: Sp.sampling(body), structured: so,
    reasoning_effort: effort, include_reasoning: include, cache_salt: Sp.cacheSalt(body) });
}

function fromCompletions(body: Row, task: string | null): InfReq {
  requireFields(body, "model", "prompt");
  let prompt = body.prompt;
  if (Array.isArray(prompt)) {
    if (prompt.length !== 1 || typeof prompt[0] !== "string") throw bad("Send one text prompt per request", "unsupported_parameter");
    prompt = prompt[0];
  }
  if (typeof prompt !== "string") throw bad("prompt must be a string");
  if (body.echo) throw new GwErr(400, "unsupported_parameter", "echo is not offered");
  if (body.suffix != null && typeof body.suffix !== "string") throw bad("suffix must be a string");
  const so = Sp.structured(body, body.response_format ?? {}, schemaOf);
  return mkReq({ model: body.model, kind: "completion", prompt, suffix: body.suffix ?? null, max_tokens: Sp.maxTokens(body, ["max_tokens"], 16),
    response_schema: so?.json ?? null, json_mode: !!so?.json_object, structured: so, service_tier: tierOf(body.service_tier), task,
    sampling: Sp.sampling(body, true), cache_salt: Sp.cacheSalt(body) });
}
function completionLogprobs(lps: Row[] | null): Row | null {
  if (lps == null) return null;
  const offsets: number[] = []; let at = 0;
  for (const t of lps) { offsets.push(at); at += t.token.length; }
  return { tokens: lps.map((t) => t.token), token_logprobs: lps.map((t) => t.logprob),
    top_logprobs: lps.map((t) => Object.fromEntries(t.top_logprobs.map((a: Row) => [a.token, a.logprob]))), text_offset: offsets };
}
function completionResponse(r: Row, f: Row) {
  const p = r.input_tokens + r.cache_read_input_tokens;
  return { id: `cmpl-${r.id}`, object: "text_completion", created: r.created, model: r.model,
    choices: f.choices.map((c: Row, i: number) => ({ index: i, text: c.content ?? "", logprobs: completionLogprobs(c.logprobs), finish_reason: c.finish_reason })),
    usage: { prompt_tokens: p, completion_tokens: r.output_tokens, total_tokens: p + r.output_tokens, prompt_tokens_details: { cached_tokens: r.cache_read_input_tokens } },
    ...extras(r) };
}

const HERMES = /<tool_call>\s*([\s\S]*?)\s*<\/tool_call>/g;
function callOf(o: any): Row | null {
  if (!o || typeof o !== "object" || typeof o.name !== "string") return null;
  let args = o.arguments ?? o.parameters ?? {};
  if (typeof args === "string") { try { args = JSON.parse(args); } catch { return null; } }
  return { name: o.name, arguments: args && typeof args === "object" && !Array.isArray(args) ? args : {} };
}
function parseTools(parser: string, t: string | null): [string | null, Row[]] {
  if (!t) return [t, []];
  try {
    if (parser === "hermes") {
      const blocks = [...t.matchAll(HERMES)].map((m) => m[1]);
      const calls = blocks.map((b) => callOf(JSON.parse(b)));
      if (blocks.length && calls.every(Boolean)) { const rest = t.replace(HERMES, "").trim(); return [rest || null, calls as Row[]]; }
    } else if (parser === "llama3_json") {
      const b = t.trim().replace(/^<\|python_tag\|>/, "").trim();
      if (b.startsWith("{")) { const o = JSON.parse(b); const c = callOf(o); if (c && ("parameters" in o || "arguments" in o)) return [null, [c]]; }
    } else if (parser === "mistral" && t.includes("[TOOL_CALLS]")) {
      const i = t.indexOf("[TOOL_CALLS]");
      const items = JSON.parse(t.slice(i + 12).trim());
      const calls = (Array.isArray(items) ? items : [items]).map(callOf);
      if (calls.length && calls.every(Boolean)) return [t.slice(0, i).trim() || null, calls as Row[]];
    }
  } catch { /* plain text */ }
  return [t, []];
}

function finishOne(c: Row, r: Row, req: InfReq, index: number): Row {
  let content = c.text, calls: Row[] = [...(c.tool_calls ?? [])];
  // Fallback: the engine returned the model's raw text (it ran without --tool-call-parser).
  if (req.tools && !calls.length && content) [content, calls] = parseTools(r.tool_parser, content);
  const so = req.structured ?? {};
  if (!calls.length && (req.response_schema !== null || req.json_mode)) {
    try { JSON.parse(content || ""); } catch { throw new GwErr(502, "structured_output_invalid", "The reply is not valid JSON"); }
  }
  if (!calls.length && "choice" in so && !so.choice.includes(content)) throw new GwErr(502, "structured_output_invalid", "The reply is not one of the choices");
  const suffix = index === 0 ? "" : `_${index}`;
  calls = calls.map((x, i) => ({ id: `call_${r.id}${suffix}_${i}`, name: x.name, arguments: x.arguments }));
  const reason = calls.length ? "tool_calls" : c.finish_reason !== "tool_calls" ? c.finish_reason : "stop";
  return { content, tool_calls: calls, finish_reason: reason, reasoning: c.reasoning ?? null, logprobs: calls.length ? null : c.logprobs ?? null };
}
function finish(r: Row, req: InfReq): Row {
  const raw: Row[] = r.choices ?? [{ text: r.text, finish_reason: r.finish_reason, tool_calls: r.tool_calls, reasoning: r.reasoning, logprobs: r.logprobs }];
  const choices = raw.map((c, i) => finishOne(c, r, req, i));
  return { ...choices[0], choices };
}

const usageOpenai = (r: Row) => { const p = r.input_tokens + r.cache_read_input_tokens;
  return { prompt_tokens: p, completion_tokens: r.output_tokens, total_tokens: p + r.output_tokens, prompt_tokens_details: { cached_tokens: r.cache_read_input_tokens } }; };
const extras = (r: Row) => ({ service_tier: r.service_tier, ...(r.route ? { route: r.route } : {}),
  ...(r.timing ? { timing: r.timing } : {}),                 // time to first token and total latency the gateway measured (ms)
  ...(r.guardrails?.length ? { guardrails: r.guardrails.map((g: Row) => ({ rail: g.rail, stage: g.stage })) } : {}) });

function messageOf(c: Row): Row {
  const message: Row = { role: "assistant", content: c.content };
  if (c.reasoning != null) message.reasoning = c.reasoning;        // vLLM's field (chat_completion/protocol.py:112-113)
  if (c.tool_calls.length) message.tool_calls = c.tool_calls.map((t: Row) => ({ id: t.id, type: "function", function: { name: t.name, arguments: pyJson(t.arguments) } }));
  return message;
}
function chatResponse(r: Row, f: Row) {
  const choices: Row[] = f.choices ?? [f];
  return { id: `chatcmpl-${r.id}`, object: "chat.completion", created: r.created, model: r.model,
    choices: choices.map((c, i) => ({ index: i, message: messageOf(c), logprobs: c.logprobs != null ? { content: c.logprobs } : null, finish_reason: c.finish_reason })),
    usage: usageOpenai(r), ...extras(r) };
}
function chatChunks(r: Row, f: Row, includeUsage: boolean): string[] {
  const base = { id: `chatcmpl-${r.id}`, object: "chat.completion.chunk", created: r.created, model: r.model };
  const ev = (delta: Row, fr: string | null = null) => "data: " + pyJson({ ...base, choices: [{ index: 0, delta, finish_reason: fr }] }) + "\n\n";
  const out = [ev({ role: "assistant", content: "" })];
  if (f.reasoning) f.reasoning.split(" ").forEach((w: string, i: number) => out.push(ev({ reasoning: i === 0 ? w : " " + w })));
  if (f.content && !f.tool_calls.length) f.content.split(" ").forEach((w: string, i: number) => {
    const lp = f.logprobs && i < f.logprobs.length ? f.logprobs[i] : null;
    if (lp) out.push("data: " + pyJson({ ...base, choices: [{ index: 0, delta: { content: i === 0 ? w : " " + w }, logprobs: { content: [lp] }, finish_reason: null }] }) + "\n\n");
    else out.push(ev({ content: i === 0 ? w : " " + w }));
  });
  f.tool_calls.forEach((c: Row, i: number) => out.push(ev({ tool_calls: [{ index: i, id: c.id, type: "function", function: { name: c.name, arguments: pyJson(c.arguments) } }] })));
  out.push(ev({}, f.finish_reason));
  if (includeUsage) out.push("data: " + pyJson({ ...base, choices: [], usage: usageOpenai(r) }) + "\n\n");
  out.push("data: [DONE]\n\n");
  return out;
}

function fromResponses(body: Row, task: string | null): InfReq {
  requireFields(body, "model", "input");
  const messages: Row[] = body.instructions ? [{ role: "system", content: body.instructions }] : [];
  const items = Array.isArray(body.input) ? body.input : [{ role: "user", content: body.input }];
  for (const it of items) {
    const kind = it.type ?? "message";
    if (kind === "message") messages.push({ role: it.role ?? "user", content: text(it.content) });
    else if (kind === "function_call") messages.push({ role: "assistant", content: pyJson({ name: it.name, arguments: it.arguments }) });
    else if (kind === "function_call_output") messages.push({ role: "tool", content: text(it.output) });
    else throw bad(`Input item type '${kind}' is not supported`);
  }
  const tools = (body.tools ?? []).filter((t: Row) => t.type === "function").map((t: Row) => ({ name: t.name, description: t.description ?? "",
    parameters: t.parameters ?? { type: "object", properties: {} } }));
  let choice = body.tool_choice ?? "auto";
  if (choice && typeof choice === "object") choice = { name: choice.name };
  const fmt = body.text?.format ?? {};
  const rf = fmt.type === "json_schema" ? { type: "json_schema", json_schema: { schema: fmt.schema } } : fmt.type === "json_object" ? { type: "json_object" } : null;
  const so = Sp.structured(body, rf, schemaOf);
  const [effort, include] = Sp.reasoning(body);
  const smp = Sp.sampling(body);
  return mkReq({ model: body.model, messages, max_tokens: Sp.maxTokens(body, ["max_output_tokens"]), tools: tools.length ? tools : null, tool_choice: choice,
    response_schema: so?.json ?? null, json_mode: !!so?.json_object, service_tier: tierOf(body.service_tier), task: body.metadata?.task || task,
    structured: so, sampling: Object.fromEntries(Object.entries(smp).filter(([k]) => ["temperature", "top_p", "seed"].includes(k))),
    reasoning_effort: effort, include_reasoning: include, cache_salt: Sp.cacheSalt(body) });
}
function responsesResponse(r: Row, f: Row, body: Row) {
  const output: Row[] = [];
  if (f.reasoning) output.push({ type: "reasoning", id: `rs_${r.id}`, summary: [], content: [{ type: "reasoning_text", text: f.reasoning }] });
  if (f.content && !f.tool_calls.length) output.push({ type: "message", id: `msg_${r.id}`, status: "completed", role: "assistant",
    content: [{ type: "output_text", text: f.content, annotations: [] }] });
  for (const c of f.tool_calls) output.push({ type: "function_call", id: `fc_${c.id}`, call_id: c.id, name: c.name, arguments: pyJson(c.arguments), status: "completed" });
  const incomplete = f.finish_reason === "length";
  const p = r.input_tokens + r.cache_read_input_tokens;
  return { id: `resp_${r.id}`, object: "response", created_at: r.created, status: incomplete ? "incomplete" : "completed",
    incomplete_details: incomplete ? { reason: "max_output_tokens" } : null, error: null, model: r.model, output, instructions: body.instructions ?? null,
    text: body.text || { format: { type: "text" } }, store: false,
    usage: { input_tokens: p, input_tokens_details: { cached_tokens: r.cache_read_input_tokens }, output_tokens: r.output_tokens,
      output_tokens_details: { reasoning_tokens: words(f.reasoning ?? "").length }, total_tokens: p + r.output_tokens }, ...extras(r) };
}
function fromMessages(body: Row, task: string | null): InfReq {
  requireFields(body, "model", "messages", "max_tokens");
  const messages: Row[] = [];
  if (body.system) messages.push({ role: "system", content: text(body.system) });
  for (const m of body.messages) {
    if (!m || typeof m !== "object" || !["user", "assistant"].includes(m.role)) throw bad("Each message needs a role of user or assistant");
    const blocks = Array.isArray(m.content) ? m.content : [];
    const role = blocks.length && blocks.every((b: Row) => b && b.type === "tool_result") ? "tool" : m.role;
    messages.push({ role, content: text(m.content) });
  }
  const tools = (body.tools ?? []).map((t: Row) => ({ name: t.name, description: t.description ?? "", parameters: t.input_schema ?? { type: "object", properties: {} } }));
  const tc = body.tool_choice ?? { type: "auto" };
  let choice: any = ({ auto: "auto", any: "required", none: "none" } as Row)[tc.type] ?? "auto";
  if (tc.type === "tool") choice = { name: tc.name };
  const fmt = body.output_format ?? body.output_config?.format ?? {};
  const smp = Sp.sampling({ temperature: body.temperature, top_p: body.top_p, top_k: body.top_k, stop: body.stop_sequences });
  return mkReq({ model: body.model, messages, max_tokens: Sp.maxTokens(body, ["max_tokens"]), tools: tools.length ? tools : null, tool_choice: choice,
    response_schema: fmt.type === "json_schema" ? schemaOf(fmt.schema) : null, service_tier: tierOf(body.service_tier), task, sampling: smp });
}
function messagesResponse(r: Row, f: Row) {
  const content: Row[] = [];
  if (f.content && !f.tool_calls.length) content.push({ type: "text", text: f.content });
  for (const c of f.tool_calls) content.push({ type: "tool_use", id: `toolu_${c.id}`, name: c.name, input: c.arguments });
  const stop = ({ tool_calls: "tool_use", length: "max_tokens" } as Row)[f.finish_reason] ?? "end_turn";
  return { id: `msg_${r.id}`, type: "message", role: "assistant", model: r.model, content, stop_reason: stop, stop_sequence: null,
    usage: { input_tokens: r.input_tokens, cache_creation_input_tokens: 0, cache_read_input_tokens: r.cache_read_input_tokens, output_tokens: r.output_tokens,
      service_tier: r.service_tier }, ...(r.route ? { route: r.route } : {}) };
}
function fromEmbeddings(body: Row): InfReq {
  requireFields(body, "model", "input");
  const inputs = Array.isArray(body.input) ? body.input : [body.input];
  if (!inputs.every((i: any) => typeof i === "string")) throw bad("input must be a string or a list of strings");
  return mkReq({ model: body.model, kind: "embeddings", inputs, service_tier: tierOf(body.service_tier) });
}
function embeddingsResponse(r: Row, body: Row) {
  const dims = body.dimensions;
  const n = r.input_tokens + r.cache_read_input_tokens;
  return { object: "list", data: r.embeddings.map((v: number[], i: number) => ({ object: "embedding", index: i, embedding: dims ? v.slice(0, dims) : v })),
    model: r.model, usage: { prompt_tokens: n, total_tokens: n } };
}
function fromRerank(body: Row): InfReq {
  requireFields(body, "model", "query", "documents");
  const docs = body.documents.map((d: any) => (typeof d === "string" ? d : d && typeof d === "object" ? text([d]) : String(d)));
  return mkReq({ model: body.model, kind: "rerank", query: String(body.query), documents: docs, service_tier: tierOf(body.service_tier) });
}
function rerankResponse(r: Row, body: Row) {
  const order = r.scores.map((_: number, i: number) => i).sort((a: number, b: number) => r.scores[b] - r.scores[a] || a - b);
  const top = body.top_n || order.length;
  const docs = body.documents.map((d: any) => (typeof d === "string" ? d : text([d])));
  return { id: `rerank-${r.id}`, model: r.model, results: order.slice(0, top).map((i: number) => ({ index: i, relevance_score: r.scores[i],
    ...(body.return_documents ? { document: { text: docs[i] } } : {}) })), usage: { total_tokens: r.input_tokens + r.cache_read_input_tokens } };
}
export function openaiError(e: A.GatewayError): [Row, Record<string, string>] {
  const body = { error: { message: e.message, type: ERROR_TYPES[e.status] ?? "api_error", code: e.code, param: null, ...e.extra } };
  return [body, "retry_after" in e.extra ? { "Retry-After": String(e.extra.retry_after) } : {}];
}
function anthropicError(e: A.GatewayError): [Row, Record<string, string>] {
  const body = { type: "error", error: { type: ERROR_TYPES[e.status] ?? "api_error", message: e.message, code: e.code, ...e.extra } };
  return [body, "retry_after" in e.extra ? { "retry-after": String(e.extra.retry_after) } : {}];
}

// ------------------------------------------------------------------ the batch system (MockBatchSystem)

const WINDOWS: Record<string, number> = { "24h": 86400 };
const ENDPOINTS = ["/v1/chat/completions", "/v1/responses", "/v1/embeddings"];
const batchSys = () => A.gateway() && (A as any) && batches();
const batches = () => (A.gateway().batch_jobs ??= {}) as Record<string, Row>;
void batchSys;

function validateLines(data: Uint8Array): Row[] {
  const out: Row[] = [], ids = new Set<string>();
  new TextDecoder().decode(data).split(/\r?\n/).forEach((raw, i) => {
    const n = i + 1;
    if (!raw.trim()) return;
    let line: any;
    try { line = JSON.parse(raw); } catch { throw new GwErr(400, "invalid_batch_file", `Line ${n} is not JSON`); }
    if (!line || typeof line !== "object" || Array.isArray(line) || !line.custom_id || line.method !== "POST" || !ENDPOINTS.includes(line.url) ||
      !line.body || typeof line.body !== "object" || !line.body.model)
      throw new GwErr(400, "invalid_batch_file", `Line ${n} needs custom_id, method POST, url in ['/v1/chat/completions', '/v1/responses', '/v1/embeddings'] and a body with a model`);
    if (ids.has(line.custom_id)) throw new GwErr(400, "invalid_batch_file", `Line ${n} repeats custom_id '${line.custom_id}'`);
    ids.add(line.custom_id);
    out.push(line);
  });
  if (!out.length) throw new GwErr(400, "invalid_batch_file", "The file has no requests");
  return out;
}

function runLine(line: Row, key: Row, jobId: string, allowed: boolean): Row {
  const body = line.body, url = line.url;
  if (url === "/v1/embeddings") { const req = fromEmbeddings(body); req.batch_id = jobId; return embeddingsResponse(inferForKey(key, req, allowed), body); }
  const req = url === "/v1/chat/completions" ? fromChat(body, null) : fromResponses(body, null);
  req.batch_id = jobId; req.service_tier = "standard";
  const r = inferForKey(key, req, allowed);
  const f = finish(r, req);
  return url === "/v1/chat/completions" ? chatResponse(r, f) : responsesResponse(r, f, body);
}

function batchSubmit(spec: Row): string {
  const ext = `bq-${spec.job_id}`;
  const lines = validateLines(A.storageBytes(spec.input_uri) ?? new Uint8Array());
  batches()[ext] = { spec, created: now(), next: 0, out: [], err: [], status: { state: "in_progress", total: lines.length, completed: 0, failed: 0,
    in_progress_at: now(), finished_at: null, output_written: false, error_written: false, output_uri: spec.output_uri, error_uri: spec.error_uri } };
  return ext;
}
function batchClose(job: Row, state: string) {
  const st = job.status, spec = job.spec;
  const enc = (rows: Row[]) => utf8(rows.map((l) => pyJson(l)).join("\n") + "\n");
  if (job.out.length) { A.storagePut(spec.output_uri, enc(job.out)); st.output_written = true; }
  if (job.err.length) { A.storagePut(spec.error_uri, enc(job.err)); st.error_written = true; }
  job.out = []; job.err = [];
  st.state = state; st.finished_at = now();
}
function batchStatus(ext: string): Row {
  const job = batches()[ext];
  if (!job) return { state: "failed", total: 0, completed: 0, failed: 0 };
  const st = job.status;
  if (st.state !== "in_progress") return st;
  if (now() >= job.created + BATCH_START_SECONDS) batchRun(job);
  if (st.state === "in_progress" && now() >= job.created + job.spec.window_seconds) batchClose(job, "expired");
  return st;
}
function batchRun(job: Row) {
  const spec = job.spec, st = job.status;
  let key: Row | null;
  try { key = keyInfo(spec.key_external_id); } catch { key = null; }
  const lines = validateLines(A.storageBytes(spec.input_uri) ?? new Uint8Array());
  while (job.next < lines.length) {
    const line = lines[job.next];
    const rid = `batch_req_${spec.job_id.slice(-8)}_${String(job.next).padStart(6, "0")}`;
    if (!key) {
      job.err.push({ id: rid, custom_id: line.custom_id, response: null, error: { code: "invalid_api_key", message: "The submitting key was revoked" } });
      st.failed++; job.next++; continue;
    }
    try {
      const body = runLine(line, key, spec.job_id, spec.serverless_allowed);
      job.out.push({ id: rid, custom_id: line.custom_id, response: { status_code: 200, request_id: rid, body }, error: null });
      st.completed++;
    } catch (e) {
      if (!(e instanceof GwErr)) throw e;
      if (e.code === "capacity_exceeded") return;
      job.err.push({ id: rid, custom_id: line.custom_id, response: { status_code: e.status, request_id: rid, body: openaiError(e)[0] }, error: null });
      st.failed++;
    }
    job.next++;
  }
  batchClose(job, "completed");
}
function batchCancel(ext: string) {
  const job = batches()[ext];
  if (job && ["validating", "in_progress"].includes(job.status.state)) batchClose(job, "cancelled");
}

// ------------------------------------------------------------------ usage sources and prices (usage.py)

const METERS = ["input_tokens", "cache_read_input_tokens", "output_tokens"];
const pyF = (n: number) => (Number.isInteger(n) ? `${n}.0` : String(n));
const eventId = (...parts: any[]) => "ue_" + sha256(["inference-dataplane", ...parts.map(String)].join("|")).slice(0, 32);

export function tokenSource(orgId: string, start: number, end: number): A.UsageLine[] {
  const sums = new Map<string, number>();
  for (const r of (dp().token_records as Row[])) {
    if (r.organisation_id !== orgId || !(start <= r.ts && r.ts < end)) continue;
    const day = Math.floor(r.ts / A.DAY) * A.DAY;
    for (const m of METERS) if (r[m]) {
      const k = JSON.stringify([r.project_id, r.service_key, r.resource_id, r.sku_prefix, day, m]);
      sums.set(k, (sums.get(k) ?? 0) + r[m]);
    }
  }
  return [...sums.keys()].sort().map((k) => {
    const [project, service, resource, prefix, day, meter] = JSON.parse(k);
    const sku = `${prefix}.${meter}`;
    const l = A.usageLine(orgId, project, service, resource, meter, sums.get(k)!, "tokens", sku, Math.max(day, start), Math.min(day + A.DAY, end));
    l.event_id = eventId(orgId, project, resource, sku, pyF(day));
    return l;
  });
}

export function reservationSource(orgId: string, start: number, end: number): A.UsageLine[] {
  const out: A.UsageLine[] = [];
  for (const [rid, r] of Object.entries(dp().reservations as Record<string, Row>)) {
    if (r.organisation_id !== orgId) continue;
    const stop = r.cancelled !== null ? r.cancelled : now();
    const sku = `reserved.${r.model}.throughput`;
    for (const [a, b] of A.splitByDay(r.created, stop, start, end)) {
      const l = A.usageLine(orgId, r.project_id, "serverless", rid, "reserved_ktpm_seconds", (b - a) * r.tpm / 1000, "kTPM-seconds", sku, a, b);
      l.event_id = eventId(orgId, r.project_id, rid, sku, pyF(Math.floor(a / A.DAY)));
      out.push(l);
    }
  }
  return out;
}

function registerPrices() {
  const M = 1_000_000;
  const add = (sku: string, e: [string, number, number]) => { if (!(sku in A.MOCK_PRICES)) A.MOCK_PRICES[sku] = e; };
  for (const [model, s] of Object.entries(SERVERLESS)) {
    const base: Row = { input_tokens: s.price_input, cache_read_input_tokens: s.price_input * CACHED_FRACTION, output_tokens: s.price_output };
    for (const [meter, price] of Object.entries(base) as [string, number][]) {
      for (const [t, mult] of Object.entries(TIER_MULTIPLIER)) add(`serverless.${model}${t === "standard" ? "" : `.${t}`}.${meter}`, ["1M tokens", price * mult, M]);
      add(`batch.${model}.${meter}`, ["1M tokens", price * BATCH_MULTIPLIER, M]);
      add(`reserved.${model}.${meter}`, ["1M tokens", 0, M]);
    }
    add(`reserved.${model}.throughput`, ["1k TPM-hour", RESERVED_PER_KTPM_HOUR, 3600]);
  }
  for (const m of METERS) add(`dedicated.lora.${m}`, ["1M tokens", 0, M]);
}

function reconcileTokens(orgId: string, projectIds: Set<string>, start: number, end: number) {
  const s = Math.floor(start / A.DAY) * A.DAY, e = Math.ceil(end / A.DAY) * A.DAY;
  const ledger = new Map<string, number>();
  for (const ev of where("usage_events", (x) => x.organisation_id === orgId && projectIds.has(x.project_id) && METERS.includes(x.meter) && x.ts_start >= s && x.ts_start < e)) {
    const k = JSON.stringify([ev.project_id, ev.resource_id, ev.meter]);
    ledger.set(k, (ledger.get(k) ?? 0) + Number(ev.quantity));
  }
  const counters = A.tokenCounters(orgId, s, e);
  const keys = new Set<string>();
  for (const k of ledger.keys()) { const [p, r] = JSON.parse(k); keys.add(JSON.stringify([p, r])); }
  for (const k of counters.keys()) if (projectIds.has(JSON.parse(k)[0])) keys.add(k);
  const rows: Row[] = [];
  let matched = true;
  for (const k of [...keys].sort()) {
    const [project, resource] = JSON.parse(k);
    for (const meter of METERS) {
      const lv = Math.trunc(ledger.get(JSON.stringify([project, resource, meter])) ?? 0);
      const ev = Math.trunc(counters.get(k)?.[meter] ?? 0);
      matched = matched && lv === ev;
      rows.push({ project_id: project, resource_id: resource, meter, ledger: lv, endpoint: ev, difference: lv - ev, matched: lv === ev });
    }
  }
  return { from: A.pyIso(s), to: A.pyIso(e), matched, rows };
}

// usage.cache_stats: hit rate per resource and what the cache saved, cached input tokens x (input price - cached input
// price), both from the BillingAdapter; null with a reason when a token SKU has no price (GPU-time billing).
function cacheStats(orgId: string, projectId: string, start: number, end: number) {
  const acc: Record<string, Row> = {};
  const cached: Record<string, Record<string, number>> = {};
  for (const line of A.tokenUsage(orgId, start, end).lines) {
    if (line.project_id !== projectId || !["input_tokens", "cache_read_input_tokens"].includes(line.meter)) continue;
    const a = (acc[line.resource_id] ??= { resource_id: line.resource_id, input_tokens: 0, cache_read_input_tokens: 0 });
    a[line.meter] += Math.trunc(line.quantity);
    if (line.meter === "cache_read_input_tokens") {
      const bySku = (cached[line.resource_id] ??= {});
      bySku[line.sku] = (bySku[line.sku] ?? 0) + Math.trunc(line.quantity);
    }
  }
  return Object.values(acc).map((a) => { const total = a.input_tokens + a.cache_read_input_tokens;
    return { ...a, prompt_tokens: total, hit_rate: total ? round(a.cache_read_input_tokens / total, 4) : 0,
      ...cacheSaving(orgId, cached[a.resource_id] ?? {}) } as Row; })
    .sort((a, b) => (a.resource_id < b.resource_id ? -1 : 1));
}

function cacheSaving(orgId: string, cached: Record<string, number>): Row {
  if (!Object.keys(cached).length) return { saved: 0.0, currency: null, saved_reason: null };
  let saved = 0, currency: string | null = null;
  for (const [sku, tokens] of Object.entries(cached)) {
    const inputSku = sku.slice(0, sku.lastIndexOf(".")) + ".input_tokens";
    const pin = A.priceFor(orgId, inputSku), pc = A.priceFor(orgId, sku);
    if (pin.unit_price <= 0 || pin.pricing_unit === "unit" || pc.pricing_unit === "unit" || pin.currency !== pc.currency)
      return { saved: null, currency: null, saved_reason: `No per-token input price for ${inputSku} (billed another way, for example by GPU time)` };
    saved += tokens * (pin.unit_price / pin.units_per_pricing_unit - pc.unit_price / pc.units_per_pricing_unit);
    currency = pin.currency;
  }
  return { saved: Math.round(saved * 1e6) / 1e6, currency, saved_reason: null };
}

// ------------------------------------------------------------------ onboarding (A1.22)

const STEPS = ["licence_gate", "quantise", "benchmark", "quality_gate", "parser_tests", "canary_release"];
const MOCK_DELTA: Record<string, number> = { none: 0, fp8: 0.004, int8: 0.008, int4: 0.02 };
class StepFailed extends Error { constructor(public code: string, message: string, public detail: Row = {}) { super(message); } }

function parserTests(parser: string) {
  const cases: [string, Row][] = [["get_weather", { city: "Sydney", unit: "celsius" }], ["lookup", { ids: [1, 2], exact: true }], ["ping", {}]];
  let passed = 0;
  for (const [name, args] of cases) {
    const [, calls] = parseTools(parser, formatToolCall(parser, name, args));
    if (calls.length === 1 && calls[0].name === name && JSON.stringify(calls[0].arguments) === JSON.stringify(args)) passed++;
  }
  if (!parseTools(parser, "No tool needed.")[1].length) passed++;
  return { parser, cases: cases.length + 1, passed };
}

function runOnboarding(project: Row, actor: string, version: Row, endpoint: Row, q: string, gpuType: string, tolerance: number, canaryPct: number,
                       minTps: number | null, run: Row) {
  const model = byId("models", version.model_id)!;
  const parser = toolParserFor(model.base_model || model.name);
  const state: Row = {};
  const isoNow = () => A.pyIso(Date.now() / 1000);
  const steps: Record<string, () => Row> = {
    licence_gate: () => { const st = licenceStatus(model); if (!st.approved) throw new StepFailed("licence_not_approved", `${model.name}: licence '${st.licence_id}' is not approved`, st); return st; },
    quantise: () => {
      const uri = q === "none" ? version.artifact_uri : `${version.artifact_uri.replace(/\/+$/, "")}-${q}`;
      const out = { artifact_uri: uri, scheme: q, tool: "llm-compressor (mock)", size_ratio: ({ none: 1.0, fp8: 0.5, int8: 0.5, int4: 0.27 } as Row)[q] };
      state.candidate = q === "none" ? version : Sv.registerVersion(model, actor, { artifact_uri: uri, kind: version.kind });
      run.candidate_version_id = state.candidate.id;
      return { ...out, candidate_version_id: state.candidate.id };
    },
    benchmark: () => {
      const h = parseInt(sha256(state.candidate.artifact_uri).slice(0, 4), 16);
      const out = { tool: "guidellm (mock)", gpu_type: gpuType, output_tokens_per_second_per_gpu: 2000 + (h % 1000), time_to_first_token_ms_p50: 80 + (h % 40),
        time_to_first_token_ms_p95: 160 + (h % 80) };
      if (minTps !== null && out.output_tokens_per_second_per_gpu < minTps) throw new StepFailed("below_throughput_target", "Throughput is below the target sheet", out);
      return out;
    },
    quality_gate: () => {
      const base = 0.7, cand = round(base - MOCK_DELTA[q], 6);
      const delta = round(base - cand, 6);
      const out: Row = { tool: "lm-evaluation-harness (mock)", suite: "general", baseline_score: base, candidate_score: cand, delta, tolerance };
      if (delta > tolerance) throw new StepFailed("quality_gate_failed", `Score dropped by ${delta}, more than the tolerance ${tolerance}`, out);
      const c = state.candidate;
      if (c.id !== version.id && c.stage === "candidate") { c.stage = "approved"; out.approved_version_id = c.id; }
      return out;
    },
    parser_tests: () => { const out = parserTests(parser); if (out.passed !== out.cases) throw new StepFailed("parser_tests_failed", `${out.cases - out.passed} parser cases failed`, out); return out; },
    canary_release: () => {
      try { Sv.deploy(endpoint, state.candidate, model, Sv.settingsFor(project), "canary", canaryPct, actor); } catch (e) {
        if (e instanceof LifecycleError) throw new StepFailed(e.code, e.message);
        throw e;
      }
      return { endpoint_id: endpoint.id, version_id: state.candidate.id, traffic_percent: canaryPct };
    },
  };
  const record: Row[] = [];
  let failed = false;
  for (const name of STEPS) {
    if (failed) { record.push({ step: name, status: "not_run" }); continue; }
    const started = isoNow();
    try { const detail = steps[name](); record.push({ step: name, status: "passed", started_at: started, finished_at: isoNow(), detail }); } catch (e) {
      if (!(e instanceof StepFailed)) throw e;
      failed = true;
      record.push({ step: name, status: "failed", started_at: started, finished_at: isoNow(), error: { code: e.code, message: e.message }, detail: e.detail });
    }
  }
  run.steps = record; run.status = failed ? "failed" : "succeeded"; run.finished_at = stamp();
}

// ------------------------------------------------------------------ control routes (control.py)

const dt: Schema = (v, loc, errs) => {
  const t = typeof v === "string" ? parseTime(v) : null;
  if (t === null) { errs.push({ type: "datetime_from_date_parsing", loc, msg: "Input should be a valid datetime or date, invalid character in year", input: v, ctx: { error: "invalid character in year" } }); return undefined; }
  return t;
};
function windowOf(start: number | null, end: number | null): [number, number] {
  const e = end ?? now() + 1;
  return [start ?? e - 31 * 86400, e];
}

const PolicyIn = obj({ requests_per_minute: opt(int({ ge: 1, le: 1_000_000 })), tokens_per_minute: opt(int({ ge: 1, le: 100_000_000 })),
  token_budget: opt(int({ ge: 0 })), approved_models: opt(list(str(), { max: 200 })) }, { forbid: true });
const ProvenanceIn = obj({ licence_id: str({ min: 1, max: 100 }), source_repo: opt(str({ max: 300 })), revision: opt(str({ max: 100 })),
  sha256: opt(str({ pattern: "^[0-9a-f]{64}$" })), model_card: opt(dict()) }, { forbid: true });
const SignupIn = obj({ accept_terms: bool() });
const multipleOf1000: Schema = (v, loc, errs) => {
  const r = int({ ge: 1000, le: 10_000_000 })(v, loc, errs);
  if (typeof r === "number" && r % 1000) { errs.push({ type: "multiple_of", loc, msg: "Input should be a multiple of 1000", input: v, ctx: { multiple_of: 1000 } }); return undefined; }
  return r;
};
const ReservationIn = obj({ model: str(), tokens_per_minute: multipleOf1000 });
const RuleIn = obj({ task: opt(str({ max: 60 })), max_price_per_mtok: opt(num({ ge: 0 })), targets: list(str(), { min: 1, max: 10 }) });
const RouteIn = obj({ rules: def(list(RuleIn, { max: 50 }), []), default: def(list(str(), { max: 10 }), []) }, { forbid: true });
const AdapterIn = obj({ endpoint_id: str(), model_version_id: str(), name: str({ min: 2, max: 40, pattern: "^[a-z0-9][a-z0-9-]*$" }) });
const OnboardingIn = obj({ model_version_id: str(), endpoint_id: str(), quantisation: def(str({ pattern: "^(none|fp8|int8|int4)$" }), "fp8"),
  gpu_type: def(str({ pattern: "^(H200|H100|B200)$" }), "H200"), quality_tolerance: def(num({ ge: 0, le: 0.5 }), 0.01),
  canary_percent: def(int({ ge: 1, le: 50 }), 10), min_tokens_per_second: opt(num({ ge: 0 })), licence: opt(ProvenanceIn) }, { forbid: true });

const policyOut = (p: Row) => ({ id: p.id, scope: p.api_key_id ? "key" : "project", api_key_id: p.api_key_id, requests_per_minute: p.requests_per_minute,
  tokens_per_minute: p.tokens_per_minute, token_budget: p.token_budget, approved_models: p.approved_models, updated_by: p.updated_by, updated_at: iso(p.updated_at) });
const provenanceOut = (p: Row) => ({ model_id: p.model_id, licence_id: p.licence_id, source_repo: p.source_repo, revision: p.revision, sha256: p.sha256,
  model_card: p.model_card, recorded_by: p.recorded_by, recorded_at: iso(p.recorded_at) });
const reservationOut = (r: Row) => ({ id: r.id, model: r.model, tokens_per_minute: r.tokens_per_minute, status: r.status, sku: `reserved.${r.model}.throughput`,
  created_at: iso(r.created_at), created_by: r.created_by, cancelled_at: iso(r.cancelled_at) });
const routeOut = (r: Row) => ({ id: r.id, name: r.name, model: `route/${r.name}`, rules: r.rules, default: r.default, revision: r.revision,
  updated_by: r.updated_by, updated_at: iso(r.updated_at) });
const adapterOut = (a: Row) => { const v = byId("model_versions", a.model_version_id);
  return { id: a.id, endpoint_id: a.endpoint_id, model_version_id: a.model_version_id, version: v ? v.version : null, name: a.name, model: a.model_name,
    status: a.status, created_at: iso(a.created_at), created_by: a.created_by }; };
const runOut = (r: Row) => ({ id: r.id, model_version_id: r.model_version_id, endpoint_id: r.endpoint_id, quantisation: r.quantisation,
  quality_tolerance: r.quality_tolerance, canary_percent: r.canary_percent, status: r.status, candidate_version_id: r.candidate_version_id, steps: r.steps,
  created_by: r.created_by, created_at: iso(r.created_at), finished_at: iso(r.finished_at) });

function pushPolicy(p: Row, key: Row | null) {
  const g = dp();
  const value = { requests_per_minute: p.requests_per_minute, tokens_per_minute: p.tokens_per_minute, token_budget: p.token_budget, approved_models: p.approved_models };
  const [scope, ref] = key ? ["key", key.external_id] : ["project", p.project_id];
  g.policies[`${scope}|${ref}`] = value;
  for (const k of Object.keys(g.buckets)) if (k.startsWith(`${scope}|${ref}|`)) delete g.buckets[k];
}

function setPolicy(user: Row, project: Row, key: Row | null, body: Row) {
  let p = find("inference_gateway_policies", (x) => x.organisation_id === user.organisation_id && x.project_id === project.id && x.api_key_id === (key ? key.id : null));
  const before = p ? policyOut(p) : null;
  if (!p) p = insert("inference_gateway_policies", { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, api_key_id: key ? key.id : null });
  Object.assign(p, body, { updated_by: user.email, updated_at: stamp() });
  pushPolicy(p, key);
  P.audit(user, "inference.policy.set", key ? key.id : project.id, { before, after: policyOut(p) });
  return policyOut(p);
}

function keyOf(user: Row, project: Row, id: string) {
  const k = find("api_keys", (x) => x.id === id && x.organisation_id === user.organisation_id && x.project_id === project.id);
  if (!k) deny("not_found", "API key not found", 404);
  return k;
}

function refreshBlocks(model: Row) {
  const g = dp();
  const versionIds = new Set(where("model_versions", (v) => v.model_id === model.id).map((v) => v.id));
  const eps = new Set([...where("endpoint_routes", (r) => r.organisation_id === model.organisation_id && versionIds.has(r.model_version_id)).map((r) => r.endpoint_id),
    ...where("inference_lora_adapters", (a) => a.organisation_id === model.organisation_id && versionIds.has(a.model_version_id) && a.status === "loaded").map((a) => a.endpoint_id)]);
  for (const eid of eps) {
    const vids = [...where("endpoint_routes", (r) => r.endpoint_id === eid).map((r) => r.model_version_id),
      ...where("inference_lora_adapters", (a) => a.endpoint_id === eid && a.status === "loaded").map((a) => a.model_version_id)];
    const ms = [...new Set(vids.map((v) => byId("model_versions", v)!.model_id))].map((id) => byId("models", id)!);
    const badM = ms.filter((m) => !licenceStatus(m).approved);
    if (badM.length) g.blocked[eid] = `${badM[0].name} has no approved licence`; else delete g.blocked[eid];
  }
}

function recordProvenance(user: Row, project: Row, model: Row, body: Row) {
  let p = find("inf_model_provenance", (x) => x.model_id === model.id && x.organisation_id === user.organisation_id);
  const before = p ? provenanceOut(p) : null;
  if (!p) p = insert("inf_model_provenance", { model_id: model.id, organisation_id: project.organisation_id, project_id: project.id });
  Object.assign(p, body, { recorded_by: user.email, recorded_at: stamp() });
  P.audit(user, "inference.provenance.set", model.id, { before, after: provenanceOut(p) });
  refreshBlocks(model);
  return p;
}

const pq = (r: Req) => r.q("project_id");
const fromTo = (r: Req): [number | null, number | null] => [r.q("from", dt, null), r.q("to", dt, null)];

// products/inference/control.py load_adapter, also called by fine-tuning's checkpoint deploy.
export function loadAdapterFor(u: Row, pid: string, body: Row) {
  const [project, endpoint] = loadEndpoint(u, pid, body.endpoint_id, "create");
  const version = Sv.getVersion(project, body.model_version_id);
  if (!version) deny("not_found", "Model version not found", 404);
  if (version.kind !== "lora") deny("not_an_adapter", "Only LoRA versions can be loaded as adapters", 422);
  const routes = Sv.routesOf(endpoint);
  if (!routes.length) deny("not_deployed", "Deploy the base model to this endpoint first", 409);
  const base = byId("models", byId("model_versions", routes[0].model_version_id)!.model_id)!;
  const model = byId("models", version.model_id)!;
  if (!model.base_model || model.base_model !== base.base_model)
    deny("base_model_mismatch", `The adapter is for ${model.base_model}; the endpoint serves ${base.base_model}`, 409);
  let auto = false;
  try { checkDeployable(model); auto = Sv.checkDeployableStage(version, Sv.settingsFor(project)); } catch (e) { Sv.raise(e); }
  if (find("inference_lora_adapters", (a) => a.endpoint_id === endpoint.id && a.name === body.name && a.status === "loaded"))
    deny("already_exists", "An adapter with this name is loaded on the endpoint", 409);
  const a = insert("inference_lora_adapters", { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, endpoint_id: endpoint.id,
    model_version_id: version.id, name: body.name, model_name: `${endpoint.model_name}:${body.name}`, status: "loaded", created_by: u.email, created_at: stamp() });
  try { A.loadAdapter(endpoint.external_id, body.name, version.artifact_uri); } catch (e) {
    if (e instanceof A.LoraLimitError) deny("max_loras_reached", e.message, 409);
    throw e;
  }
  dp().adapters[a.model_name] = { adapter_id: a.id, endpoint_id: endpoint.id, organisation_id: project.organisation_id, project_id: project.id };
  if (auto) P.audit(u, "model_version.stage", version.id, { before: "candidate", after: "approved", reason: "require_eval_gate is off" });
  P.audit(u, "inference.adapter.load", a.id, { after: adapterOut(a) });
  return adapterOut(a);
}

export function registerControl(R: Router) {
  const B = "/v1/inference";
  R.get(`${B}/policies`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); r.check();
    const [project] = P.requireAny(u, pid, "read", SERVICES);
    const rows = where("inference_gateway_policies", (p) => p.organisation_id === u.organisation_id && p.project_id === project.id)
      .sort((a, b) => (a.api_key_id === b.api_key_id ? 0 : a.api_key_id === null ? -1 : b.api_key_id === null ? 1 : a.api_key_id < b.api_key_id ? -1 : 1));
    return { items: rows.map(policyOut) };
  });
  R.put(`${B}/policies/project`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); const body = r.body(PolicyIn); r.check();
    const [project] = P.requireAny(u, pid, "manage", SERVICES);
    return setPolicy(u, project, null, body);
  });
  R.put(`${B}/policies/keys/{api_key_id}`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); const body = r.body(PolicyIn); r.check();
    const [project] = P.requireAny(u, pid, "manage", SERVICES);
    return setPolicy(u, project, keyOf(u, project, r.params.api_key_id), body);
  });
  R.del(`${B}/policies/keys/{api_key_id}`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); r.check();
    const [project] = P.requireAny(u, pid, "manage", SERVICES);
    const key = keyOf(u, project, r.params.api_key_id);
    const p = find("inference_gateway_policies", (x) => x.organisation_id === u.organisation_id && x.project_id === project.id && x.api_key_id === key.id);
    if (!p) deny("not_found", "No policy for this key", 404);
    delete dp().policies[`key|${key.external_id}`];
    P.audit(u, "inference.policy.delete", key.id, { before: policyOut(p) });
    remove("inference_gateway_policies", (x) => x.id === p.id);
    return noContent();
  }, 204);
  R.get(`${B}/catalogue`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); r.check();
    const [project] = P.requireAny(u, pid, "read", SERVICES);
    const own = where("models", (m) => m.organisation_id === u.organisation_id && m.project_id === project.id).sort((a, b) => (a.name < b.name ? -1 : 1));
    const items = Object.keys(CATALOGUE_PROVENANCE).map(catalogueEntry);
    return { items, approved: items.filter((i) => i.licence_approved).map((i) => i.name),
      project_models: own.map((m) => ({ model_id: m.id, name: m.name, source: m.source, base_model: m.base_model, ...licenceStatus(m) })) };
  });
  R.put(`${B}/models/{model_id}/provenance`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); const body = r.body(ProvenanceIn); r.check();
    const [project] = P.requireAny(u, pid, "create", ["models", ...SERVICES]);
    const model = find("models", (m) => m.id === r.params.model_id && m.organisation_id === u.organisation_id && m.project_id === project.id);
    if (!model) deny("not_found", "Model not found", 404);
    const p = recordProvenance(u, project, model, body);
    return { ...provenanceOut(p), ...licenceStatus(model) };
  });
  R.get(`${B}/serverless/models`, () => ({ items: Object.keys(publishedServerless()).map(serverlessEntry) }));
  R.post(`${B}/serverless/signup`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); const body = r.body(SignupIn); r.check();
    P.requireOrgAdmin(u);
    const project = P.getProject(u, pid);
    if (!body.accept_terms) deny("terms_not_accepted", "Accept the serverless terms to sign up", 422);
    const ent = find("entitlements", (e) => e.organisation_id === u.organisation_id && e.service_key === "serverless");
    if (!ent) insert("entitlements", { id: uuid(), organisation_id: u.organisation_id, service_key: "serverless", status: "active" });
    else if (ent.status !== "active") ent.status = "active";
    if (!P.projectServiceKeys(project.id).has("serverless")) insert("project_services", { project_id: project.id, service_key: "serverless" });
    if (!find("inference_serverless_signups", (s) => s.project_id === project.id))
      insert("inference_serverless_signups", { project_id: project.id, organisation_id: project.organisation_id, accepted_terms: true, signed_up_by: u.email, signed_up_at: stamp() });
    P.audit(u, "serverless.signup", project.id, { after: { serverless: true } });
    return { project_id: project.id, serverless: true, models: Object.keys(publishedServerless()).map(serverlessEntry) };
  }, 201);
  R.get(`${B}/cache-stats`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); const [s0, e0] = fromTo(r); r.check();
    const [project] = P.requireAny(u, pid, "read", SERVICES);
    const [s, e] = windowOf(s0, e0);
    return { from: A.pyIso(s), to: A.pyIso(e), items: cacheStats(u.organisation_id, project.id, s, e) };
  });
  R.get(`${B}/reconciliation`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); const [s0, e0] = fromTo(r); r.check();
    const [project] = P.requireAny(u, pid, "read", SERVICES);
    const [s, e] = windowOf(s0, e0);
    return reconcileTokens(u.organisation_id, new Set([project.id]), s, e);
  });
  R.get(`${B}/reservations`, (r) => {
    const u = P.currentUser(r); const pid = pq(r);
    const limit = r.q("limit", int({ ge: 1, le: MAX_LIMIT }), 50), cursor = r.q("cursor", str(), null); r.check();
    const [project] = P.requireAny(u, pid, "read", SERVICES);
    const rows = where("inference_reservations", (x) => x.organisation_id === u.organisation_id && x.project_id === project.id)
      .sort((a, b) => b.created_at - a.created_at || (a.id < b.id ? -1 : 1));
    return page(rows, limit, cursor, reservationOut);
  });
  R.post(`${B}/reservations`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); const body = r.body(ReservationIn); r.check();
    const [project] = P.requireAny(u, pid, "create", SERVICES);
    const g = dp();
    if (!(body.model in g.serverless_models)) deny("model_not_found", `${body.model} is not offered for reserved throughput`, 404);
    const room = Math.trunc(SERVERLESS[body.model].pool_tpm * RESERVABLE_SHARE) - reservedTpm(body.model);
    if (body.tokens_per_minute > room) deny("insufficient_capacity", `Only ${Math.max(room, 0)} tokens per minute can still be reserved for ${body.model}`, 409);
    const res = insert("inference_reservations", { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, model: body.model,
      tokens_per_minute: body.tokens_per_minute, status: "active", created_by: u.email, created_at: stamp(), cancelled_at: null });
    g.reservations[res.id] = { organisation_id: project.organisation_id, project_id: project.id, model: body.model, tpm: body.tokens_per_minute, created: now(), cancelled: null };
    P.audit(u, "inference.reservation.create", res.id, { after: reservationOut(res) });
    return reservationOut(res);
  }, 201);
  R.del(`${B}/reservations/{reservation_id}`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); r.check();
    const [project] = P.requireAny(u, pid, "create", SERVICES);
    const res = find("inference_reservations", (x) => x.id === r.params.reservation_id && x.organisation_id === u.organisation_id && x.project_id === project.id);
    if (!res) deny("not_found", "Reservation not found", 404);
    if (res.status === "active") {
      const gr = dp().reservations[res.id];
      if (gr && gr.cancelled === null) gr.cancelled = now();
      res.status = "cancelled"; res.cancelled_at = stamp();
      P.audit(u, "inference.reservation.cancel", res.id, { before: "active", after: "cancelled" });
    }
    return reservationOut(res);
  });
  R.get(`${B}/routes`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); r.check();
    const [project] = P.requireAny(u, pid, "read", SERVICES);
    return { items: where("inference_routing_rules", (x) => x.organisation_id === u.organisation_id && x.project_id === project.id)
      .sort((a, b) => (a.name < b.name ? -1 : 1)).map(routeOut) };
  });
  R.put(`${B}/routes/{name}`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); const body = r.body(RouteIn); r.check();
    const [project] = P.requireAny(u, pid, "create", SERVICES);
    const name = r.params.name;
    if (!(name.length >= 2 && name.length <= 40) || !/^[a-z0-9]+$/.test(name.replace(/-/g, "")) || name !== name.toLowerCase())
      deny("invalid_request", "Route names are 2-40 lower-case letters, digits and hyphens", 422);
    if (!body.rules.length && !body.default.length) deny("invalid_request", "Give at least one rule or a default chain", 422);
    let x = find("inference_routing_rules", (y) => y.organisation_id === u.organisation_id && y.project_id === project.id && y.name === name);
    const before = x ? routeOut(x) : null;
    if (!x) x = insert("inference_routing_rules", { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, name, rules: [], default: [], revision: 0 });
    x.rules = body.rules; x.default = [...body.default]; x.revision += 1; x.updated_by = u.email; x.updated_at = stamp();
    dp().routes[`${project.id}|${name}`] = { rules: x.rules, default: x.default };
    P.audit(u, "inference.route.set", x.id, { before, after: routeOut(x) });
    return routeOut(x);
  });
  R.del(`${B}/routes/{name}`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); r.check();
    const [project] = P.requireAny(u, pid, "create", SERVICES);
    const x = find("inference_routing_rules", (y) => y.organisation_id === u.organisation_id && y.project_id === project.id && y.name === r.params.name);
    if (!x) deny("not_found", "Route not found", 404);
    delete dp().routes[`${project.id}|${r.params.name}`];
    P.audit(u, "inference.route.delete", x.id, { before: routeOut(x) });
    remove("inference_routing_rules", (y) => y.id === x.id);
    return noContent();
  }, 204);
  R.get(`${B}/adapters`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); const eid = r.q("endpoint_id", str(), null); r.check();
    const [project] = P.requireAny(u, pid, "read", SERVICES);
    return { items: where("inference_lora_adapters", (a) => a.organisation_id === u.organisation_id && a.project_id === project.id && a.status === "loaded" &&
      (!eid || a.endpoint_id === eid)).sort((a, b) => (a.name < b.name ? -1 : 1)).map(adapterOut) };
  });
  R.post(`${B}/adapters`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); const body = r.body(AdapterIn); r.check();
    return loadAdapterFor(u, pid, body);
  }, 201);
  R.del(`${B}/adapters/{adapter_id}`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); r.check();
    const [project] = P.requireAny(u, pid, "read", SERVICES);
    const a = find("inference_lora_adapters", (x) => x.id === r.params.adapter_id && x.organisation_id === u.organisation_id && x.project_id === project.id && x.status === "loaded");
    if (!a) deny("not_found", "Adapter not found", 404);
    const [, endpoint] = loadEndpoint(u, pid, a.endpoint_id, "create");
    delete dp().adapters[a.model_name];
    A.unloadAdapter(endpoint.external_id, a.name);
    a.status = "unloaded";
    P.audit(u, "inference.adapter.unload", a.id, { before: "loaded", after: "unloaded" });
    return noContent();
  }, 204);
  R.post(`${B}/onboarding`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); const body = r.body(OnboardingIn); r.check();
    const [project, endpoint] = loadEndpoint(u, pid, body.endpoint_id, "create");
    const version = Sv.getVersion(project, body.model_version_id);
    if (!version || version.organisation_id !== u.organisation_id) deny("not_found", "Model version not found in this project", 404);
    const model = byId("models", version.model_id)!;
    if (body.licence) recordProvenance(u, project, model, body.licence);
    const run = insert("inference_onboarding_runs", { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, model_version_id: version.id,
      endpoint_id: endpoint.id, quantisation: body.quantisation, quality_tolerance: body.quality_tolerance, canary_percent: body.canary_percent,
      status: "running", steps: [], candidate_version_id: null, created_by: u.email, created_at: stamp(), finished_at: null });
    runOnboarding(project, u.email, version, endpoint, body.quantisation, body.gpu_type, body.quality_tolerance, body.canary_percent, body.min_tokens_per_second, run);
    P.audit(u, "inference.onboarding.run", run.id, { status: run.status, steps: run.steps.map((s: Row) => [s.step, s.status]) });
    return runOut(run);
  }, 201);
  R.get(`${B}/onboarding`, (r) => {
    const u = P.currentUser(r); const pid = pq(r);
    const limit = r.q("limit", int({ ge: 1, le: MAX_LIMIT }), 50), cursor = r.q("cursor", str(), null); r.check();
    const [project] = P.requireAny(u, pid, "read", SERVICES);
    const rows = where("inference_onboarding_runs", (x) => x.organisation_id === u.organisation_id && x.project_id === project.id)
      .sort((a, b) => b.created_at - a.created_at || (a.id < b.id ? -1 : 1));
    return page(rows, limit, cursor, runOut);
  });
  R.get(`${B}/onboarding/{run_id}`, (r) => {
    const u = P.currentUser(r); const pid = pq(r); r.check();
    const [project] = P.requireAny(u, pid, "read", SERVICES);
    const x = find("inference_onboarding_runs", (y) => y.id === r.params.run_id && y.organisation_id === u.organisation_id && y.project_id === project.id);
    if (!x) deny("not_found", "Onboarding run not found", 404);
    return runOut(x);
  });
}

export function registerInternal(R: Router) {
  const I = "/v1/internal/inference";
  R.get(`${I}/reconciliation`, (r) => {
    P.operator(r);
    const orgId = r.q("organisation_id"); const [s0, e0] = fromTo(r); r.check();
    const projects = new Set(where("projects", (p) => p.organisation_id === orgId).map((p) => p.id));
    const [s, e] = windowOf(s0, e0);
    return reconcileTokens(orgId, projects, s, e);
  });
  R.put(`${I}/pools/{pool}`, (r) => {
    P.operator(r);
    const tpm = r.q("tokens_per_minute", int({ ge: 0 })); r.check();
    const g = dp();
    g.pool_capacity[r.params.pool] = tpm;
    if (g.pools[r.params.pool]) g.pools[r.params.pool].capacity = tpm;
    return { pool: r.params.pool, tokens_per_minute: tpm };
  });
}

// ------------------------------------------------------------------ data plane routes (dataplane.py)

type Caller = { key: Row; project: Row; allowed: boolean; organisation_id: string; project_id: string; tiers: string[] | null };
// The approved commercial profile's tiers (commercial.py); null = no approved profile, every tier open.
function checkTier(c: Caller, tier: string) {
  if (c.tiers && !c.tiers.includes(tier))
    throw new GwErr(403, "tier_not_in_plan", `The ${tier} tier is not in this organisation's plan; ask your account team to add it`);
}
function inferAs(c: Caller, req: InfReq): Row {
  checkTier(c, req.service_tier);
  return Pv.isExternal(req.model) ? inferExternal(c, req) : inferForKey(c.key, req, c.allowed);
}
// ext/<connection>/<model> (dataplane.py Caller._external): scope and guardrails as for every model, then the provider.
function inferExternal(c: Caller, req: InfReq): Row {
  if (!c.key.scopes.includes("inference")) throw new GwErr(403, "scope_not_allowed", "Key does not allow inference");
  let rails: Row | null = null, out: Row;
  try {
    rails = req.kind === "chat" ? guardrailsFor(c.project_id) : null;
    if (rails) req = inputRails(rails, req);
    out = Pv.infer(c, req);
  } catch (e) {
    if (e instanceof GwErr) dp().refusals.push({ ts: now(), organisation_id: c.organisation_id, project_id: c.project_id,
      key_id: c.key.external_id, model: req.model, code: e.code, status: e.status });
    throw e;
  }
  if (rails && out.text) {
    const res = Rails.checkOutput(rails, out.text);
    out.text = res.allowed ? res.text : "I can't help with that.";
    out.guardrails = res.fired;
  }
  return out;
}
function caller(r: Req): Caller {
  const auth = r.header("authorization"), xkey = r.header("x-api-key");
  const bearer = xkey || auth.replace(/^Bearer /, "").trim();
  const key = authenticate(bearer);
  const project = byId("projects", key.project_id);
  if (!project || project.organisation_id !== key.organisation_id) throw new GwErr(401, "invalid_api_key", "Invalid or revoked API key");
  const allowed = P.entitledKeys(project.organisation_id).has("serverless") && P.projectServiceKeys(project.id).has("serverless");
  return { key, project, allowed, organisation_id: project.organisation_id, project_id: project.id, tiers: approvedTiers(project.organisation_id) };
}
async function call(r: Req, fn: (c: Caller) => any, anthropic = false): Promise<Reply> {
  try {
    const out = await fn(caller(r));
    return out && typeof out === "object" && "status" in out && ("body" in out || "text" in out || "stream" in out) && out.__reply ? out : json(out);
  } catch (e) {
    if (!(e instanceof GwErr)) throw e;
    const [body, headers] = (anthropic ? anthropicError : openaiError)(e);
    return json(body, e.status, headers);
  }
}
const reply = (x: Reply) => Object.assign(x, { __reply: true });

const tsOf = (t: number | null) => (t == null ? null : Math.trunc(t));
const fileOut = (f: Row) => ({ id: f.id, object: "file", bytes: f.bytes, created_at: tsOf(f.created_at), filename: f.filename, purpose: f.purpose, status: "processed" });
function fileOf(c: Caller, id: string) {
  const f = find("inference_files", (x) => x.id === id && x.organisation_id === c.organisation_id && x.project_id === c.project_id);
  if (!f) throw new GwErr(404, "not_found", "File not found");
  return f;
}
const fileUri = (c: Caller, id: string) => `s3://${A.DATASET_BUCKET}/${c.organisation_id}/${c.project_id}/inference-files/${id}.jsonl`;
const batchOut = (b: Row) => ({ id: b.id, object: "batch", endpoint: b.endpoint, errors: null, input_file_id: b.input_file_id, completion_window: b.completion_window,
  status: b.status, output_file_id: b.output_file_id, error_file_id: b.error_file_id, created_at: tsOf(b.created_at), in_progress_at: tsOf(b.in_progress_at),
  expires_at: tsOf(b.expires_at), completed_at: tsOf(b.completed_at), expired_at: tsOf(b.expired_at), cancelled_at: tsOf(b.cancelled_at), failed_at: null,
  request_counts: b.request_counts && Object.keys(b.request_counts).length ? b.request_counts : { total: 0, completed: 0, failed: 0 }, metadata: b.batch_metadata });

function refreshBatch(b: Row): Row {
  if (!["validating", "in_progress", "cancelling"].includes(b.status)) return b;
  const st = batchStatus(b.external_id);
  b.request_counts = { total: st.total, completed: st.completed, failed: st.failed };
  b.in_progress_at = b.in_progress_at ?? st.in_progress_at;
  if (["completed", "expired", "cancelled"].includes(st.state)) {
    b.status = st.state;
    b[({ completed: "completed_at", expired: "expired_at", cancelled: "cancelled_at" } as Row)[st.state]] = st.finished_at;
    for (const [written, attr, uri] of [[st.output_written, "output_file_id", st.output_uri], [st.error_written, "error_file_id", st.error_uri]] as [boolean, string, string][]) {
      if (written && uri) {
        const data = A.storageBytes(uri) ?? new Uint8Array();
        const f = insert("inference_files", { id: "file-" + hexToken(12), organisation_id: b.organisation_id, project_id: b.project_id, purpose: "batch_output",
          filename: `${b.id}_${attr.split("_")[0]}.jsonl`, bytes: data.length, lines: new TextDecoder().decode(data).split("\n").filter((l, i, a) => i < a.length - 1 || l).length,
          uri, created_at: stamp() });
        b[attr] = f.id;
      }
    }
  } else b.status = st.state;
  return b;
}
function batchOf(c: Caller, id: string) {
  const b = find("inference_batches", (x) => x.id === id && x.organisation_id === c.organisation_id && x.project_id === c.project_id);
  if (!b) throw new GwErr(404, "not_found", "Batch not found");
  return b;
}

export function registerDataplane(R: Router) {
  const B = "/v1/inference";
  const bodyDict = (r: Req) => { const b = r.body(dict()); r.check(); return b; };
  R.post(`${B}/chat/completions`, (r) => {
    const body = bodyDict(r);
    return call(r, (c) => {
      const req = fromChat(body, r.header("x-task") || null);
      const res = inferAs(c, req);
      const f = finish(res, req);
      if (body.stream) {
        const chunks = chatChunks(res, f, !!body.stream_options?.include_usage);
        // Paced like a real engine (a word every ~25 ms) so the console shows the reply arriving.
        let i = 0;
        const stream = new ReadableStream<Uint8Array>({ async pull(ctl) {
          if (i > 0) await new Promise((res) => setTimeout(res, 25));
          if (i < chunks.length) ctl.enqueue(utf8(chunks[i++])); else ctl.close();
        } });
        return reply({ status: 200, stream, contentType: "text/event-stream; charset=utf-8" });
      }
      return chatResponse(res, f);
    });
  });
  R.post(`${B}/completions`, (r) => {
    const body = bodyDict(r);
    return call(r, (c) => {
      if (body.stream) throw new GwErr(400, "unsupported_parameter", "Streaming is offered on /chat/completions");
      const req = fromCompletions(body, r.header("x-task") || null);
      const res = inferAs(c, req);
      return completionResponse(res, finish(res, req));
    });
  });
  R.post(`${B}/responses`, (r) => {
    const body = bodyDict(r);
    return call(r, (c) => {
      if (body.previous_response_id) throw new GwErr(400, "unsupported_parameter", "Responses are not stored; send the full input instead");
      if (body.stream) throw new GwErr(400, "unsupported_parameter", "Streaming is offered on /chat/completions");
      const req = fromResponses(body, r.header("x-task") || null);
      const res = inferAs(c, req);
      return responsesResponse(res, finish(res, req), body);
    });
  });
  R.post(`${B}/anthropic/v1/messages`, (r) => {
    const body = bodyDict(r);
    return call(r, (c) => {
      if (body.stream) throw new GwErr(400, "unsupported_parameter", "Streaming is offered on /chat/completions");
      const req = fromMessages(body, r.header("x-task") || null);
      const res = inferAs(c, req);
      return messagesResponse(res, finish(res, req));
    }, true);
  });
  R.post(`${B}/embeddings`, (r) => { const body = bodyDict(r); return call(r, (c) => embeddingsResponse(inferAs(c, fromEmbeddings(body)), body)); });
  R.post(`${B}/rerank`, (r) => { const body = bodyDict(r); return call(r, (c) => rerankResponse(inferAs(c, fromRerank(body)), body)); });
  R.get(`${B}/models`, (r) => call(r, (c) => {
    const g = dp();
    const items: Row[] = [];
    if (c.allowed) for (const [m, v] of Object.entries(g.serverless_models as Record<string, Row>)) items.push({ id: m, object: "model", owned_by: "shared-pool", type: v.type });
    for (const [n, p] of Object.entries(g.published as Record<string, Row>)) if (p.project_id === c.project_id) items.push({ id: n, object: "model", owned_by: "project", type: "chat" });
    for (const [n, a] of Object.entries(g.adapters as Record<string, Row>)) if (a.project_id === c.project_id) items.push({ id: n, object: "model", owned_by: "project", type: "lora" });
    for (const k of Object.keys(g.routes)) { const [pid, name] = k.split("|"); if (pid === c.project_id) items.push({ id: `route/${name}`, object: "model", owned_by: "project", type: "route" }); }
    for (const m of Pv.modelsFor(c.organisation_id)) if (m.enabled) items.push({ id: m.model, object: "model", owned_by: m.provider, type: "external" });
    return { object: "list", data: items };
  }));
  R.post(`${B}/files`, async (r) => {
    const form = r.form;
    const file = form?.get("file"), purpose = form?.get("purpose");
    const errs: Row[] = [];
    if (!(file instanceof Blob)) errs.push({ type: "missing", loc: ["body", "file"], msg: "Field required", input: null });
    if (typeof purpose !== "string") errs.push({ type: "missing", loc: ["body", "purpose"], msg: "Field required", input: null });
    if (errs.length) { r.errors.push(...(errs as any)); r.check(); }
    const data = new Uint8Array(await (file as Blob).arrayBuffer());
    return call(r, (c) => {
      if (purpose !== "batch") throw new GwErr(400, "invalid_request", "Only purpose 'batch' is supported");
      if (data.length > MAX_FILE_BYTES) throw new GwErr(413, "file_too_large", "Batch files are limited to 100 MB");
      const lines = validateLines(data);
      const f = insert("inference_files", { id: "file-" + hexToken(12), organisation_id: c.organisation_id, project_id: c.project_id, purpose: "batch",
        filename: ((file as File).name || "batch.jsonl").slice(0, 255), bytes: data.length, lines: lines.length, uri: "", created_at: stamp() });
      f.uri = fileUri(c, f.id);
      A.storagePut(f.uri, data);
      return fileOut(f);
    });
  });
  R.get(`${B}/files/{file_id}`, (r) => call(r, (c) => fileOut(fileOf(c, r.params.file_id))));
  R.get(`${B}/files/{file_id}/content`, (r) => call(r, (c) => {
    const data = A.storageBytes(fileOf(c, r.params.file_id).uri);
    if (!data) throw new GwErr(404, "not_found", "File content not found");
    return reply(plain(new TextDecoder().decode(data), "application/jsonl"));
  }));
  R.post(`${B}/batches`, (r) => {
    const body = bodyDict(r);
    return call(r, (c) => {
      checkTier(c, "batch");
      const window = body.completion_window ?? "24h";
      if (!(window in WINDOWS)) throw new GwErr(400, "invalid_request", "completion_window must be one of ['24h']");
      if (!ENDPOINTS.includes(body.endpoint)) throw new GwErr(400, "invalid_request", "endpoint must be one of ['/v1/chat/completions', '/v1/responses', '/v1/embeddings']");
      const f = fileOf(c, String(body.input_file_id));
      if (f.purpose !== "batch") throw new GwErr(400, "invalid_request", "input_file_id must be a file uploaded with purpose 'batch'");
      const lines = validateLines(A.storageBytes(f.uri) ?? new Uint8Array());
      if (lines.some((l) => l.url !== body.endpoint)) throw new GwErr(400, "invalid_batch_file", "Every line's url must match the batch endpoint");
      const created = now();
      const b = insert("inference_batches", { id: "batch_" + hexToken(12), organisation_id: c.organisation_id, project_id: c.project_id, api_key_id: c.key.external_id,
        endpoint: body.endpoint, input_file_id: f.id, output_file_id: null, error_file_id: null, completion_window: window, status: "validating", request_counts: {},
        batch_metadata: body.metadata ?? null, external_id: null, created_at: created, expires_at: created + WINDOWS[window], in_progress_at: null, completed_at: null,
        expired_at: null, cancelled_at: null });
      b.external_id = batchSubmit({ job_id: b.id, organisation_id: c.organisation_id, project_id: c.project_id, key_external_id: c.key.external_id, endpoint: b.endpoint,
        input_uri: f.uri, output_uri: fileUri(c, b.id + "-output"), error_uri: fileUri(c, b.id + "-errors"), window_seconds: WINDOWS[window], serverless_allowed: c.allowed });
      Object.assign(b, { status: "in_progress", in_progress_at: created, request_counts: { total: lines.length, completed: 0, failed: 0 } });
      return batchOut(b);
    });
  });
  R.get(`${B}/batches`, (r) => {
    const limit = r.q("limit", int({ ge: 1, le: 100 }), 20); r.check();
    return call(r, (c) => ({ object: "list", data: where("inference_batches", (b) => b.organisation_id === c.organisation_id && b.project_id === c.project_id)
      .sort((a, b) => b.created_at - a.created_at || (a.id < b.id ? -1 : 1)).slice(0, limit).map((b) => batchOut(refreshBatch(b))) }));
  });
  R.get(`${B}/batches/{batch_id}`, (r) => call(r, (c) => batchOut(refreshBatch(batchOf(c, r.params.batch_id)))));
  R.post(`${B}/batches/{batch_id}/cancel`, (r) => call(r, (c) => {
    const b = batchOf(c, r.params.batch_id);
    if (["validating", "in_progress"].includes(b.status)) batchCancel(b.external_id);
    return batchOut(refreshBatch(b));
  }));
}

export function init() {
  A.TOKEN_SOURCES.push(tokenSource);
  A.COMPUTE_SOURCES.push(reservationSource);
  registerPrices();
  Sv.RESOURCE_NAMES.push(["inference_reservations", "reserved_throughput"], ["inference_lora_adapters", "lora_adapter"], ["inference_batches", "batch_job"]);
}
void HttpError; void anyS;
