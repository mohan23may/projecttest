// products/assistant (docs/ASSISTANT.md): the platform assistant's read-only routes with the mock adapter.
//
// The plan is built from the existing routes, called in-process with the caller's own headers so their permission
// checks and organisation filter apply unchanged (tools.py), then every table is restored (the API's readonly(db)
// rollback) before the audit record is written. The intent and the question are never stored. The gateway adapter
// is API-only: the artifact always plans with the deterministic mock, as ASSISTANT_ADAPTER=mock does.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { HttpError, Invalid, Req, Router, Row, bool, def, int, iso, obj, opt, str, wall } from "./core";
import * as Rule from "./capacity";
import * as A from "./adapters";
import CAT_JSON from "./data/assistant.json";
import { facts as guideFacts } from "./guide";
import { measuresOf } from "./finetuning";
import * as P from "./perm";
import { projectPrefix } from "./routes_core";
import { S, byId, where } from "./state";

const CAT: any = CAT_JSON;
const WORKFLOWS: Record<string, Row> = Object.fromEntries(CAT.workflows.map((w: Row) => [w.id, w]));
const HOURS_PER_MONTH = Rule.HOURS_PER_MONTH;
const SENSITIVE = ["confidential", "restricted"];
const SERVICE_NAMES: Record<string, string> = { k8s: "Managed Kubernetes", slurm: "Managed Slurm", models: "Models", jobs: "Jobs and queues",
  inference: "Inference endpoints", serverless: "Serverless tokens" };
const RECOMMENDATION_CODES = ["release", "rightsize", "scale_to_zero", "move_to_serverless"];

const CITATIONS: Record<string, [string, string, string]> = {
  journeys: ["Project state (journeys)", "/v1/projects/{pid}/journeys", ""],
  regions: ["Regions and GPU pools", "/v1/platform/regions", "/capacity?tab=regions"],
  sovereignty: ["Sovereignty policies", "/v1/platform/sovereignty", "/capacity?tab=regions"],
  capacity: ["Quotas and holdings", "/v1/platform/capacity", "/capacity?tab=quotas"],
  reservations: ["Reservations", "/v1/platform/reservations", "/capacity?tab=quotas"],
  catalogue: ["Catalogue shapes and SKUs", "/v1/platform/catalogue", "/usage?tab=skus"],
  prices: ["Rate card (billing platform)", "/v1/prices", "/usage?tab=skus"],
  usage: ["Usage over the last 30 days (metering)", "/v1/usage?project_id={pid}", "/usage"],
  datasets: ["Datasets and their classification", "/v1/datasets?project_id={pid}", "/data?tab=datasets"],
  clusters: ["Managed clusters", "/v1/platform/clusters?project_id={pid}", "/clusters"],
  utilisation: ["GPU utilisation over the last 7 days", "/v1/utilisation?project_id={pid}", "/utilisation"],
  measures: ["Fine-tune measures and insights", "/v1/workloads/fine-tuning/compare?project_id={pid}", "/fine-tune?tab=compare"],
  estimate: ["Fine-tune estimate (rate card)", "/v1/workloads/fine-tunes/estimate?project_id={pid}", "/fine-tune?tab=new"],
  gateway: ["Gateway latency and goodput against objectives", "/v1/gateway/analytics?project_id={pid}", "/gateway?tab=overview"],
  policies: ["Gateway policies", "/v1/inference/policies?project_id={pid}", "/gateway?tab=keys"],
  plan: ["Deployment planner (sizing and price)", "/v1/deployments/plan?project_id={pid}", "/deployments?tab=new"],
  evidence: ["Sovereignty evidence", "/v1/platform/sovereignty/evidence", "/capacity?tab=regions"],
  pipeline: ["Pipeline demand items", "/v1/projects/{pid}/capacity-demand", "/capacity?tab=pipeline"],
  forecast: ["Capacity forecast (demand against supply)", "/v1/capacity/forecast", "/capacity?tab=forecast"],
};

// ------------------------------------------------------------------ numbers and words

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
// A title inside a sentence: the first letter lowercased, unless the first word is an acronym (GPU, VAST).
export const lc = (text: string) => { const first = text.split(" ")[0]; return first.length > 1 && first === first.toUpperCase() && /[A-Z]/.test(first) ? text : text.slice(0, 1).toLowerCase() + text.slice(1); };
// One decimal at most, thousands separated, no trailing .0: 792, 1,234.5.
const num = (x: number) => x.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 }).replace(/\.0$/, "");
const r2 = (x: number) => Math.round(x * 100 + Number.EPSILON * Math.sign(x)) / 100;
const money = (x: number) => r2(x).toFixed(2);
const pct = (x: number) => `${Number(x).toFixed(0)}%`;
const ceilTo = (x: number, step: number) => Math.ceil(x / step) * step;
const thousands = (n: number) => Math.round(n).toLocaleString("en-US");
// An amount as the option cards show it: thousands separated, two places (49,056.00).
const amountText = (x: number | string) => r2(Number(x)).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const isAre = (n: number, one = "is", many = "are") => (n === 1 ? one : many);
// a, b and c.
const andList = (items: string[]) => { const xs = items.filter(Boolean); return xs.length < 2 ? xs.join("") : xs.slice(0, -1).join(", ") + " and " + xs[xs.length - 1]; };
// a or b; a; b; or c. Items that hold commas themselves are always parted with semicolons.
const orList = (items: string[]) => (items.length < 2 ? items.join("") : items.length === 2 && !items.some((i) => i.includes(","))
  ? `${items[0]} or ${items[1]}` : items.slice(0, -1).join("; ") + "; or " + items[items.length - 1]);
// A rate-card price as the API prints a Decimal: two places unless it has more.
const priceText = (x: number) => (Math.abs(x * 100 - Math.round(x * 100)) < 1e-9 ? x.toFixed(2) : String(x));

function stable(v: any): string {
  if (Array.isArray(v)) return "[" + v.map(stable).join(",") + "]";
  if (v && typeof v === "object") return "{" + Object.keys(v).sort().map((k) => JSON.stringify(k) + ":" + stable(v[k])).join(",") + "}";
  return JSON.stringify(v);
}

