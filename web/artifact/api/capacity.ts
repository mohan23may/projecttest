// products/capacity (docs/FORECAST.md): the projects' pipeline of GPU demand and the capacity forecast, with the
// mock adapters. A copy of api/app/products/capacity (rule.py, forecast.py, routes.py): same numbers, same texts.
/* eslint-disable @typescript-eslint/no-explicit-any */
import * as A from "./adapters";
import { bool, deny, HttpError, int, iso, num as numQ, obj, opt, Req, Router, Row, str, uuid, VError, wall } from "./core";
import { utilisationOf } from "./fleet";
import * as P from "./perm";
import { catalogue, catRegion, cStatus, tenantQuota } from "./platform";
import { byId, insert, remove, where } from "./state";
import { stamp } from "./time";

// ------------------------------------------------------------------ the reservation rule (rule.py), shared with the assistant

export const HOURS_PER_MONTH = 730;
export const RULE = "Rule: reserve when the use you expect would cost more on demand than the reservation commits you to; otherwise stay on demand.";
const RESERVED_PRODUCTS = ["gpu_instance", "vm_instance"];
const ON_DEMAND_PRODUCTS = ["managed_kubernetes", "gpu_instance"];

export function skuOf(cat: Row | null, pricing: string, gpu: string, products: string[]): Row | null {
  if (!cat) return null;
  return (cat.skus as Row[]).find((s) => s.pricing === pricing && s.gpu_type === gpu && products.includes(s.product) && s.status === "active") ?? null;
}
export const reservedSku = (cat: Row | null, gpu: string) => skuOf(cat, "reserved", gpu, RESERVED_PRODUCTS);
export const onDemandSku = (cat: Row | null, gpu: string) => skuOf(cat, "on_demand", gpu, ON_DEMAND_PRODUCTS);

export function decide(gpus: number, months: number, expectedGpuHours: number, reservedRate: number, onDemandRate: number) {
  const held = gpus * HOURS_PER_MONTH * months;
  const committed = reservedRate * held;
  const onDemand = onDemandRate * Math.min(expectedGpuHours, held);
  return { held_hours: held, committed, on_demand: onDemand, reserve_cheaper: committed < onDemand - 1e-9,
    breakeven_hours: Math.floor((held * reservedRate) / onDemandRate + 0.5 + 1e-9), rate_share: reservedRate / onDemandRate };
}

// ------------------------------------------------------------------ constants (forecast.py)

const DAY = 86400;
const Z90 = 1.2816;
const GPUS_PER_NODE = 8;
const MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const STAGES = ["idea", "proposed", "approved", "committed"];
export const DEFAULT_LIKELIHOOD: Record<string, number> = { idea: 0.2, proposed: 0.5, approved: 0.8, committed: 1.0 };
const SCENARIO_STAGES: Record<string, string[]> = { committed: ["committed"], likely: ["proposed", "approved", "committed"], all: STAGES };
const FIRM = ["approved", "committed"];
const CITATIONS: Record<string, [string, string, string]> = {
  metering: ["Compute usage over the last 90 days (metering)", "/v1/usage", "/usage"],
  pipeline: ["Pipeline demand items", "/v1/capacity/demand", "/capacity?tab=pipeline"],
  capacity: ["Quotas and holdings", "/v1/platform/capacity", "/capacity?tab=quotas"],
  reservations: ["Reservations", "/v1/platform/reservations", "/capacity?tab=quotas"],
  regions: ["Regions and GPU pools", "/v1/platform/regions", "/capacity?tab=regions"],
  catalogue: ["Catalogue shapes and SKUs", "/v1/platform/catalogue", "/usage?tab=skus"],
  prices: ["Rate card (billing platform)", "/v1/prices", "/usage?tab=skus"],
  utilisation: ["GPU utilisation over the last 7 days", "/v1/utilisation", "/utilisation"],
};
const METHOD = {
  summary: "Demand per month and GPU type is today's run rate per project plus the pipeline, weighted by likelihood; " +
    "supply is reservations held plus on-demand headroom within the GPU quota, capped by the region pools.",
  baseline: "Each project's GPU-hours in the last 30 days (MeteringAdapter compute usage; node-hours of bare-metal " +
    "servers count 8 GPUs) divided by the hours they cover, up to 720. With 60 or more days of history a " +
    "trend is added: the change per month between 30-day buckets. With less the baseline is held flat. " +
    "Capacity that is ordered or still provisioning (not metered yet) counts at its full GPU count: it is " +
    "committed spend.",
  pipeline: "An item counts in a month when the month is between its start and its end (ongoing items never end; " +
    "repeating items count for their duration every N months). The scenario sets which stages count.",
  p50: "Baseline + sum over the items of likelihood x GPUs.",
  p90: "Baseline + approved and committed items in full + the expected GPUs of proposed and idea items + 1.2816 x " +
    "the square root of the sum of likelihood x (1 - likelihood) x GPUs squared over those items; never above " +
    "everything landing.",
  committed: "Baseline + committed items only, whatever the scenario.",
  supply: "Reserved GPUs active in the month (on the 15th, or now for this month) + on-demand headroom: the GPU " +
    "quota less every reservation of that GPU type, never more than the region pools less the reservations " +
    "in them. Other tenants' holdings are not shown.",
  gap: "Supply less P50 demand: positive is headroom, negative is a shortfall. At risk when P90 is above supply.",
  reservation_rule: RULE,
  hours_per_month: HOURS_PER_MONTH,
  z90: Z90,
};
const ASSUMPTIONS = [
  "A month has 730 hours; months start on the 1st, UTC.",
  "Each pipeline item lands in full or not at all, independently of the others (the P90 uses a normal approximation).",
  "Usage without a known region counts in the default region.",
  "Other tenants' holdings in a region pool are not visible: on-demand headroom can still be refused when the pool is full.",
];

// ------------------------------------------------------------------ numbers and months

