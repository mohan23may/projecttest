// products/fleet (resources, views, economics, physical, facility, routes) with the mock adapters it uses
// (adapters/telemetry.py MockTelemetry, adapters/dcim.py MockDcim and MockReadings): GPU utilisation per resource with
// recommendations, tokens per GPU-hour, the operator fleet views and DCIM. See docs/FLEET.md.
//
// GPU time held comes from the metering usage lines (A.computeUsage), amounts from the billing prices, tokens from the
// gateway's per-request counts. Telemetry is computed when a view is read; nothing per sample is stored.
/* eslint-disable @typescript-eslint/no-explicit-any */
import * as A from "./adapters";
import { def, deny, int, iso, num, obj, opt, Req, Router, Row, round, str, uuid } from "./core";
import { GPU_SPEED, paramsFrom, replicaTps } from "./deploy";
import { gpuSpec } from "./gpus";
import { sha256 } from "./hash";
import { CATALOGUE_PROVENANCE, publishedServerless, SERVERLESS } from "./infcatalogue";
import * as P from "./perm";
import { catalogue, catRegion, holdings } from "./platform";
import { ad, byId, find, insert, mclock, S, where } from "./state";
import { stamp } from "./time";


const HOUR = 3600;
const DAY = 86400;
const CURRENCY = A.CURRENCY;

// ------------------------------------------------------------------ helpers

const hcache = new Map<string, number>();
// A stable number in [0, 1) from the parts (adapters/telemetry.py and dcim.py `_h`).
function h(...parts: (string | number)[]): number {
  const key = parts.map(String).join("|");
  let v = hcache.get(key);
  if (v === undefined) {
    v = parseInt(sha256(key).slice(0, 8), 16) / 0xffffffff;
    if (hcache.size > 200_000) hcache.clear();
    hcache.set(key, v);
  }
  return v;
}
const clip = (x: number, lo = 0, hi = 1) => Math.max(lo, Math.min(hi, x));
const f = (x: number, n = 1) => round(Number(x), n);
const money = (x: number) => (Math.round(x * 100) / 100).toFixed(2);
const moneyFine = (x: number) => (Math.round(x * 1e6) / 1e6).toFixed(6);
const isoT = (t: number) => A.pyIso(t);
const dateOf = (t: number) => new Date(t * 1000).toISOString().slice(0, 10);
const pctOf = (a: number, b: number) => (b ? round((100 * a) / b, 1) : 0.0);
const cmp = (a: any, b: any) => (a < b ? -1 : a > b ? 1 : 0);
const tupleCmp = (a: any[], b: any[]) => { for (let i = 0; i < a.length; i++) { const c = cmp(a[i], b[i]); if (c) return c; } return 0; };

export function hoursOf(start: number, end: number): number[] {
  const out: number[] = [];
  for (let t = Math.floor(start / HOUR) * HOUR; t < end; t += HOUR) out.push(t);
  return out;
}

// ------------------------------------------------------------------ telemetry (MockTelemetry)

const spec = gpuSpec;
const TENSOR_SHARE: Record<string, number> = { inference: 0.55, training: 0.7, interactive: 0.3, seeded: 0.45 };

type Target = { kind: string; id: string; gpu_type: string; gpus: number; profile: string; load: Map<number, number> | null;
  hosts: [string, number[]][]; xid: number; seed?: string };
type Point = { util: number; sm: number; tensor: number; mem: number; power_w: number; temp_c: number; xid: number };

const telemetry = () => ad("fleet_telemetry", () => ({ overrides: {} as Record<string, Row> }));

// telemetry.py MockTelemetry._key: a training job's level is its own, not the clock's.
const sid = (t: Target) => t.seed || t.id;
const hkey = (t: Target, hour: number): number | string => (t.profile === "training" && t.load === null ? "run" : hour);

function demand(t: Target, hour: number): number {
  if (t.load !== null) return t.load.get(hour) ?? 0.0;
  if (t.profile === "training") return 0.86 + 0.06 * (h(sid(t), hkey(t, hour)) - 0.5);
  if (t.profile === "interactive") return 0.06 + 0.08 * h(sid(t), hour);
  const level = 0.08 + 0.8 * h("level", t.id);
  const day = 0.8 + 0.2 * Math.sin((2 * Math.PI * ((Math.floor(hour / HOUR) % 24) - 6)) / 24);
  return clip(level * day + 0.04 * (h(sid(t), hour) - 0.5));
}

function point(t: Target, hour: number, salt = ""): Point {
  const o = telemetry().overrides[t.id] ?? {};
  const s = spec(t.gpu_type);
  let sm = "sm" in o ? o.sm : clip(0.01 + 0.99 * demand(t, hour) * (1 + 0.04 * (h(sid(t), hkey(t, hour), "sm") - 0.5)));
  if (salt) sm = clip(sm * (1 + 0.12 * (h(sid(t), hkey(t, hour), salt) - 0.5)));
  const util = sm > 0.02 ? clip(sm * 1.3 + 0.03) : sm;
  const tensor = sm * (TENSOR_SHARE[t.profile] ?? 0.45);
  let mem: number;
  if ("mem" in o) mem = o.mem;
  else if (t.profile === "inference") mem = 0.86 + 0.02 * h(sid(t), "mem");
  else if (t.profile === "training") mem = 0.55 + 0.3 * h(sid(t), "mem");
  else if (t.profile === "interactive") mem = 0.2 + 0.15 * h(sid(t), "mem");
  else mem = clip(0.1 + 0.65 * sm);
  const power = s.idle_w + (s.tdp_w - s.idle_w) * clip(0.15 * util + 0.85 * sm);
  const temp = 30 + (45 * power) / s.tdp_w + (o.temp_add ?? 0);
  return { util, sm, tensor, mem, power_w: power, temp_c: temp, xid: 0 };
}

function series(t: Target, start: number, end: number): Map<number, Point> {
  const out = new Map<number, Point>();
  for (const hr of hoursOf(start, end)) out.set(hr, point(t, hr));
  const xid = t.xid + (telemetry().overrides[t.id]?.xid ?? 0);
  if (xid && out.size) out.get(Math.max(...out.keys()))!.xid = xid;
  return out;
}

function gpuUuid(host: string, index: number) {
  const d = sha256(`${host}/${index}`);
  return `GPU-${d.slice(0, 8)}-${d.slice(8, 12)}-${d.slice(12, 16)}-${d.slice(16, 20)}-${d.slice(20, 32)}`;
}

function gpusNow(t: Target, at: number): Row[] {
  const hour = Math.floor(at / HOUR) * HOUR;
  const s = spec(t.gpu_type);
  const slots: [string, number[]][] = t.hosts.length ? t.hosts
    : [[`${t.kind}-${t.id.slice(0, 8)}`, Array.from({ length: Math.max(1, Math.ceil(t.gpus)) }, (_, i) => i)]];
  const xid = t.xid + (telemetry().overrides[t.id]?.xid ?? 0);
  const fraction = t.gpus < 1 ? t.gpus : 1.0;
  const out: Row[] = [];
  for (const [host, indices] of slots) for (const i of indices) {
    const p = point(t, hour, `${host}/${i}`);
    const total = s.memory_gb * fraction;
    out.push({ index: i, uuid: gpuUuid(host, i), host, util_pct: f(p.util * 100), sm_active_pct: f(p.sm * 100),
      tensor_active_pct: f(p.tensor * 100), mem_used_gb: f(p.mem * total), mem_total_gb: f(total), power_w: f(p.power_w),
      temp_c: f(p.temp_c), xid_errors: out.length ? 0 : xid });
  }
  return out;
}

// A training job's GPUs as the TelemetryAdapter reads them (finetuning/measures.py telemetry_for): hourly points over
// [start, end) and the per-GPU samples at `at`.
export function trainingTelemetry(jobId: string, gpuType: string, gpus: number, start: number, end: number, at: number, seed = ""): { series: Point[]; gpus: Row[] } {
  const t: Target = { kind: "training_job", id: jobId, gpu_type: gpuType, gpus, profile: "training", load: null, hosts: [], xid: 0, seed };
  return { series: Array.from(series(t, start, end).values()), gpus: gpusNow(t, at) };
}

// ------------------------------------------------------------------ resources (products/fleet/resources.py)

const KIND_SERVICES: Record<string, string[]> = { bare_metal: ["bare_metal"], instance: ["gpu_instances", "confidential_ai"], cluster: ["k8s", "slurm"],
  deployment: ["inference", "serverless"], slurm: ["slurm"], job: ["jobs", "models"], workspace: ["workspaces"], serverless: ["serverless", "inference"] };
const READ_SERVICES = ["observability", "inference", "serverless", "bare_metal", "k8s", "slurm", "gpu_instances", "jobs", "workspaces", "models",
  "confidential_ai"];
const SERVERLESS_POOLS: Record<string, [string, number]> = {
  "llama-3.1-8b-instruct": ["H100", 2], "llama-3.3-70b-instruct": ["H200", 4], "qwen2.5-7b-instruct": ["H100", 2],
  "mistral-7b-instruct-v0.3": ["H100", 1], "gpt-oss-20b": ["H100", 1], "bge-m3": ["H100", 1], "bge-reranker-v2-m3": ["H100", 1] };
const POOL_PARAMS: Record<string, number> = { "llama-3.1-8b-instruct": 8, "llama-3.3-70b-instruct": 70, "qwen2.5-7b-instruct": 7.6,
  "mistral-7b-instruct-v0.3": 7.2, "gpt-oss-20b": 3.6, "bge-m3": 0.6, "bge-reranker-v2-m3": 0.6 };

type Res = { kind: string; id: string; name: string; organisation_id: string | null; project_id: string | null; gpu_type: string; product: string;
  href_kind: string; region: string; intervals: [number, number, number][]; cost: number; cost_basis: string; gpus_now: number; profile: string;
  load: Map<number, number> | null; hosts: [string, number[]][]; xid: number; runs_on: Row | null; in_totals: boolean; extra: Row };

function newRes(kind: string, id: string, name: string, org: string | null, project: string | null, gpu: string, product: string, href: string,
                o: Partial<Res> = {}): Res {
  return { kind, id, name, organisation_id: org, project_id: project, gpu_type: gpu, product, href_kind: href, region: "", intervals: [], cost: 0,
    cost_basis: "rated_usage", gpus_now: 0, profile: "seeded", load: null, hosts: [], xid: 0, runs_on: null, in_totals: true, extra: {}, ...o };
}
function avgGpus(r: Res): number {
  const span = r.intervals.reduce((n, [a, b]) => n + (b - a), 0);
  return span ? r.intervals.reduce((n, [a, b, g]) => n + (b - a) * g, 0) / span : 0;
}
const target = (r: Res): Target => ({ kind: r.kind, id: r.id, gpu_type: r.gpu_type, gpus: r.gpus_now || avgGpus(r) || 1, profile: r.profile,
  load: r.load, hosts: r.hosts, xid: r.xid });

type Measured = { gpu_hours: number; busy: number; covered: number; sm_w: number; util_w: number; tensor_w: number; mem_w: number; power_wh: number;
  temp_max: number | null; xid: number; by_day: Map<string, [number, number]> };
const newMeasured = (): Measured => ({ gpu_hours: 0, busy: 0, covered: 0, sm_w: 0, util_w: 0, tensor_w: 0, mem_w: 0, power_wh: 0, temp_max: null,
  xid: 0, by_day: new Map() });
function addMeasured(m: Measured, o: Measured) {
  for (const k of ["gpu_hours", "busy", "covered", "sm_w", "util_w", "tensor_w", "mem_w", "power_wh"] as const) m[k] += o[k];
  m.xid += o.xid;
  if (o.temp_max !== null) m.temp_max = m.temp_max === null ? o.temp_max : Math.max(m.temp_max, o.temp_max);
  for (const [d, [a, b]] of o.by_day) { const x = m.by_day.get(d) ?? [0, 0]; x[0] += a; x[1] += b; m.by_day.set(d, x); }
}

export const now = () => mclock();
const windowOf = (days: number): [number, number] => { const end = now(); return [end - days * DAY, end]; };