function b64url(s: string): string {
  const bytes = new TextEncoder().encode(s);
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function draftToken(workflowId: string, stepId: string, form: string, fields: Row): string {
  return b64url(stable({ v: 1, w: workflowId, s: stepId, f: form, d: fields }));
}

const href = (page: string, token: string | null) => (token ? page + (page.includes("?") ? "&" : "?") + "draft=" + token : page);

// ------------------------------------------------------------------ intent

function words(text: string): string[] {
  const t = text.toLowerCase().replace(/fine tune/g, "fine-tune").replace(/fine tuned/g, "fine-tuned");
  return t.match(/[a-z0-9][a-z0-9-]*/g) ?? [];
}

export function classify(text: string, page: string): [string, string] {
  const ws = words(text);
  let best = { score: 0, i: 0, id: CAT.workflows[0].id };
  CAT.workflows.forEach((w: Row, i: number) => {
    const score = ws.reduce((a, x) => a + (w.keywords[x] ?? 0), 0);
    if (score > best.score) best = { score, i, id: w.id };
  });
  if (best.score > 0) return [best.id, "keywords"];
  const path = page.split("?")[0];
  for (const w of CAT.workflows)
    if (path && w.steps.some(([s]: [string]) => CAT.steps[s].page.split("?")[0] === path)) return [w.id, "page"];
  return [CAT.workflows[0].id, "default"];
}

const BASE_PARAMS = () => ({ months: null as number | null, gpus: null as number | null, gpu_type: null as string | null,
  prefer_cost: false, sovereign: false, scheduler: null as string | null });

export function parameters(text: string): Row {
  const t = text.toLowerCase();
  const out: Row = BASE_PARAMS();
  let m = /\b(\d{1,2})\s*(?:-\s*)?(?:months?|mo)\b/.exec(t);
  if (m) out.months = Math.max(1, Math.min(12, parseInt(m[1], 10)));
  else if (/\b(a|one)\s+year\b|\b12\s*months\b/.test(t)) out.months = 12;
  m = /\b(\d{1,3})\s*(?:x\s*)?(?:gpus?|h100s?|h200s?|b200s?)\b/.exec(t);
  if (m) out.gpus = Math.max(1, Math.min(512, parseInt(m[1], 10)));
  m = /\b(h100|h200|b200)s?\b/.exec(t);
  if (m) out.gpu_type = m[1].toUpperCase();
  out.prefer_cost = /cheap|low[- ]cost|budget|save|saving|cost[- ]effective|inexpensive|frugal/.test(t);
  out.sovereign = /sovereign|australia|onshore|residency|in-country|data must stay/.test(t);
  if (/\bslurm\b/.test(t)) out.scheduler = "slurm";
  else if (/\bkubernetes\b|\bk8s\b/.test(t)) out.scheduler = "kubernetes";
  return out;
}

function cleanParameters(p: Row | null | undefined): Row {
  const base: Row = BASE_PARAMS();
  for (const k of Object.keys(base)) if (p && p[k] !== undefined && p[k] !== null) base[k] = p[k];
  return base;
}

// ------------------------------------------------------------------ tools: existing routes, called in-process

const isReply = (v: any) => v && typeof v === "object" && typeof v.status === "number" &&
  Object.keys(v).every((k) => ["status", "body", "text", "contentType", "headers", "stream", "__reply"].includes(k));

let ROUTER: Router | null = null;

class ToolBox {
  cache: Record<string, any> = {};
  gaps: Record<string, string> = {};
  used: string[] = [];
  prices: Record<string, Row | null> = {};
  org: Row;
  constructor(public r: Req, public user: Row, public project: Row) { this.org = P.org(user.organisation_id); }

  // One route, as the caller. A refusal (HttpError, validation) becomes a data gap; nothing is thrown.
  async call(method: string, path: string, query: Row = {}, body?: any): Promise<any> {
    const found = ROUTER!.find(method, path);
    if (!found || found === "method") throw new Error(`assistant: no route ${method} ${path}`);
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(query)) if (v !== null && v !== undefined) qs.set(k, String(v));
    const raw = body === undefined ? null : new TextEncoder().encode(JSON.stringify(body));
    const req = new Req(method, path, qs, this.r.headers, raw, raw ? "application/json" : "", found.params);
    (req as any).commit = () => {};
    const out = await found.route.handler(req);
    if (isReply(out)) {
      if (out.status >= 400) throw new HttpError(out.status, out.body);
      return out.body;
    }
    return out;
  }

  async load(key: string, fn: () => any): Promise<any> {
    if (key in this.cache) return this.cache[key];
    let value: any = null;
    try {
      value = await fn();
    } catch (e) {
      if (e instanceof HttpError) this.gaps[key] = e.body?.error?.message ?? e.body?.detail ?? "Not available";
      else if (e instanceof Invalid) this.gaps[key] = "Not available";
      else throw e;
      value = null;
    }
    this.cache[key] = value;
    return value;
  }

  // Read a prefetched tool. Only tools the planner reads report their gaps, as in the API where tools run on demand.
  touched = new Set<string>();
  get = (key: string) => { this.touched.add(key); return this.cache[key] ?? null; };

  // While set, the tools one step's status was read from.
  recording: string[] | null = null;
  cite(key: string): string {
    if (!this.used.includes(key)) this.used.push(key);
    if (this.recording && !this.recording.includes(key)) this.recording.push(key);
    return key;
  }

  citations(): Row[] {
    return this.used.map((key) => {
      const [label, resource, page] = CITATIONS[key];
      return { id: key, label, resource: resource.replace("{pid}", this.project.id), page };
    });
  }

  get isAdmin() { return Boolean(this.user.is_org_admin); }
  get contractBilling() { return this.org.billing_mode === "contract"; }
  can(action: string, services: string[]) { return services.length ? services.some((s) => P.can(this.user, this.project, action, s)) : true; }

  // Everything the planner reads, fetched before it runs (the routes may be async; the planner is not).
  async prefetch(workflowId: string, params: Row) {
    const pid = this.project.id;
    this.cache.journeys = guideFacts(this.project);
    await this.load("regions", () => this.call("GET", "/v1/platform/regions"));
    await this.load("sovereignty", async () => {
      const items = (await this.call("GET", "/v1/platform/sovereignty")).items;
      const org = items.find((p: Row) => p.scope === "organisation");
      const mine = items.find((p: Row) => p.project_id === pid);
      return { applies: org && org.sovereign ? org : (mine ?? org ?? null), items };
    });
    await this.load("capacity", () => this.call("GET", "/v1/platform/capacity"));
    await this.load("reservations", async () => (await this.call("GET", "/v1/platform/reservations")).items);
    await this.load("catalogue", () => this.call("GET", "/v1/platform/catalogue"));
    await this.load("usage", async () => {
      const rep = await this.call("GET", "/v1/usage", { project_id: pid, start: iso(wall() - 30 * 86400), group_by: "sku" });
      return { totals: rep.totals, currency: rep.currency, billing_mode: rep.billing_mode, data_as_of: rep.data_as_of };
    });
    await this.load("datasets", async () => (await this.call("GET", "/v1/datasets", { project_id: pid, limit: 100 })).items);
    await this.load("clusters", async () => (await this.call("GET", "/v1/platform/clusters", { project_id: pid })).items);
    await this.load("utilisation", () => this.call("GET", "/v1/utilisation", { project_id: pid, days: 7 }));
    await this.load("measures", () => {
      P.require(this.user, pid, "read", "models");
      const rows = where("wl_fine_tunes", (f) => f.organisation_id === this.user.organisation_id && f.project_id === pid)
        .sort((a, b) => (b.created_at - a.created_at) || (a.id < b.id ? -1 : 1)).slice(0, 20);
      return rows.map((ft) => {
        const m = measuresOf(ft);
        const job = byId("training_jobs", ft.training_job_id);
        return { id: ft.id, name: byId("models", job?.model_id)?.name ?? ft.id, method: ft.method, mfu: m.mfu.value, goodput: m.goodput.value,
          cost_per_million_training_tokens: m.cost.per_million_training_tokens, currency: m.cost.currency,
          insights: m.insights.map((i: Row) => ({ code: i.code, severity: i.severity ?? "info", message: i.message ?? "" })) };
      });
    });
    await this.load("gateway", () => this.call("GET", "/v1/gateway/analytics", { project_id: pid, days: 7 }));
    await this.load("policies", async () => {
      const items = (await this.call("GET", "/v1/inference/policies", { project_id: pid })).items;
      return { project: items.find((p: Row) => p.scope === "project") ?? null };
    });
    await this.load("evidence", () => this.call("GET", "/v1/platform/sovereignty/evidence"));
    if (["capacity-forecast", "cost-review"].includes(workflowId)) {
      await this.load("pipeline", async () => (await this.call("GET", `/v1/projects/${pid}/capacity-demand`)).items);
      await this.load("forecast", () => this.call("GET", "/v1/capacity/forecast", { horizon: 6, scenario: "likely", project_id: pid }));
    }
    const wf = WORKFLOWS[workflowId];
    const decisions = new Set(wf.steps.map(([s]: [string]) => CAT.steps[s].decision));
    const gpu = params.gpu_type ?? "H200";
    if (decisions.has("method")) {
      const ds = (this.get("datasets") ?? []).filter((d: Row) => d.status === "ready" && (d.kind ?? "chat") === "chat");
      const base = this.catalogueVersion("qwen2.5-7b-instruct");
      if (ds.length && base)
        for (const method of ["lora", "qlora", "full"]) {
          const key = `estimate:${method}:${gpu}`;
          await this.load(key, async () => {
            const e = await this.call("POST", "/v1/workloads/fine-tunes/estimate", { project_id: pid },
              { base_model_version_id: base, dataset_id: ds[0].id, method, gpu_type: gpu });
            return { gpus: e.sizing.gpu_count, hours: e.estimate.hours, total: e.estimate.total, currency: e.estimate.currency,
              sku: e.estimate.lines[0].sku };
          });
          if (key in this.gaps) { this.gaps.estimate = this.gaps[key]; delete this.gaps[key]; }
        }
    }
    if (decisions.has("tier")) {
      const [source] = deploySource(this, workflowId);
      if (source) {
        const load = trafficLoad(this.get("gateway"));
        for (const [tier, g] of TIER_CHOICES) {
          const key = `plan:${tier}:${g}`;
          await this.load(key, () => this.call("POST", "/v1/deployments/plan", { project_id: pid },
            { source, tier, load: load ?? {}, gpu_type: g }));
          delete this.gaps[key];
        }
      }
    }
    this.touched.clear();
  }

  regions = () => this.get("regions");
  sovereignty = () => this.get("sovereignty");
  capacity = () => this.get("capacity");
  reservations = () => this.get("reservations");
  catalogue = () => this.get("catalogue");
  usage = () => this.get("usage");
  datasets = () => this.get("datasets");
  clusters = () => this.get("clusters");
  utilisation = () => this.get("utilisation");
  measures = () => this.get("measures");
  gateway = () => this.get("gateway");
  projectPolicy = () => this.get("policies");
  demand = () => this.get("pipeline");
  forecast = () => this.get("forecast");
  facts = () => this.cache.journeys;
  estimate = (method: string, gpu: string) => { this.touched.add("estimate"); return this.get(`estimate:${method}:${gpu}`); };

  price(sku: string): Row | null {
    if (!(sku in this.prices)) {
      const p = A.priceFor(this.user.organisation_id, sku);
      this.prices[sku] = { sku, unit_price: priceText(p.unit_price), value: p.unit_price, pricing_unit: p.pricing_unit,
        currency: p.currency, contract: p.organisation_id != null };
    }
    return this.prices[sku];
  }

  catalogueVersion(name: string): string | null {
    const m = where("models", (x) => x.source === "catalogue" && x.name === name)[0];
    if (!m) return null;
    const v = where("model_versions", (x) => x.model_id === m.id).sort((a, b) => b.version - a.version)[0];
    return v ? v.id : null;
  }

  ownVersions(stages: string[]): Row[] {
    if (!this.can("read", ["models"])) return [];
    const out: Row[] = [];
    for (const m of where("models", (x) => x.organisation_id === this.user.organisation_id && x.project_id === this.project.id && x.source !== "catalogue"))
      for (const v of where("model_versions", (x) => x.model_id === m.id && stages.includes(x.stage)))
        out.push({ id: v.id, model: m.name, version: v.version, stage: v.stage, kind: v.kind, created_at: v.created_at });
    return out.sort((a, b) => b.created_at - a.created_at);
  }
}

const TIER_CHOICES: [string, string | null, string][] = [["serverless", null, "Serverless (pay per token)"], ["dedicated", "H100", "Dedicated H100"],
  ["dedicated", "H200", "Dedicated H200"]];

function trafficLoad(an: Row | null): Row | null {
  if (!an || !an.totals.requests) return null;
  const t = an.totals;
  return { requests_per_minute: Math.max(1, Math.ceil(t.requests / (7 * 1440))),
    prompt_tokens: Math.max(1, Math.floor((t.input_tokens + t.cached_tokens) / t.requests)),
    output_tokens: Math.max(1, Math.floor(t.output_tokens / t.requests)) };
}

function deploySource(tb: ToolBox, workflowId: string): [Row | null, string] {
  if (workflowId === "fine-tune-deploy") {
    const v = tb.ownVersions(["approved", "canary", "live"]);
    return v.length ? [{ kind: "model_version", id: v[0].id }, `${v[0].model} v${v[0].version}`] : [null, ""];
  }
  const vid = tb.catalogueVersion("llama-3.1-8b-instruct");
  return vid ? [{ kind: "model_version", id: vid }, "llama-3.1-8b-instruct"] : [null, ""];
}

// ------------------------------------------------------------------ the context every rule reads

class Ctx {
  prefix: string;
  constructor(public tb: ToolBox, public workflowId: string, public p: Row) {
    this.prefix = tb.project.name.split(/[-_]/)[0] || tb.project.name;
  }
  get f() { return this.tb.facts(); }
  ownDeployed() { const f = this.f; return f.own_routes > 0 || ["dedicated", "shared", "bare_metal"].some((t) => f.tiers[t]); }
  sensitiveDatasets(): Row[] { return (this.tb.datasets() ?? []).filter((d: Row) => SENSITIVE.includes(d.classification)); }
  gpu(): string { return this.p.gpu_type || "H200"; }
  placementRegion(): string | null {
    const a = this.tb.sovereignty()?.applies;
    if (a && a.sovereign) return a.control_plane_region;
    const regs = this.tb.regions();
    return regs ? regs.default_region : null;
  }
  skuOf(pricing: string, gpu: string, products: string[]): Row | null {
    const cat = this.tb.catalogue();
    if (!cat) return null;
    return cat.skus.find((s: Row) => s.pricing === pricing && s.gpu_type === gpu && products.includes(s.product) && s.status === "active") ?? null;
  }
  gpuHour(billingSku: string | null | undefined) { return billingSku ? this.tb.price(billingSku) : null; }
  quotaRoom(gpu: string): [number | null, number, number | null] {
    const cap = this.tb.capacity();
    if (!cap) return [null, 0, null];
    const quota = cap.quotas_by_gpu_type[gpu] ?? cap.gpu_quota_total;
    const held = cap.pools.filter((p: Row) => p.gpu_type === gpu).reduce((a: number, p: Row) => a + p.held, 0);
    return [quota, held, quota - held];
  }
  flagged(): Row[] {
    return (this.tb.utilisation()?.resources ?? []).filter((r: Row) => r.recommendation && RECOMMENDATION_CODES.includes(r.recommendation.code));
  }
}