const r1 = (x: number) => Math.floor(x * 10 + 0.5 + 1e-9) / 10;
const r2 = (x: number) => Math.floor(x * 100 + 0.5 + 1e-9) / 100;
const money = (x: number) => r2(x).toFixed(2);
const amountText = (x: number) => r2(x).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const num = (x: number) => Number(x).toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 }).replace(/\.0$/, "");
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
const priceText = (x: number) => (Math.abs(x * 100 - Math.round(x * 100)) < 1e-9 ? x.toFixed(2) : String(x));
const cmp = (a: any, b: any) => (a < b ? -1 : a > b ? 1 : 0);
const cmpTuple = (a: any[], b: any[]) => { for (let i = 0; i < a.length; i++) { const c = cmp(a[i], b[i]); if (c) return c; } return 0; };

const monthIndex = (t: number) => { const d = new Date(t * 1000); return d.getUTCFullYear() * 12 + d.getUTCMonth(); };
const monthKey = (i: number) => `${String(Math.floor(i / 12)).padStart(4, "0")}-${String((i % 12) + 1).padStart(2, "0")}`;
const monthLabel = (i: number) => `${MONTH_NAMES[i % 12]} ${Math.floor(i / 12)}`;
const parseMonth = (s: string) => { const [y, m] = s.split("-").map(Number); return y * 12 + m - 1; };
const monthStart = (i: number) => Date.UTC(Math.floor(i / 12), i % 12, 1) / 1000;

function active(item: Row, k: number): boolean {
  const s = parseMonth(item.start_month);
  if (k < s) return false;
  const d = item.duration_months;
  if (item.every_months) return (k - s) % item.every_months < (d || 1);
  return d == null || k < s + d;
}

const cost = (amount: number | null, currency: string | null, unit: string | null, basis: string, sku: string | null = null, missing: string | null = null) =>
  ({ amount: amount === null ? null : money(amount), currency, unit, basis, sku, missing });
const noCost = (basis: string, missing: string | null = null) => ({ amount: null, currency: null, unit: null, basis, sku: null, missing });

// ------------------------------------------------------------------ inputs

type Base = { rate: number; slope: number | null; history_days: number };

// Capacity the organisation has ordered that metering does not report yet (forecast.py committed_unmetered): managed
// clusters still provisioning, and bare-metal allocations awaiting their signed acceptance.
function committedUnmetered(orgId: string, regions: Record<string, string>, defaultRegion: string): Row[] {
  const out: Row[] = [];
  for (const d of where("platform_clusters", (x) => x.organisation_id === orgId && x.deleted_at == null)) {
    const c = byId("clusters", d.cluster_id);
    if (!c || c.organisation_id !== orgId || c.status === "deleted") continue;
    const status = d.external_id ? cStatus(d.external_id).status : c.status;
    if (status === "provisioning")
      out.push({ project_id: d.project_id, resource_id: c.id, name: c.name, kind: "cluster", gpu_type: c.gpu_type,
        gpus: d.node_count * d.gpus_per_node, region: d.region, status: "provisioning" });
  }
  for (const a of where("bare_metal_allocations", (x) => x.organisation_id === orgId && x.status === "allocated" && x.accepted_at == null))
    out.push({ project_id: a.project_id, resource_id: a.id, name: a.name, kind: "bare_metal", gpu_type: a.gpu_type,
      gpus: a.nodes * a.gpus_per_node, region: regions[a.id] ?? defaultRegion, status: "awaiting_acceptance" });
  return out.sort((x, y) => cmpTuple([x.project_id, x.kind, x.name], [y.project_id, y.kind, y.name]));
}

// Run rate per (project, GPU type, region) from the MeteringAdapter, keyed "project|gpu|region", plus capacity that is
// ordered but not metered yet at its full GPU count.
function baselines(orgId: string, now: number, defaultRegion: string): [Map<string, Base>, Row[], string | null] {
  const rep = A.computeUsage(orgId, now - 90 * DAY, now);
  const regions: Record<string, string> = {};
  for (const a of where("platform_allocations", (x) => x.organisation_id === orgId).sort((x, y) => x.started_at - y.started_at))
    regions[a.resource_id] = a.region;
  const pending = committedUnmetered(orgId, regions, defaultRegion);
  const pendingIds = new Set(pending.map((p) => p.resource_id));
  const acc = new Map<string, { key: string[]; b: number[]; first: number }>();
  for (const line of rep.lines) {
    let gpuS: number;
    if (line.meter === "gpu_seconds") gpuS = line.quantity;
    else if (line.meter === "node_seconds") gpuS = line.quantity * GPUS_PER_NODE;
    else continue;
    const parts = line.sku.split(".");
    if (parts.length < 2 || !["gpu", "node"].includes(parts[0])) continue;
    if (pendingIds.has(line.resource_id)) continue;     // counted below at its full size
    const key = [line.project_id, parts[1], regions[line.resource_id] ?? defaultRegion, line.resource_id];
    const k = JSON.stringify(key);
    let a = acc.get(k);
    if (!a) { a = { key, b: [0, 0, 0], first: now }; acc.set(k, a); }
    a.b[Math.min(2, Math.max(0, Math.floor((now - line.ts_start) / (30 * DAY))))] += gpuS / 3600;
    a.first = Math.min(a.first, line.ts_start);
  }
  const sums = new Map<string, { rate: number; prev: number; old: number; history: number }>();
  for (const a of [...acc.values()].sort((x, y) => cmpTuple(x.key, y.key))) {
    const k3 = a.key.slice(0, 3).join("|");
    let o = sums.get(k3);
    if (!o) { o = { rate: 0, prev: 0, old: 0, history: 0 }; sums.set(k3, o); }
    const history = now - a.first;
    const coveredH = Math.max(Math.min(history, 30 * DAY) / 3600, 1 / 3600);
    o.rate += a.b[0] / coveredH;
    o.prev += a.b[1] / 720;
    o.old += a.b[2] / 720;
    o.history = Math.max(o.history, history);
  }
  for (const p of pending) {
    const k3 = [p.project_id, p.gpu_type, p.region].join("|");
    let o = sums.get(k3);
    if (!o) { o = { rate: 0, prev: 0, old: 0, history: 0 }; sums.set(k3, o); }
    o.rate += p.gpus;
  }
  const out = new Map<string, Base>();
  for (const [k, o] of sums) {
    let slope: number | null = null;
    if (o.history >= 89 * DAY) slope = (o.rate - o.old) / 2;
    else if (o.history >= 60 * DAY) slope = o.rate - o.prev;
    if (o.rate <= 0 && !slope) continue;
    out.set(k, { rate: r2(o.rate), slope: slope === null ? null : r2(slope), history_days: Math.floor(o.history / DAY) });
  }
  return [out, pending, rep.as_of ? A.pyIso(rep.as_of) : null];
}