function measure(r: Res, start: number, end: number, ser: Map<number, Point> | null = null): Measured {
  const m = newMeasured();
  const s = ser ?? (r.intervals.length ? series(target(r), start, end) : new Map<number, Point>());
  for (const [a0, b0, g] of r.intervals) {
    const a = Math.max(a0, start), b = Math.min(b0, end);
    for (const hr of hoursOf(a, b)) {
      const frac = (Math.min(b, hr + HOUR) - Math.max(a, hr)) / HOUR;
      const gh = g * frac;
      if (gh <= 0) continue;
      const day = dateOf(hr);
      const bd = m.by_day.get(day) ?? [0, 0];
      m.by_day.set(day, bd);
      m.gpu_hours += gh; bd[0] += gh;
      const p = s.get(hr);
      if (!p) continue;
      m.covered += gh; m.busy += gh * p.sm; bd[1] += gh * p.sm;
      m.sm_w += gh * p.sm; m.util_w += gh * p.util; m.tensor_w += gh * p.tensor; m.mem_w += gh * p.mem; m.power_wh += gh * p.power_w;
      m.temp_max = m.temp_max === null ? p.temp_c : Math.max(m.temp_max, p.temp_c);
    }
  }
  m.xid = Array.from(s.values()).reduce((n, p) => n + p.xid, 0);
  return m;
}

// Per-request token counts the gateway recorded (data plane and the playground path): counts only.
function tokenRecords(start: number, end: number, orgId: string | null = null): Row[] {
  const g: Row = A.gateway();
  const adapters: Record<string, string> = {};
  for (const a of Object.values((g.adapters ?? {}) as Record<string, Row>)) adapters[a.adapter_id] = a.endpoint_id;
  const out: Row[] = [];
  for (const r of (g.token_records ?? []) as Row[]) {
    if (!(start <= r.ts && r.ts <= end) || (orgId && r.organisation_id !== orgId)) continue;
    const rid = r.resource_id ?? "";
    const endpoint = r.kind === "dedicated" ? rid : r.kind === "lora" ? adapters[rid] ?? null : null;
    out.push({ ts: r.ts, organisation_id: r.organisation_id, project_id: r.project_id, endpoint_id: endpoint, model: r.model ?? null, lane: r.kind,
      sku_prefix: r.sku_prefix ?? null, input: r.input_tokens ?? 0, cached: r.cache_read_input_tokens ?? 0, output: r.output_tokens ?? 0 });
  }
  for (const r of g.requests as Row[]) {
    if (!(start <= r.ts && r.ts <= end) || (orgId && r.organisation_id !== orgId)) continue;
    out.push({ ts: r.ts, organisation_id: r.organisation_id, project_id: r.project_id, endpoint_id: r.endpoint_id ?? null, model: null, lane: "endpoint",
      sku_prefix: null, input: r.input_tokens ?? 0, cached: r.cache_read_input_tokens ?? 0, output: r.output_tokens ?? 0 });
  }
  return out;
}

function hourlyLoad(records: Row[], cap: number): Map<number, number> {
  const out = new Map<number, number>();
  if (cap <= 0) return out;
  for (const r of records) {
    const hr = Math.floor(r.ts / HOUR) * HOUR;
    out.set(hr, (out.get(hr) ?? 0) + r.output + 0.1 * (r.input + r.cached));
  }
  for (const [k, v] of out) out.set(k, Math.min(1, v / (cap * HOUR)));
  return out;
}
const capacityTps = (params: number, gpu: string, tp: number, replicas: number) => replicaTps(params, gpu in GPU_SPEED ? gpu : "H100", Math.max(1, tp)) * replicas;

function lineKind(sku: string): [string, string] | null {
  const parts = sku.split(".");
  if (sku.startsWith("node.") && sku.endsWith(".bare_metal")) return ["bare_metal", "bare_metal"];
  if (!sku.startsWith("gpu.") || parts.length < 3) return null;
  const use = parts[2];
  if (use === "cluster") return ["cluster", "cluster"];
  if (use.startsWith("instance") || use.startsWith("vm")) return ["instance", "instance"];
  if (use === "enclave") return ["instance", "enclave"];
  if (use === "serving") return ["deployment", "deployment"];
  if (use === "slurm") return ["slurm", "slurm_cluster"];
  if (use === "jobs") return ["job", "job"];
  if (use === "training") return ["job", "training_job"];
  return null;
}

const defaultRegion = (): string => catalogue().default_region;
export function regionOfSite(site: string): string {
  const s = (site || "").toLowerCase();
  for (const r of catalogue().regions as Row[]) {
    const parts = r.id.split("-");
    if (parts.length === 3 && (s === `${parts[1]}${parts[2]}` || s === r.id || s.startsWith(parts[1]))) return r.id;
  }
  return defaultRegion();
}
const siteSlug = (regionId: string) => { const p = regionId.split("-"); return p.length === 3 ? `${p[1]}${p[2]}` : regionId; };

function attachedCluster(orgId: string, projectId: string | null): Row | undefined {
  // The API's query has no ORDER BY; SQLite walks the (project_id, cluster_id) key, so the lowest cluster id wins.
  for (const pc of where("project_clusters", (x) => x.project_id === projectId).sort((a, b) => cmp(a.cluster_id, b.cluster_id))) {
    const c = byId("clusters", pc.cluster_id);
    if (c && c.organisation_id === orgId && c.type === "kubernetes") return c;
  }
  return undefined;
}

function xidEvents(hostIds: string[], since: number): number {
  if (!hostIds.length) return 0;
  return where("bm_health_events", (e) => hostIds.includes(e.host_id) && String(e.code).toUpperCase().startsWith("XID") && (e.at ?? 0) >= since).length;
}

function nowGpus(r: Res, end: number): number {
  for (const [, b, g] of r.intervals) if (b >= end - 1) return g;
  return 0.0;
}

function routeModel(ep: Row): [Row | undefined, Row | undefined] {
  const routes = where("endpoint_routes", (x) => x.endpoint_id === ep.id && x.organisation_id === ep.organisation_id)
    .sort((a, b) => b.traffic_percent - a.traffic_percent);
  if (!routes.length) return [undefined, undefined];
  const v = byId("model_versions", routes[0].model_version_id);
  return [v, v ? byId("models", v.model_id) : undefined];
}
function endpointParams(ep: Row): number {
  const [, m] = routeModel(ep);
  if (m) return paramsFrom(`${m.base_model || ""} ${m.name}`);
  return paramsFrom(ep.model_name);
}
function serverlessEquivalent(ep: Row): string | null {
  const [v, m] = routeModel(ep);
  if (!m) return null;
  if (m.name in SERVERLESS) return m.name;
  const base = Object.entries(CATALOGUE_PROVENANCE).find(([, p]) => p.source_repo === (m.base_model || ""))?.[0] ?? null;
  return base === null || v?.kind === "lora" ? null : base in SERVERLESS ? base : null;
}

function orgResources(orgId: string, start: number, end: number, projectId: string | null = null): Res[] {
  const lines = A.computeUsage(orgId, start, end).lines.filter((l) => l.organisation_id === orgId && (projectId === null || l.project_id === projectId));
  const found = new Map<string, Res>();
  for (const ln of lines) {
    const kk = lineKind(ln.sku);
    if (!kk) continue;
    const [kind, href] = kk;
    const gpu = ln.sku.split(".")[1];
    let rid = ln.resource_id;
    if (kind === "slurm") {
      if (rid.startsWith("slurm:")) rid = rid.split(":")[1];
      else { const job = find("wl_slurm_jobs", (j) => j.id === rid && j.organisation_id === orgId); rid = job ? job.cluster_id : rid; }
    }
    const key = `${kind}|${rid}`;
    let r = found.get(key);
    if (!r) { r = newRes(kind, rid, rid.slice(0, 8), orgId, ln.project_id, gpu, "", href); r.extra.skus = new Set<string>(); found.set(key, r); }
    const a = ln.ts_start, b = ln.ts_end;
    let perGpu = ln.quantity;
    if (kind === "bare_metal") {
      const alloc = find("bare_metal_allocations", (x) => x.id === rid && x.organisation_id === orgId);
      perGpu = ln.quantity * (alloc ? alloc.gpus_per_node : 8);
    }
    if (b > a) r.intervals.push([a, b, perGpu / (b - a)]);
    const price = A.priceFor(orgId, ln.sku);
    r.cost += (ln.quantity / price.units_per_pricing_unit) * price.unit_price;
    r.extra.skus.add(ln.sku);
  }
  // Workspaces: not metered yet; GPU time from the hub's start to the console's stop.
  const hub = ad("wl_hub", () => ({ servers: {} as Record<string, Row> }));
  for (const w of where("wl_workspaces", (x) => x.organisation_id === orgId && x.gpus > 0 && (!projectId || x.project_id === projectId))) {
    const srv = hub.servers[`${w.hub_user}|${w.name}`];
    let a = srv ? srv.started : w.created_at;
    let b = w.status === "stopped" && w.stopped_at ? w.stopped_at : end;
    if (srv && srv.stopped && w.stopped_at == null) b = a;
    a = Math.max(a, start); b = Math.min(b, end);
    if (b <= a) continue;
    const cluster = attachedCluster(orgId, w.project_id);
    const gpu = cluster ? cluster.gpu_type : "H100";
    const r = newRes("workspace", w.id, w.name, orgId, w.project_id, gpu, "kubernetes", "workspace", { cost_basis: "rate_card_estimate" });
    r.intervals.push([a, b, Number(w.gpus)]);
    const price = A.priceFor(orgId, `gpu.${gpu}.workspace`);
    r.cost = (((b - a) * w.gpus) / price.units_per_pricing_unit) * price.unit_price;
    r.extra.skus = new Set([`gpu.${gpu}.workspace`]);
    r.gpus_now = w.status !== "stopped" ? Number(w.gpus) : 0;
    found.set(`workspace|${w.id}`, r);
  }
  const out = Array.from(found.values());
  for (const r of out) describe(r, orgId, start, end);
  const listed = new Set(out.map((r) => `${r.kind}|${r.id}`));
  for (const r of out) if (r.runs_on && listed.has(`cluster|${r.runs_on.id}`)) r.in_totals = false;
  return out.sort((x, y) => tupleCmp([x.kind, x.name, x.id], [y.kind, y.name, y.id]));
}