const cost = (amount: number | null, currency: string | null, unit: string | null, basis: string, sku: string | null = null, missing: string | null = null) =>
  ({ amount: amount === null ? null : money(amount), currency, unit, basis, sku, missing });
const noCost = (basis: string, missing: string | null = null) => ({ amount: null, currency: null, unit: null, basis, sku: null, missing });

// `inPlace` marks what a step that is already done uses ("already in place: risk-batch"), so the choice can be reviewed.
function option(id: string, title: string, recommended: boolean, why: string, tradeoffs: string[], c: Row, riskLevel: string, riskText: string,
                cites: string[], form: string | null = null, fields: Row | null = null, inPlace: string | null = null): Row {
  return { id, title, recommended, why, tradeoffs, cost: c, risk: { level: riskLevel, text: riskText }, citations: [...cites], in_place: inPlace,
    draft: form ? { form, fields } : null };
}

function termCost(ctx: Ctx, price: Row | null, gpus: number, months: number, label: string) {
  if (ctx.tb.contractBilling) return noCost("Billed on contract: amounts come from the contract schedule, not the rate card");
  if (!price) return noCost(`No ${label} price in the rate card`, "price");
  const amount = price.value * gpus * HOURS_PER_MONTH * months;
  const assumed = ([["GPU count", "gpus"], ["term", "months"]] as const).filter(([, k]) => ctx.p[k] == null).map(([w]) => w);
  const note = assumed.length ? ` (${assumed.join(" and ")} assumed: say them in your request to change)` : "";
  return cost(amount, price.currency, `for ${plural(months, "month")}`,
    `${price.unit_price} ${price.currency} per GPU-hour (${price.sku}) x ${plural(gpus, "GPU")} x ${HOURS_PER_MONTH} h x ${months}${note}`, price.sku);
}

// On demand you pay for the hours you use: the last 30 days' GPU-hours projected over the term (planner._use_cost).
function useCost(ctx: Ctx, price: Row | null, expected: number, gh: number, gpus: number, months: number, label: string) {
  if (ctx.tb.contractBilling || !price) return termCost(ctx, price, gpus, months, label);
  const full = price.value * gpus * HOURS_PER_MONTH * months;
  return cost(price.value * expected, price.currency, `for ${plural(months, "month")} at your use`,
    `${price.unit_price} ${price.currency} per GPU-hour (${price.sku}) x ${num(expected)} GPU-hours: the last 30 days' ${num(gh)} GPU-hours ` +
    `projected over ${plural(months, "month")}. ${plural(gpus, "GPU")} for the whole term would be ${amountText(full)} ${price.currency}`, price.sku);
}

// ------------------------------------------------------------------ decisions

function optsResidency(ctx: Ctx): Row[] {
  const tb = ctx.tb, regs = tb.regions();
  if (!regs) return [];
  const cites = [tb.cite("regions"), tb.cite("sovereignty")];
  const gpu = ctx.gpu();
  const eligible = regs.regions.filter((r: Row) => r.sovereign_eligible && r.status === "active");
  const elsewhere = regs.regions.filter((r: Row) => !r.sovereign_eligible || r.country !== "AU");
  const sens = ctx.sensitiveDatasets();
  if (tb.datasets() !== null) cites.push(tb.cite("datasets"));
  const first = eligible.find((r: Row) => r.gpu_types.includes(gpu)) ?? eligible[0] ?? null;
  const whyData = sens.length ? `${sens[0].name} is classified ${sens[0].classification}. ` : "";
  const sovereignRec = sens.length > 0 || ctx.p.sovereign || ctx.workflowId === "sovereign-cluster";
  const enclaves = P.entitledKeys(tb.user.organisation_id).has("confidential_ai");
  const names = eligible.map((r: Row) => `${r.name} (${r.id})`).join(", ");
  const out: Row[] = [];
  if (first) {
    const trade = [`Resources can be placed only in ${names}`, "Assurance evidence records where each resource ran"];
    if (enclaves) trade.push("Encryption in use is available through Confidential AI enclaves in Settings");
    out.push(option("sovereign", `Sovereign Australian region (${first.name})`, sovereignRec,
      whyData + `A sovereign project keeps its data and control plane in ${names}; ${first.id} offers ${first.gpu_types.join(", ")}.`,
      trade, noCost("The rate card prices GPU-hours by SKU, not by region: no uplift for sovereignty"),
      "low", `${plural(eligible.length, "region")} to fail over between.`, cites,
      "sovereignty", { sovereign: true, control_plane_region: first.id }));
  }
  const other = elsewhere.map((r: Row) => `${r.id} (${r.country}, ${r.status})`).join(", ") || "none";
  out.push(option("shared", `Shared default region (${regs.default_region})`, !sovereignRec,
    `Placement starts in ${regs.default_region} and may use every active region, including ${other}.`,
    ["Every region and GPU pool is available", "No residency evidence is kept"],
    noCost("Same GPU-hour prices as the sovereign option"), sens.length ? "high" : "low",
    sens.length ? `Data classified ${sens[0].classification} could be placed outside Australia.` : "Fine for data classified public or internal.",
    cites, "sovereignty", { sovereign: false }));
  return out;
}

function optsCapacity(ctx: Ctx): Row[] {
  const tb = ctx.tb;
  const gpu = ctx.gpu(), gpus = ctx.p.gpus || 8, months = ctx.p.months || 3;
  const alt = gpu !== "H100" ? "H100" : "H200";
  const cites = [tb.cite("catalogue"), tb.cite("prices")];
  const reservedSku = Rule.reservedSku(tb.catalogue(), gpu);
  const ondemandSku = Rule.onDemandSku(tb.catalogue(), gpu);
  const altSku = Rule.onDemandSku(tb.catalogue(), alt);
  const pRes = ctx.gpuHour(reservedSku?.billing_sku), pOn = ctx.gpuHour(ondemandSku?.billing_sku), pAlt = ctx.gpuHour(altSku?.billing_sku);
  const [quota, held, room] = ctx.quotaRoom(gpu);
  if (quota !== null) cites.push(tb.cite("capacity"));
  const use = tb.usage();
  const gh = Number(use?.totals?.gpu_hours ?? 0);
  if (use !== null) cites.push(tb.cite("usage"));
  const region = ctx.placementRegion();
  const fits = room === null || room >= gpus;
  const contract = tb.contractBilling;
  const heldHours = gpus * HOURS_PER_MONTH * months;             // GPU-hours a reservation holds and bills for the term
  // The use to expect: the last 30 days (720 h) of metered GPU-hours, projected over the term.
  const expected = use === null ? null : Math.round((gh * HOURS_PER_MONTH * months) / 720);
  const assumed = [...(ctx.p.gpus == null ? [`GPU count (${gpus})`] : []), ...(ctx.p.months == null ? [`term (${plural(months, "month")})`] : [])];
  const assumedText = assumed.length ? `The ${andList(assumed)} ${isAre(assumed.length)} assumed: say ${assumed.length === 1 ? "it" : "them"} in your request to change.` : "";
  // The rule (shared with the capacity forecast, capacity.ts): reserve when the use you expect would cost more on demand
  // than the reservation commits you to.
  const rule = Rule.RULE;
  let reserveCheaper = false, numbers: string, verdict: string;
  if (pRes && pOn && expected !== null) {
    const d = Rule.decide(gpus, months, expected, pRes.value, pOn.value);
    const committed = d.committed, onDemand = d.on_demand, breakeven = d.breakeven_hours;
    reserveCheaper = d.reserve_cheaper;
    numbers = `This project used ${num(gh)} GPU-hours in the last 30 days, about ${num(expected)} over ${plural(months, "month")}` +
      (!contract ? `: ${amountText(onDemand)} ${pOn.currency} on demand against ${amountText(committed)} ${pRes.currency} committed for the reservation.` : ".") +
      ` A reservation of ${gpus} x ${gpu} holds ${num(heldHours)} GPU-hours and pays off from ${num(breakeven)} of them ` +
      `(${pct((pRes.value / pOn.value) * 100)} of the term, its rate against the on-demand rate).`;
    verdict = !reserveCheaper ? "So staying on demand costs less." : fits ? "So reserving costs less."
      : "Reserving would cost less, but it does not fit the quota: stay on demand until GPUs are released.";
  } else {
    numbers = `${expected === null ? "Usage is not visible to you" : "The rate card has no reserved or on-demand price for " + gpu}, so the expected use cannot be priced.`;
    verdict = "Without that, nothing is committed: stay on demand.";
  }
  const decide = [rule, numbers, verdict, assumedText].filter(Boolean).join(" ");
  const reserveRec = fits && reserveCheaper;
  // On demand, the GPU asked for meets the need; another GPU type does only when none was named and cost comes first.
  const altRec = !reserveRec && Boolean(ctx.p.prefer_cost) && ctx.p.gpu_type == null && pAlt !== null && pOn !== null && pAlt.value < pOn.value;
  const facts: string[] = [];
  if (quota !== null) facts.push(`Your ${gpu} quota is ${quota}; ${held} ${isAre(held)} held, so ${room} more ${room === 1 ? "fits" : "fit"}.`);
  else facts.push("Quota and holdings are visible to organisation admins only.");
  if (pRes && pOn && !contract) {
    const saving = (1 - pRes.value / pOn.value) * 100;
    facts.push(`The reserved rate is ${pRes.unit_price} against ${pOn.unit_price} ${pOn.currency} on demand per GPU-hour (${saving.toFixed(0)}% less).`);
  }
  if (!fits) facts.push(`Only ${room} more ${gpu} ${room === 1 ? "fits" : "fit"} the quota, so the reservation would be refused.`);
  const out = [option("reserve", `Reserve ${gpus} x ${gpu} for ${plural(months, "month")}`, reserveRec,
    reserveRec ? [decide, ...facts].join(" ") : [...facts, numbers, ...(assumedText ? [assumedText] : [])].join(" "),
    ["Capacity is held for the term whether it is used or not", "Preemptible instances are moved off to make room", `Placed in ${region || "the default region"}`],
    termCost(ctx, pRes, gpus, months, `reserved ${gpu}`), fits ? "low" : "high",
    fits && room !== null ? "Fits the quota." : room === null ? "Quota not visible: the reservation is checked against it when you submit."
      : `Needs ${plural(gpus, "GPU")} but only ${room} ${room === 1 ? "fits" : "fit"} the ${gpu} quota: the platform would refuse it (quota_exceeded).`,
    cites, "reservation", { region, gpu_type: gpu, gpus, months })];
  let altWhy = `No commitment: launch and release ${alt} GPUs at any time` + (pAlt && !contract ? `, at ${pAlt.unit_price} ${pAlt.currency} per GPU-hour.` : ".");
  if (altRec) altWhy += ` You asked for low cost and named no GPU type, and ${alt} is the cheaper GPU on demand. ` + decide;
  out.push(option("on-demand-alt", `On-demand ${alt} (${plural(gpus, "GPU")})`, altRec, altWhy,
    ["Nothing is held: a launch can be refused when the pool is full (capacity_unavailable)",
      alt === "H100" ? `${alt} has less memory per GPU than ${gpu}` : `${alt} costs more per GPU-hour`],
    expected !== null ? useCost(ctx, pAlt, expected, gh, gpus, months, `on-demand ${alt}`) : termCost(ctx, pAlt, gpus, months, `on-demand ${alt}`),
    "medium", "Capacity is not guaranteed for the term.", cites));
  const onRec = !reserveRec && !altRec;
  let onWhy = "Same GPU as the reservation without the commitment" + (pOn && !contract ? `, at ${pOn.unit_price} ${pOn.currency} per GPU-hour.` : ".");
  if (onRec) onWhy += " " + decide;
  out.push(option("on-demand", `On-demand ${gpu} (${plural(gpus, "GPU")})`, onRec, onWhy,
    ["Release at any time", "You pay only for the hours you use, at the highest hourly rate"],
    expected !== null ? useCost(ctx, pOn, expected, gh, gpus, months, `on-demand ${gpu}`) : termCost(ctx, pOn, gpus, months, `on-demand ${gpu}`),
    "medium", "Capacity is not guaranteed for the term.", cites));
  return out;
}