function utilisationFlags(user: Row, projectIds: string[]): Row[] {
  const out: Row[] = [];
  for (const pid of projectIds) {
    let u: Row;
    try { u = utilisationOf(user, pid, 7); } catch (e) { if (e instanceof HttpError) continue; throw e; }
    for (const r of u.resources) {
      const rec = r.recommendation;
      if (rec && ["release", "rightsize"].includes(rec.code) && r.live)
        out.push({ project_id: pid, id: r.id, name: r.name, kind: r.kind, gpu_type: r.gpu_type, region: r.region, gpus: Number(r.gpus),
          utilisation_pct: Number(r.utilisation_pct), idle_cost: r.idle_cost, code: rec.code });
    }
  }
  return out;
}

// ------------------------------------------------------------------ the forecast

export function itemOut(i: Row, names: Record<string, string> = {}): Row {
  return { id: i.id, project_id: i.project_id, project: names[i.project_id] ?? null, name: i.name, kind: i.kind, gpu_type: i.gpu_type,
    gpu_count: i.gpu_count, start_month: i.start_month, duration_months: i.duration_months, every_months: i.every_months,
    ongoing: i.duration_months == null && !i.every_months, stage: i.stage, likelihood: i.likelihood, region: i.region, note: i.note,
    created_by: i.created_by, created_at: iso(i.created_at), updated_at: iso(i.updated_at), decided_by: i.decided_by,
    decided_at: i.decided_at ? iso(i.decided_at) : null };
}

type Opts = { horizon: number; scenario: string; region: string | null; gpu_type: string | null; project_id: string | null };