function describe(r: Res, orgId: string, start: number, end: number) {
  r.region = defaultRegion();
  const liveAlloc = where("platform_allocations", (a) => a.organisation_id === orgId && a.resource_id === r.id).sort((a, b) => b.started_at - a.started_at)[0];
  if (r.kind === "bare_metal") {
    const a = find("bare_metal_allocations", (x) => x.id === r.id && x.organisation_id === orgId);
    const hosts = where("bm_hosts", (x) => x.allocation_id === r.id && x.organisation_id === orgId).sort((x, y) => cmp(x.name, y.name));
    r.product = "bare_metal";
    if (a) { r.name = a.name; r.gpus_now = a.status === "allocated" ? a.nodes * a.gpus_per_node : 0; }
    r.hosts = hosts.map((x) => [x.name, Array.from({ length: x.gpu_count }, (_, i) => i)]);
    if (hosts.length) r.region = regionOfSite(hosts[0].site);
    r.extra.host_ids = hosts.map((x) => x.id);
    r.xid = xidEvents(r.extra.host_ids, start);
  } else if (r.kind === "cluster") {
    const c = find("clusters", (x) => x.id === r.id && x.organisation_id === orgId);
    const d = find("platform_clusters", (x) => x.cluster_id === r.id && x.organisation_id === orgId);
    r.product = "kubernetes";
    if (c) {
      r.name = c.name;
      r.gpus_now = d && c.status !== "deleted" ? d.node_count * d.gpus_per_node : 0;
      r.extra.nodes = d ? d.node_count : null; r.extra.shape = d ? d.shape : null;
    }
    if (d) r.region = d.region;
  } else if (r.kind === "instance") {
    const i = find("platform_instances", (x) => x.id === r.id && x.organisation_id === orgId);
    r.product = "instances";
    if (i) { r.name = i.name; r.region = i.region; r.gpus_now = i.status === "running" ? Number(i.gpus) : 0; }
    else {
      const e = find("platform_enclaves", (x) => x.id === r.id && x.organisation_id === orgId);
      if (e) { r.name = e.name; r.region = e.region; r.gpus_now = e.status === "running" ? 1 : 0; }
    }
  } else if (r.kind === "deployment") {
    const ep = find("endpoints", (x) => x.id === r.id && x.organisation_id === orgId);
    const dep = find("deployments", (x) => x.endpoint_id === r.id && x.organisation_id === orgId);
    r.product = ep && ep.routing === "llm-d" ? "shared" : "dedicated";
    r.profile = "inference";
    r.extra.endpoint_id = r.id;
    let params = 8.0;
    if (ep) {
      r.name = ep.name;
      r.gpus_now = ep.status !== "deleted" ? ep.min_replicas * ep.gpus_per_replica : 0;
      Object.assign(r.extra, { model: ep.model_name, tp: ep.gpus_per_replica, replicas: ep.min_replicas, engine: ep.engine });
      params = endpointParams(ep);
    }
    if (dep) {
      r.id = dep.id; r.name = dep.name; r.href_kind = "deployment";
      r.extra.serverless_name = dep.source?.serverless_name ?? null;
      params = dep.source?.active_params_b || dep.source?.params_b || params;
    } else {
      r.href_kind = "endpoint";
      r.extra.serverless_name = ep ? serverlessEquivalent(ep) : null;
    }
    r.extra.base_model = (ep ? routeModel(ep)[1]?.name : null) || r.extra.serverless_name;
    r.extra.params_b = params;
    const recs = tokenRecords(start, end, orgId).filter((x) => x.endpoint_id === r.extra.endpoint_id);
    r.extra.tokens = recs;
    const cap = capacityTps(params, r.gpu_type, Number(r.extra.tp || 1), Math.max(1, r.extra.replicas || 1));
    r.extra.capacity_tps = cap;
    r.load = hourlyLoad(recs, cap);
  } else if (r.kind === "slurm") {
    const sc = find("wl_slurm_clusters", (x) => x.id === r.id && x.organisation_id === orgId);
    r.product = "slurm"; r.profile = "training";
    if (sc) { r.name = sc.name; r.runs_on = { kind: "cluster", id: sc.host_cluster_id }; }
    r.gpus_now = nowGpus(r, end);
  } else if (r.kind === "job") {
    r.product = "jobs"; r.profile = "training";
    const j = find("wl_jobs", (x) => x.id === r.id && x.organisation_id === orgId);
    if (j) {
      r.name = j.name;
      const c = attachedCluster(orgId, j.project_id);
      if (c) r.runs_on = { kind: "cluster", id: c.id };
    } else {
      const t = find("training_jobs", (x) => x.id === r.id && x.organisation_id === orgId);
      if (t) { const m = byId("models", t.model_id); if (m) r.name = `fine-tune ${m.name}`; }
    }
    r.gpus_now = nowGpus(r, end);
  } else if (r.kind === "workspace") {
    r.product = "workspaces"; r.profile = "interactive";
    const c = attachedCluster(orgId, r.project_id);
    if (c) r.runs_on = { kind: "cluster", id: c.id };
  }
  if (liveAlloc && (r.kind === "cluster" || r.kind === "instance")) r.region = liveAlloc.region;
}

function serverlessPools(start: number, end: number): Res[] {
  const published = publishedServerless();
  const recs = tokenRecords(start, end);
  const out: Res[] = [];
  for (const [model, [gpu, n]] of Object.entries(SERVERLESS_POOLS)) {
    if (!(model in published)) continue;
    const r = newRes("serverless", `pool:${model}`, model, null, null, gpu, "serverless", "serverless_model", { region: defaultRegion(), cost_basis: "platform" });
    r.intervals = [[start, end, n]];
    r.gpus_now = n;
    r.profile = "inference";
    const mine = recs.filter((x) => x.model === model && ["serverless", "batch", "reserved"].includes(x.lane));
    Object.assign(r.extra, { tokens: mine, params_b: POOL_PARAMS[model] ?? 8, model });
    const cap = capacityTps(POOL_PARAMS[model] ?? 8, gpu, 1, n);
    r.extra.capacity_tps = cap;
    r.load = hourlyLoad(mine, cap);
    out.push(r);
  }
  return out;
}

const allOrgs = () => [...S.t.organisations].sort((a, b) => cmp(a.name, b.name));

// ------------------------------------------------------------------ views (products/fleet/views.py)

const LOW = 20.0, RELEASE = 5.0, HIGH = 85.0, MEMORY_HIGH = 90.0, SUSTAINED_HOURS = 6.0;
const TARGET_ALLOCATION_PCT = 85, TARGET_UTILISATION_PCT = 70;
const GPU_COST_PER_HOUR: Record<string, number> = { H100: 2.1, H200: 2.6, B200: 3.9, L40S: 0.9 };

function serverlessCost(orgId: string, model: string, tin: number, cached: number, out: number): number | null {
  if (!(model in SERVERLESS)) return null;
  let total = 0;
  for (const [meter, qty] of [["input_tokens", tin], ["cache_read_input_tokens", cached], ["output_tokens", out]] as [string, number][]) {
    const p = A.priceFor(orgId, `serverless.${model}.${meter}`);
    total += (qty / p.units_per_pricing_unit) * p.unit_price;
  }
  return total;
}
const tokenTotals = (recs: Row[]): [number, number, number] =>
  [recs.reduce((n, r) => n + r.input, 0), recs.reduce((n, r) => n + r.cached, 0), recs.reduce((n, r) => n + r.output, 0)];

function recommend(r: Res, m: Measured, util: number, mem: number): Row | null {
  const held = r.intervals.length ? m.gpu_hours / Math.max(avgGpus(r), 1e-9) : 0;
  if (m.xid > 0 || r.xid > 0) {
    const n = Math.max(m.xid, r.xid);
    return { code: "health_check", severity: "critical", message: `${n} Xid error${n !== 1 ? "s" : ""} reported by the GPUs in this window. Run a health ` +
      "check; bare-metal servers are replaced automatically through break-fix when the code is fatal.", link: { kind: "break_fix", path: "/v1/bare-metal/tickets" } };
  }
  if (m.covered && mem > MEMORY_HIGH && ["job", "instance", "bare_metal", "cluster", "workspace", "slurm"].includes(r.kind))
    return { code: "larger_gpu", severity: "warning", message: `GPU memory is ${mem.toFixed(0)}% used. Move to a GPU with more memory (H100 80 GB to H200 141 GB ` +
      "or B200 180 GB) or reduce batch size to avoid out-of-memory failures.", link: null };
  if (held < SUSTAINED_HOURS || !m.covered) return null;
  if (util > HIGH) return { code: "scale_out", severity: "info", message: `Busy ${util.toFixed(0)}% of the time it was held. Add replicas or nodes before ` +
    "queues and latency grow.", link: null };
  if (util >= LOW) return null;
  if (r.kind === "deployment") {
    const [i, c, o] = tokenTotals(r.extra.tokens ?? []);
    const model = r.extra.serverless_name;
    const sc = model ? serverlessCost(r.organisation_id!, model, i, c, o) : null;
    if (sc !== null && sc < r.cost)
      return { code: "move_to_serverless", severity: "warning", message: `Busy only ${util.toFixed(0)}% of the time. The same ${(i + c + o).toLocaleString("en-US")} ` +
        `tokens on the serverless ${model} pool would have cost ${moneyFine(sc)} ${CURRENCY} instead of ${money(r.cost)} ${CURRENCY} of GPU time.`,
        link: { kind: "serverless_model", path: "/v1/inference/serverless/models" }, serverless_cost: moneyFine(sc), dedicated_cost: money(r.cost) };
    return { code: "scale_to_zero", severity: "warning", message: `Busy only ${util.toFixed(0)}% of the time. Set min_replicas to 0 so it scales to zero ` +
      `when idle (idle cost in this window: ${money(r.cost * (1 - util / 100))} ${CURRENCY}).`,
      link: r.href_kind === "deployment" ? { kind: "deployment", path: `/v1/deployments/${r.id}` } : null };
  }
  if (["instance", "cluster", "bare_metal"].includes(r.kind)) {
    if (util < RELEASE) return { code: "release", severity: "warning", message: `Busy ${util.toFixed(1)}% of the time. Release it if it is not needed; it is ` +
      "billed while held.", link: null };
    const what = ({ instance: "a fractional GPU SKU", cluster: "fewer nodes", bare_metal: "fewer servers" } as Record<string, string>)[r.kind];
    return { code: "rightsize", severity: "info", message: `Busy ${util.toFixed(0)}% of the time. Rightsize to ${what} or share it across more workloads.`, link: null };
  }
  return null;
}

function resourceOut(r: Res, m: Measured): Row {
  const util = pctOf(m.busy, m.gpu_hours), mem = pctOf(m.mem_w, m.covered);
  const idle = r.cost * (1 - util / 100);
  return { kind: r.kind, id: r.id, name: r.name, project_id: r.project_id, gpu_type: r.gpu_type, region: r.region, gpus: f(r.gpus_now || avgGpus(r), 3),
    live: r.gpus_now > 0, gpu_hours_allocated: f(m.gpu_hours, 2), gpu_hours_busy: f(m.busy, 2), utilisation_pct: util,
    sm_active_pct: pctOf(m.sm_w, m.covered), gpu_util_pct: pctOf(m.util_w, m.covered), tensor_active_pct: pctOf(m.tensor_w, m.covered),
    memory_used_pct: mem, power_w_avg: m.covered ? f(m.power_wh / m.covered, 1) : null, temp_c_max: m.temp_max !== null ? f(m.temp_max, 1) : null,
    xid_errors: Math.max(m.xid, r.xid), telemetry_coverage_pct: pctOf(m.covered, m.gpu_hours), cost: money(r.cost), idle_cost: money(idle),
    cost_basis: r.cost_basis, href_kind: r.href_kind, runs_on: r.runs_on, in_totals: r.in_totals, recommendation: recommend(r, m, util, mem) };
}

const projectResources = (project: Row, kinds: Set<string>, start: number, end: number) =>
  orgResources(project.organisation_id, start, end, project.id).filter((r) => kinds.has(r.kind));

function customerUtilisation(orgId: string, projectId: string | null, kinds: Set<string>, days: number): Row {
  const [start, end] = windowOf(days);
  const items: Row[] = [];
  const total = newMeasured();
  let cost = 0, idle = 0, gpusNowTotal = 0;
  for (const r of orgResources(orgId, start, end, projectId)) {
    if (!kinds.has(r.kind)) continue;
    const m = measure(r, start, end);
    const out = resourceOut(r, m);
    items.push(out);
    cost += r.cost; idle += Number(out.idle_cost);
    if (r.in_totals) { addMeasured(total, m); gpusNowTotal += r.gpus_now; }
  }
  const byDay: Row[] = [];
  for (let d = Math.floor(start / DAY) * DAY; d <= Math.floor(end / DAY) * DAY; d += DAY) {
    const k = dateOf(d);
    const [a, b] = total.by_day.get(k) ?? [0, 0];
    byDay.push({ date: k, gpu_hours_allocated: f(a, 2), gpu_hours_busy: f(b, 2), utilisation_pct: a ? round((100 * b) / a, 1) : 0.0 });
  }
  return { organisation_id: orgId, project_id: projectId, days, window: { start: isoT(start), end: isoT(end) }, currency: CURRENCY,
    totals: { gpus_allocated: f(gpusNowTotal, 3), gpu_hours_allocated: f(total.gpu_hours, 2), gpu_hours_busy: f(total.busy, 2),
      utilisation_pct: pctOf(total.busy, total.gpu_hours), sm_active_pct: pctOf(total.sm_w, total.covered), gpu_util_pct: pctOf(total.util_w, total.covered),
      memory_used_pct: pctOf(total.mem_w, total.covered), power_kwh: f(total.power_wh / 1000, 2), cost: money(cost), idle_cost: money(idle) },
    by_day: byDay, resources: items,
    thresholds: { low_utilisation_pct: LOW, release_utilisation_pct: RELEASE, high_utilisation_pct: HIGH, memory_high_pct: MEMORY_HIGH,
      sustained_hours: SUSTAINED_HOURS } };
}