// `review`: the step is already done with a ready cluster. Reusing it comes first, marked "already in place", and the
// new-cluster options follow (not recommended), so the choice can be reviewed while the step stays done.
function optsScheduler(ctx: Ctx, review = false): Row[] {
  const tb = ctx.tb, cat = tb.catalogue();
  if (!cat) return [];
  const cites = [tb.cite("catalogue"), tb.cite("prices")];
  const shapes: Record<string, Row> = Object.fromEntries(cat.cluster_shapes.map((s: Row) => [s.id, s]));
  const clusters = tb.clusters() ?? [];
  const util: Record<string, Row> = Object.fromEntries((tb.utilisation()?.resources ?? []).filter((r: Row) => r.kind === "cluster").map((r: Row) => [r.id, r]));
  const region = ctx.placementRegion();
  const services = P.projectServiceKeys(tb.project.id);
  const out: Row[] = [];
  let reuse: [Row, Row | null] | null = null;
  for (const c of clusters) {
    const u = util[c.id];
    if (c.status === "ready" && u && u.recommendation && ["rightsize", "release"].includes(u.recommendation.code)) { reuse = [c, u]; break; }
  }
  if (review) {
    const c = clusters.find((x: Row) => x.status === "ready");
    if (!c) return [];
    reuse = [c, util[c.id] ?? null];
  }
  if (reuse) {
    const [c, u] = reuse as [Row, Row | null];
    cites.push(tb.cite("clusters"), ...(u ? [tb.cite("utilisation")] : []));
    const busy = u ? `${c.name} was busy ${pct(u.utilisation_pct)} of the time over 7 days; its idle time cost ${amountText(u.idle_cost)} USD. ` : "";
    out.push(option("reuse", `Reuse ${c.name} (${c.type}, ${c.gpus} x ${c.gpu_type})`, true,
      (review ? `${c.name} is ready in ${c.region}. ` : "") + busy + "Running the new jobs there uses GPUs you already pay for.",
      ["No new cluster to run", `Stays in ${c.region}`, "Shares the cluster with the work already on it"],
      tb.contractBilling ? noCost("Billed on contract") : cost(0, "USD", "extra", "No new GPUs: the jobs use the cluster's existing GPU-hours"),
      "low", "Jobs share the cluster's queue with the existing work.", cites, null, null, review ? `already in place: ${c.name}` : null));
  }
  const pref = ctx.p.scheduler;
  const kinds: [string, string, string, string, string[]][] = [
    ["slurm-h100-small", "slurm", "Slurm", "Batch training and scoring with sbatch, fair share and per-job accounting.",
      ["Familiar to HPC and quant teams", "No serving or notebooks on the same cluster"]],
    ["k8s-h200-small", "kubernetes", "Kubernetes", "Containers, Kueue queues, serving and notebooks on one cluster.",
      ["One cluster for training and serving", "Jobs are containers: images must be built first"]]];
  for (const [sid, kind, label, why, trade] of kinds) {
    const s = shapes[sid];
    if (!s) continue;
    const sku = cat.skus.find((x: Row) => x.id === s.sku);
    const price = ctx.gpuHour(sku?.billing_sku);
    const gpus = s.gpus_per_node * s.nodes;
    const svc = kind === "slurm" ? "slurm" : "k8s";
    const enabled = services.has(svc);
    const rec = !reuse && (pref === kind || (pref == null && kind === (["onboard-data", "sovereign-cluster"].includes(ctx.workflowId) ? "slurm" : "kubernetes")));
    const tr = [...trade];
    if (!enabled) tr.push(`${SERVICE_NAMES[svc]} is not enabled in this project: a project admin enables it in Settings`);
    out.push(option(kind, `New ${label} cluster (${s.id}: ${gpus} x ${s.gpu_type})`, rec && enabled, why, tr,
      tb.contractBilling ? noCost("Billed on contract") : termCost(ctx, price, gpus, 1, `${label} ${s.gpu_type}`),
      enabled ? "low" : "medium",
      enabled ? `Billed per GPU-hour from creation, ${plural(s.min_nodes, "node")} to ${s.max_nodes} nodes.` : "Needs the service enabled first.",
      cites, "cluster", { name: `${ctx.prefix}-${svc}`, shape: s.id, region: region ?? "" }));
  }
  if (out.length && !out.some((o) => o.recommended)) out[0].recommended = true;
  return out;
}

function optsDataSource(ctx: Ctx): Row[] {
  const tb = ctx.tb, ds = tb.datasets();
  if (ds === null) return [];
  const cites = [tb.cite("datasets")];
  const sens = ctx.sensitiveDatasets();
  const classification = sens.length ? sens[0].classification : (ds.length ? ds[0].classification : "internal");
  const prefix = projectPrefix(tb.project);
  let name = ctx.workflowId === "onboard-data" ? `${ctx.prefix}-features` : `${ctx.prefix}-train`;
  if (ds.some((d: Row) => d.name === name)) name = `${name}-${ds.length + 1}`;
  const waiting = ds.filter((d: Row) => d.status === "awaiting_upload");
  const recVast = !waiting.length && (sens.length > 0 || ctx.workflowId === "onboard-data");
  const storage = "Storage is not priced in the rate card, so no amount is shown";
  const out: Row[] = [];
  if (waiting.length) {
    // A dataset already registered and waiting for its file: finishing it beats registering a second one.
    const w = waiting[0];
    out.push(option("complete", `Finish the upload of ${w.name}`, true,
      `${w.name} is registered (${w.classification}) but nothing has been uploaded to it yet. Put the JSONL file at ${w.uri}, under the project's ` +
        "VAST S3 prefix, and check it: the name and classification already recorded are kept and no second dataset is made.",
      ["Keeps the dataset, its name and its classification", "The file must be at exactly that location", "Validated in place, so large files are fine"],
      noCost(storage), "low", "The check refuses an empty location (upload_missing), so nothing half-done is used.", cites,
      "dataset", { mode: "complete", dataset_id: w.id, name: w.name, uri: w.uri }));
  }
  return [...out,
    option("vast", "Register a new dataset from the project's VAST S3 prefix", recVast,
      `The data stays in object storage: the dataset points at ${prefix} and is validated in place.` +
        (sens.length ? ` It is classified ${classification}, so it should not pass through a laptop.` : ""),
      ["Files must already be under the project prefix; other locations are refused (uri_outside_project)", "No browser upload, so large files are fine"],
      noCost(storage), "low", "The project prefix is the only location the platform reads from.", cites,
      "dataset", { mode: "import", name, format: "jsonl", uri: `${prefix}${name}.jsonl`, classification }),
    option("upload", "Upload a new file through the console", !recVast && !waiting.length,
      "A pre-signed upload URL takes one JSONL file or documents (PDF, Word, text, a zip of a folder).",
      ["The file is copied from your computer", "Counts and line numbers are kept, never the content"],
      noCost(storage), sens.length ? "medium" : "low",
      sens.length ? `A ${classification} file leaves the controlled store for a laptop first.` : "Fine for small files.",
      cites, "dataset", { mode: "upload", name, format: "jsonl", classification }),
  ];
}

function optsMethod(ctx: Ctx): Row[] {
  const tb = ctx.tb;
  const ds = (tb.datasets() ?? []).filter((d: Row) => d.status === "ready" && (d.kind ?? "chat") === "chat");
  const baseName = "qwen2.5-7b-instruct";
  const gpu = ctx.gpu();
  const runs: Row[] = tb.measures() ?? [];
  const cites = [tb.cite("datasets")];
  if (runs.length) cites.push(tb.cite("measures"));
  const texts: [string, string, string, string[]][] = [
    ["lora", "LoRA", "Trains a small adapter on a frozen base; many adapters share one base deployment.", ["Cheapest and fastest", "Served as an adapter on the base model"]],
    ["qlora", "QLoRA", "LoRA on a 4-bit base: fits larger bases on fewer GPUs, a little slower per step.", ["Fewest GPUs", "Dequantising the base lowers MFU"]],
    ["full", "Full fine-tuning", "Updates every weight: the highest quality ceiling, the most GPUs.", ["Most GPUs and the highest cost", "Needs its own dedicated deployment"]]];
  const est: Record<string, Row> = {};
  for (const [method] of texts) { const e = ds.length ? tb.estimate(method, gpu) : null; if (e) est[method] = e; }
  const methods = Object.keys(est);
  if (methods.length) cites.push(tb.cite("estimate"));
  const cheapest = methods.length ? methods.reduce((a, b) => (Number(est[b].total) < Number(est[a].total) ? b : a)) : "lora";
  const rec = ctx.p.prefer_cost ? cheapest : ("lora" in est || !methods.length ? "lora" : cheapest);
  const past: Record<string, Row> = {};
  for (const r of runs) past[r.method] ??= r;
  return texts.map(([method, label, why, trade]) => {
    const e = est[method];
    let w = why;
    if (past[method] && past[method].mfu != null) w += ` Your run ${past[method].name} reached MFU ${(past[method].mfu * 100).toFixed(0)}%.`;
    const c = !e ? noCost(!ds.length ? "The estimate needs a ready chat dataset" : (tb.gaps.estimate || "No estimate"), "estimate")
      : tb.contractBilling ? noCost("Billed on contract")
        : cost(Number(e.total), e.currency, "for the run", `Estimate for ${baseName} on ${ds[0].name}: ${e.gpus} x ${gpu} for ${e.hours} h (${e.sku})`, e.sku);
    return option(method, `${label} on ${baseName}`, method === rec, w, trade, c, method !== "full" ? "low" : "medium",
      method !== "full" ? "Quality depends on the data more than the method." : "Most GPUs held for the longest time.",
      cites, "finetune", { objective: "sft", method, base: baseName, dataset_id: ds.length ? ds[0].id : "", gpu_type: gpu,
        output_model_name: `${ctx.prefix}-${method}` });
  });
}