export function build(user: Row, o: Opts, now = wall()): Row {
  const cat: Row = catalogue();
  const org = P.org(user.organisation_id);
  const admin = Boolean(user.is_org_admin);
  const scope = admin ? "organisation" : "project";
  const contract = org.billing_mode === "contract";
  const used: string[] = [];
  const gaps: Record<string, string> = {};
  const cite = (...keys: string[]) => { for (const k of keys) if (!used.includes(k)) used.push(k); return keys; };

  const k0 = monthIndex(now);
  const months = Array.from({ length: o.horizon }, (_, j) => k0 + j);
  const regionsAll = (cat.regions as Row[]).filter((r) => r.status !== "retired");
  const regionIds = regionsAll.filter((r) => o.region === null || r.id === o.region).map((r) => r.id);
  const projects = where("projects", (p) => p.organisation_id === org.id);
  const names: Record<string, string> = Object.fromEntries(projects.map((p) => [p.id, p.name]));
  const visible = new Set(admin ? projects.map((p) => p.id) : [o.project_id]);

  const [base0, pending0, asOf] = baselines(org.id, now, cat.default_region);
  cite("metering");
  const base = new Map([...base0].filter(([k]) => visible.has(k.split("|")[0])));
  const pending = pending0.filter((p) => visible.has(p.project_id) && (!o.gpu_type || p.gpu_type === o.gpu_type));
  const baseRows = [...base].map(([k, v]) => { const [pid, g, reg] = k.split("|"); return { pid, g, reg, v }; });
  const rows = where("capacity_demand", (i) => i.organisation_id === org.id && visible.has(i.project_id))
    .sort((a, b) => cmpTuple([a.start_month, a.name, a.created_at], [b.start_month, b.name, b.created_at]));
  cite("pipeline");
  const stages = SCENARIO_STAGES[o.scenario];
  let gpuTypes = [...new Set([...regionsAll.flatMap((r) => Object.keys(r.pools)), ...baseRows.map((b) => b.g), ...rows.map((i) => i.gpu_type)])].sort(cmp);
  if (o.gpu_type) gpuTypes = gpuTypes.filter((g) => g === o.gpu_type);

  let reservations: Row[] = [];
  if (admin) {
    reservations = where("platform_reservations", (r) => r.organisation_id === org.id && r.status === "active" && r.ends_at > now);
    cite("capacity", "reservations", "regions");
  }
  const reservedAt = (g: string, k: number, regs: string[] | null) => {
    const t = Math.max(now, monthStart(k) + 14 * DAY);
    return reservations.filter((r) => r.gpu_type === g && (regs === null || regs.includes(r.region)) && r.starts_at <= t && t < r.ends_at)
      .reduce((n, r) => n + r.gpus, 0);
  };
  const demand = (g: string, k: number, regs: string[] | null = null, project: string | null = null) => {
    const rs = regs ?? regionIds;
    let b = 0;
    for (const x of baseRows) if (x.g === g && rs.includes(x.reg) && (project === null || x.pid === project)) b += x.v.rate + (x.v.slope ?? 0) * (k - k0);
    b = Math.max(0, b);
    let p50 = 0, firm = 0, meanSoft = 0, vari = 0, everything = 0, committed = 0;
    for (const i of rows) {
      if (i.gpu_type !== g || !active(i, k) || (project !== null && i.project_id !== project)) continue;
      if (!rs.includes(i.region)) continue;
      if (i.stage === "committed") committed += i.gpu_count;
      if (!stages.includes(i.stage)) continue;
      p50 += i.likelihood * i.gpu_count;
      everything += i.gpu_count;
      if (FIRM.includes(i.stage)) firm += i.gpu_count;
      else { meanSoft += i.likelihood * i.gpu_count; vari += i.likelihood * (1 - i.likelihood) * i.gpu_count ** 2; }
    }
    const p90 = Math.min(b + everything, b + firm + meanSoft + Z90 * Math.sqrt(vari));
    return { baseline: r1(b), pipeline: r1(p50), p50: r1(b + p50), p90: r1(Math.max(p90, b + p50)), committed: r1(b + committed), _firm: firm };
  };

  const series: Row[] = [];
  for (const g of gpuTypes) {
    const regs = regionsAll.filter((r) => regionIds.includes(r.id) && g in r.pools);
    const pool = regs.reduce((n, r) => n + r.pools[g], 0);
    const [quota, quotaScope] = admin ? tenantQuota(org, g) : [null, null];
    if (admin && !regs.length) gaps[`pool:${g}`] = `No ${g} pool in ${o.region || "any region"}: there is no supply to plan against`;
    const mrows: Row[] = [];
    for (const k of months) {
      const d: Row = demand(g, k);
      const firm = d._firm; delete d._firm;
      const row: Row = { month: monthKey(k), label: monthLabel(k), demand: d, supply: null, gap: null, gap_p90: null, status: null,
        reserved_utilisation_pct: null, _firm: firm };
      if (admin) {
        const res = reservedAt(g, k, regs.map((r) => r.id));
        const resAll = reservedAt(g, k, null);
        const quotaRoom = (quota as number) - resAll;
        const poolRoom = pool - res;
        const onDemand = Math.max(0, Math.min(quotaRoom, poolRoom));
        const total = res + onDemand;
        row.supply = { reserved: r1(res), on_demand: r1(onDemand), total: r1(total), binding: quotaRoom <= poolRoom ? "quota" : "pool" };
        row.gap = r1(total - d.p50);
        row.gap_p90 = r1(total - d.p90);
        row.status = d.p50 > total + 1e-9 ? "short" : d.p90 > total + 1e-9 ? "at_risk" : "ok";
        row.reserved_utilisation_pct = res ? r1((Math.min(d.p50, res) / res) * 100) : null;
      }
      mrows.push(row);
    }
    series.push({ gpu_type: g, quota, quota_scope: quotaScope, pool: admin ? pool : null, regions: regs.map((r) => r.id), months: mrows });
  }

  // Projects and items
  const nameOf = (x: string) => names[x] ?? x;
  const projOut: Row[] = [];
  for (const pid of [...new Set([...baseRows.map((b) => b.pid), ...rows.map((i) => i.project_id)])].sort((a, b) => cmp(nameOf(a), nameOf(b)))) {
    const b: Record<string, number> = {};
    const trend: Record<string, number> = {};
    let hist: number | null = null;
    for (const x of baseRows) if (x.pid === pid) {
      b[x.g] = (b[x.g] ?? 0) + x.v.rate;
      if (x.v.slope !== null) trend[x.g] = r2((trend[x.g] ?? 0) + x.v.slope);
      hist = hist === null ? x.v.history_days : Math.max(hist, x.v.history_days);
    }
    projOut.push({ project_id: pid, project: names[pid] ?? null, baseline: Object.fromEntries(Object.keys(b).sort(cmp).map((g) => [g, r1(b[g])])),
      trend, history_days: hist, items: rows.filter((i) => i.project_id === pid).length });
    if (hist === null && rows.some((i) => i.project_id === pid))
      gaps[`usage:${names[pid]}`] = `${names[pid]} has no metered GPU usage in the last 90 days: its baseline is 0`;
  }
  const shortHistory = projOut.filter((p) => p.history_days !== null && !Object.keys(p.trend).length).map((p) => p.project);
  if (shortHistory.length)
    gaps.trend = `Less than 60 days of usage history for ${shortHistory.join(", ")}: ` +
      `${shortHistory.length === 1 ? "its baseline is" : "their baselines are"} held flat at today's run rate`;
  const itemsOut: Row[] = [];
  for (const i of rows) {
    const inc = stages.includes(i.stage) && (o.gpu_type === null || i.gpu_type === o.gpu_type) && regionIds.includes(i.region);
    itemsOut.push({ ...itemOut(i, names), included: inc, by_month: months.map((k) => (inc && active(i, k) ? r1(i.likelihood * i.gpu_count) : 0.0)) });
    if (admin && !regionsAll.some((r) => r.id === i.region && i.gpu_type in r.pools))
      gaps[`pool:${i.region}/${i.gpu_type}`] = `${i.name} asks for ${i.gpu_type} in ${i.region}, which has no ${i.gpu_type} pool`;
  }

  // Shortfalls
  const shortfalls: Row[] = [];
  for (const s of series) {
    const short = s.months.map((m: Row, j: number) => [j, m] as [number, Row]).filter(([, m]: [number, Row]) => m.status === "short");
    if (!short.length) continue;
    const g = s.gpu_type;
    const [j0, first] = short[0];
    const k = months[j0];
    let peak = short[0][1];
    for (const [, m] of short) if (m.gap < peak.gap) peak = m;
    const risk = s.months.find((m: Row) => ["short", "at_risk"].includes(m.status)) ?? first;
    const byRegion = s.regions.map((r: string) => [demand(g, k, [r]).p50, r] as [number, string]).sort((a: any, b: any) => cmpTuple([-a[0], a[1]], [-b[0], b[1]]));
    const contributors: Row[] = [];
    for (const pid of [...new Set(baseRows.filter((x) => x.g === g).map((x) => x.pid))].sort((a, b) => cmp(nameOf(a), nameOf(b)))) {
      const v = demand(g, k, null, pid).baseline;
      if (v > 0) contributors.push({ project_id: pid, project: names[pid] ?? null, item_id: null, name: "Run rate today", kind: "baseline", stage: null, gpus: v });
    }
    for (const i of rows)
      if (i.gpu_type === g && stages.includes(i.stage) && active(i, k) && regionIds.includes(i.region))
        contributors.push({ project_id: i.project_id, project: names[i.project_id] ?? null, item_id: i.id, name: i.name, kind: i.kind, stage: i.stage,
          gpus: r1(i.likelihood * i.gpu_count) });
    contributors.sort((a, b) => cmpTuple([-a.gpus, a.project || "", a.name], [-b.gpus, b.project || "", b.name]));
    shortfalls.push({ gpu_type: g, region: byRegion.length ? byRegion[0][1] : null, first_month: first.month, first_label: first.label,
      last_month: short[short.length - 1][1].month, months_short: short.length, first_risk_month: risk.month, peak_month: peak.month,
      peak_label: peak.label, peak_gap: r1(-peak.gap), gpus_needed: Math.ceil(-peak.gap - 1e-9), binding: first.supply.binding,
      demand_p50: first.demand.p50, demand_p90: first.demand.p90, supply: first.supply.total, contributors });
  }

  const recs = admin ? recommendations(user, org, cat, series, shortfalls, rows, months, names, demand, reservedAt, contract, cite, gaps, o.scenario, regionIds) : [];
  if (!admin) gaps.supply = "Supply, quotas, reservations and the organisation's totals are visible to organisation admins only";
  if (contract) gaps.amounts = "Billed on contract: amounts come from the contract schedule, so none are shown";
  for (const s of series) for (const m of s.months) delete m._firm;
  return { organisation_id: org.id, scope, project_id: !admin ? o.project_id : null, generated_at: A.pyIso(now), data_as_of: asOf,
    horizon: o.horizon, scenario: o.scenario, filters: { region: o.region, gpu_type: o.gpu_type }, billing_mode: org.billing_mode,
    currency: contract ? null : "USD", months: months.map((k) => ({ month: monthKey(k), label: monthLabel(k) })), method: METHOD,
    assumptions: [...ASSUMPTIONS, ...(pending.length ? [pendingText(pending, names)] : []), ...(admin && series.some((s) => s.quota_scope === "all")
      ? [`The quota of ${org.gpu_quota_total} GPUs is shared by every GPU type without a quota of its own.`] : [])],
    series, shortfalls, projects: projOut, items: itemsOut, provisioning: pending.map((p) => ({ ...p, project: names[p.project_id] ?? null })),
    recommendations: recs,
    data_gaps: Object.keys(gaps).sort(cmp).map((k) => ({ source: k, reason: gaps[k] })),
    citations: used.map((k) => ({ id: k, label: CITATIONS[k][0], resource: CITATIONS[k][1], page: CITATIONS[k][2] })) };
}