function resourceDetail(project: Row, kinds: Set<string>, kind: string, rid: string, days: number): Row | null {
  const [start, end] = windowOf(days);
  const r = projectResources(project, kinds, start, end).find((x) => x.kind === kind && x.id === rid);
  if (!r) return null;
  if (!r.hosts.length && r.gpus_now > 0 && r.kind !== "bare_metal") {
    const placed = buildFleet(end).resources.get(`${r.kind}|${r.id}`);
    if (placed) r.hosts = placed.hosts;
  }
  let ser = r.intervals.length ? series(target(r), start, end) : new Map<number, Point>();
  const m = measure(r, start, end, ser);
  ser = new Map(Array.from(ser).filter(([hr]) => r.intervals.some(([a, b]) => a < hr + 3600 && b > hr)));
  const gpus = r.gpus_now > 0 ? gpusNow(target(r), end) : [];
  return { resource: resourceOut(r, m), days, window: { start: isoT(start), end: isoT(end) },
    hosts: r.hosts.map(([host, idx]) => ({ host, gpu_indices: idx })), gpus,
    series: Array.from(ser).sort((a, b) => a[0] - b[0]).map(([hr, p]) => ({ ts: isoT(hr), util_pct: f(p.util * 100), sm_active_pct: f(p.sm * 100),
      tensor_active_pct: f(p.tensor * 100), memory_used_pct: f(p.mem * 100), power_w: f(p.power_w), temp_c: f(p.temp_c), xid_errors: p.xid })) };
}

function rate(orgId: string, prefix: string | null, rec: Row): number {
  if (!prefix) return 0;
  let total = 0;
  for (const [meter, key] of [["input_tokens", "input"], ["cache_read_input_tokens", "cached"], ["output_tokens", "output"]]) {
    if (!rec[key]) continue;
    const p = A.priceFor(orgId, `${prefix}.${meter}`);
    total += (rec[key] / p.units_per_pricing_unit) * p.unit_price;
  }
  return total;
}

// views.py MIN_COMPARE_OUTPUT_TOKENS: under this, a cost per million tokens is mostly idle GPU time.
const MIN_COMPARE_OUTPUT_TOKENS = 100_000;

function tokenRow(name: string, kind: string, gpu: string | null, gpus: number | null, gh: number | null, busy: number | null, recs: Row[], cost: number,
                  serverless: number | null): Row {
  const [i, c, o] = tokenTotals(recs);
  const tph = gh ? o / gh : null;
  const tps = busy ? o / (busy * 3600) : null;
  const cpm = o ? cost / (o / 1e6) : null;
  const comparable = o >= MIN_COMPARE_OUTPUT_TOKENS;
  let cheaper: string | null = null;
  if (serverless !== null && comparable && kind !== "serverless") cheaper = cost <= serverless ? "dedicated" : "serverless";
  return { name, kind, gpu_type: gpu, gpus, gpu_hours: gh !== null ? f(gh, 2) : null, requests: recs.length, input_tokens: i, cached_tokens: c,
    output_tokens: o, tokens_per_gpu_hour: tph !== null ? Math.round(tph) : null, output_tokens_per_sec_per_gpu: tps !== null ? f(tps, 1) : null,
    cost: kind === "serverless" ? moneyFine(cost) : money(cost), cost_per_million_tokens: cpm !== null ? money(cpm) : null,
    serverless_cost_same_tokens: serverless !== null ? moneyFine(serverless) : null, cheaper, comparable, min_output_tokens: MIN_COMPARE_OUTPUT_TOKENS };
}

function customerTokens(project: Row, kinds: Set<string>, days: number): Row {
  const [start, end] = windowOf(days);
  const org = project.organisation_id;
  const rows: Row[] = [];
  if (kinds.has("deployment")) {
    for (const r of projectResources(project, new Set(["deployment"]), start, end)) {
      const m = measure(r, start, end);
      const recs = r.extra.tokens ?? [];
      const [i, c, o] = tokenTotals(recs);
      const model = r.extra.serverless_name;
      const sc = model ? serverlessCost(org, model, i, c, o) : null;
      const row = tokenRow(r.name, r.product, r.gpu_type, f(r.gpus_now || avgGpus(r), 3), m.gpu_hours, m.busy, recs, r.cost, sc);
      Object.assign(row, { id: r.id, href_kind: r.href_kind, model: r.extra.model ?? null, serverless_model: model ?? null });
      rows.push(row);
    }
  }
  if (kinds.has("serverless")) {
    const recs = tokenRecords(start, end, org).filter((x) => x.project_id === project.id);
    const pools = new Map(serverlessPools(start, end).map((p) => [p.extra.model, p]));
    const byModel = new Map<string, Row[]>();
    for (const x of recs) if (["serverless", "batch", "reserved"].includes(x.lane)) byModel.set(x.model, [...(byModel.get(x.model) ?? []), x]);
    for (const model of Array.from(byModel.keys()).sort()) {
      const mine = byModel.get(model)!;
      const pool = pools.get(model);
      const cost = mine.reduce((n, x) => n + rate(org, x.sku_prefix, x), 0);
      let gh: number | null = null, busy: number | null = null;
      if (pool) {
        const pm = measure(pool, start, end);
        const poolOut = pool.extra.tokens.reduce((n: number, x: Row) => n + x.output, 0) || 1;
        const share = mine.reduce((n, x) => n + x.output, 0) / poolOut;
        gh = pm.gpu_hours * share; busy = pm.busy * share;
      }
      const row = tokenRow(model, "serverless", pool ? pool.gpu_type : null, null, gh, busy, mine, cost, null);
      Object.assign(row, { id: `serverless:${model}`, href_kind: "serverless_model", model, serverless_model: model });
      rows.push(row);
    }
  }
  return { project_id: project.id, days, window: { start: isoT(start), end: isoT(end) }, currency: CURRENCY, items: rows };
}

// operator: fleet

function inventory(): Map<string, number> {
  const inv = new Map<string, number>();
  const add = (k: string, n: number) => inv.set(k, (inv.get(k) ?? 0) + n);
  for (const r of catalogue().regions as Row[]) for (const [gpu, n] of Object.entries(r.pools as Record<string, number>)) add(JSON.stringify([r.id, gpu, "platform"]), n);
  for (const x of where("bm_hosts", (x) => x.in_inventory && x.managed)) add(JSON.stringify([regionOfSite(x.site), x.gpu_type, "bare_metal"]), x.gpu_count);
  return inv;
}

function fleetResources(start: number, end: number): Res[] {
  const out: Res[] = [];
  for (const o of allOrgs()) out.push(...orgResources(o.id, start, end).filter((r) => r.in_totals));
  return [...out, ...serverlessPools(start, end)];
}

const PRODUCTS = ["bare_metal", "kubernetes", "instances", "dedicated", "shared", "serverless", "slurm", "jobs", "workspaces"];

function fleetUtilisation(days: number, region: string | null, gpuType: string | null): Row {
  const [start, end] = windowOf(days);
  const spanH = (end - start) / 3600;
  const inv = new Map(Array.from(inventory()).filter(([k]) => { const [rg, g] = JSON.parse(k); return (region === null || rg === region) && (gpuType === null || g === gpuType); }));
  const totalGpus = Array.from(inv.values()).reduce((a, b) => a + b, 0);
  const orgs = Object.fromEntries(allOrgs().map((o) => [o.id, o.name]));
  const product = new Map<string, [number, number]>(PRODUCTS.map((p) => [p, [0, 0]]));
  const pools = new Map<string, [number, number]>(), tenants = new Map<string | null, [number, number]>(), daysAcc = new Map<string, [number, number]>();
  const acc = <K>(m: Map<K, [number, number]>, k: K) => { let v = m.get(k); if (!v) { v = [0, 0]; m.set(k, v); } return v; };
  let allAlloc = 0, allBusy = 0;
  for (const r of fleetResources(start, end)) {
    if ((region && r.region !== region) || (gpuType && r.gpu_type !== gpuType)) continue;
    const m = measure(r, start, end);
    let split: [string, number][] = [[r.product, 1.0]];
    if (r.kind === "cluster" && r.gpus_now) {
      const slurmGpus = where("wl_slurm_clusters", (sc) => sc.host_cluster_id === r.id && sc.organisation_id === r.organisation_id && sc.status !== "deleted")
        .reduce((n, sc) => n + (sc.partitions ?? []).reduce((k: number, p: Row) => k + (p.nodes ?? 0) * (p.gpus_per_node ?? 0), 0), 0);
      const share = slurmGpus ? Math.min(1, slurmGpus / r.gpus_now) : 0;
      if (share) split = [["kubernetes", 1 - share], ["slurm", share]];
    }
    for (const [p, fr] of split) { const v = acc(product, p); v[0] += m.gpu_hours * fr; v[1] += m.busy * fr; }
    const pv = acc(pools, JSON.stringify([r.region, r.gpu_type, r.kind === "bare_metal" ? "bare_metal" : "platform"]));
    pv[0] += m.gpu_hours; pv[1] += m.busy;
    const tv = acc(tenants, r.organisation_id); tv[0] += m.gpu_hours; tv[1] += m.busy;
    for (const [d, [a, b]] of m.by_day) { const dv = acc(daysAcc, d); dv[0] += a; dv[1] += b; }
    allAlloc += m.gpu_hours; allBusy += m.busy;
  }
  const allocGpus = allAlloc / spanH, busyGpus = allBusy / spanH;
  const byProduct: Row[] = Array.from(product).map(([p, [a, b]]) => ({ product: p, gpus: f(a / spanH, 2), gpu_hours_allocated: f(a, 1), gpu_hours_busy: f(b, 1),
    utilisation_pct: pctOf(b, a), share_of_fleet_pct: pctOf(a / spanH, totalGpus) }));
  byProduct.push({ product: "unallocated", gpus: f(Math.max(0, totalGpus - allocGpus), 2), gpu_hours_allocated: f(Math.max(0, totalGpus * spanH - allAlloc), 1),
    gpu_hours_busy: 0.0, utilisation_pct: 0.0, share_of_fleet_pct: pctOf(Math.max(0, totalGpus - allocGpus), totalGpus) });
  const keys = Array.from(new Set([...inv.keys(), ...pools.keys()])).map((k) => JSON.parse(k) as string[]).sort(tupleCmp);
  const byPool = keys.map((k) => {
    const [a, b] = pools.get(JSON.stringify(k)) ?? [0, 0];
    const n = inv.get(JSON.stringify(k)) ?? 0;
    return { region: k[0], gpu_type: k[1], pool: k[2], gpus_total: n, gpus_allocated: f(a / spanH, 2), gpus_busy_equiv: f(b / spanH, 2),
      allocation_pct: pctOf(a / spanH, n), utilisation_pct: pctOf(b, a), effective_pct: pctOf(b / spanH, n) };
  });
  const byTenant = Array.from(tenants).sort((x, y) => y[1][0] - x[1][0]).map(([oid, [a, b]]) => ({ organisation_id: oid,
    organisation: oid ? orgs[oid] ?? "Platform: shared serverless pools" : "Platform: shared serverless pools", gpus: f(a / spanH, 2),
    gpu_hours_allocated: f(a, 2), gpu_hours_busy: f(b, 2), utilisation_pct: pctOf(b, a) }));
  const byDay = Array.from(daysAcc).sort((x, y) => cmp(x[0], y[0])).map(([d, [a, b]]) => {
    const ds = Date.parse(`${d}T00:00:00Z`) / 1000;
    const hrs = (Math.min(end, ds + DAY) - Math.max(start, ds)) / 3600;
    return { date: d, gpus_allocated: hrs ? f(a / hrs, 2) : 0.0, gpu_hours_allocated: f(a, 1), gpu_hours_busy: f(b, 1),
      allocation_pct: hrs ? pctOf(a / hrs, totalGpus) : 0.0, utilisation_pct: pctOf(b, a) };
  });
  return { days, window: { start: isoT(start), end: isoT(end) }, filters: { region, gpu_type: gpuType }, gpus_total: totalGpus,
    gpus_allocated: f(allocGpus, 2), gpus_busy_equiv: f(busyGpus, 2), allocation_pct: pctOf(allocGpus, totalGpus), utilisation_pct: pctOf(allBusy, allAlloc),
    effective_pct: pctOf(busyGpus, totalGpus), gpu_hours_allocated: f(allAlloc, 2), gpu_hours_busy: f(allBusy, 2), by_pool: byPool, by_product: byProduct,
    by_tenant: byTenant, by_day: byDay, targets: { allocation_pct: TARGET_ALLOCATION_PCT, utilisation_pct: TARGET_UTILISATION_PCT } };
}