function optsTier(ctx: Ctx): Row[] {
  const tb = ctx.tb;
  const [source, label] = deploySource(tb, ctx.workflowId);
  if (!source) return [];
  const an = tb.gateway();
  const load = trafficLoad(an);
  const cites = an ? [tb.cite("gateway")] : [];
  const plans: [string, string | null, string, Row][] = [];
  for (const [tier, g, title] of TIER_CHOICES) { const p = tb.get(`plan:${tier}:${g}`); if (p) plans.push([tier, g, title, p]); }
  if (!plans.length) return [];
  cites.push(tb.cite("plan"));
  const cheapestOf = (xs: typeof plans) => xs.reduce((a, b) => (Number(b[3].monthly_cost) < Number(a[3].monthly_cost) ? b : a));
  const rec = ctx.p.prefer_cost || !load ? cheapestOf(plans) : cheapestOf(plans.filter((x) => x[0] === "dedicated").length ? plans.filter((x) => x[0] === "dedicated") : plans);
  const traffic = load ? `At your traffic over 7 days (${load.requests_per_minute} requests a minute, ${load.prompt_tokens} prompt and ${load.output_tokens} output tokens each). `
    : "At the planner's default load (no traffic yet). ";
  return plans.map((x) => {
    const [tier, g, title, p] = x;
    let why: string, trade: string[], risk: [string, string];
    if (tier === "serverless") {
      why = traffic + `Billed per token (${p.price_basis}); nothing to size or keep running.`;
      trade = ["Scales to zero by design", "Published rate limits apply", "Shared pool: latency varies with load"];
      risk = ["medium", "Latency is not reserved for you."];
    } else {
      why = traffic + `${p.gpu_count} x ${p.gpu_type} at ${p.precision}, ${plural(p.replicas, "replica")}; ${p.price_basis}.`;
      trade = ["GPUs reserved for this project", "Set minimum replicas to 0 to scale to zero when idle", "LoRA adapters share the base deployment"];
      risk = ["low", "Predictable latency; you pay for idle time unless it scales to zero."];
    }
    const c = tb.contractBilling ? noCost("Billed on contract") : cost(Number(p.monthly_cost), p.currency, "a month", `Deployment planner: ${p.price_basis}`);
    return option(`${tier}-${g ?? "pool"}`.toLowerCase(), `${title}: ${label}`, x === rec, why, trade, c, risk[0], risk[1], cites, "deployment",
      { kind: source.kind, id: source.id, tier, gpu_type: g ?? "", name: `${ctx.prefix}-${tier}` + (g ? `-${g.toLowerCase()}` : "") });
  });
}

function optsSlo(ctx: Ctx): Row[] {
  const tb = ctx.tb, an = tb.gateway();
  if (!an) return [];
  const cites = [tb.cite("gateway")];
  const t = an.totals, dflt = an.slo.default;
  const traffic = Boolean(t.requests) && t.p95_ttft_ms != null;
  const out: Row[] = [];
  const free = noCost("An objective changes no price");
  if (traffic) {
    const ttft = ceilTo(t.p95_ttft_ms * 1.25, 50);
    const itl = Math.max(1, Math.ceil((t.p95_itl_ms || dflt.itl_ms) * 1.25));
    const g = t.goodput != null ? `${(t.goodput * 100).toFixed(1)}%` : "not measured";
    out.push(option("observed", `Match today's service: TTFT ${ttft} ms, ITL ${itl} ms`, true,
      `Over 7 days p95 time to first token was ${t.p95_ttft_ms} ms and p95 inter-token latency ${t.p95_itl_ms} ms across ${t.requests} requests; goodput against the objective in force is ${g}. This sets the objective 25% above p95.`,
      ["Goodput then tracks real regressions", "Tighter than the platform default"], free, "low", "Few requests should miss it on a normal day.",
      cites, "slo", { scope: "project", ttft_ms: ttft, itl_ms: itl }));
  }
  out.push(option("default", `Platform default: TTFT ${dflt.ttft_ms} ms, ITL ${dflt.itl_ms} ms`, !traffic,
    `The default objective (${dflt.source}).` + (traffic ? "" : " There is no traffic in the last 7 days to measure against yet."),
    ["Loose enough for batch and background work", "May hide a slow interactive model"], free, traffic ? "medium" : "low",
    "Interactive users may notice slowness before goodput drops.", cites, "slo", { scope: "project", ttft_ms: dflt.ttft_ms, itl_ms: dflt.itl_ms }));
  out.push(option("interactive", "Interactive reference: TTFT 450 ms, ITL 40 ms", false,
    "The MLPerf Inference v5.0 interactive limits (TTFT p99 450 ms, TPOT 40 ms; docs/MEASUREMENTS.md).",
    ["Strict: suits chat and agents", "Usually needs dedicated GPUs"], free, traffic && (t.p95_ttft_ms || 0) > 450 ? "high" : "medium",
    "Requests above it count against goodput." + (traffic ? ` Today's p95 TTFT is ${t.p95_ttft_ms} ms.` : ""),
    cites, "slo", { scope: "project", ttft_ms: 450, itl_ms: 40 }));
  return out;
}

function optsBudget(ctx: Ctx): Row[] {
  const tb = ctx.tb, an = tb.gateway();
  if (!an) return [];
  const cites = [tb.cite("gateway")];
  if (tb.projectPolicy() !== null) cites.push(tb.cite("policies"));
  const t = an.totals;
  const tokens = t.input_tokens + t.cached_tokens + t.output_tokens;
  if (!tokens)
    return [option("wait", "Set per-minute limits now, a budget after a week of traffic", true,
      "There is no gateway traffic in the last 7 days, so any monthly budget would be a guess.",
      ["Limits stop bursts now", "Revisit once usage appears"], noCost("No traffic to price"), "medium", "Spend is uncapped until a budget is set.", cites)];
  const month = Math.floor((tokens * 30) / 7);
  const perM = an.by_model.filter((m: Row) => m.cost_per_million_tokens).map((m: Row) => Number(m.cost_per_million_tokens));
  const unit = perM.length ? Math.max(...perM) : null;
  const out: Row[] = [];
  for (const [id, factor, rec] of [["headroom", 1.5, true], ["loose", 3, false]] as [string, number, boolean][]) {
    const budget = ceilTo(Math.floor(month * factor), 1_000_000);
    const c = unit !== null && !tb.contractBilling
      ? cost((budget / 1_000_000) * unit, "USD", "a month at most", `${budget} tokens at the highest cost per 1M tokens of your models (${unit} USD)`)
      : noCost("Dedicated models are billed on GPU time, not tokens");
    out.push(option(id, `Monthly budget of ${thousands(budget)} tokens`, rec,
      `${thousands(tokens)} tokens went through the gateway in 7 days, about ${thousands(month)} a month; this allows ${factor}x that.`,
      ["Requests over it are refused with token_budget_exceeded", "Resets on the 1st of each month (UTC)"], c, rec ? "low" : "medium",
      rec ? "A traffic spike above it is refused." : "A runaway client can spend up to this before it stops.", cites, "policy", { token_budget: budget }));
  }
  out.push(option("none", "No budget", false, "Keep only the published per-minute limits.", ["Nothing refused for spend", "Spend is uncapped"],
    noCost("Uncapped"), "high", "A leaked key or a loop can spend without limit until someone notices.", cites));
  return out;
}

function optsIdle(ctx: Ctx): Row[] {
  const tb = ctx.tb, flagged = ctx.flagged();
  if (!flagged.length) return [];
  const cites = [tb.cite("utilisation")];
  const idle = flagged.reduce((a, r) => a + Number(r.idle_cost), 0);
  const items = flagged.map((r) => `${r.name}: ${pct(r.utilisation_pct)} busy, idle cost ${r.idle_cost} USD (${r.recommendation.code.replace(/_/g, " ")})`).join("; ");
  return [
    option("act", "Act on the recommendations", true, `Over 7 days: ${items}.`, ["Release stops the billing at once", "Rightsize keeps the resource with fewer GPUs"],
      tb.contractBilling ? noCost("Billed on contract") : cost(idle, "USD", "idle cost in 7 days", "Sum of the idle cost of the flagged resources (GPU utilisation)"),
      "low", "Check nobody still needs a resource before releasing it.", cites),
    option("keep", "Keep them as they are", false, "Keep the capacity for work that is coming.", ["No change to running work", "The idle cost continues"],
      tb.contractBilling ? noCost("Billed on contract") : cost(idle, "USD", "every 7 days", "The same idle cost again next week, if usage stays the same"),
      "medium", "Idle GPUs keep billing.", cites),
  ];
}

const RISK: Record<string, [string, string]> = {
  reserve: ["low", "Capacity is held for the term whether it is used or not."],
  raise_quota: ["medium", "The platform operator raises the quota; until then launches above it are refused (quota_exceeded)."],
  move: ["medium", "The workload must run on the other GPU type or in the other region."],
  release: ["low", "Check nobody still needs the capacity before releasing it."],
};

// The forecast's recommendations as options (docs/FORECAST.md): a GPU type named in the intent comes first; one is recommended.
function optsForecast(ctx: Ctx): Row[] {
  const f = ctx.tb.forecast();
  if (!f || !f.recommendations.length) return [];
  const cites = [ctx.tb.cite("forecast")];
  const g = ctx.p.gpu_type;
  const recs = [...f.recommendations].sort((a: Row, b: Row) => Number(g != null && a.gpu_type !== g) - Number(g != null && b.gpu_type !== g));
  const first = recs.find((r: Row) => r.recommended)?.id ?? null;
  return recs.slice(0, 4).map((r: Row) => {
    const [level, text] = RISK[r.kind];
    return option(r.id, r.title, r.id === first, r.why, r.assumptions, r.cost, level, text,
      [...cites, ...(r.kind === "reserve" ? [ctx.tb.cite("prices")] : [])], r.draft ? r.draft.form : null, r.draft ? r.draft.fields : null);
  });
}