function pendingText(pending: Row[], names: Record<string, string>): string {
  const total = pending.reduce((n, p) => n + p.gpus, 0);
  const what = pending.map((p) => `${p.name} (${num(p.gpus)} x ${p.gpu_type}, ${names[p.project_id] ?? null}, ${p.status.replace(/_/g, " ")})`).join("; ");
  return `The run rate includes ${plural(total, "GPU")} still provisioning or awaiting acceptance: ${what}. Ordered capacity counts in ` +
    "full from the day it is ordered, because it is committed spend; the forecast does not change when it starts to be metered.";
}

// ------------------------------------------------------------------ recommendations

function rec(id: string, kind: string, g: string, region: string | null, title: string, recommended: boolean, why: string, numbers: Row,
             assumptions: string[], citations: string[], c: Row, draft: [string, Row] | null = null, page: string | null = null): Row {
  return { id, kind, gpu_type: g, region, title, recommended, why, numbers, assumptions, citations, cost: c,
    draft: draft ? { form: draft[0], fields: draft[1] } : null, page };
}

function recommendations(user: Row, org: Row, cat: Row, series: Row[], shortfalls: Row[], rows: Row[], months: number[],
                         names: Record<string, string>, demand: (g: string, k: number, regs?: string[] | null, project?: string | null) => Row,
                         reservedAt: (g: string, k: number, regs: string[] | null) => number, contract: boolean,
                         cite: (...k: string[]) => string[], gaps: Record<string, string>, scenario: string, regionIds: string[]): Row[] {
  const shortBy: Record<string, Row> = Object.fromEntries(shortfalls.map((s) => [s.gpu_type, s]));
  let flags: Row[] | null = null;
  const out: Row[] = [];
  const order = [...series].sort((a, b) => cmpTuple([!(a.gpu_type in shortBy), a.gpu_type], [!(b.gpu_type in shortBy), b.gpu_type]));
  for (const s of order) {
    const g: string = s.gpu_type;
    const sf = shortBy[g];
    const mrows: Row[] = s.months;
    const defaultRegion = s.regions.length ? s.regions[0] : cat.default_region;
    // 1. Raise the quota: the shortfall is set by the quota, not by the pool.
    if (sf && sf.binding === "quota") {
      const peak50 = Math.max(...mrows.map((m) => m.demand.p50));
      const peak90 = Math.max(...mrows.map((m) => m.demand.p90));
      const nq = Math.ceil(peak50 - 1e-9);
      const scope = s.quota_scope === g ? "" : " (the organisation's quota for every GPU type)";
      out.push(rec(`raise-quota-${g.toLowerCase()}`, "raise_quota", g, sf.region, `Raise the ${g} quota from ${s.quota} to ${nq}`, true,
        `From ${sf.first_label} the P50 demand for ${g} (${num(sf.demand_p50)}) is above what the quota of ` +
        `${s.quota}${scope} lets you hold: ${num(sf.peak_gap)} GPUs short at the peak in ${sf.peak_label}. ` +
        `A quota of ${nq} covers the P50 peak of ${num(peak50)}; the P90 peak is ${num(peak90)}. The pool in ` +
        `${s.regions.join(", ")} has ${s.pool} ${g} GPUs.`,
        { quota: s.quota, proposed_quota: nq, peak_p50: peak50, peak_p90: peak90, first_month: sf.first_month, peak_gap: sf.peak_gap },
        ["The platform operator sets quotas (at order time or on request)", "A quota is a limit, not a charge"],
        cite("capacity", "pipeline", "metering"),
        noCost("A quota is a limit, not a charge: GPUs are billed when they are used or reserved")));
    }
    // 2. Reserve the approved and committed pipeline, on the shared rule.
    const need = mrows.map((m) => Math.max(0, m._firm - (m.supply ? m.supply.reserved : 0)));
    const x = need.findIndex((v) => v >= 1);
    if (x >= 0) {
      const n = Math.floor(need[x] + 1e-9);
      let term = 0;
      for (const v of need.slice(x)) { if (v + 1e-9 < n || term === 12) break; term++; }
      const k = months[x];
      const firmItems = rows.filter((i) => i.gpu_type === g && FIRM.includes(i.stage) && SCENARIO_STAGES[scenario].includes(i.stage) && active(i, k) && regionIds.includes(i.region));
      const reg = firmItems.length ? firmItems[0].region : defaultRegion;
      let expected = 0;
      for (const m of mrows.slice(x, x + term)) {
        const res = m.supply ? m.supply.reserved : 0;
        expected += Math.min(n, Math.max(0, m.demand.p50 - res)) * HOURS_PER_MONTH;
      }
      const expectedH = Math.floor(expected + 0.5 + 1e-9);
      const rs = reservedSku(cat, g), os = onDemandSku(cat, g);
      const pRes = rs ? A.priceFor(org.id, rs.billing_sku) : null;
      const pOn = os ? A.priceFor(org.id, os.billing_sku) : null;
      cite("prices", "catalogue");
      const who = firmItems.map((i) => `${i.name} in ${names[i.project_id] ?? null}, ${i.stage}`).join("; ");
      const start = monthKey(k);
      const fields = { region: reg, gpu_type: g, gpus: n, months: term, start_month: start };
      const title = `Reserve ${n} x ${g} from ${monthLabel(k)} for ${plural(term, "month")}`;
      const lead = `${n} x ${g} ${n === 1 ? "is" : "are"} approved or committed from ${monthLabel(k)}` + (who ? ` (${who})` : "") + ". ";
      if (pRes === null || pOn === null) {
        const what = pRes === null ? "reserved" : "on-demand";
        gaps[`price:${g}`] = `The rate card has no ${what} price for ${g}, so no reservation is recommended for it`;
        out.push(rec(`reserve-${g.toLowerCase()}`, "reserve", g, reg, title, false,
          lead + `The rate card has no ${what} ${g} price, so the rule cannot be applied: stay on demand.`,
          { gpus: n, months: term, start_month: start, expected_gpu_hours: expectedH },
          ["Reservations start on the first day of the month"], cite("pipeline", "prices", "catalogue"),
          noCost(`No ${what} ${g} price in the rate card`, "price"), ["reservation", fields], "/capacity?tab=quotas"));
      } else {
        const d = decide(n, term, expectedH, pRes.unit_price, pOn.unit_price);
        const quotaOk = s.quota === null || reservedAt(g, k, null) + n <= s.quota;
        const share = `${(d.rate_share * 100).toFixed(0)}%`;
        const numbers = `Over ${plural(term, "month")} the P50 forecast puts ${num(expectedH)} GPU-hours on them` +
          (!contract ? `: ${amountText(d.on_demand)} ${pOn.currency} on demand against ${amountText(d.committed)} ${pRes.currency} committed for the reservation.` : ".") +
          ` A reservation of ${n} x ${g} holds ${num(d.held_hours)} GPU-hours and pays off from ` +
          `${num(d.breakeven_hours)} of them (${share} of the term, its rate against the on-demand rate).`;
        let verdict = d.reserve_cheaper ? "So reserving costs less." : "So staying on demand costs less.";
        if (d.reserve_cheaper && !quotaOk) verdict += ` It needs the ${g} quota raised first: ${s.quota} would be exceeded.`;
        const c = contract ? noCost("Billed on contract: amounts come from the contract schedule, not the rate card")
          : cost(d.committed, pRes.currency, `for ${plural(term, "month")}`,
            `${priceText(pRes.unit_price)} ${pRes.currency} per GPU-hour (${pRes.sku}) x ${plural(n, "GPU")} x ${HOURS_PER_MONTH} h x ${term}`, pRes.sku);
        out.push(rec(`reserve-${g.toLowerCase()}`, "reserve", g, reg, title, d.reserve_cheaper,
          [lead.trim(), RULE, numbers, verdict].join(" "),
          { gpus: n, months: term, start_month: start, expected_gpu_hours: expectedH, held_gpu_hours: d.held_hours,
            breakeven_gpu_hours: d.breakeven_hours, reserved_rate: priceText(pRes.unit_price), on_demand_rate: priceText(pOn.unit_price),
            committed: contract ? null : money(d.committed), on_demand: contract ? null : money(d.on_demand), fits_quota: quotaOk },
          ["Reservations start on the first day of the month and hold capacity for the whole term",
            "Expected use is the P50 demand above what existing reservations cover, up to the GPUs reserved",
            `${HOURS_PER_MONTH} hours a month`],
          cite("pipeline", "metering", "reservations", "prices", "catalogue"), c, ["reservation", fields], "/capacity?tab=quotas"));
      }
    }
    // 3. Move an item to another GPU type or region where there is headroom in every month it runs.
    if (sf) {
      const movable = rows.filter((i) => i.gpu_type === g && SCENARIO_STAGES[scenario].includes(i.stage) && i.stage !== "committed"
        && active(i, parseMonth(sf.first_month)) && regionIds.includes(i.region))
        .sort((a, b) => cmpTuple([-a.likelihood * a.gpu_count, a.name], [-b.likelihood * b.gpu_count, b.name]));
      for (const i of movable.slice(0, 1)) {
        const run = months.map((k, j) => [j, k]).filter(([, k]) => active(i, k)).map(([j]) => j);
        let choice: [string, string, number] | null = null;
        for (const other of series.filter((z) => z.gpu_type !== g).sort((a, b) => cmp(a.gpu_type, b.gpu_type))) {
          if (run.every((j) => other.months[j].supply && other.months[j].gap >= i.gpu_count)) {
            choice = ["gpu_type", other.gpu_type, Math.min(...run.map((j) => other.months[j].gap))];
            break;
          }
        }
        if (choice === null && sf.binding === "pool") {
          for (const r of (cat.regions as Row[]).filter((r) => r.status === "active" && g in r.pools && r.id !== i.region)) {
            const room = Math.min(...run.map((j) => r.pools[g] - reservedAt(g, months[j], [r.id]) - demand(g, months[j], [r.id]).p50));
            if (room >= i.gpu_count) { choice = ["region", r.id, r1(room)]; break; }
          }
        }
        if (choice) {
          const [what, to, room] = choice;
          const frm = what === "gpu_type" ? i.gpu_type : i.region;
          out.push(rec(`move-${g.toLowerCase()}-${what.replace("_", "-")}`, "move", g, what === "gpu_type" ? i.region : to,
            `Move ${i.name} from ${frm} to ${to}`, false,
            `${i.name} (${names[i.project_id] ?? null}, ${i.stage}, ${i.gpu_count} x ${g}) runs in ${monthLabel(months[run[0]])}` +
            `${run.length === 1 ? "" : ` and ${run.length - 1} more month` + (run.length === 2 ? "" : "s")}, when ${g} is short. ` +
            `${to} has at least ${num(room)} GPUs of headroom in each of those months, enough for all ${i.gpu_count}.`,
            { item_id: i.id, item: i.name, gpus: i.gpu_count, from: frm, to, headroom: room },
            [what === "gpu_type" ? "The workload runs on the other GPU type or region without changes"
              : "The data and the workload may move to that region (check sovereignty)"],
            cite("pipeline", "capacity", "regions"),
            noCost(what === "gpu_type" ? "The rate card prices GPU-hours by SKU: see the other GPU type's rate" : "Same GPU-hour price in every region"),
            ["demand", { id: i.id, [what]: to }], "/capacity?tab=pipeline"));
        }
      }
    }
    // 4. Release: idle reservations, and idle resources when the type is short.
    const idleRes = mrows.filter((m) => m.supply && m.supply.reserved > 0).map((m) => m.supply.reserved - m.demand.p50);
    if (idleRes.length && Math.min(...idleRes) >= 1) {
      const n = Math.floor(Math.min(...idleRes) + 1e-9);
      out.push(rec(`release-reserved-${g.toLowerCase()}`, "release", g, defaultRegion,
        `Release ${n} idle reserved ${g} ${n === 1 ? "GPU" : "GPUs"} at the end of the term`, false,
        `P50 demand stays at least ${n} ${g} GPUs below what is reserved in every month of the forecast: those ` +
        "GPUs are paid for and idle. Do not renew them, or move pipeline items onto them.",
        { gpus: n, reserved_peak: Math.max(...mrows.filter((m) => m.supply).map((m) => m.supply.reserved)) },
        ["A reservation cannot be ended early in the console"], cite("reservations", "pipeline", "metering"),
        noCost("Saves the reserved rate for the GPUs not renewed"), null, "/capacity?tab=quotas"));
    }
    if (sf) {
      if (flags === null) flags = utilisationFlags(user, Object.keys(names).sort((a, b) => cmp(names[a], names[b])));
      const mine = flags.filter((f) => f.gpu_type === g && regionIds.includes(f.region));
      const freed: [Row, number][] = [];
      for (const f of mine) {
        const keep = f.code === "rightsize" ? Math.ceil((f.gpus * f.utilisation_pct) / 100 - 1e-9) : 0;
        if (f.gpus - keep > 0) freed.push([f, f.gpus - keep]);
      }
      const total = freed.reduce((n, [, v]) => n + v, 0);
      if (freed.length) {
        cite("utilisation");
        const idle = freed.reduce((n, [f]) => n + Number(f.idle_cost), 0);
        const what = freed.map(([f, v]) => `${f.name} (${names[f.project_id] ?? null}) was ${f.utilisation_pct.toFixed(0)}% busy over 7 days: ` +
          `${f.code} frees ${num(v)}`).join("; ");
        out.push(rec(`release-idle-${g.toLowerCase()}`, "release", g, sf.region, `Release or rightsize idle ${g}: frees ${num(total)} GPUs`, false,
          `${what}. That covers ${num(Math.min(total, sf.peak_gap))} of the ${num(sf.peak_gap)} GPUs short in ${sf.peak_label}.`,
          { gpus_freed: total, peak_gap: sf.peak_gap, resources: freed.map(([f]) => f.name) },
          ["Rightsizing keeps the GPUs the resource was busy on, rounded up", "Nobody still needs the idle capacity"],
          cite("utilisation"),
          contract ? noCost("Billed on contract") : cost(idle, "USD", "idle cost in 7 days", "Sum of the idle cost of these resources (GPU utilisation)"),
          null, "/utilisation"));
      }
    }
  }
  return out;
}