// operator: token economics (section 14.6, P2)

const CASES: [string, number, number][] = [
  ["Baseline: self-managed, untuned", 0.35, 1.0],
  ["Utilisation raised by shared pools, tiers and batch", 0.7, 1.0],
  ["Plus engine tuning at the low end of the claim", 0.7, 1.2],
  ["Plus engine tuning at the high end of the claim", 0.7, 1.5],
];
const P2_UTILISATION = [0.35, 0.5, 0.7];
const MIN_MEASURED_OUTPUT_TOKENS = 100_000;

const scenarios = (tps: number, price: number) => CASES.map(([name, util, mult]) => {
  const tokens = tps * mult * 3600 * util;
  return { case: name, utilisation: util, throughput: mult, tokens_per_gpu_hour: tokens, revenue_per_gpu_hour: (tokens / 1e6) * price };
});
function p2Costs(cost: number, tps: number): Row | null {
  if (tps <= 0) return null;
  return Object.fromEntries(P2_UTILISATION.map((u) => [`${Math.round(u * 100)}%`, round(cost / ((tps * 3600 * u) / 1e6), 4)]));
}
function rentalPrice(gpu: string): [number, string] {
  const sku = `gpu.${gpu}.instance`;
  return [A.priceFor("", sku).unit_price, sku];
}

function economicsRow(gpu: string, gh: number, busy: number, recs: Row[], revenue: number, basis: string): Row {
  const [i, c, o] = tokenTotals(recs);
  const [price, sku] = rentalPrice(gpu);
  const revPer = gh ? revenue / gh : null;
  const tps = busy ? o / (busy * 3600) : 0;
  const measured = tps > 0 && o >= MIN_MEASURED_OUTPUT_TOKENS;
  const tpsBasis = measured ? tps : replicaTps(8.0, gpu in GPU_SPEED ? gpu : "H100", 1);
  const cost = GPU_COST_PER_HOUR[gpu] ?? null;
  return { gpu_hours_available: f(gh, 2), gpu_hours_serving: f(busy, 2), utilisation_pct: gh ? round((100 * busy) / gh, 1) : 0.0,
    input_tokens: i, cached_tokens: c, output_tokens: o, tokens: i + c + o, tokens_per_gpu_hour: gh ? Math.round(o / gh) : null,
    tokens_per_sec_per_gpu: measured ? f(tps, 3) : null, token_revenue: moneyFine(revenue), revenue_basis: basis,
    revenue_per_gpu_hour: revPer !== null ? round(revPer, 4) : null, rental_price_per_gpu_hour: price, rental_price_sku: sku,
    decision: revPer !== null ? (revPer >= price ? "serve_tokens" : "rent_gpus") : null, gpu_cost_per_hour: cost,
    cost_per_million_tokens: cost !== null ? p2Costs(cost, tpsBasis) : null, throughput_basis: measured ? "measured" : "planning_estimate" };
}

function isoWeek(t: number): string {
  const d = new Date(Math.floor(t / DAY) * DAY * 1000);
  const dow = (d.getUTCDay() + 6) % 7;
  d.setUTCDate(d.getUTCDate() - dow + 3);                       // the Thursday of this week decides the year
  const year = d.getUTCFullYear();
  const jan4 = new Date(Date.UTC(year, 0, 4));
  const week = 1 + Math.round(((d.getTime() - jan4.getTime()) / 86400000 - 3 + ((jan4.getUTCDay() + 6) % 7)) / 7);
  return `${year}-W${String(week).padStart(2, "0")}`;
}

function tokenEconomics(days: number, tps: number, price: number): Row {
  const [start, end] = windowOf(days);
  const serving = fleetResources(start, end).filter((r) => r.kind === "deployment" || r.kind === "serverless");
  const pools = new Map<string, Row>(), models = new Map<string, Row>();
  for (const r of serving) {
    const m = measure(r, start, end);
    const recs: Row[] = r.extra.tokens ?? [];
    const revenue = r.kind === "serverless" ? recs.reduce((n, x) => n + rate(x.organisation_id, x.sku_prefix, x), 0) : r.cost;
    const model = r.extra.base_model || r.extra.model || r.name;
    for (const [key, accm] of [[[r.region, r.gpu_type, r.product], pools], [[model, r.gpu_type, r.product], models]] as [string[], Map<string, Row>][]) {
      const k = JSON.stringify(key);
      const a = accm.get(k) ?? { gh: 0, busy: 0, recs: [] as Row[], rev: 0, n: 0 };
      accm.set(k, a);
      a.gh += m.gpu_hours; a.busy += m.busy; a.recs.push(...recs); a.rev += revenue; a.n += 1;
    }
  }
  const basis = (p: string) => (p === "serverless" ? "per_token" : "per_gpu_hour");
  const rows = (accm: Map<string, Row>, first: string) => Array.from(accm).map(([k, a]) => [JSON.parse(k) as string[], a] as [string[], Row])
    .sort((x, y) => tupleCmp(x[0], y[0]))
    .map(([k, a]) => ({ [first]: k[0], gpu_type: k[1], product: k[2], resources: a.n, ...economicsRow(k[1], a.gh, a.busy, a.recs, a.rev, basis(k[2])) }));
  return { days, week: isoWeek(start), window: { start: isoT(start), end: isoT(end) }, currency: CURRENCY, pools: rows(pools, "region"),
    models: rows(models, "model"), scenarios: { tokens_per_second: tps, price_per_million_tokens: price, cases: scenarios(tps, price) },
    assumptions: { p2_utilisation: P2_UTILISATION, gpu_cost_per_hour: { ...GPU_COST_PER_HOUR }, target_utilisation_pct: TARGET_UTILISATION_PCT } };
}

// ------------------------------------------------------------------ physical fleet (products/fleet/physical.py)

const SERVER_ENVELOPES: Record<string, { max_w: number; u_height: number; nongpu_idle_w: number; model: string }> = {
  H100: { max_w: 10200, u_height: 8, nongpu_idle_w: 1600, model: "HGX H100 8-GPU (8U)" },
  H200: { max_w: 10200, u_height: 8, nongpu_idle_w: 1600, model: "HGX H200 8-GPU (8U)" },
  B200: { max_w: 14300, u_height: 10, nongpu_idle_w: 2200, model: "HGX B200 8-GPU (10U)" },
  L40S: { max_w: 3800, u_height: 4, nongpu_idle_w: 450, model: "8x L40S PCIe server (4U, estimate)" },
};

type PNode = { name: string; kind: string; region: string; gpu_type: string; gpu_count: number; host: Row | null; slots: [string, number][][] };
type Fleet = { nodes: PNode[]; resources: Map<string, Res>; points: Map<string, Point>; at: number };
const free = (n: PNode, i: number) => 1.0 - n.slots[i].reduce((s, [, x]) => s + x, 0);

function poolNodes(): PNode[] {
  const out: PNode[] = [];
  for (const r of catalogue().regions as Row[])
    for (const [gpu, n] of Object.entries(r.pools as Record<string, number>).sort((a, b) => cmp(a[0], b[0])))
      for (let i = 0; i < Math.ceil(n / 8); i++) {
        const c = Math.min(8, n - 8 * i);
        out.push({ name: `${siteSlug(r.id)}-${gpu.toLowerCase()}-n${String(i + 1).padStart(2, "0")}`, kind: "pool", region: r.id, gpu_type: gpu, gpu_count: c,
          host: null, slots: Array.from({ length: c }, () => []) });
      }
  return out;
}
const bmNodes = (): PNode[] => where("bm_hosts", (x) => x.in_inventory).sort((a, b) => cmp(a.name, b.name)).map((x) => ({ name: x.name, kind: "bare_metal",
  region: regionOfSite(x.site), gpu_type: x.gpu_type, gpu_count: x.gpu_count, host: x, slots: Array.from({ length: x.gpu_count }, () => []) }));

function buildFleet(at: number | null = null): Fleet {
  at = at ?? now();
  const start = at - HOUR, end = at;
  const live: Res[] = [];
  for (const o of allOrgs()) live.push(...orgResources(o.id, start, end).filter((r) => r.gpus_now > 0 && r.in_totals));
  live.push(...serverlessPools(start, end));
  const nodes = [...bmNodes(), ...poolNodes()];
  const byHost = new Map(nodes.filter((n) => n.host).map((n) => [n.host!.id, n]));
  const keyed = new Map(live.map((r) => [`${r.kind}|${r.id}`, r]));
  const firstStart = (r: Res) => Math.min(...r.intervals.map(([a]) => a), at!);
  const order = Array.from(keyed).sort((x, y) => firstStart(x[1]) - firstStart(y[1]) || cmp(x[0], y[0]));
  for (const [key, r] of order) {
    if (r.kind === "bare_metal") {
      for (const hid of r.extra.host_ids ?? []) { const n = byHost.get(hid); if (n) for (let i = 0; i < n.gpu_count; i++) n.slots[i].push([key, 1.0]); }
      continue;
    }
    let need = r.gpus_now;
    let pool = nodes.filter((n) => n.kind === "pool" && n.gpu_type === r.gpu_type && n.region === r.region);
    if (!pool.length) pool = nodes.filter((n) => n.kind === "pool" && n.gpu_type === r.gpu_type);
    const placed: [PNode, number, number][] = [];
    const whole = need >= 1;
    for (const n of pool) {
      for (let i = 0; i < n.gpu_count; i++) {
        if (need <= 1e-9) break;
        const fr = free(n, i);
        const take = !whole ? Math.min(fr, need) : fr >= 1 - 1e-9 ? 1.0 : 0.0;
        if (take > 1e-9) { placed.push([n, i, take]); need -= take; }
      }
      if (need <= 1e-9) break;
    }
    if (need > 1e-9) continue;
    for (const [n, i, take] of placed) n.slots[i].push([key, take]);
    const hosts = new Map<string, number[]>();
    for (const [n, i] of placed) hosts.set(n.name, [...(hosts.get(n.name) ?? []), i]);
    r.hosts = Array.from(hosts);
  }
  const hour = Math.floor(at / HOUR) * HOUR;
  const points = new Map<string, Point>();
  for (const [key, r] of keyed) {
    const s = series(target(r), hour, hour + HOUR);
    points.set(key, s.get(hour) ?? { util: 0, sm: 0, tensor: 0, mem: 0, power_w: spec(r.gpu_type).idle_w, temp_c: 30, xid: 0 });
  }
  return { nodes, resources: keyed, points, at };
}

function nodePower(fleet: Fleet, node: PNode): Row {
  const s = spec(node.gpu_type);
  const env = SERVER_ENVELOPES[node.gpu_type] ?? SERVER_ENVELOPES.H100;
  const off = node.host !== null && (node.host.power_state ?? "On") === "Off" && !node.slots.some((x) => x.length);
  const gpuW: number[] = [], temps: number[] = [], sms: number[] = [];
  for (let i = 0; i < node.gpu_count; i++) {
    let w = 0, t = 0, sm = 0, used = 0;
    for (const [key, share] of node.slots[i]) {
      const p = fleet.points.get(key);
      if (!p) continue;
      w += share * p.power_w; t = Math.max(t, p.temp_c); sm += share * p.sm; used += share;
    }
    if (off) { w = 0; t = 0; }
    else { w += (1 - used) * s.idle_w; if (used < 1) t = Math.max(t, 30 + (45 * s.idle_w) / s.tdp_w); }
    gpuW.push(w); temps.push(t); sms.push(sm);
  }
  const avgSm = sms.length ? sms.reduce((a, b) => a + b, 0) / sms.length : 0;
  const nongpuMax = env.max_w - node.gpu_count * s.tdp_w;
  const server = off ? 60.0 : env.nongpu_idle_w + Math.max(0, nongpuMax - env.nongpu_idle_w) * avgSm + gpuW.reduce((a, b) => a + b, 0);
  return { power_w: f(server, 1), gpu_temp_max_c: temps.length ? f(Math.max(...temps), 1) : null, sm_active_pct: f(avgSm * 100, 1),
    gpu_power_w: gpuW.map((x) => f(x, 1)) };
}

// ------------------------------------------------------------------ DCIM (adapters/dcim.py mock, products/fleet/facility.py)