const shortfallText = (sf: Row) => `From ${sf.first_label} the P50 demand for ${sf.gpu_type} (${num(sf.demand_p50)}) is above supply ` +
  `(${num(sf.supply)}): ${plural(sf.gpus_needed, "more GPU")} needed at the peak in ${sf.peak_label}.`;

const DECISIONS: Record<string, (ctx: Ctx) => Row[]> = { forecast_action: optsForecast, residency: optsResidency, capacity_term: optsCapacity, scheduler: optsScheduler,
  data_source: optsDataSource, method: optsMethod, tier: optsTier, slo: optsSlo, budget: optsBudget, idle: optsIdle };

// ------------------------------------------------------------------ step states

function jobCount(ctx: Ctx): number {
  const tb = ctx.tb;
  let n = 0;
  for (const [table, services] of [["wl_jobs", ["jobs"]], ["wl_slurm_jobs", ["slurm"]]] as [string, string[]][])
    if (tb.can("read", services)) n += where(table, (j) => j.organisation_id === tb.user.organisation_id && j.project_id === tb.project.id).length;
  return n + ctx.f.jobs;
}

type State = [boolean, string, string];

function stateOf(sid: string, ctx: Ctx): State {
  const tb = ctx.tb, f = ctx.f;
  switch (sid) {
    case "region": {
      const s = tb.sovereignty();
      tb.cite("sovereignty");
      const a = s?.applies;
      if (a) return [true, a.sovereign ? `Sovereign (${a.scope}): control plane in ${a.control_plane_region}.` : "Recorded as not sovereign.", ""];
      return [false, "", "No residency decision is recorded for this project."];
    }
    case "capacity": {
      const res = tb.reservations();
      if (res === null) return [false, "", "Reservations are visible to organisation admins only."];
      tb.cite("reservations");
      const active = res.filter((r: Row) => r.status === "active");
      if (active.length) {
        const r = active[0];
        return [true, `${plural(active.length, "active reservation")}: ${r.gpus} x ${r.gpu_type} in ${r.region} for ${plural(r.months, "month")}.`, ""];
      }
      return [false, "", "No reservation: the organisation runs on demand."];
    }
    case "compute": {
      const cl: Row[] = tb.clusters() ?? [];
      const ready = cl.filter((c) => c.status === "ready");
      if (cl.length) tb.cite("clusters");
      if (ready.length) { const c = ready[0]; return [true, `${c.name} (${c.type}, ${c.gpus} x ${c.gpu_type}, ${c.region}) is ready.`, ""]; }
      if (f.clusters) return [true, `The project runs on ${plural(f.clusters, "shared cluster")}.`, ""];
      const busy = cl.filter((c) => ["provisioning", "updating", "scaling", "repairing"].includes(c.status));
      if (busy.length) return [false, "", `${busy[0].name} is ${busy[0].status}; this step is done when it is ready.`];
      return [false, "", "The project has no cluster yet."];
    }
    case "data": {
      const ds = tb.datasets();
      if (ds === null) return [false, "", "Datasets are not visible to you."];
      tb.cite("datasets");
      const ready = ds.filter((d: Row) => d.status === "ready");
      if (ready.length) return [true, `${plural(ready.length, "dataset")} ready: ${ready.slice(0, 3).map((d: Row) => d.name).join(", ")}.`, ""];
      const waiting = ds.filter((d: Row) => d.status === "awaiting_upload");
      if (waiting.length) return [false, "", `${waiting[0].name} (${waiting[0].classification}) is registered but nothing is uploaded yet.`];
      return [false, "", "No datasets yet."];
    }
    case "first-job": { const n = jobCount(ctx); return [n > 0, `${plural(n, "job")} submitted.`, "No job has run on the project's queue yet."]; }
    case "evidence": {
      const ev = tb.get("evidence");
      if (ev === null) return [false, "", "Evidence is recorded by organisation admins."];
      tb.cite("evidence");
      if (ev.items.length) return [true, `Evidence recorded (${ev.items[ev.items.length - 1].status}).`, ""];
      return [false, "", "No evidence recorded yet."];
    }
    case "launch": return [f.jobs > 0, plural(f.jobs, "training job") + (f.jobs_running ? `, ${f.jobs_running} running.` : "."), "No fine-tune yet."];
    case "evaluate": return [f.evaluations > 0, `${plural(f.evaluations, "evaluation")} finished.`, "No evaluation has finished."];
    case "approve": return [f.approved > 0, `${plural(f.approved, "version")} approved.`, "No version is approved yet."];
    case "deploy": return [ctx.ownDeployed(), "Your fine-tuned model is serving.", "Your model is not deployed yet."];
    case "pick": {
      const anyTier = Object.values(f.tiers as Record<string, number>).reduce((a, b) => a + b, 0);
      return [anyTier > 0 || f.routes > 0, "A model is deployed or reachable.", "No model is deployed in this project."];
    }
    case "serve": {
      const anyTier = Object.values(f.tiers as Record<string, number>).reduce((a, b) => a + b, 0);
      return [anyTier > 0 || f.endpoints > 0, `${plural(f.endpoints, "endpoint")} in this project.`, "Nothing is deployed yet."];
    }
    case "slo": {
      const an = tb.gateway();
      if (an === null) return [false, "", "Gateway data is not visible to you."];
      tb.cite("gateway");
      const p = an.slo.project;
      if (p) return [true, `Objective set: TTFT ${p.ttft_ms} ms, ITL ${p.itl_ms} ms.`, ""];
      return [false, "", `The platform default applies (TTFT ${an.slo.default.ttft_ms} ms, ITL ${an.slo.default.itl_ms} ms).`];
    }
    case "guardrails": return [f.guardrails, "Guardrails are set for this project.", "No guardrails are set."];
    case "key": return [f.keys > 0, `${plural(f.keys, "active key")}.`, "No API key yet."];
    case "test": return [f.usage_events > 0 && f.routes > 0, "Requests have reached the gateway.", "No requests yet."];
    case "budget": {
      const pol = tb.projectPolicy();
      if (pol === null) return [false, "", "Gateway policies are not visible to you."];
      tb.cite("policies");
      const p = pol.project;
      if (p && p.token_budget != null) return [true, `Monthly budget: ${thousands(p.token_budget)} tokens.`, ""];
      return [false, "", "No token budget on the project policy."];
    }
    case "routes": return [f.routing_rules > 0, `${plural(f.routing_rules, "routing rule")}.`, "No routing rule yet."];
    case "review": {
      const u = tb.utilisation();
      const held = (u?.resources ?? []).filter((r: Row) => r.gpu_hours_allocated >= 24);
      if (u !== null) tb.cite("utilisation");
      if (held.length) return [true, `Utilisation over 7 days: ${pct(u.totals.utilisation_pct)} busy.`, ""];
      return [false, "", "Less than a day of GPU time to judge yet."];
    }
    case "usage": {
      const use = tb.usage();
      if (use === null) return [false, "", "Usage is not visible to you."];
      tb.cite("usage");
      const t = use.totals;
      if (t.gpu_hours || t.tokens) {
        const amount = t.amount != null && use.currency ? `, ${money(Number(t.amount))} ${use.currency}` : "";
        return [true, `Last 30 days: ${Number(t.gpu_hours).toFixed(1)} GPU-hours and ${thousands(t.tokens)} tokens${amount}.`, ""];
      }
      return [false, "", "No usage in the last 30 days."];
    }
    case "idle": {
      const flagged = ctx.flagged();
      if (tb.utilisation() !== null) tb.cite("utilisation");
      if (!flagged.length) return [true, "No resource is flagged as idle.", ""];
      return [false, "", `${plural(flagged.length, "resource")} flagged: ` + flagged.map((r) => `${r.name} (${r.recommendation.code.replace(/_/g, " ")})`).join(", ") + "."];
    }
    case "training-efficiency": {
      const runs = tb.measures();
      if (runs === null) return [false, "", "Fine-tune measures are not visible to you."];
      tb.cite("measures");
      const bad = (i: Row) => ["warning", "critical"].includes(i.severity);
      const warn = runs.filter((r: Row) => r.insights.some(bad));
      if (!warn.length) return [true, runs.length ? `${plural(runs.length, "run")}, no warnings.` : "No fine-tunes to review.", ""];
      return [false, "", `${plural(warn.length, "run")} with findings: ` + warn.slice(0, 3).map((r: Row) => `${r.name} (${r.insights.filter(bad).map((i: Row) => i.code).join(", ")})`).join(", ") + "."];
    }
    case "goodput": {
      const an = tb.gateway();
      if (an === null) return [false, "", "Gateway data is not visible to you."];
      tb.cite("gateway");
      const t = an.totals;
      if (!t.requests) return [true, "No traffic in the last 7 days.", ""];
      if (t.goodput != null && t.goodput >= 0.99) return [true, `Goodput ${(t.goodput * 100).toFixed(1)}% over 7 days.`, ""];
      return [false, "", t.goodput != null ? `Goodput ${(t.goodput * 100).toFixed(1)}% over 7 days, under the 99% target.` : "Goodput is not measured."];
    }
    case "pipeline": {
      const items = tb.demand();
      if (items === null) return [false, "", "The pipeline is not visible to you."];
      tb.cite("pipeline");
      // The forecast this workflow runs covers every project for an organisation admin: say so, with this project's share.
      const f = tb.isAdmin ? tb.forecast() : null;
      const scope: Row[] | null = f !== null && f.scope === "organisation" ? f.items : null;
      const every: Row[] = scope ?? items;
      if (every.length) {
        const stages = ["idea", "proposed", "approved", "committed"].filter((st) => every.some((i: Row) => i.stage === st))
          .map((st) => `${every.filter((i: Row) => i.stage === st).length} ${st}`).join(", ");
        if (scope === null) return [true, `${plural(items.length, "demand item")} in this project (${stages}).`, ""];
        const projects = new Set(scope.map((i: Row) => i.project_id)).size;
        return [true, `${plural(scope.length, "demand item")} across ${plural(projects, "project")} (${items.length} in this project; ${stages}). ` +
          "The forecast covers all of them.", ""];
      }
      return [false, "", "This project has no demand items yet."];
    }
    case "pipeline-confirm": {
      const items = tb.demand();
      if (items === null) return [false, "", "The pipeline is not visible to you."];
      tb.cite("pipeline");
      const firm = items.filter((i: Row) => ["approved", "committed"].includes(i.stage));
      if (firm.length) return [true, "Agreed: " + firm.slice(0, 3).map((i: Row) => `${i.name} (${i.gpu_count} x ${i.gpu_type}, ${i.stage})`).join(", ") + ".", ""];
      if (items.length) return [false, "", `${plural(items.length, "item")} ${isAre(items.length)} still an idea or proposed: an organisation admin approves or commits what is agreed.`];
      return [false, "", "Add what this project plans to run first."];
    }
    case "forecast": case "forecast-action": case "forecast-review": {
      const f = tb.forecast();
      if (f === null || f.scope !== "organisation") return [false, "", "The organisation-wide forecast is visible to organisation admins only."];
      tb.cite("forecast");
      const sf: Row[] = f.shortfalls;
      if (sid === "forecast") {
        if (sf.length) return [true, `Forecast for ${plural(f.horizon, "month")}: ` + sf.map(shortfallText).join(" "), ""];
        return [true, `Forecast for ${plural(f.horizon, "month")}: no shortfall at P50.`, ""];
      }
      if (sid === "forecast-action") {
        const todo = f.recommendations.filter((r: Row) => r.recommended && r.kind === "reserve");
        if (!sf.length && !todo.length) return [true, "Supply covers the P50 demand in every month.", ""];
        if (!todo.length) return [true, "The reservations the rule supports are in place. " +
          sf.map((x) => `${x.gpu_type} is still short in ${x.first_label}: the quota needs raising.`).join(" "), ""];
        return [false, "", (sf.length ? sf.map(shortfallText).join(" ") + " " : "") +
          "The forecast recommends: " + f.recommendations.filter((r: Row) => r.recommended).map((r: Row) => r.title).join("; ") + "."];
      }
      const res: Row[] = tb.reservations() ?? [];
      const nowMs = Date.now();
      const old = res.filter((r) => r.status === "active" && r.starts_at && Math.floor((nowMs - Date.parse(r.starts_at)) / 86400000) >= 30);
      if (old.length) return [true, `A reservation has run for a month since ${old[0].starts_at.slice(0, 10)}: compare it with the forecast.`, ""];
      const due = new Date(nowMs + 30 * 86400000).toISOString().slice(0, 10);
      return [false, "", `Come back on ${due}: compare the forecast with the metered use and update the pipeline.`];
    }
    case "forecast-commit": {
      const items = tb.demand();
      if (items === null) return [false, "", "The pipeline is not visible to you."];
      tb.cite("pipeline");
      const approved = items.filter((i: Row) => i.stage === "approved");
      if (approved.length) return [false, "", `${andList(approved.map((i: Row) => i.name))} ${isAre(approved.length)} approved, not committed yet.`];
      return [true, "Nothing approved is waiting to be committed.", ""];
    }
  }
  throw new Error(`assistant: unknown step ${sid}`);
}