// ------------------------------------------------------------------ routes (routes.py)

const MONTH = "^\\d{4}-(0[1-9]|1[0-2])$";
const KINDS = "^(training|fine_tuning|inference|batch)$";
const STAGE = "^(idea|proposed|approved|committed)$";
const GPU = "^(H100|H200|B200)$";
const FIELDS = ["name", "kind", "gpu_type", "gpu_count", "start_month", "duration_months", "every_months", "stage", "likelihood", "region"];

const DemandIn = obj({
  name: str({ min: 2, max: 80 }), kind: str({ pattern: KINDS }), gpu_type: str({ pattern: GPU }), gpu_count: int({ ge: 1, le: 1024 }),
  start_month: str({ pattern: MONTH }), duration_months: opt(int({ ge: 1, le: 36 })), every_months: opt(int({ ge: 2, le: 12 })),
  stage: { s: str({ pattern: STAGE }), default: "proposed" }, likelihood: opt(numQ({ ge: 0, le: 1 })), region: opt(str()),
  note: opt(str({ max: 500 })),
}, { forbid: true });
const PATCH_FIELDS = {
  name: opt(str({ min: 2, max: 80 })), kind: opt(str({ pattern: KINDS })), gpu_type: opt(str({ pattern: GPU })),
  gpu_count: opt(int({ ge: 1, le: 1024 })), start_month: opt(str({ pattern: MONTH })), duration_months: opt(int({ ge: 1, le: 36 })),
  ongoing: opt(bool()), every_months: opt(int({ ge: 0, le: 12 })), stage: opt(str({ pattern: STAGE })), likelihood: opt(numQ({ ge: 0, le: 1 })),
  region: opt(str()), note: opt(str({ max: 500 })),
};
const DemandPatch = obj(PATCH_FIELDS, { forbid: true });