const SWITCHES: [string, number, number][] = [["mgmt", 47, 150], ["leaf", 48, 750]];
const SERVER_TOP_U = 46;
const RACK_TYPES: Record<string, { u_height: number; voltage: number; amperage: number; max_utilization: number; cooling_kw: number }> = {
  air: { u_height: 42, voltage: 415, amperage: 63, max_utilization: 80, cooling_kw: 30.0 },
  rdhx: { u_height: 48, voltage: 415, amperage: 100, max_utilization: 80, cooling_kw: 50.0 },
  liquid: { u_height: 48, voltage: 415, amperage: 250, max_utilization: 80, cooling_kw: 130.0 },
};
const ASHRAE_RECOMMENDED: [number, number] = [18.0, 27.0];
const ASHRAE_ALLOWABLE_A1: [number, number] = [15.0, 32.0];
const RACK_POWER_WARN = 0.8, RACK_POWER_CRIT = 0.95, PHASE_IMBALANCE_PCT = 15.0, GPU_TEMP_WARN_C = 85.0, GPU_TEMP_CRIT_C = 90.0;
const COOLING_OVERHEAD: Record<string, number> = { liquid: 0.12, rdhx: 0.3, air: 0.4 };
const DISTRIBUTION_LOSS = 0.06, SITE_FIXED_W = 20000, SWITCH_LOAD = 0.7;
const DCIM_ADAPTER = "mock";

const availableW = (v: number, a: number, mu: number, phase: string) => { const kva = Math.abs(v) * a * (mu / 100); return Math.round(phase === "three-phase" ? kva * 1.732 : kva); };
const phaseCurrents = (w: number, shares: number[], v = 415) => shares.map((s) => f((w * s) / (v / Math.sqrt(3)), 1));
const imbalancePct = (vals: number[]) => { const mean = vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : 0;
  return mean ? f((Math.max(...vals.map((x) => Math.abs(x - mean))) / mean) * 100, 1) : 0.0; };
const rackTypeFor = (gpu: string) => (gpu === "B200" ? "liquid" : "rdhx");

const readings = () => ad("fleet_readings", () => ({ overrides: {} as Record<string, Row> }));
function rackEnv(rack: Row, itW: number): Row {
  const o = readings().overrides[rack.id] ?? {};
  const inlet = o.inlet_c ?? f(20.5 + 3.5 * h(rack.id, "inlet"), 1);
  const frac = rack.cooling_kw ? itW / (rack.cooling_kw * 1000) : 0;
  const rise = rack.cooling === "liquid" ? 4 + 4 * frac : rack.cooling === "rdhx" ? 8 + 8 * frac : 10 + 10 * frac;
  const skew = o.phase_skew ?? 0.0;
  const phases: Record<string, number[]> = {};
  for (const leg of ["A", "B"]) {
    const raw = [1, 2, 3].map((p) => 1 + 0.05 * (h(rack.id, leg, p) - 0.5));
    raw[0] += skew * 3;
    const tot = raw.reduce((a, b) => a + b, 0);
    phases[leg] = raw.map((x) => x / tot);
  }
  return { inlet_c: inlet, outlet_c: f(inlet + rise, 1), phase_shares: phases };
}

type DNode = { name: string; serial: string; region: string; site: string; rack: string; gpu_type: string; gpu_count: number; role: string };

function snapshot(nodes: DNode[]) {
  const snap = { sites: [] as Row[], racks: [] as Row[], devices: [] as Row[], feeds: [] as Row[] };
  for (const r of catalogue().regions as Row[]) { const slug = siteSlug(r.id); snap.sites.push({ id: `site-${slug}`, name: `${r.name} DC1`, slug, region: r.id, status: "active" }); }
  const bySite = new Map(snap.sites.map((s) => [s.slug, s])), regionSite = new Map(snap.sites.map((s) => [s.region, s]));
  const racks = new Map<string, Row>();
  const feedsFor = (site: Row, name: string, rackId: string, rt: Row) => { for (const leg of ["A", "B"])
    snap.feeds.push({ id: `feed-${name}-${leg}`, name: `${name}-${leg}`, rack_id: rackId, panel: `${site.slug}-pp-${leg}`, leg, voltage: rt.voltage,
      amperage: rt.amperage, phase: "three-phase", max_utilization: rt.max_utilization }); };
  const newRack = (site: Row, name: string, kind: string, row: string): Row => {
    const rt = RACK_TYPES[kind];
    const rack = { id: `rack-${name}`, name, site_id: site.id, room: kind === "liquid" ? "Hall 2" : "Hall 1", row, u_height: rt.u_height, status: "active",
      cooling: kind, cooling_kw: rt.cooling_kw };
    snap.racks.push(rack);
    feedsFor(site, name, rack.id, rt);
    const sw = SWITCHES.reduce((n, [, , w]) => n + w, 0);
    const st: Row = { rack, rt, u: 0, w: sw, heat: sw, site, kind, servers: 0 };
    racks.set(name, st);
    for (const [role, u, w] of SWITCHES) snap.devices.push({ id: `dev-${role}-${name}`, name: `${role}-${name}`, rack_id: rack.id, position: u, face: "front",
      u_height: 1, role: "switch", serial: "", gpu_type: "", gpu_count: 0, max_draw_w: w });
    return st;
  };
  const fits = (rt: Row, u: number, su: number, w: number, sw: number, heat: number) =>
    u + su <= SERVER_TOP_U && w + sw <= availableW(rt.voltage, rt.amperage, rt.max_utilization, "three-phase") && heat + sw <= rt.cooling_kw * 1000;
  const counters = new Map<string, number>();
  const sorted = [...nodes].sort((a, b) => tupleCmp([a.role !== "gpu-server" ? 1 : 0, a.region, a.gpu_type, a.rack, a.name],
    [b.role !== "gpu-server" ? 1 : 0, b.region, b.gpu_type, b.rack, b.name]));
  for (const n of sorted) {
    const site = bySite.get(n.site) ?? regionSite.get(n.region) ?? snap.sites[0];
    const env = SERVER_ENVELOPES[n.gpu_type] ?? SERVER_ENVELOPES.H100;
    const kind = rackTypeFor(n.gpu_type);
    let st = n.rack ? racks.get(n.rack) : undefined;
    if (n.rack && !st) st = newRack(site, n.rack, kind, "A");
    if (!st || !fits(st.rt, st.u, env.u_height, st.w, env.max_w, st.heat)) {
      if (!(n.rack && st)) {
        const key = JSON.stringify([site.slug, n.gpu_type, n.role]);
        st = Array.from(racks.values()).find((s) => s.key === key && fits(s.rt, s.u, env.u_height, s.w, env.max_w, s.heat));
        if (!st) {
          counters.set(key, (counters.get(key) ?? 0) + 1);
          const prefix = n.role === "gpu-server" ? "gs" : "pn";
          st = newRack(site, `${site.slug}-${prefix}-${n.gpu_type.toLowerCase()}-${String(counters.get(key)).padStart(2, "0")}`, kind, "B");
          st.key = key;
        }
      }
    }
    st!.u += env.u_height; st!.w += env.max_w; st!.heat += env.max_w; st!.servers += 1;
    snap.devices.push({ id: `dev-${n.name}`, name: n.name, rack_id: st!.rack.id, position: st!.u - env.u_height + 1, face: "front", u_height: env.u_height,
      role: n.role, serial: n.serial, gpu_type: n.gpu_type, gpu_count: n.gpu_count, max_draw_w: env.max_w });
  }
  for (const site of snap.sites) for (const kind of ["rdhx", "liquid"]) {
    const rt = RACK_TYPES[kind];
    const name = `${site.slug}-spare-${kind}-01`;
    const rack = { id: `rack-${name}`, name, site_id: site.id, room: kind === "liquid" ? "Hall 2" : "Hall 1", row: "C", u_height: rt.u_height, status: "reserved",
      cooling: kind, cooling_kw: rt.cooling_kw };
    snap.racks.push(rack);
    feedsFor(site, name, rack.id, rt);
  }
  return snap;
}

const nodesForDcim = (): DNode[] => [
  ...where("bm_hosts", (x) => x.in_inventory).sort((a, b) => cmp(a.name, b.name)).map((x) => ({ name: x.name, serial: x.serial, region: regionOfSite(x.site),
    site: x.site, rack: x.rack, gpu_type: x.gpu_type, gpu_count: x.gpu_count, role: "gpu-server" })),
  ...poolNodes().map((n) => ({ name: n.name, serial: `PN-${n.name.toUpperCase()}`, region: n.region, site: "", rack: "", gpu_type: n.gpu_type,
    gpu_count: n.gpu_count, role: "pool-node" })),
];

const TABLES: [string, string][] = [["site", "dcim_sites"], ["rack", "dcim_racks"], ["device", "dcim_devices"], ["power_feed", "dcim_power_feeds"]];

function sync(): Row {
  const snap = snapshot(nodesForDcim());
  const hosts = where("bm_hosts", (x) => x.in_inventory);
  const bySerial = new Map(hosts.filter((x) => x.serial).map((x) => [x.serial, x])), byName = new Map(hosts.map((x) => [x.name, x]));
  const fresh: Record<string, Row[]> = { site: snap.sites, rack: snap.racks, device: snap.devices, power_feed: snap.feeds };
  const summary: Row = {}, changes: Row[] = [];
  for (const [kind, table] of TABLES) {
    const old = new Map(S.t[table].map((r) => [r.id, r]));
    const next = new Map<string, Row>();
    for (const item of fresh[kind]) {
      const row = { ...item };
      if (kind === "device") {
        const hx = bySerial.get(item.serial) ?? (item.role === "gpu-server" ? byName.get(item.name) : undefined);
        row.host_id = hx ? hx.id : null;
      }
      next.set(row.id, row);
    }
    const s = { added: 0, removed: 0, changed: 0, total: next.size };
    for (const [i, row] of next) {
      const o = old.get(i);
      if (!o) { s.added++; changes.push({ kind, id: i, name: row.name ?? null, change: "added" }); continue; }
      const diff: Row = {};
      for (const [k, v] of Object.entries(row)) if (o[k] !== v) diff[k] = { from: o[k] ?? null, to: v };
      if (Object.keys(diff).length) { s.changed++; changes.push({ kind, id: i, name: row.name ?? null, change: "changed", fields: diff }); }
    }
    for (const [i, o] of old) if (!next.has(i)) { s.removed++; changes.push({ kind, id: i, name: o.name ?? null, change: "removed" }); }
    summary[kind] = s;
    S.t[table].length = 0;
    S.t[table].push(...next.values());
  }
  const placed = new Set(S.t.dcim_devices.map((d) => d.host_id).filter(Boolean));
  const unplaced = hosts.filter((x) => !placed.has(x.id)).map((x) => ({ host_id: x.id, name: x.name, serial: x.serial }));
  return insert("dcim_sync_runs", { id: uuid(), adapter: DCIM_ADAPTER, at: stamp(), summary, changes: changes.slice(0, 500), unplaced_hosts: unplaced });
}
const syncOut = (run: Row) => ({ id: run.id, adapter: run.adapter, at: iso(run.at), summary: run.summary, changes: run.changes, unplaced_hosts: run.unplaced_hosts });

export function ensure() {
  if (!S.t.dcim_sites.length) { sync(); return; }
  const placed = new Set(S.t.dcim_devices.map((d) => d.host_id).filter(Boolean));
  if (where("bm_hosts", (x) => x.in_inventory).some((x) => !placed.has(x.id))) sync();
}