function blockedReason(spec: Row, ctx: Ctx): string | null {
  const tb = ctx.tb;
  if (spec.admin && !tb.isAdmin) return "Needs an organisation admin. Ask one to do this step.";
  const services: string[] = spec.services;
  if (services.length) {
    const enabled = P.projectServiceKeys(tb.project.id);
    if (!services.some((s) => enabled.has(s)))
      return `${services.map((s) => SERVICE_NAMES[s] ?? s).join(" or ")} is not enabled in this project. A project admin can enable it in Settings.`;
    const action = spec.form || spec.decision ? "create" : "read";
    if (!tb.can(action, services)) return "Your role cannot do this step in this project.";
  }
  return null;
}

// ------------------------------------------------------------------ the plan

function insights(ctx: Ctx): Row[] {
  const tb = ctx.tb, out: Row[] = [];
  for (const r of ctx.flagged().slice(0, 3))
    out.push({ id: `util-${r.id.slice(0, 8)}`, severity: r.recommendation.severity, text: `${r.name}: ${r.recommendation.message}`, citations: [tb.cite("utilisation")] });
  for (const r of tb.utilisation()?.resources ?? []) {
    const rec = r.recommendation;
    if (rec && rec.code === "health_check")
      out.push({ id: `health-${r.id.slice(0, 8)}`, severity: "critical", text: `${r.name}: ${rec.message}`, citations: [tb.cite("utilisation")] });
  }
  for (const d of ctx.sensitiveDatasets().slice(0, 2))
    out.push({ id: `class-${d.id.slice(0, 8)}`, severity: "info", text: `${d.name} is classified ${d.classification}: keep it in a sovereign region and out of laptops.`,
      citations: [tb.cite("datasets")] });
  if (["fine-tune-deploy", "cost-review"].includes(ctx.workflowId))
    for (const r of (tb.measures() ?? []).slice(0, 5)) {
      const i = r.insights.find((x: Row) => ["warning", "critical"].includes(x.severity));
      if (i) out.push({ id: `ft-${r.id.slice(0, 8)}-${i.code}`, severity: i.severity, text: `${r.name}: ${i.message}`, citations: [tb.cite("measures")] });
    }
  if (["deploy-endpoint", "gateway-setup", "cost-review", "fine-tune-deploy"].includes(ctx.workflowId)) {
    const an = tb.gateway();
    if (an && an.totals.requests && an.totals.goodput != null && an.totals.goodput < 0.99)
      out.push({ id: "goodput", severity: "warning", text: `Goodput is ${(an.totals.goodput * 100).toFixed(1)}% over 7 days: some requests miss the latency objective.`,
        citations: [tb.cite("gateway")] });
  }
  if (["onboard-data", "sovereign-cluster", "cost-review"].includes(ctx.workflowId)) {
    const [quota, , room] = ctx.quotaRoom(ctx.gpu());
    if (room !== null && room <= 0)
      out.push({ id: "quota", severity: "warning", text: `The ${ctx.gpu()} quota (${quota}) is fully held: new ${ctx.gpu()} capacity will be refused until something is released.`,
        citations: [tb.cite("capacity")] });
  }
  if (["capacity-forecast", "cost-review"].includes(ctx.workflowId) && tb.isAdmin) {
    const f = tb.forecast();
    for (const sf of (f?.shortfalls ?? []).slice(0, 2))
      out.push({ id: `forecast-${sf.gpu_type.toLowerCase()}`, severity: "warning", text: "Capacity forecast: " + shortfallText(sf) + " See Capacity › Forecast.",
        citations: [tb.cite("forecast")] });
  }
  if (tb.contractBilling)
    out.push({ id: "contract", severity: "info", text: "Your organisation is billed on contract, so no amounts are shown.", citations: [tb.cite("usage")] });
  return out.slice(0, 6);
}

function defaultFields(form: string, ctx: Ctx): Row {
  if (form === "api-key") return { name: `${ctx.prefix}-app` };
  if (form === "slo") return { scope: "project" };
  if (form === "demand") {
    const p = ctx.p;
    return Object.fromEntries(([["gpu_type", p.gpu_type], ["gpu_count", p.gpus], ["duration_months", p.months]] as [string, any][]).filter(([, v]) => v));
  }
  return {};
}

function pageLabel(page: string): string {
  const path = page.split("?")[0];
  const p = CAT.pages[path];
  const tab = /tab=([a-z-]+)/.exec(page);
  return (p ? p.title : path) + (tab ? ` · ${tab[1].replace(/-/g, " ")}` : "");
}

function pageHelp(page: string): Row {
  const path = page.split("?")[0];
  const keys = Object.keys(CAT.pages).filter((k) => k && (path === k || path.startsWith(k + "/"))).sort((a, b) => b.length - a.length);
  return CAT.pages[keys[0] ?? ""];
}

function pageStep(steps: Row[], page: string, openOnly = false): Row | null {
  if (!page) return null;
  const pool = openOnly ? steps.filter((s) => s.status !== "done") : steps;
  return pool.find((s) => s.page === page) ?? pool.find((s) => s.page.split("?")[0] === page.split("?")[0]) ?? null;
}

function build(tb: ToolBox, workflowId: string, params: Row, page: string): Row {
  const wf = WORKFLOWS[workflowId];
  const ctx = new Ctx(tb, workflowId, params);
  tb.cite("journeys");
  const rows = wf.steps.map(([sid, prereq]: [string, string[]], i: number) => {
    const spec = CAT.steps[sid];
    tb.recording = [];
    const [done, whyDone, whyTodo] = stateOf(sid, ctx);
    // The sources the step's status was read from; the project state (journeys) when no other tool was needed.
    const citations = tb.recording.length ? tb.recording : ["journeys"];
    tb.recording = null;
    return { id: sid, n: i + 1, spec, done, whyDone, whyTodo, prereq, blocked: done ? null : blockedReason(spec, ctx), citations };
  });
  const byStep: Record<string, Row> = Object.fromEntries(rows.map((r: Row) => [r.id, r]));
  const steps: Row[] = [];
  let nextSeen = false;
  for (const r of rows) {
    const spec = r.spec;
    const waiting = r.prereq.filter((p: string) => !byStep[p].done);
    let status: string, reason: string;
    if (r.done) [status, reason] = ["done", r.whyDone];
    else if (r.blocked) [status, reason] = ["blocked", r.blocked];
    else if (waiting.length) [status, reason] = ["todo", `After step ${byStep[waiting[0]].n}: ${lc(byStep[waiting[0]].spec.title)}. ${r.whyTodo}`.trim()];
    else if (!nextSeen) { [status, reason] = ["next", r.whyTodo]; nextSeen = true; }
    else [status, reason] = ["todo", r.whyTodo];
    // A done step keeps no options, except the scheduler: done with a ready cluster, its options stay for review, reuse first.
    const options = status !== "done" ? (spec.decision ? DECISIONS[spec.decision](ctx) : [])
      : spec.decision === "scheduler" ? optsScheduler(ctx, true) : [];
    const rec = options.find((o) => o.recommended);
    let draft: Row | null = rec && status !== "done" ? rec.draft : null;
    if (!draft && spec.form && status !== "done") draft = { form: spec.form, fields: defaultFields(spec.form, ctx) };
    const token = draft ? draftToken(workflowId, r.id, draft.form, draft.fields) : null;
    steps.push({ id: r.id, n: r.n, title: spec.title, page: spec.page, page_label: pageLabel(spec.page), section: spec.section, action: spec.action,
      prerequisites: r.prereq, status, reason, citations: r.citations, decision: spec.decision ? (CAT.decisions[spec.decision] ?? null) : null,
      options, draft, href: href(spec.page, token) });
  }
  const nxt = steps.find((s) => s.status === "next") ?? null;
  const here = pageStep(steps, page, true);
  // The plan's open decision: never a step that is already done (its options are there for review only).
  const decision = [here, nxt].find((s) => s && s.options.length) ?? steps.find((s) => s.options.length && s.status !== "done") ?? null;
  const done = steps.filter((s) => s.status === "done").length, total = steps.length;
  const position = nxt ? `You are on step ${nxt.n} of ${total}: ${lc(nxt.title)}.` : done === total ? `All ${total} steps are done.`
    : `${done} of ${total} steps ${isAre(done)} done; the rest are blocked or waiting.`;
  return { workflow_id: workflowId, title: wf.title, description: wf.description, project: { id: tb.project.id, name: tb.project.name }, parameters: params,
    steps, current_step: nxt ? nxt.id : null, position: { n: nxt ? nxt.n : null, of: total, done, text: position },
    on_page_step: here ? here.id : null, decision: decision ? { step_id: decision.id, question: decision.decision } : null,
    options: decision ? decision.options : [], insights: insights(ctx), citations: [], data_gaps: [] };
}