function region(r: string | null): string {
  const cat: Row = catalogue();
  const id = r || cat.default_region;
  const reg = catRegion(id);
  if (!reg || reg.status === "retired") deny("invalid_request", `Unknown region ${id}`, 422);
  return id;
}

const fieldsOf = (i: Row) => ({ ...Object.fromEntries(FIELDS.map((k) => [k, i[k]])), note: i.note !== null });

function getItem(user: Row, projectId: string, itemId: string): Row {
  const i = byId("capacity_demand", itemId);
  if (!i || i.organisation_id !== user.organisation_id || i.project_id !== projectId) deny("not_found", "Demand item not found", 404);
  return i;
}

function decideRole(user: Row, stage: string) {
  if (FIRM.includes(stage) && !user.is_org_admin) deny("role_not_allowed", "Only an organisation admin can approve or commit demand");
}

// The model validator of DemandIn, as pydantic reports it.
function repeatCheck(r: Req, raw: any, body: Row | null) {
  if (body && body.every_months != null && (body.duration_months || 1) > body.every_months) {
    const e: VError = { type: "value_error", loc: ["body"], msg: "Value error, duration_months must not be longer than every_months", input: raw, ctx: { error: {} } };
    r.errors.push(e);
  }
}

const rawBody = (r: Req) => { try { return r.raw ? JSON.parse(new TextDecoder().decode(r.raw)) : null; } catch { return null; } };