class Live {
  sites: Row[]; racks: Row[]; devices = new Map<string, Row[]>(); feeds = new Map<string, Row[]>(); fleet: Fleet; nodes: Map<string, PNode>;
  hosts: Map<string, Row>; orgs: Record<string, string>; private dev = new Map<string, Row>(); private rk = new Map<string, Row>();
  constructor() {
    ensure();
    this.sites = [...S.t.dcim_sites].sort((a, b) => cmp(a.name, b.name));
    this.racks = [...S.t.dcim_racks].sort((a, b) => cmp(a.name, b.name));
    for (const d of [...S.t.dcim_devices].sort((a, b) => (a.position ?? -1) - (b.position ?? -1))) this.devices.set(d.rack_id, [...(this.devices.get(d.rack_id) ?? []), d]);
    for (const fd of [...S.t.dcim_power_feeds].sort((a, b) => cmp(a.leg, b.leg))) this.feeds.set(fd.rack_id, [...(this.feeds.get(fd.rack_id) ?? []), fd]);
    this.fleet = buildFleet();
    this.nodes = new Map(this.fleet.nodes.map((n) => [n.name, n]));
    this.hosts = new Map(S.t.bm_hosts.map((x) => [x.id, x]));
    this.orgs = Object.fromEntries(S.t.organisations.map((o) => [o.id, o.name]));
  }
  devs(rackId: string) { return this.devices.get(rackId) ?? []; }
  site(id: string) { return this.sites.find((s) => s.id === id); }
  nodeFor(d: Row) {
    if (d.host_id && this.hosts.has(d.host_id)) return this.nodes.get(this.hosts.get(d.host_id)!.name);
    return this.nodes.get(d.name);
  }
  device(d: Row): Row {
    const hit = this.dev.get(d.id);
    if (hit) return hit;
    const out: Row = { power_w: f(d.max_draw_w * (d.role === "switch" ? SWITCH_LOAD : 0.5), 1), gpu_temp_max_c: null, sm_active_pct: null, tenants: [], xid_errors: 0 };
    const node = ["gpu-server", "pool-node"].includes(d.role) ? this.nodeFor(d) : undefined;
    if (node) {
      Object.assign(out, nodePower(this.fleet, node));
      const keys = new Set(node.slots.flatMap((s) => s.map(([k]) => k)));
      const res = Array.from(keys).map((k) => this.fleet.resources.get(k)).filter(Boolean) as Res[];
      const orgs = Array.from(new Set(res.map((r) => r.organisation_id).filter(Boolean) as string[])).sort();
      out.tenants = orgs.map((o) => ({ organisation_id: o, organisation: this.orgs[o] ?? o }));
      if (res.some((r) => r.kind === "serverless")) out.tenants.push({ organisation_id: null, organisation: "Platform: shared serverless pools" });
      out.xid_errors = Array.from(keys).reduce((n, k) => n + (this.fleet.points.get(k)?.xid ?? 0), 0);
      out.gpus_allocated = f(node.slots.flat().reduce((n, [, s]) => n + s, 0), 3);
    }
    if (d.host_id) out.xid_errors = Math.max(out.xid_errors, xidEvents([d.host_id], now() - 7 * DAY));
    this.dev.set(d.id, out);
    return out;
  }
  rack(r: Row): Row {
    const hit = this.rk.get(r.id);
    if (hit) return hit;
    const devs = this.devs(r.id);
    const itW = devs.reduce((n, d) => n + this.device(d).power_w, 0);
    const feeds = this.feeds.get(r.id) ?? [];
    const capW = feeds.length ? Math.min(...feeds.map((x) => availableW(x.voltage, x.amperage, x.max_utilization, x.phase))) : 0;
    const env = rackEnv(r, itW);
    const liveFeeds = feeds.map((x) => {
      const share = itW / Math.max(1, feeds.length);
      const avail = availableW(x.voltage, x.amperage, x.max_utilization, x.phase);
      const shares = env.phase_shares[x.leg] ?? [1 / 3, 1 / 3, 1 / 3];
      const currents = x.phase === "three-phase" ? phaseCurrents(share, shares, x.voltage) : [f(share / Math.max(x.voltage, 1), 1)];
      return { id: x.id, name: x.name, leg: x.leg, panel: x.panel, voltage: x.voltage, amperage: x.amperage, phase: x.phase, max_utilization: x.max_utilization,
        available_kw: f(avail / 1000, 2), load_kw: f(share / 1000, 2), utilisation_pct: avail ? f((100 * share) / avail, 1) : null,
        phase_currents_a: currents, phase_imbalance_pct: currents.length === 3 ? imbalancePct(currents) : 0.0 };
    });
    const used = devs.filter((d) => d.position !== null).reduce((n, d) => n + d.u_height, 0);
    const tmax = Math.max(0, ...devs.map((d) => this.device(d).gpu_temp_max_c || 0));
    const out = { power_capacity_kw: f(capW / 1000, 2), power_draw_kw: f(itW / 1000, 2), power_utilisation_pct: capW ? f((100 * itW) / capW, 1) : null,
      committed_kw: f(devs.reduce((n, d) => n + d.max_draw_w, 0) / 1000, 2), cooling_kw: r.cooling_kw, inlet_c: env.inlet_c, outlet_c: env.outlet_c,
      u_used: used, u_free: r.u_height - used, feeds: liveFeeds, gpus: devs.reduce((n, d) => n + d.gpu_count, 0), gpu_temp_max_c: tmax || null };
    this.rk.set(r.id, out);
    return out;
  }
  sitePue(siteId: string): [number, number, number | null] {
    let it = 0, fac = 0;
    for (const r of this.racks) {
      if (r.site_id !== siteId) continue;
      const w = this.rack(r).power_draw_kw * 1000;
      it += w; fac += w * (1 + (COOLING_OVERHEAD[r.cooling] ?? 0.4) + DISTRIBUTION_LOSS);
    }
    if (it) fac += SITE_FIXED_W;
    return [it, fac, it ? round(fac / it, 3) : null];
  }
}

function siteMeta(site: Row): Row {
  const reg = catRegion(site.region);
  return { region: site.region, region_name: reg ? reg.name : null, country: reg ? reg.country : null, sovereign: reg ? !!reg.sovereign_eligible : false,
    region_status: reg ? reg.status : null };
}

function sitesView(): Row {
  const live = new Live();
  const alerts = alertsFor(live);
  const items = live.sites.map((s) => {
    const racks = live.racks.filter((r) => r.site_id === s.id);
    const [it, fac, pue] = live.sitePue(s.id);
    const rooms = Array.from(new Set(racks.map((r) => r.room))).sort();
    const devices = racks.flatMap((r) => live.devs(r.id));
    return { id: s.id, name: s.name, slug: s.slug, status: s.status, ...siteMeta(s),
      rooms: rooms.map((room) => ({ name: room, racks: racks.filter((r) => r.room === room).length })), racks: racks.length,
      servers: devices.filter((d) => ["gpu-server", "pool-node"].includes(d.role)).length, gpus: devices.reduce((n, d) => n + d.gpu_count, 0),
      power_capacity_kw: f(racks.reduce((n, r) => n + live.rack(r).power_capacity_kw, 0), 1), it_power_kw: f(it / 1000, 2), facility_power_kw: f(fac / 1000, 2),
      pue, alerts: Object.fromEntries(["critical", "warning"].map((sev) => [sev, alerts.filter((a) => a.site_id === s.id && a.severity === sev).length])) };
  });
  const last = [...S.t.dcim_sync_runs].sort((a, b) => b.at - a.at)[0];
  return { items, adapter: DCIM_ADAPTER, last_sync: last ? { ...syncOut(last), changes: null } : null };
}

function rackSummary(live: Live, r: Row): Row {
  const { feeds: _f, ...x } = live.rack(r); void _f;
  const site = live.site(r.site_id);
  return { id: r.id, name: r.name, site_id: r.site_id, site: site ? site.name : null, room: r.room, row: r.row, u_height: r.u_height, status: r.status,
    cooling: r.cooling, ...x, servers: live.devs(r.id).filter((d) => ["gpu-server", "pool-node"].includes(d.role)).length };
}

function deviceOut(live: Live, d: Row): Row {
  const x = live.device(d);
  const hx = d.host_id ? live.hosts.get(d.host_id) : undefined;
  let health = "ok";
  const reasons: string[] = [];
  if (hx && hx.state === "failed") { health = "critical"; reasons.push("host in failed state"); }
  if (x.xid_errors) { health = "critical"; reasons.push(`${x.xid_errors} Xid error(s)`); }
  const t = x.gpu_temp_max_c;
  if (t !== null && t !== undefined && t > GPU_TEMP_WARN_C) { health = t >= GPU_TEMP_CRIT_C || health === "critical" ? "critical" : "warning"; reasons.push(`GPU at ${t} C`); }
  const tenant = hx && hx.organisation_id ? { organisation_id: hx.organisation_id, organisation: live.orgs[hx.organisation_id] ?? null } : null;
  return { id: d.id, name: d.name, role: d.role, position: d.position, top_u: d.position !== null ? d.position + d.u_height - 1 : null, u_height: d.u_height,
    face: d.face, serial: d.serial, gpu_type: d.gpu_type || null, gpu_count: d.gpu_count, max_draw_w: d.max_draw_w, host_id: d.host_id,
    lifecycle_state: hx ? hx.state : null, power_state: hx ? hx.power_state : null, allocation_id: hx ? hx.allocation_id : null, tenant,
    tenants: tenant ? [tenant] : x.tenants, gpus_allocated: x.gpus_allocated ?? null, power_w: x.power_w, gpu_temp_max_c: x.gpu_temp_max_c ?? null,
    sm_active_pct: x.sm_active_pct ?? null, xid_errors: x.xid_errors, health, health_reasons: reasons };
}

function rackDetail(rackId: string): Row | null {
  const live = new Live();
  const r = live.racks.find((x) => x.id === rackId);
  if (!r) return null;
  const devices = [...live.devs(r.id)].sort((a, b) => -(a.position ?? 0) + (b.position ?? 0)).map((d) => deviceOut(live, d));
  const occupied = new Map<number, string>();
  for (const d of devices) if (d.position !== null) for (let u = d.position; u <= d.top_u; u++) occupied.set(u, d.id);
  const units = Array.from({ length: r.u_height }, (_, i) => r.u_height - i).map((u) => ({ u, device_id: occupied.get(u) ?? null }));
  return { rack: rackSummary(live, r), feeds: live.rack(r).feeds, devices, units, alerts: alertsFor(live).filter((a) => a.rack_id === r.id) };
}

function freeRuns(r: Row, devs: Row[]): number[] {
  const occ = new Set<number>();
  for (const d of devs) if (d.position !== null) for (let u = d.position; u < d.position + d.u_height; u++) occ.add(u);
  const top = r.u_height - (devs.some((d) => d.role === "switch") ? 0 : 2);
  const runs: number[] = [];
  let run = 0;
  for (let u = 1; u <= top; u++) { if (occ.has(u)) { if (run) runs.push(run); run = 0; } else run++; }
  if (run) runs.push(run);
  return runs;
}

function capacityView(gpuType: string): Row {
  const env = SERVER_ENVELOPES[gpuType];
  const live = new Live();
  const sitesOut = live.sites.map((s) => {
    const rows = live.racks.filter((r) => r.site_id === s.id && ["active", "reserved", "planned"].includes(r.status)).map((r) => {
      const devs = live.devs(r.id);
      const feeds = live.feeds.get(r.id) ?? [];
      const capW = feeds.length ? Math.min(...feeds.map((x) => availableW(x.voltage, x.amperage, x.max_utilization, x.phase))) : 0;
      const committed = devs.reduce((n, d) => n + d.max_draw_w, 0);
      const powerFree = capW - committed, coolingFree = r.cooling_kw * 1000 - committed;
      const runs = freeRuns(r, devs);
      const by: Record<string, number> = { power: Math.max(0, Math.floor(powerFree / env.max_w)), cooling: Math.max(0, Math.floor(coolingFree / env.max_w)),
        space: runs.reduce((n, x) => n + Math.floor(x / env.u_height), 0) };
      const fit = Math.min(by.power, by.cooling, by.space);
      const binding = ["power", "cooling", "space"].reduce((best, k) => (by[k] < by[best] ? k : best), "power");
      return { rack_id: r.id, rack: r.name, room: r.room, row: r.row, cooling: r.cooling, status: r.status, power_capacity_kw: f(capW / 1000, 2),
        committed_kw: f(committed / 1000, 2), power_free_kw: f(powerFree / 1000, 2), cooling_free_kw: f(coolingFree / 1000, 2), u_free_runs: runs,
        fits_by_power: by.power, fits_by_cooling: by.cooling, fits_by_space: by.space, fits: fit, binding_constraint: binding };
    });
    const reg = catRegion(s.region);
    const held = reg ? holdings(s.region, gpuType) : {};
    const hv = Object.values(held);
    const reserved = hv.reduce((n, x) => n + x.reserved, 0), inUse = hv.reduce((n, x) => n + x.in_use, 0);
    const heldGpus = hv.reduce((n, x) => n + Math.max(x.reserved, x.in_use), 0);
    const pool = reg ? (reg.pools[gpuType] ?? 0) : 0;
    const bm = Array.from(live.hosts.values()).filter((x) => x.gpu_type === gpuType && regionOfSite(x.site) === s.region && x.in_inventory);
    const fitsTotal = rows.reduce((n, r) => n + r.fits, 0);
    const binding: Record<string, number> = {};
    for (const r of rows) binding[r.binding_constraint] = (binding[r.binding_constraint] ?? 0) + 1;
    return { site_id: s.id, site: s.name, region: s.region, servers_fit: fitsTotal, gpus_fit: fitsTotal * 8, binding_constraints: binding,
      committed: { pool_gpus: pool, reserved_gpus: reserved, in_use_gpus: inUse, held_gpus: heldGpus, headroom_gpus: pool - heldGpus,
        servers_needed_for_reservations: Math.ceil(Math.max(0, reserved - pool) / 8) },
      bare_metal: { hosts: bm.length, allocated: bm.filter((x) => x.state === "allocated").length, tenant_ready: bm.filter((x) => x.state === "tenant_ready").length,
        failed: bm.filter((x) => x.state === "failed").length },
      racks: rows };
  });
  return { gpu_type: gpuType, server: { model: env.model, max_power_kw: env.max_w / 1000, u_height: env.u_height, gpus: 8 }, sites: sitesOut,
    servers_fit: sitesOut.reduce((n, s) => n + s.servers_fit, 0) };
}