function finish(tb: ToolBox, plan: Row): Row {
  plan.citations = tb.citations();
  plan.data_gaps = Object.keys(tb.gaps).filter((k) => tb.touched.has(k) && !k.startsWith("plan:")).sort().map((k) => ({ source: k, reason: tb.gaps[k] }));
  return plan;
}

function summary(plan: Row): string {
  const nxt = plan.steps.find((s: Row) => s.id === plan.current_step);
  let text = `${plan.title}: ${plan.position.done} of ${plan.position.of} steps ${isAre(plan.position.done)} done.`;
  if (nxt) text += ` Next: ${lc(nxt.title)} on ${nxt.page_label}.`;
  const blocked = plan.steps.filter((s: Row) => s.status === "blocked").length;
  if (blocked) text += ` ${blocked} blocked.`;
  return text;
}

// ------------------------------------------------------------------ follow-up questions

function questionKind(text: string): string {
  const t = text.toLowerCase();
  if (/this page|what does|explain|what can i do here|what is this|how does this/.test(t)) return "page";
  if (/which|pick|choose|recommend|should i|best option|better/.test(t)) return "choose";
  if (/cost|price|how much|cheap|expensive|spend/.test(t)) return "cost";
  return "progress";
}

const STATUS_WORDS: Record<string, string> = { done: "done", next: "next", todo: "still to do", blocked: "blocked" };
// The amount as the option card shows it (49,056.00 USD for 3 months), or null when the option has none.
const costText = (o: Row): string | null => (o.cost.amount != null ? `${amountText(o.cost.amount)} ${o.cost.currency} ${o.cost.unit}` : null);
const uniq = (...groups: string[][]) => { const out: string[] = []; for (const g of groups) for (const c of g) if (!out.includes(c)) out.push(c); return out; };

// The answer in plain sentences, and only the citations it uses: the sources of the options it names, or of the steps
// whose status it reports (planner.answer).
function answer(plan: Row, kind: string, page: string, stepId: string | null): Row {
  const steps: Record<string, Row> = Object.fromEntries(plan.steps.map((s: Row) => [s.id, s]));
  let target: Row | null = stepId ? steps[stepId] ?? null : null;
  if (!target && plan.on_page_step) target = steps[plan.on_page_step];
  if (!target && plan.decision) target = steps[plan.decision.step_id];
  if (!target && plan.current_step) target = steps[plan.current_step];
  let options: Row[] = target ? target.options : [];
  const where = target ? `step ${target.n}, ${lc(target.title)},` : "";
  const Where = where.slice(0, 1).toUpperCase() + where.slice(1);
  let cites: string[] = [];
  let text: string;
  if (kind === "page") {
    const h = pageHelp(page);
    const on = pageStep(plan.steps, page);
    text = `This is ${h.title}. ${h.does} Here you can ${orList(h.actions.map((a: string) => lc(a)))}.`;
    if (on) {
      text += ` In your plan it is step ${on.n} of ${plan.steps.length}, ${lc(on.title)}, which is ${STATUS_WORDS[on.status]}.`;
      if (on.status !== "done") text += ` ${on.action}`;
      target = on; options = on.options; cites = on.citations;
    }
  } else if (kind === "choose") {
    const rec = options.find((o) => o.recommended);
    if (!rec) {
      text = target ? `${Where} has no choice to make. ${target.action}` : plan.position.text;
      cites = target ? target.citations : ["journeys"];
    } else {
      const price = costText(rec);
      const at = price ? `, at ${price}` : "";
      text = target!.status === "done" && rec.in_place
        ? `${Where} is already done (${rec.in_place}). I suggest keeping it: ${rec.title}${at}. ${rec.why}`
        : `For ${where} I suggest ${rec.title}${at}. ${rec.why}`;
      const others = options.filter((o) => o !== rec);
      if (others.length) text += " You could also choose " + orList(others.map((o) => `${o.title}: ${costText(o) ?? "no amount"}, ${o.risk.level} risk`)) + ".";
      cites = uniq(...options.map((o) => o.citations));
    }
  } else if (kind === "cost") {
    if (options.length) {
      const rec = options.find((o) => o.recommended);
      const bases = [...new Set(options.map((o) => o.cost.basis as string))];
      if (options.every((o) => costText(o) === null) && bases.length === 1) text = `No option for ${where} has a price: ${lc(bases[0])}.`;
      else text = `Here is what each option for ${where} costs. ` + options.map((o) => { const p = costText(o); return p ? `${o.title}: ${p}.` : `${o.title}: ${lc(o.cost.basis)}.`; }).join(" ");
      if (rec) text += ` I suggest ${rec.title}.`;
      cites = uniq(...options.map((o) => o.citations));
    } else {
      text = (target ? `${Where} has no options to price. ` : "This step has no options to price. ") + plan.position.text;
      cites = uniq(target ? target.citations : [], ["journeys"]);
    }
  } else {
    const nxt = plan.current_step ? steps[plan.current_step] : null;
    const blocked = plan.steps.filter((s: Row) => s.status === "blocked");
    text = plan.position.text;
    if (nxt) text += ` Go to ${nxt.page_label} to do it: ${lc(nxt.action)}`;
    for (const s of blocked) text += ` Step ${s.n}, ${lc(s.title)}, is blocked: ${lc(s.reason)}`;
    cites = uniq(["journeys"], ...[...(nxt ? [nxt] : []), ...blocked].map((s: Row) => s.citations));
  }
  return { kind, answer: text, step_id: target ? target.id : null, options, citations: cites };
}

// ------------------------------------------------------------------ routes

const WORKFLOW_PATTERN = "^(" + CAT.workflows.map((w: Row) => w.id).join("|") + ")$";
const ParamsIn = obj({ months: opt(int({ ge: 1, le: 12 })), gpus: opt(int({ ge: 1, le: 512 })), gpu_type: opt(str({ pattern: "^(H100|H200|B200)$" })),
  prefer_cost: def(bool(), false), sovereign: def(bool(), false), scheduler: opt(str({ pattern: "^(slurm|kubernetes)$" })) }, { forbid: true });
const PlanIn = obj({ project_id: str(), intent: str({ min: 1, max: 2000 }), page: def(str({ max: 300 }), ""), parameters: opt(ParamsIn),
  workflow_id: opt(str({ pattern: WORKFLOW_PATTERN })) }, { forbid: true });
const AskIn = obj({ project_id: str(), question: str({ min: 1, max: 2000 }), page: def(str({ max: 300 }), ""),
  workflow_id: opt(str({ pattern: WORKFLOW_PATTERN })), step_id: opt(str({ max: 40 })), parameters: opt(ParamsIn) }, { forbid: true });

// The API runs the tools in a read-only session and rolls it back; here every table is copied and put back.
async function readonly<T>(fn: () => Promise<T>): Promise<T> {
  const snap: Row = {};
  for (const k of Object.keys(S.t)) snap[k] = structuredClone(S.t[k]);
  try {
    return await fn();
  } finally {
    for (const k of Object.keys(S.t)) if (!(k in snap)) S.t[k].length = 0;
    for (const [k, rows] of Object.entries(snap)) { const t = S.t[k]; t.length = 0; t.push(...(rows as Row[])); }
  }
}

export function register(R: Router) {
  ROUTER = R;
  R.get("/v1/assistant/workflows", (r) => {
    P.currentUser(r);
    return { version: CAT.version,
      workflows: CAT.workflows.map((w: Row) => ({ id: w.id, title: w.title, description: w.description, examples: w.examples,
        steps: w.steps.map(([s]: [string]) => ({ id: s, title: CAT.steps[s].title, page: CAT.steps[s].page })) })),
      suggested_prompts: CAT.workflows.map((w: Row) => w.examples[0]) };
  });
  R.post("/v1/assistant/plan", async (r) => {
    const user = P.currentUser(r);
    const body = r.body(PlanIn);
    r.check();
    const project = P.require(user, body.project_id, "read");
    const out = await readonly(async () => {
      const [wid, matched] = body.workflow_id ? [body.workflow_id, "chosen"] : classify(body.intent, body.page);
      // A value the console leaves unset (null or false) keeps what the intent said (planner.merge_parameters).
      const params = cleanParameters({ ...parameters(body.intent),
        ...Object.fromEntries(Object.entries(body.parameters ?? {}).filter(([, v]) => v !== null && v !== false)) });
      const tb = new ToolBox(r, user, project);
      await tb.prefetch(wid, params);
      const plan = build(tb, wid, params, body.page);
      Object.assign(plan, { summary: summary(plan), planner: "mock", matched_by: matched, fallback: null });
      return finish(tb, plan);
    });
    P.audit(user, "assistant.plan", project.id, { workflow_id: out.workflow_id, step_count: out.steps.length });
    return out;
  });
  R.post("/v1/assistant/ask", async (r) => {
    const user = P.currentUser(r);
    const body = r.body(AskIn);
    r.check();
    const project = P.require(user, body.project_id, "read");
    return readonly(async () => {
      const wid = body.workflow_id ?? classify(body.question, body.page)[0];
      const params = cleanParameters(body.parameters);
      const tb = new ToolBox(r, user, project);
      await tb.prefetch(wid, params);
      const plan = build(tb, wid, params, body.page);
      const a = answer(plan, questionKind(body.question), body.page, body.step_id);
      // Only the sources the answer uses, in the order it uses them.
      const known: Record<string, Row> = Object.fromEntries(tb.citations().map((c) => [c.id, c]));
      return { ...a, workflow_id: wid, current_step: plan.current_step, position: plan.position, planner: "mock", fallback: null,
        citations: (a.citations as string[]).filter((i) => i in known).map((i) => known[i]) };
    });
  });
}