export function register(R: Router) {
  const D = "/v1/projects/{project_id}/capacity-demand";
  R.get(D, (r) => {
    const u = P.currentUser(r);
    const project = P.require(u, r.params.project_id, "read");
    const rows = where("capacity_demand", (i) => i.organisation_id === u.organisation_id && i.project_id === project.id)
      .sort((a, b) => cmpTuple([a.start_month, a.name, a.created_at], [b.start_month, b.name, b.created_at]));
    return { items: rows.map((i) => itemOut(i, { [project.id]: project.name })), stages: DEFAULT_LIKELIHOOD };
  });
  R.post(D, (r) => {
    const u = P.currentUser(r);
    const body = r.body(DemandIn);
    repeatCheck(r, rawBody(r), body);
    r.check();
    const project = P.require(u, r.params.project_id, "create");
    decideRole(u, body.stage);
    const now = stamp();
    const firm = FIRM.includes(body.stage);
    const i = insert("capacity_demand", { id: uuid(), organisation_id: u.organisation_id, project_id: project.id, name: body.name, kind: body.kind,
      gpu_type: body.gpu_type, gpu_count: body.gpu_count, start_month: body.start_month, duration_months: body.duration_months,
      every_months: body.every_months, stage: body.stage, likelihood: body.likelihood !== null ? body.likelihood : DEFAULT_LIKELIHOOD[body.stage],
      region: region(body.region), note: body.note || null, created_by: u.email, created_at: now, updated_at: now,
      decided_by: firm ? u.email : null, decided_at: firm ? now : null });
    P.audit(u, "capacity_demand.create", i.id, { project_id: project.id, after: fieldsOf(i) });
    return itemOut(i, { [project.id]: project.name });
  }, 201);
  R.get(`${D}/{item_id}`, (r) => {
    const u = P.currentUser(r);
    const project = P.require(u, r.params.project_id, "read");
    return itemOut(getItem(u, project.id, r.params.item_id), { [project.id]: project.name });
  });
  R.patch(`${D}/{item_id}`, (r) => {
    const u = P.currentUser(r);
    const body = r.body(DemandPatch); r.check();
    const raw = rawBody(r) ?? {};
    const given: Row = Object.fromEntries(Object.keys(PATCH_FIELDS).filter((k) => k in raw).map((k) => [k, body[k]]));
    const project = P.require(u, r.params.project_id, "create");
    const i = getItem(u, project.id, r.params.item_id);
    decideRole(u, i.stage);
    if (given.stage != null) decideRole(u, given.stage);
    const before = fieldsOf(i);
    for (const k of ["name", "kind", "gpu_type", "gpu_count", "start_month"]) if (given[k] != null) i[k] = given[k];
    if (given.ongoing) { i.duration_months = null; i.every_months = null; }
    else if ("duration_months" in given) i.duration_months = given.duration_months;
    if ("every_months" in given) i.every_months = given.every_months || null;
    if (i.every_months != null && (i.duration_months || 1) > i.every_months)
      deny("invalid_request", "duration_months must not be longer than every_months", 422);
    if ("region" in given) i.region = region(given.region);
    if ("note" in given) i.note = given.note || null;
    if (given.stage && given.stage !== i.stage) {
      i.stage = given.stage;
      if (given.likelihood == null) i.likelihood = DEFAULT_LIKELIHOOD[i.stage];
      if (FIRM.includes(i.stage)) { i.decided_by = u.email; i.decided_at = stamp(); }
    }
    if (given.likelihood != null) i.likelihood = given.likelihood;
    i.updated_at = stamp();
    const after: Row = fieldsOf(i);
    const b: Row = before;
    P.audit(u, "capacity_demand.update", i.id, { project_id: project.id,
      before: Object.fromEntries(Object.entries(b).filter(([k, v]) => after[k] !== v)),
      after: Object.fromEntries(Object.entries(after).filter(([k, v]) => b[k] !== v)) });
    return itemOut(i, { [project.id]: project.name });
  });
  R.del(`${D}/{item_id}`, (r) => {
    const u = P.currentUser(r);
    const project = P.require(u, r.params.project_id, "create");
    const i = getItem(u, project.id, r.params.item_id);
    decideRole(u, i.stage);
    P.audit(u, "capacity_demand.delete", i.id, { project_id: project.id, before: fieldsOf(i) });
    remove("capacity_demand", (x) => x.id === i.id);
  }, 204);
  R.get("/v1/capacity/demand", (r) => {
    const u = P.currentUser(r);
    const stage = r.q("stage", str({ pattern: STAGE }), null); r.check();
    P.requireOrgAdmin(u);
    const names: Record<string, string> = Object.fromEntries(where("projects", (p) => p.organisation_id === u.organisation_id).map((p) => [p.id, p.name]));
    const rows = where("capacity_demand", (i) => i.organisation_id === u.organisation_id && (!stage || i.stage === stage))
      .sort((a, b) => cmpTuple([names[a.project_id] ?? "", a.start_month, a.name], [names[b.project_id] ?? "", b.start_month, b.name]));
    return { items: rows.map((i) => itemOut(i, names)), stages: DEFAULT_LIKELIHOOD };
  });
  R.get("/v1/capacity/forecast", (r) => {
    const u = P.currentUser(r);
    const horizon = r.q("horizon", int({ ge: 1, le: 18 }), 6);
    const scenario = r.q("scenario", str({ pattern: "^(committed|likely|all)$" }), "likely");
    const reg = r.q("region", str(), null);
    const gpuType = r.q("gpu_type", str({ pattern: GPU }), null);
    const projectId = r.q("project_id", str(), null);
    r.check();
    if (!u.is_org_admin) {
      if (!projectId) deny("role_not_allowed", "The organisation-wide forecast needs an organisation admin; name a project_id to see its share");
      P.require(u, projectId, "read");
    } else if (projectId) P.getProject(u, projectId);
    if (reg !== null) region(reg);
    return build(u, { horizon, scenario, region: reg, gpu_type: gpuType, project_id: projectId });
  });
}