function alertsFor(live: Live): Row[] {
  const out: Row[] = [];
  const add = (code: string, severity: string, message: string, r: Row, value: any = null, threshold: any = null, device: Row | null = null) => {
    const site = live.site(r.site_id);
    out.push({ id: `${code}:${device ? device.id : r.id}`, code, severity, message, site_id: r.site_id, site: site ? site.name : null, rack_id: r.id, rack: r.name,
      device_id: device ? device.id : null, device: device ? device.name : null, host_id: device ? device.host_id ?? null : null, value, threshold });
  };
  const [lo, hi] = ASHRAE_RECOMMENDED, [alo, ahi] = ASHRAE_ALLOWABLE_A1;
  for (const r of live.racks) {
    const x = live.rack(r);
    const u = (x.power_utilisation_pct || 0) / 100;
    if (u > RACK_POWER_WARN) add("rack_power_high", u > RACK_POWER_CRIT ? "critical" : "warning",
      `${r.name} draws ${x.power_draw_kw} kW, ${Math.round(u * 100)}% of its ${x.power_capacity_kw} kW feed capacity`, r, f(u * 100, 1), RACK_POWER_WARN * 100);
    if (x.power_draw_kw && !(lo <= x.inlet_c && x.inlet_c <= hi)) add("inlet_temperature", !(alo <= x.inlet_c && x.inlet_c <= ahi) ? "critical" : "warning",
      `${r.name} inlet at ${x.inlet_c} C, outside the ASHRAE recommended ${lo} to ${hi} C`, r, x.inlet_c, [lo, hi]);
    for (const fd of x.feeds) if (fd.load_kw && fd.phase_imbalance_pct > PHASE_IMBALANCE_PCT) add("pdu_phase_imbalance", "warning",
      `Feed ${fd.name} phases are ${fd.phase_imbalance_pct}% out of balance (currents ${JSON.stringify(fd.phase_currents_a).replace(/,/g, ", ")} A)`, r,
      fd.phase_imbalance_pct, PHASE_IMBALANCE_PCT);
    for (const d of live.devs(r.id)) {
      if (!["gpu-server", "pool-node"].includes(d.role)) continue;
      const dv = deviceOut(live, d);
      const t = dv.gpu_temp_max_c;
      if (t !== null && t > GPU_TEMP_WARN_C) add("gpu_temperature", t >= GPU_TEMP_CRIT_C ? "critical" : "warning",
        `${d.name}: hottest GPU at ${t} C (threshold ${GPU_TEMP_WARN_C} C)`, r, t, GPU_TEMP_WARN_C, dv);
      if (dv.xid_errors) add("xid_errors", "critical", `${d.name}: ${dv.xid_errors} Xid error(s); see break-fix tickets`, r, dv.xid_errors, 0, dv);
      if (dv.lifecycle_state === "failed") add("host_failed", "critical", `${d.name} is in the failed lifecycle state`, r, null, null, dv);
    }
  }
  const order: Record<string, number> = { critical: 0, warning: 1 };
  return out.sort((a, b) => tupleCmp([order[a.severity], a.code, a.rack ?? "", a.device ?? ""], [order[b.severity], b.code, b.rack ?? "", b.device ?? ""]));
}

function alertsView(): Row {
  const items = alertsFor(new Live());
  return { items, counts: Object.fromEntries(["critical", "warning"].map((s) => [s, items.filter((a) => a.severity === s).length])),
    thresholds: { rack_power_pct: RACK_POWER_WARN * 100, rack_power_critical_pct: RACK_POWER_CRIT * 100, inlet_c: ASHRAE_RECOMMENDED,
      inlet_allowable_c: ASHRAE_ALLOWABLE_A1, phase_imbalance_pct: PHASE_IMBALANCE_PCT, gpu_temp_c: GPU_TEMP_WARN_C, gpu_temp_critical_c: GPU_TEMP_CRIT_C },
    at: isoT(now()) };
}

// Where a bare-metal host sits, for its operator view (GET /v1/internal/bare-metal/hosts/{id}).
export function hostLocation(hostId: string): Row | null {
  const find1 = () => {
    const d = find("dcim_devices", (x) => x.host_id === hostId);
    if (!d) return null;
    const r = byId("dcim_racks", d.rack_id);
    const s = r ? byId("dcim_sites", r.site_id) : undefined;
    return { site_id: s ? s.id : null, site: s ? s.name : null, room: r ? r.room : null, row: r ? r.row : null, rack_id: r ? r.id : null,
      rack: r ? r.name : null, position: d.position, u_height: d.u_height, face: d.face };
  };
  const loc = find1();
  if (loc) return loc;
  ensure();                                   // the mock layout places new inventory hosts on read
  return find1();
}

// ------------------------------------------------------------------ routes

const KINDS = ["bare_metal", "instance", "cluster", "deployment", "slurm", "job", "workspace"];
const daysQ = (r: Req) => r.q("days", int({ ge: 1, le: 90 }), 7);

function kindsFor(allowed: string[]): Set<string> {
  if (allowed.includes("observability")) return new Set(Object.keys(KIND_SERVICES));
  return new Set(Object.entries(KIND_SERVICES).filter(([, s]) => s.some((x) => allowed.includes(x))).map(([k]) => k));
}

const TelemetryIn = obj({ sm: opt(num({ ge: 0, le: 1 })), mem: opt(num({ ge: 0, le: 1 })), temp_add: opt(num({ ge: -20, le: 40 })),
  xid: opt(int({ ge: 0, le: 100 })) }, { forbid: true });
const RackIn = obj({ inlet_c: opt(num({ ge: 5, le: 50 })), phase_skew: opt(num({ ge: 0, le: 0.5 })) }, { forbid: true });
const pick = (b: Row) => Object.fromEntries(Object.entries(b ?? {}).filter(([, v]) => v !== null && v !== undefined));

// GET /v1/utilisation as the caller (the capacity forecast reads its release and rightsize flags).
export function utilisationOf(user: Row, projectId: string, days: number): Row {
  const [project, allowed] = P.requireAny(user, projectId, "read", READ_SERVICES);
  return customerUtilisation(user.organisation_id, project.id, kindsFor(allowed), days);
}

export function register(R: Router) {
  const U = "/v1/utilisation";
  R.get(U, (r) => {
    const user = P.currentUser(r); const pid = r.q("project_id"); const days = daysQ(r); r.check();
    const [project, allowed] = P.requireAny(user, pid, "read", READ_SERVICES);
    return customerUtilisation(user.organisation_id, project.id, kindsFor(allowed), days);
  });
  R.get(`${U}/tokens`, (r) => {
    const user = P.currentUser(r); const pid = r.q("project_id"); const days = daysQ(r); r.check();
    const [project, allowed] = P.requireAny(user, pid, "read", READ_SERVICES);
    return customerTokens(project, kindsFor(allowed), days);
  });
  R.get(`${U}/resources/{kind}/{resource_id}`, (r) => {
    const user = P.currentUser(r); const pid = r.q("project_id"); const days = daysQ(r); r.check();
    const [project, allowed] = P.requireAny(user, pid, "read", READ_SERVICES);
    const kinds = kindsFor(allowed);
    const kind = r.params.kind;
    if (!KINDS.includes(kind)) deny("invalid_request", `kind must be one of ${KINDS.join(", ")}`, 422);
    const out = kinds.has(kind) ? resourceDetail(project, kinds, kind, r.params.resource_id, days) : null;
    if (out === null) deny("not_found", "Resource not found", 404);
    return out;
  });

  const F = "/v1/internal/fleet";
  R.get(`${F}/utilisation`, (r) => {
    P.operator(r); const days = daysQ(r); const region = r.q("region", str(), null); const gpu = r.q("gpu_type", str(), null); r.check();
    return fleetUtilisation(days, region, gpu);
  });
  R.get(`${F}/tenants/{organisation_id}/utilisation`, (r) => {
    P.operator(r); const days = daysQ(r); r.check();
    if (!byId("organisations", r.params.organisation_id)) deny("not_found", "Organisation not found", 404);
    return customerUtilisation(r.params.organisation_id, null, new Set(Object.keys(KIND_SERVICES)), days);
  });
  R.get(`${F}/token-economics`, (r) => {
    P.operator(r); const days = daysQ(r); const tps = r.q("tps", num({ gt: 0 }), 2500.0); const price = r.q("price", num({ ge: 0 }), 0.6); r.check();
    return tokenEconomics(days, tps, price);
  });

  const D = "/v1/internal/dcim";
  R.get(`${D}/sites`, (r) => { P.operator(r); return sitesView(); });
  R.get(`${D}/racks`, (r) => {
    P.operator(r); const site = r.q("site_id", str(), null); r.check();
    const live = new Live();
    return { items: live.racks.filter((x) => site === null || x.site_id === site).map((x) => rackSummary(live, x)) };
  });
  R.get(`${D}/racks/{rack_id}`, (r) => {
    P.operator(r);
    const out = rackDetail(r.params.rack_id);
    if (out === null) deny("not_found", "Rack not found", 404);
    return out;
  });
  R.get(`${D}/capacity`, (r) => {
    P.operator(r); const gpu = r.q("gpu_type", str(), "H200"); r.check();
    if (!(gpu in SERVER_ENVELOPES)) deny("invalid_request", `gpu_type must be one of ${Object.keys(SERVER_ENVELOPES).join(", ")}`, 422);
    return capacityView(gpu);
  });
  R.get(`${D}/alerts`, (r) => {
    P.operator(r); const sev = r.q("severity", str({ pattern: "^(critical|warning)$" }), null); r.check();
    const out = alertsView();
    if (sev) out.items = out.items.filter((a: Row) => a.severity === sev);
    return out;
  });
  R.post(`${D}/sync`, (r) => {
    P.operator(r);
    const run = sync();
    insert("audit_log", { id: uuid(), organisation_id: "platform", actor: "operator", action: "dcim.sync", target: run.id, detail: { summary: run.summary }, at: stamp() });
    return syncOut(run);
  });
  R.get(`${D}/sync-runs`, (r) => {
    P.operator(r); const limit = r.q("limit", int({ ge: 1, le: 100 }), 20); r.check();
    return { items: [...S.t.dcim_sync_runs].sort((a, b) => b.at - a.at).slice(0, limit).map(syncOut) };
  });

  // development only (AUTH_MODE=mock and mock telemetry, as in the API)
  R.put("/v1/dev/fleet/telemetry/{resource_id}", (r) => {
    const body = r.body(TelemetryIn); r.check();
    const o = (telemetry().overrides[r.params.resource_id] ??= {});
    Object.assign(o, pick(body));
    return { resource_id: r.params.resource_id, ...o };
  });
  R.put("/v1/dev/fleet/racks/{rack_id}", (r) => {
    const body = r.body(RackIn); r.check();
    const o = (readings().overrides[r.params.rack_id] ??= {});
    Object.assign(o, pick(body));
    return { rack_id: r.params.rack_id, ...o };
  });
  void def;
}
