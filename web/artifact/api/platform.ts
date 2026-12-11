// products/platform: catalogue, placement, the mock cluster, instance and enclave systems, the billing platform's
// extensions, reconciliation, and the customer (/v1/platform) and operator (/v1/internal/platform) routes.
/* eslint-disable @typescript-eslint/no-explicit-any */
import * as A from "./adapters";
import { bool, deny, dict, int, iso, list, obj, opt, def, parseTime, pyList, Req, Router, Row, round, sortedStrings, str, uuid,
  Schema, hexToken } from "./core";
import { sha256 } from "./hash";
import { canonical, keyHistory, sign as signPayload, verifyWith } from "./baremetal";
import * as P from "./perm";
import * as Sv from "./services";
import { ad, byId, find, insert, mclock, remove, S, tbl, where } from "./state";
import { stamp } from "./time";
import CAT_JSON from "./data/skus.json";

export const CLUSTER_OP_SECONDS = 30;
const REPAIR_SECONDS = 300;
const TOLERANCE = 0.5;
const CONFIDENTIAL_AI_AVAILABLE = false;
const SOVEREIGN = "AU";
const CLUSTER_SERVICES = ["k8s", "slurm"];
const INSTANCE_SERVICE = "gpu_instances";
const ENCLAVE_SERVICE = "confidential_ai";

// ------------------------------------------------------------------ catalogue (F.4)

const SKU_FIELDS = ["id", "product", "service_key", "kind", "gpu_type", "gpus", "gpu_fraction", "unit", "pricing", "billing_sku", "regions",
  "list_price", "status", "sla", "partner", "blueprint"];
const cat: Row = CAT_JSON as Row;
const skuDump = (s: Row) => Object.fromEntries(SKU_FIELDS.map((k) => [k, s[k] ?? null]));
const gpusHeld = (s: Row) => (s.gpus || 0) * (s.gpu_fraction || 0);
export const catSku = (id: string) => (cat.skus as Row[]).find((s) => s.id === id);
export const catRegion = (id: string) => (cat.regions as Row[]).find((r) => r.id === id);
export const catShape = (id: string) => (cat.cluster_shapes as Row[]).find((c) => c.id === id);
const byBillingSku = (b: string) => (cat.skus as Row[]).find((s) => s.billing_sku === b);
export const catalogue = () => cat;

// ------------------------------------------------------------------ mock cluster system (Rafay)

type Cl = Row;
const clusters = () => ad("pf_clusters", () => ({ clusters: {} as Record<string, Cl>, inventory: {} as Record<string, Row>, down: [] as string[] }));
const now = () => mclock();

function cAdd(ext: string, kind: string) {
  const rid = `${kind}-${uuid().replace(/-/g, "").slice(0, 8)}`;
  clusters().inventory[rid] = { kind, cluster: ext, region: clusters().clusters[ext].region };
  return rid;
}
function cRemoveAll(ext: string) {
  const inv = clusters().inventory;
  for (const rid of Object.keys(inv)) if (inv[rid].cluster === ext) delete inv[rid];
}
function cBuild(ext: string) {
  const c = clusters().clusters[ext];
  c.control_plane = cAdd(ext, "control-plane"); c.lb = cAdd(ext, "load-balancer"); c.volume = cAdd(ext, "volume");
  c.nodes = {} as Record<string, number | null>;
  for (let i = 0; i < c.node_count; i++) c.nodes[cAdd(ext, "node")] = null;
}
function cSegment(c: Cl, t: number) {
  const segs = c.segments;
  if (segs.length && segs[segs.length - 1][1] === null) segs[segs.length - 1][1] = t;
  if (c.status !== "deleted") segs.push([t, null, c.node_count]);
}
function cBegin(c: Cl, status: string, after: Row = {}) {
  if (!["ready", "upgrade_failed", "degraded", "unavailable"].includes(c.status) || c.op) throw new Error(`cluster is ${c.status}`);
  c.status = status; c.op = { until: now() + CLUSTER_OP_SECONDS, after };
}
function cCreate(orgId: string, clusterId: string, spec: Row): string {
  const ext = "rafay-cl-" + clusterId.slice(0, 8);
  if (clusters().clusters[ext]) return ext;
  clusters().clusters[ext] = { org: orgId, cluster_id: clusterId, project_id: spec.project_id, service_key: spec.service_key,
    billing_sku: spec.billing_sku, gpu_type: spec.gpu_type, gpus_per_node: spec.gpus_per_node, node_count: spec.nodes, region: spec.region,
    control_plane_region: spec.control_plane_region, version: spec.version, previous_version: null, status: "provisioning",
    op: { until: now() + CLUSTER_OP_SECONDS, after: {} }, incidents: [], segments: [] };
  cBuild(ext);
  cSegment(clusters().clusters[ext], now());
  return ext;
}
function cGet(ext: string): Cl {
  const c = clusters().clusters[ext];
  if (!c || c.status === "deleted") throw new Error(`KeyError ${ext}`);
  cTick(ext, c);
  return c;
}
function cScale(ext: string, nodes: number) {
  const c = cGet(ext);
  cBegin(c, "scaling");
  while (Object.keys(c.nodes).length < nodes) c.nodes[cAdd(ext, "node")] = null;
  for (const rid of Object.keys(c.nodes).slice(nodes)) { delete c.nodes[rid]; delete clusters().inventory[rid]; }
  c.node_count = nodes;
  cSegment(c, now());
}
const cUpgrade = (ext: string, version: string) => cBegin(cGet(ext), "upgrading", { version, fail: false });
function cRollback(ext: string) {
  const c = cGet(ext);
  if (c.status === "upgrade_failed") { cBegin(c, "rolling_back", { version: c.version, rollback: true, keep_previous: true }); return; }
  if (!c.previous_version) throw new Error("no previous version to roll back to");
  cBegin(c, "rolling_back", { version: c.previous_version, rollback: true });
}
function cFailover(ext: string, region: string) {
  const c = cGet(ext);
  const old = c.region;
  cRemoveAll(ext);
  c.region = region;
  if (c.control_plane_region === old) c.control_plane_region = region;
  cBuild(ext);
  c.op = null;
  cBegin(c, "failing_over");
  for (const i of c.incidents) if (i.kind === "region_outage" && i.recovered_at === null) i.recovered_at = c.op.until;
}
function cDelete(ext: string) {
  const c = clusters().clusters[ext];
  if (!c || c.status === "deleted") return;
  cRemoveAll(ext);
  c.status = "deleted"; c.op = null; c.nodes = {};
  cSegment(c, now());
}
function cTick(ext: string, c: Cl) {
  const t = now();
  const op = c.op;
  if (op && t >= op.until) {
    c.op = null;
    const after = op.after;
    if ("version" in after && after.fail) c.status = "upgrade_failed";
    else {
      if ("version" in after && !after.keep_previous) { c.previous_version = after.rollback ? null : c.version; c.version = after.version; }
      c.status = "ready";
    }
  }
  for (const [rid, failedAt] of Object.entries(c.nodes) as [string, number | null][]) {
    if (failedAt !== null && t >= failedAt + REPAIR_SECONDS) {
      delete c.nodes[rid]; delete clusters().inventory[rid];
      c.nodes[cAdd(ext, "node")] = null;
      for (const i of c.incidents) if (i.resource === rid && i.recovered_at === null) i.recovered_at = failedAt + REPAIR_SECONDS;
    }
  }
  if (c.status === "degraded" && Object.values(c.nodes).every((v) => v === null)) c.status = "ready";
  if (clusters().down.includes(c.region) && !["deleted", "failing_over"].includes(c.status)) c.status = "unavailable";
  else if (c.status === "unavailable") {
    c.status = "ready";
    for (const i of c.incidents) if (i.kind === "region_outage" && i.recovered_at === null) i.recovered_at = t;
  }
}
export function cStatus(ext: string): Row {
  const c = clusters().clusters[ext];
  if (!c) return { status: "deleted" };
  if (c.status !== "deleted") cTick(ext, c);
  return { status: c.status, version: c.version, previous_version: c.previous_version, busy_until: c.op ? c.op.until : null, nodes: Object.keys(c.nodes).length,
    failed_nodes: Object.values(c.nodes).filter((v) => v !== null).length, region: c.region, control_plane_region: c.control_plane_region,
    incidents: c.incidents.map((i: Row) => ({ ...i })) };
}
function cFailNode(ext: string): string {
  const c = cGet(ext);
  const rid = Object.keys(c.nodes).find((r) => c.nodes[r] === null)!;
  const t = now();
  c.nodes[rid] = t;
  if (c.status === "ready") c.status = "degraded";
  c.incidents.push({ kind: "node_failure", resource: rid, detected_at: t, recovered_at: null });
  return rid;
}
function cFailRegion(region: string) {
  if (!clusters().down.includes(region)) clusters().down.push(region);
  const t = now();
  for (const [ext, c] of Object.entries(clusters().clusters)) if (c.region === region && c.status !== "deleted") {
    c.incidents.push({ kind: "region_outage", resource: region, detected_at: t, recovered_at: null });
    cTick(ext, c);
  }
}
const cRestoreRegion = (region: string) => { clusters().down = clusters().down.filter((r) => r !== region); };

// ------------------------------------------------------------------ instances and enclaves

const instances = () => ad("pf_instances", () => ({ instances: {} as Record<string, Row> }));
function iLaunch(orgId: string, projectId: string, instanceId: string, spec: Row) {
  const ext = (spec.kind === "vm" ? "kubevirt-vm-" : "rafay-inst-") + instanceId.slice(0, 8);
  instances().instances[ext] ??= { org: orgId, project_id: projectId, instance_id: instanceId, ...spec, started_at: now(), ended_at: null, status: "running" };
  return ext;
}
function iEnd(ext: string, status: string) {
  const i = instances().instances[ext];
  if (i && i.ended_at === null) { i.ended_at = now(); i.status = status; }
}
const enclaves = () => ad("pf_enclaves", () => ({ enclaves: {} as Record<string, Row> }));
function eCreate(orgId: string, projectId: string, enclaveId: string, region: string) {
  const ext = "vast-enclave-" + enclaveId.slice(0, 8);
  enclaves().enclaves[ext] ??= { org: orgId, project_id: projectId, region, deleted: false, measurement: sha256(`enclave-image/${enclaveId}`) };
  return ext;
}
function eAttest(ext: string, nonce: string) {
  const e = enclaves().enclaves[ext];
  const report = `${e.measurement}|${nonce}|${e.region}`;
  return { format: "mock-confidential-computing-report", verifier: "mock", measurement: e.measurement, nonce, region: e.region,
    issued_at: A.pyIso(now()), report_digest: sha256(report), verified: true };
}

export function computeSource(orgId: string, start: number, end: number): A.UsageLine[] {
  const out: A.UsageLine[] = [];
  for (const c of Object.values(clusters().clusters)) {
    if (c.org !== orgId) continue;
    for (const [s0, s1, nodes] of c.segments)
      for (const [a, b] of A.splitByDay(s0, s1 !== null ? s1 : now(), start, end)) {
        const gpus = nodes * c.gpus_per_node;
        if (gpus) out.push(A.usageLine(orgId, c.project_id, c.service_key, c.cluster_id, "gpu_seconds", (b - a) * gpus, "GPU-seconds", c.billing_sku, a, b));
      }
  }
  for (const i of Object.values(instances().instances)) {
    if (i.org !== orgId) continue;
    const gpus = i.gpus * i.gpu_fraction;
    for (const [a, b] of A.splitByDay(i.started_at, i.ended_at || now(), start, end))
      out.push(A.usageLine(orgId, i.project_id, "gpu_instances", i.instance_id, "gpu_seconds", (b - a) * gpus, "GPU-seconds", i.billing_sku, a, b));
  }
  return out;
}

// ------------------------------------------------------------------ billing platform extensions

const pbilling = () => ad("pf_billing", () => ({ accounts: {} as Record<string, Row>, subscriptions: [] as Row[], issued: {} as Record<string, Row[]> }));

function platformListPrice(sku: string): A.Price | null {
  const s = byBillingSku(sku);
  const known = sku in A.MOCK_PRICES || sku.endsWith(".serving") || sku.endsWith(".training") || sku.endsWith(".bare_metal");
  if (!s || known) return null;
  const base = { sku, currency: A.CURRENCY, organisation_id: null, valid_from: null, valid_to: null };
  if (s.unit === "GPU-hour") return { ...base, pricing_unit: "GPU-hour", unit_price: Number(s.list_price), units_per_pricing_unit: 3600, meter: "gpu_seconds" };
  return { ...base, pricing_unit: s.unit, unit_price: Number(s.list_price), units_per_pricing_unit: 1, meter: "subscription" };
}

const dec = (x: number) => { const r = round(x, 6); return Number.isInteger(r) ? String(r) : String(r); };

function issueInvoice(orgId: string, start: number, end: number): Row {
  const bySku: Record<string, Row> = {};
  for (const r of A.ratedLines(orgId, start, end)) {
    const row = (bySku[r.line.sku] ??= { sku: r.line.sku, quantity: 0, amount: 0 });
    row.quantity += r.line.quantity; row.amount += r.amount;
  }
  const lines = sortedStrings(Object.keys(bySku)).map((k) => ({ sku: k, quantity: dec(bySku[k].quantity), amount: dec(bySku[k].amount) }));
  const total = Object.values(bySku).reduce((n, v) => n + v.amount, 0);
  const inv = { invoice_id: `inv-${orgId.slice(0, 8)}-${A.pyIso(start).slice(0, 10)}-${A.pyIso(end).slice(0, 10)}`, tenant_id: orgId,
    period_start: A.pyIso(start), period_end: A.pyIso(end), currency: A.CURRENCY, lines, total: dec(total) };
  const b = pbilling();
  b.issued[orgId] = [...(b.issued[orgId] ?? []).filter((i) => i.invoice_id !== inv.invoice_id), inv];
  return inv;
}

// ------------------------------------------------------------------ placement (C.3, C.9, C.12)

function sovereignty(orgId: string, projectId: string | null): Row | undefined {
  const rows = where("platform_sovereignty", (p) => p.organisation_id === orgId && p.sovereign);
  return rows.find((r) => r.project_id === null) ?? rows.find((r) => projectId !== null && r.project_id === projectId);
}

export function place(orgId: string, projectId: string | null, regionId: string | null, sku: Row | null = null): [string, string] {
  regionId = regionId || cat.default_region;
  const region = catRegion(regionId!);
  if (!region || region.status === "retired") deny("invalid_request", `Unknown region ${regionId}`, 422);
  if (sku && !sku.regions.includes(regionId)) deny("not_offered_in_region", `${sku.id} is not offered in ${regionId}`, 422);
  const policy = sovereignty(orgId, projectId);
  if (policy) {
    if (region.country !== SOVEREIGN || !region.sovereign_eligible)
      deny("sovereignty_violation", `Sovereign workloads must stay in Australian regions; ${regionId} is in ${region.country}`);
    return [regionId!, policy.control_plane_region];
  }
  return [regionId!, regionId!];
}

export function allocate(orgId: string, projectId: string, kind: string, resourceId: string, region: string, gpuType: string, gpus: number,
                  billingSku: string, at: number, preemptible = false) {
  return insert("platform_allocations", { id: uuid(), organisation_id: orgId, project_id: projectId, resource_kind: kind, resource_id: resourceId,
    region, gpu_type: gpuType, gpus, preemptible, billing_sku: billingSku, started_at: at, ended_at: null });
}
export function endAllocation(orgId: string, resourceId: string, at: number) {
  for (const a of where("platform_allocations", (x) => x.organisation_id === orgId && x.resource_id === resourceId && x.ended_at === null)) a.ended_at = at;
}

export type Holding = { reserved: number; in_use: number; preemptible: number };
const held = (h: Holding) => Math.max(h.reserved, h.in_use);
const H = (): Holding => ({ reserved: 0, in_use: 0, preemptible: 0 });

function activeReservations(orgId: string | null = null): Row[] {
  const t = Date.now() / 1000;
  const out: Row[] = [];
  for (const r of where("platform_reservations", (x) => x.status === "active" && (!orgId || x.organisation_id === orgId))) {
    if (r.ends_at <= t) { r.status = "expired"; continue; }
    if (r.starts_at <= t) out.push(r);
  }
  return out;
}

export function holdings(region: string, gpuType: string): Record<string, Holding> {
  const h: Record<string, Holding> = {};
  const get = (o: string) => (h[o] ??= H());
  for (const r of activeReservations()) if (r.region === region && r.gpu_type === gpuType) get(r.organisation_id).reserved += r.gpus;
  for (const a of where("platform_allocations", (x) => x.ended_at === null && x.region === region && x.gpu_type === gpuType)) {
    if (a.preemptible) get(a.organisation_id).preemptible += a.gpus; else get(a.organisation_id).in_use += a.gpus;
  }
  return h;
}

// ------------------------------------------------------------------ contract (products/platform/contract.py)

export const tenantOrder = (orgId: string) => where("platform_orders", (o) => o.organisation_id === orgId && o.kind === "tenant")
  .sort((a, b) => a.created_at - b.created_at)[0] ?? null;
function committedOf(org: Row) {
  const q: Row = {};
  for (const x of where("platform_tenant_quotas", (t) => t.organisation_id === org.id).sort((a, b) => (a.gpu_type < b.gpu_type ? -1 : 1))) q[x.gpu_type] = x.max_gpus;
  return { gpus: org.gpu_quota_total, by_gpu_type: q };
}
function contractTerms(org: Row, order: Row) {
  const d = order.detail ?? {};
  return { organisation_id: org.id, order_ref: order.order_ref, services: sortedStrings(d.services ?? []), skus: sortedStrings(d.skus ?? []),
    tenancy: d.tenancy ?? "shared", connectivity: d.connectivity ?? "connected", sovereign: !!d.sovereign, billing_mode: org.billing_mode,
    committed: committedOf(org) };
}
const termsSha = (t: Row) => sha256(canonical(t));
const signOffOf = (orgId: string, orderId: string) => find("platform_contract_signoffs", (s) => s.organisation_id === orgId && s.order_id === orderId);
const signOffOut = (s: Row | undefined | null) => s ? { id: s.id, signed_by: s.signed_by, signed_at: iso(s.signed_at), terms_sha256: s.terms_sha256,
  signature: s.signature, key_id: s.key_id } : null;
function contractOrderOut(o: Row, org: Row) {
  const d = o.detail ?? {};
  return { id: o.id, order_ref: o.order_ref, status: o.status, created_at: iso(o.created_at), services: sortedStrings(d.services ?? []),
    skus: sortedStrings(d.skus ?? []), tenancy: d.tenancy ?? "shared", connectivity: d.connectivity ?? "connected", sovereign: !!d.sovereign,
    billing_mode: org.billing_mode };
}
function requireTenantOrder(orgId: string): Row {
  const o = tenantOrder(orgId);
  if (!o) deny("not_found", "No contract for this organisation", 404);
  return o;
}

export function tenantQuota(org: Row, gpuType: string): [number, string] {
  const row = find("platform_tenant_quotas", (q) => q.organisation_id === org.id && q.gpu_type === gpuType);
  return row ? [row.max_gpus, gpuType] : [org.gpu_quota_total, "all"];
}

function tenantHeld(orgId: string, gpuType: string | null): number {
  const pools: Record<string, Holding> = {};
  const get = (k: string) => (pools[k] ??= H());
  for (const r of activeReservations(orgId)) if (gpuType === null || r.gpu_type === gpuType) get(`${r.region}|${r.gpu_type}`).reserved += r.gpus;
  for (const a of where("platform_allocations", (x) => x.organisation_id === orgId && x.ended_at === null))
    if (gpuType === null || a.gpu_type === gpuType) get(`${a.region}|${a.gpu_type}`).in_use += a.gpus;
  return Object.values(pools).reduce((n, p) => n + held(p), 0);
}

function quotaDelta(orgId: string, region: string, gpuType: string, gpus: number, kind: string) {
  if (kind === "preemptible") return gpus;
  const h = holdings(region, gpuType)[orgId] ?? H();
  const inUse = h.in_use + h.preemptible;
  if (kind === "reservation") return Math.max(h.reserved + gpus, inUse) - Math.max(h.reserved, inUse);
  return Math.max(h.reserved, inUse + gpus) - Math.max(h.reserved, inUse);
}

const fmtG = (n: number) => String(n);

export function check(org: Row, region: string, gpuType: string, gpus: number, kind = "on_demand"): Row[] {
  const [limit, scope] = tenantQuota(org, gpuType);
  if (tenantHeld(org.id, scope === "all" ? null : gpuType) + quotaDelta(org.id, region, gpuType, gpus, kind) > limit)
    deny("quota_exceeded", `${fmtG(gpus)} ${gpuType} GPUs would exceed the tenant quota of ${limit}`);
  const pool = catRegion(region)!.pools[gpuType] ?? 0;
  const h = holdings(region, gpuType);
  const mine = h[org.id] ?? H();
  const heldTotal = Object.values(h).reduce((n, x) => n + held(x), 0);
  const preTotal = Object.values(h).reduce((n, x) => n + x.preemptible, 0);
  if (kind === "preemptible") {
    if (heldTotal + preTotal + gpus > pool) deny("capacity_unavailable", `No spare ${gpuType} capacity in ${region} for preemptible instances`, 409);
    return [];
  }
  const after = { reserved: mine.reserved + (kind === "reservation" ? gpus : 0), in_use: mine.in_use + (kind === "on_demand" ? gpus : 0), preemptible: 0 };
  const delta = held(after) - held(mine);
  if (heldTotal + delta > pool) deny("capacity_unavailable", `${gpuType} capacity in ${region} is fully held`, 409);
  let overflow = heldTotal + delta + preTotal - pool;
  const victims: Row[] = [];
  if (overflow > 0) {
    const rows = where("platform_allocations", (a) => a.ended_at === null && a.preemptible && a.region === region && a.gpu_type === gpuType)
      .sort((a, b) => b.started_at - a.started_at);
    for (const a of rows) { if (overflow <= 0) break; victims.push(a); overflow -= a.gpus; }
  }
  return victims;
}

function reservedHeadroom(orgId: string, region: string, gpuType: string) {
  const h = holdings(region, gpuType)[orgId] ?? H();
  return h.reserved - h.in_use;
}

// The project's GPU quota, from the one capacity ledger (services.projectLedger, docs/CAPACITY-LEDGER.md).
function requireProjectQuota(project: Row, gpus: number, kind: "cluster" | "workload" | "direct") {
  if (gpus > 0 && !Sv.fits(project, gpus, kind)) deny("quota_exceeded", `${gpus} more GPUs would exceed the project quota of ${project.gpu_quota}`);
}

export function preempt(victims: Row[]) {
  const at = now();
  for (const a of victims) {
    const i = find("platform_instances", (x) => x.id === a.resource_id && x.organisation_id === a.organisation_id);
    if (!i) continue;
    iEnd(i.external_id, "preempted");
    i.status = "preempted"; i.released_at = at;
    a.ended_at = at;
    P.auditAs(i.organisation_id, "system:preemption", "instance.preempt", i.id);
  }
}

// ------------------------------------------------------------------ views

export const BUSY = ["provisioning", "scaling", "upgrading", "rolling_back", "failing_over"];

function clusterOut(c: Row, d: Row, live: Row | null = null, incidents = true) {
  const out: Row = { id: c.id, name: c.name, type: c.type, shape: d.shape, sku_id: d.sku_id, gpu_type: c.gpu_type, nodes: d.node_count,
    gpus: d.node_count * d.gpus_per_node, status: c.status, version: d.version, previous_version: d.previous_version, region: d.region,
    control_plane_region: d.control_plane_region, project_id: d.project_id, created_by: d.created_by, created_at: iso(d.created_at),
    deleted_at: iso(d.deleted_at), ready_in_seconds: null };
  if (live && live.busy_until != null && BUSY.includes(c.status)) out.ready_in_seconds = Math.max(0, Math.ceil(live.busy_until - now()));
  if (live && incidents) {
    out.incidents = (live.incidents ?? []).map((i: Row) => ({ ...i, detected_at: A.pyIso(i.detected_at),
      recovered_at: i.recovered_at ? A.pyIso(i.recovered_at) : null, recovery_seconds: i.recovered_at ? i.recovered_at - i.detected_at : null }));
    out.failed_nodes = live.failed_nodes ?? 0;
  }
  return out;
}

// A cluster's state from the ClusterAdapter (refreshed into the row for a managed cluster) and the seconds until the
// operation under way ends (routes.py readiness).
export function readiness(c: Row): [string, number | null] {
  const d = find("platform_clusters", (x) => x.cluster_id === c.id && x.organisation_id === c.organisation_id);
  if (!d || c.status === "deleted") return [c.status, null];
  const live = refresh(c, d);
  if (live.busy_until == null || !BUSY.includes(c.status)) return [c.status, null];
  return [c.status, Math.max(0, Math.ceil(live.busy_until - now()))];
}

export const etaText = (seconds: number | null) => (seconds === null ? "" : `ready in about ${Math.max(1, Math.ceil(seconds / 60))} min`);

export function refresh(c: Row, d: Row): Row {
  const live = cStatus(d.external_id);
  c.status = live.status;
  if (live.status !== "deleted") {
    d.version = live.version; d.previous_version = live.previous_version;
    d.region = live.region; d.control_plane_region = live.control_plane_region;
  }
  return live;
}

const instanceOut = (i: Row) => ({ id: i.id, name: i.name, sku_id: i.sku_id, kind: i.kind, pricing: i.pricing, gpu_type: i.gpu_type, gpus: i.gpus,
  region: i.region, status: i.status, created_by: i.created_by, launched_at: iso(i.launched_at), released_at: iso(i.released_at) });
const reservationOut = (r: Row) => ({ id: r.id, region: r.region, gpu_type: r.gpu_type, gpus: r.gpus, months: r.months, starts_at: iso(r.starts_at),
  ends_at: iso(r.ends_at), status: r.status, created_by: r.created_by });
const orderOut = (o: Row) => ({ id: o.id, order_ref: o.order_ref, kind: o.kind, status: o.status, organisation_id: o.organisation_id, detail: o.detail,
  created_by: o.created_by, created_at: iso(o.created_at) });
const entitlementOut = (e: Row) => ({ id: e.id, sku_id: e.sku_id, region: e.region, order_id: e.order_id, status: e.status, created_at: iso(e.created_at) });
const policyOut = (p: Row | undefined) => (p ? { scope: p.project_id === null ? "organisation" : "project", project_id: p.project_id,
  sovereign: p.sovereign, country: p.country, control_plane_region: p.control_plane_region, set_by: p.set_by, set_at: iso(p.set_at) } : null);
const evidenceOut = (e: Row) => ({ id: e.id, kind: e.kind, status: e.status, detail: e.detail, created_by: e.created_by, created_at: iso(e.created_at) });
const enclaveOut = (e: Row) => ({ id: e.id, name: e.name, sku_id: e.sku_id, region: e.region, status: e.status, created_by: e.created_by,
  created_at: iso(e.created_at), deleted_at: iso(e.deleted_at) });
const runOut = (r: Row) => ({ id: r.id, organisation_id: r.organisation_id, period_start: A.pyIso(r.period_start), period_end: A.pyIso(r.period_end),
  status: r.status, tolerance_pct: r.tolerance_pct, checks: r.checks, created_at: iso(r.created_at) });

function setPolicy(orgId: string, projectId: string | null, body: Row, actor: string): Row {
  const cp = body.control_plane_region || (cat.regions as Row[]).find((r) => r.country === SOVEREIGN && r.sovereign_eligible && r.status === "active")!.id;
  const region = catRegion(cp);
  if (!region || region.country !== SOVEREIGN || !region.sovereign_eligible)
    deny("sovereignty_violation", "The control plane of a sovereign tenant must be in an Australian region", 422);
  let p = find("platform_sovereignty", (x) => x.organisation_id === orgId && x.project_id === projectId);
  if (!p) p = insert("platform_sovereignty", { id: uuid(), organisation_id: orgId, project_id: projectId, country: "AU", control_plane_region: cp, set_by: actor });
  Object.assign(p, { sovereign: body.sovereign, control_plane_region: cp, set_by: actor, set_at: stamp() });
  return p;
}

// ------------------------------------------------------------------ reconciliation (F.5, C.6)

const pct = (a: number, b: number) => (a === b ? 0 : (Math.abs(a - b) / Math.max(Math.abs(a), Math.abs(b))) * 100);
const ledgerEvents = (orgId: string, start: number, end: number) =>
  where("usage_events", (e) => e.organisation_id === orgId && e.ts_start >= start && e.ts_start < end);

function shadowInvoice(orgId: string, start: number, end: number) {
  const events = ledgerEvents(orgId, start, end);
  const rated: Record<string, Row> = {};
  for (const r of where("rated_usage", (r) => r.organisation_id === orgId)) rated[r.event_id] = r;
  const bySku: Record<string, Row> = {};
  for (const e of events) {
    const row = (bySku[e.sku] ??= { sku: e.sku, quantity: 0, unit: e.unit, amount: 0, pending_events: 0 });
    row.quantity += Number(e.quantity);
    const r = rated[e.event_id];
    if (!r) row.pending_events++; else row.amount += Number(r.amount);
  }
  const total = Object.values(bySku).reduce((n, r) => n + r.amount, 0);
  const lines = sortedStrings(Object.keys(bySku)).map((k) => ({ ...bySku[k], quantity: dec(bySku[k].quantity), amount: dec(bySku[k].amount) }));
  return { organisation_id: orgId, period_start: A.pyIso(start), period_end: A.pyIso(end), currency: "USD", lines, total: dec(total),
    pending_events: Object.values(bySku).reduce((n, r) => n + r.pending_events, 0) };
}

// The one tolerance rule of the reconciliation and the invoice check (reconciliation.py within).
const within = (ours: number, theirs: number): [number, boolean] => { const p = pct(ours, theirs); return [p, p <= TOLERANCE]; };
const cents = (x: number) => Math.floor(Math.abs(x) * 100 + 0.5 + 1e-9) / 100 * Math.sign(x || 1);

const item = (key: string, ours: number, theirs: number) => {
  const [p, ok] = within(ours, theirs);
  return { key, ledger: dec(ours), other: dec(theirs), difference_pct: round(p, 4), within_tolerance: ok } as Row;
};

function reconcileOrg(org: Row, start: number, end: number): Row {
  const events = ledgerEvents(org.id, start, end);
  const ledgerQty: Record<string, number> = {}, billedQty: Record<string, number> = {};
  for (const e of events) ledgerQty[e.sku] = (ledgerQty[e.sku] ?? 0) + Number(e.quantity);
  for (const r of A.ratedLines(org.id, start, end))
    if (r.line.organisation_id === org.id && start <= r.line.ts_start && r.line.ts_start < end) billedQty[r.line.sku] = (billedQty[r.line.sku] ?? 0) + r.line.quantity;
  const check1 = sortedStrings(new Set([...Object.keys(ledgerQty), ...Object.keys(billedQty)])).map((s) => item(s, ledgerQty[s] ?? 0, billedQty[s] ?? 0));
  const expected: Record<string, number> = {};
  for (const a of where("platform_allocations", (x) => x.organisation_id === org.id)) {
    const s0 = Math.max(a.started_at, start), s1 = Math.min(a.ended_at ?? end, end);
    expected[a.resource_id] = (expected[a.resource_id] ?? 0) + Math.max(0, s1 - s0) * a.gpus;
  }
  const metered: Record<string, number> = {};
  for (const e of events) if (e.resource_id in expected && e.meter === "gpu_seconds") metered[e.resource_id] = (metered[e.resource_id] ?? 0) + Number(e.quantity);
  const check2 = sortedStrings(Object.keys(expected)).map((rid) => item(rid, metered[rid] ?? 0, expected[rid]));
  const shadow = shadowInvoice(org.id, start, end);
  const invoice = issueInvoice(org.id, start, end);
  const check3 = [item("total", Number(shadow.total), Number(invoice.total))];
  if (shadow.pending_events) { check3[0].within_tolerance = false; check3[0].note = `${shadow.pending_events} ledger events have no rated line yet`; }
  const checks = { ledger_vs_billing: check1, ledger_vs_inventory: check2, shadow_vs_invoice: check3, invoice_id: invoice.invoice_id };
  const ok = [...check1, ...check2, ...check3].every((i) => i.within_tolerance);
  let run = find("platform_reconciliation_runs", (r) => r.organisation_id === org.id && r.period_start === start && r.period_end === end);
  if (!run) run = insert("platform_reconciliation_runs", { id: uuid(), organisation_id: org.id, period_start: start, period_end: end });
  Object.assign(run, { status: ok ? "reconciled" : "mismatch", tolerance_pct: TOLERANCE, checks, created_at: stamp() });
  return run;
}

function dayWindow(dayStartTs: number): [number, number] { return [dayStartTs, dayStartTs + 86400]; }

function runDaily(day: number | null = null, orgIds: string[] | null = null, start: number | null = null, end: number | null = null): Row[] {
  if (start === null || end === null) [start, end] = dayWindow(day ?? (Math.floor(Date.now() / 86400000) - 1) * 86400);
  Sv.ledgerRun(orgIds, start, end);
  return tbl("organisations").filter((o) => !orgIds || orgIds.length === 0 || orgIds.includes(o.id)).map((o) => reconcileOrg(o, start!, end!));
}

function invoiceCheck(org: Row, start: number, end: number) {
  const projects = new Set(where("projects", (p) => p.organisation_id === org.id).map((p) => p.id));
  const rep = Sv.usageReport(org, projects, start, end);
  const consoleTotal = cents(Number(rep.totals.amount ?? 0));
  const invoice = issueInvoice(org.id, start, end);
  const invoiceTotal = cents(Number(invoice.total));
  const diff = cents(Math.abs(consoleTotal - invoiceTotal));
  const [p, ok] = within(consoleTotal, invoiceTotal);
  return { organisation_id: org.id, period_start: A.pyIso(start), period_end: A.pyIso(end), console_total: consoleTotal, invoice_total: invoiceTotal,
    invoice_id: invoice.invoice_id, difference: diff, difference_pct: round(p, 4), tolerance_pct: TOLERANCE,
    tolerance_amount: cents(Math.max(consoleTotal, invoiceTotal) * TOLERANCE / 100), matches: ok, pending_lines: rep.totals.pending_lines };
}

// ------------------------------------------------------------------ routes

const NAME = "^[a-z0-9][a-z0-9-]*$";
const dt: Schema = (v, loc, errs) => {
  const t = typeof v === "string" ? parseTime(v) : null;
  if (t === null) { errs.push({ type: "datetime_from_date_parsing", loc, msg: "Input should be a valid datetime or date, invalid character in year", input: v, ctx: { error: "invalid character in year" } }); return undefined; }
  return t;
};
const dateS: Schema = (v, loc, errs) => {
  const t = typeof v === "string" && /^\d{4}-\d{2}-\d{2}$/.test(v) ? parseTime(v) : null;
  if (t === null) { errs.push({ type: "date_from_datetime_parsing", loc, msg: "Input should be a valid date or datetime, invalid character in year", input: v, ctx: { error: "invalid character in year" } }); return undefined; }
  return t;
};
const ClusterIn = obj({ name: str({ min: 2, max: 40, pattern: NAME }), shape: str(), region: opt(str()), version: opt(str()), nodes: opt(int({ ge: 1 })) });
const ScaleIn = obj({ nodes: int({ ge: 1 }) });
const UpgradeIn = obj({ version: str() });
const FailoverIn = obj({ region: str() });
const InstanceIn = obj({ name: str({ min: 2, max: 40, pattern: NAME }), sku_id: str(), region: opt(str()) });
const ReservationIn = obj({ region: opt(str()), gpu_type: str(), gpus: int({ gt: 0, le: 1024 }), months: int({ ge: 1, le: 12 }),
  start_month: opt(str({ pattern: "^\\d{4}-(0[1-9]|1[0-2])$" })) });
const QuotaIn = obj({ quotas: dict(int()) });
const OrderIn = obj({ order_ref: str({ min: 3, max: 80 }), customer_name: str({ min: 2, max: 120 }), admin_email: str(),
  billing_mode: def(str({ pattern: "^(usage|contract)$" }), "usage"), gpu_quota_total: def(int({ ge: 0 }), 0), skus: { s: list(str()), factory: () => [] },
  services: { s: list(str()), factory: () => [] }, sovereign: def(bool(), false),
  tenancy: def(str({ pattern: "^(shared|dedicated)$" }), "shared"), connectivity: def(str({ pattern: "^(connected|airgapped)$" }), "connected") });
const PurchaseIn = obj({ sku_id: str(), region: opt(str()), order_ref: opt(str()) });
const SovereigntyIn = obj({ sovereign: def(bool(), true), control_plane_region: opt(str()) });
const EnclaveIn = obj({ name: str({ min: 2, max: 40, pattern: NAME }), sku_id: def(str(), "enclave-h100"), region: opt(str()) });
const ReconcileIn = obj({ day: opt(dateS), start: { s: (v: any, l: any, e: any) => (v === null ? null : dt(v, l, e)), default: null, alias: "from" },
  end: { s: (v: any, l: any, e: any) => (v === null ? null : dt(v, l, e)), default: null, alias: "to" }, organisation_ids: opt(list(str())) });
const InvoiceIn = obj({ organisation_id: str(), start: { s: dt, alias: "from" }, end: { s: dt, alias: "to" } });
const DrillIn = obj({ cluster_id: opt(str()), region: opt(str()) });

const user = (r: Req) => P.currentUser(r);
const versionT = (v: string) => v.split(".").map(Number);
const versionLe = (a: string, b: string) => { const x = versionT(a), y = versionT(b); for (let i = 0; i < Math.max(x.length, y.length); i++) { const p = x[i] ?? -1, q = y[i] ?? -1; if (p !== q) return p < q; } return true; };

function getCluster(u: Row, clusterId: string, projectId: string): [Row, Row] {
  const d = find("platform_clusters", (x) => x.cluster_id === clusterId && x.organisation_id === u.organisation_id && x.project_id === projectId);
  if (!d) deny("not_found", "Cluster not found", 404);
  return [byId("clusters", d.cluster_id)!, d];
}
function requireReady(c: Row, allowed = ["ready"]) { if (!allowed.includes(c.status)) deny("cluster_busy", `The cluster is ${c.status}`, 409); }
function clusterForChange(u: Row, clusterId: string, projectId: string): [Row, Row, Row] {
  const [c, d] = getCluster(u, clusterId, projectId);
  const project = P.require(u, projectId, "create", c.type === "kubernetes" ? "k8s" : "slurm");
  if (c.status === "deleted") deny("not_found", "Cluster not found", 404);
  refresh(c, d);
  return [project, c, d];
}
function periodQ(r: Req): [number, number] {
  const start = r.q("from", dt), end = r.q("to", dt);
  return [start, end];
}
function period(start: number, end: number): [number, number] {
  if (start >= end || end - start > 62 * 86400) deny("invalid_request", "The period must be positive and at most 62 days", 422);
  return [start, end];
}
function confidential() {
  if (!CONFIDENTIAL_AI_AVAILABLE) deny("not_available", "Confidential AI is not available yet: it waits on the partner's general availability", 503);
}
const pq = (r: Req) => r.q("project_id");
const boolQ = (r: Req, name: string) => r.q(name, bool(), false);

export function register(R: Router) {
  const B = "/v1/platform";
  R.get(`${B}/catalogue`, (r) => {
    user(r);
    const product = r.q("product", str(), null), region = r.q("region", str(), null), retired = boolQ(r, "include_retired");
    r.check();
    const skus = (cat.skus as Row[]).filter((s) => (retired || s.status !== "retired") && (product === null || s.product === product) &&
      (region === null || s.regions.includes(region))).map((s) => ({ ...skuDump(s), gpus_held: gpusHeld(s) }));
    return { version: cat.version, checksum: cat.checksum, currency: cat.currency, changelog: cat.changelog, skus,
      cluster_shapes: cat.cluster_shapes, kubernetes_versions: cat.kubernetes_versions, sla_documents: cat.sla_documents };
  });
  R.get(`${B}/regions`, (r) => {
    user(r);
    return { default_region: cat.default_region, regions: (cat.regions as Row[]).map((x) => {
      const { pools, ...rest } = x;
      return { ...rest, gpu_types: sortedStrings(Object.keys(pools)) };
    }) };
  });
  R.post(`${B}/clusters`, (r) => {
    const u = user(r);
    const projectId = pq(r);
    const body = r.body(ClusterIn); r.check();
    const shape = catShape(body.shape);
    if (!shape) deny("invalid_request", `Unknown cluster shape ${body.shape}`, 422);
    const service = shape.type === "kubernetes" ? "k8s" : "slurm";
    const project = P.require(u, projectId, "create", service);
    const sku = catSku(shape.sku)!;
    const nodes = body.nodes || shape.nodes;
    if (!(shape.min_nodes <= nodes && nodes <= shape.max_nodes)) deny("invalid_request", `${shape.id} takes ${shape.min_nodes} to ${shape.max_nodes} nodes`, 422);
    const version = body.version || cat.kubernetes_versions.default;
    if (!cat.kubernetes_versions.supported.includes(version)) deny("invalid_request", `Version ${version} is not supported`, 422);
    if (find("clusters", (c) => c.organisation_id === u.organisation_id && c.name === body.name && c.status !== "deleted"))
      deny("already_exists", "A cluster with this name exists", 409);
    const [region, cp] = place(u.organisation_id, project.id, body.region, sku);
    requireProjectQuota(project, nodes * shape.gpus_per_node, "cluster");
    const org = byId("organisations", u.organisation_id)!;
    preempt(check(org, region, shape.gpu_type, nodes * shape.gpus_per_node));
    const c = insert("clusters", { id: uuid(), organisation_id: org.id, name: body.name, type: shape.type, gpu_type: shape.gpu_type,
      gpu_count: nodes * shape.gpus_per_node, status: "provisioning", rafay_cluster_id: null });
    const ext = cCreate(org.id, c.id, { project_id: project.id, service_key: service, billing_sku: sku.billing_sku, gpu_type: shape.gpu_type,
      gpus_per_node: shape.gpus_per_node, nodes, region, control_plane_region: cp, version });
    c.rafay_cluster_id = ext;
    const d = insert("platform_clusters", { cluster_id: c.id, organisation_id: org.id, project_id: project.id, shape: shape.id, sku_id: sku.id,
      region, control_plane_region: cp, version, previous_version: null, node_count: nodes, gpus_per_node: shape.gpus_per_node, external_id: ext,
      created_by: u.email, created_at: stamp(), deleted_at: null });
    allocate(org.id, project.id, "cluster", c.id, region, shape.gpu_type, nodes * shape.gpus_per_node, sku.billing_sku, now());
    insert("project_clusters", { project_id: project.id, cluster_id: c.id, namespace: project.name });
    P.audit(u, "cluster.create", c.id, { after: { shape: shape.id, nodes, region, version } });
    return clusterOut(c, d);
  }, 201);
  R.get(`${B}/clusters`, (r) => {
    const u = user(r);
    const projectId = pq(r), incl = boolQ(r, "include_deleted"); r.check();
    const [project] = P.requireAny(u, projectId, "read", CLUSTER_SERVICES);
    const out: Row[] = [];
    for (const d of where("platform_clusters", (x) => x.organisation_id === u.organisation_id && x.project_id === project.id).sort((a, b) => a.created_at - b.created_at)) {
      const c = byId("clusters", d.cluster_id)!;
      const live = c.status !== "deleted" ? refresh(c, d) : null;
      if (incl || c.status !== "deleted") out.push(clusterOut(c, d, live, false));
    }
    return { items: out };
  });
  R.get(`${B}/clusters/{cluster_id}`, (r) => {
    const u = user(r);
    const projectId = pq(r); r.check();
    P.requireAny(u, projectId, "read", CLUSTER_SERVICES);
    const [c, d] = getCluster(u, r.params.cluster_id, projectId);
    const live = c.status !== "deleted" ? refresh(c, d) : { incidents: [] };
    return clusterOut(c, d, live);
  });
  R.post(`${B}/clusters/{cluster_id}/scale`, (r) => {
    const u = user(r);
    const projectId = pq(r); const body = r.body(ScaleIn); r.check();
    const [project, c, d] = clusterForChange(u, r.params.cluster_id, projectId);
    requireReady(c);
    const shape = catShape(d.shape)!;
    if (!(shape.min_nodes <= body.nodes && body.nodes <= shape.max_nodes)) deny("invalid_request", `${shape.id} takes ${shape.min_nodes} to ${shape.max_nodes} nodes`, 422);
    if (body.nodes === d.node_count) return clusterOut(c, d);
    const org = byId("organisations", u.organisation_id)!;
    if (body.nodes > d.node_count) {
      requireProjectQuota(project, (body.nodes - d.node_count) * d.gpus_per_node, "cluster");
      preempt(check(org, d.region, c.gpu_type, (body.nodes - d.node_count) * d.gpus_per_node));
    }
    cScale(d.external_id, body.nodes);
    const at = now();
    endAllocation(org.id, c.id, at);
    allocate(org.id, project.id, "cluster", c.id, d.region, c.gpu_type, body.nodes * d.gpus_per_node, catSku(d.sku_id)!.billing_sku, at);
    const before = d.node_count;
    d.node_count = body.nodes; c.gpu_count = body.nodes * d.gpus_per_node;
    refresh(c, d);
    P.audit(u, "cluster.scale", c.id, { before: { nodes: before }, after: { nodes: body.nodes } });
    return clusterOut(c, d);
  });
  R.post(`${B}/clusters/{cluster_id}/upgrade`, (r) => {
    const u = user(r);
    const projectId = pq(r); const body = r.body(UpgradeIn); r.check();
    const [, c, d] = clusterForChange(u, r.params.cluster_id, projectId);
    requireReady(c, ["ready", "upgrade_failed"]);
    if (!cat.kubernetes_versions.supported.includes(body.version)) deny("invalid_request", `Version ${body.version} is not supported`, 422);
    if (versionLe(body.version, d.version)) deny("invalid_request", "Upgrades go to a newer version; use rollback to go back", 422);
    cUpgrade(d.external_id, body.version);
    const before = d.version;
    refresh(c, d);
    P.audit(u, "cluster.upgrade", c.id, { before: { version: before }, after: { version: body.version } });
    return clusterOut(c, d);
  });
  R.post(`${B}/clusters/{cluster_id}/rollback`, (r) => {
    const u = user(r);
    const projectId = pq(r); r.check();
    const [, c, d] = clusterForChange(u, r.params.cluster_id, projectId);
    requireReady(c, ["ready", "upgrade_failed"]);
    if (c.status === "ready" && !d.previous_version) deny("invalid_request", "There is no previous version to roll back to", 409);
    cRollback(d.external_id);
    const before = d.version;
    refresh(c, d);
    P.audit(u, "cluster.rollback", c.id, { before: { version: before } });
    return clusterOut(c, d);
  });
  R.post(`${B}/clusters/{cluster_id}/failover`, (r) => {
    const u = user(r);
    const projectId = pq(r); const body = r.body(FailoverIn); r.check();
    const [project, c, d] = clusterForChange(u, r.params.cluster_id, projectId);
    requireReady(c, ["ready", "degraded", "unavailable", "upgrade_failed"]);
    if (body.region === d.region) deny("invalid_request", "The cluster is already in that region", 422);
    const sku = catSku(d.sku_id)!;
    const [region] = place(u.organisation_id, project.id, body.region, sku);
    const org = byId("organisations", u.organisation_id)!;
    preempt(check(org, region, c.gpu_type, d.node_count * d.gpus_per_node));
    const before = d.region;
    cFailover(d.external_id, region);
    const at = now();
    endAllocation(org.id, c.id, at);
    allocate(org.id, project.id, "cluster", c.id, region, c.gpu_type, d.node_count * d.gpus_per_node, sku.billing_sku, at);
    refresh(c, d);
    P.audit(u, "cluster.failover", c.id, { before: { region: before }, after: { region } });
    return clusterOut(c, d);
  });
  R.del(`${B}/clusters/{cluster_id}`, (r) => {
    const u = user(r);
    const projectId = pq(r); r.check();
    const [c, d] = getCluster(u, r.params.cluster_id, projectId);
    P.require(u, projectId, "create", c.type === "kubernetes" ? "k8s" : "slurm");
    if (c.status !== "deleted") {
      cDelete(d.external_id);
      endAllocation(u.organisation_id, c.id, now());
      remove("project_clusters", (pc) => pc.project_id === projectId && pc.cluster_id === c.id);
      c.status = "deleted"; d.deleted_at = stamp();
      P.audit(u, "cluster.delete", c.id);
    }
    return clusterOut(c, d);
  });

  // instances
  R.post(`${B}/instances`, (r) => {
    const u = user(r);
    const projectId = pq(r); const body = r.body(InstanceIn); r.check();
    const project = P.require(u, projectId, "create", INSTANCE_SERVICE);
    const sku = catSku(body.sku_id);
    if (!sku || !["gpu_instance", "vm_instance"].includes(sku.product) || sku.status === "retired") deny("invalid_request", `Unknown instance SKU ${body.sku_id}`, 422);
    const [region] = place(u.organisation_id, project.id, body.region, sku);
    const org = byId("organisations", u.organisation_id)!;
    const gpus = gpusHeld(sku);
    requireProjectQuota(project, gpus, "direct");
    if (sku.pricing === "reserved" && reservedHeadroom(org.id, region, sku.gpu_type) < gpus)
      deny("no_reservation", `Reserved SKUs need a reservation with free ${sku.gpu_type} GPUs in ${region}`, 409);
    preempt(check(org, region, sku.gpu_type, gpus, sku.pricing === "preemptible" ? "preemptible" : "on_demand"));
    const i = insert("platform_instances", { id: uuid(), organisation_id: org.id, project_id: project.id, name: body.name, sku_id: sku.id, kind: sku.kind,
      pricing: sku.pricing, gpu_type: sku.gpu_type, gpus, region, status: "running", external_id: null, created_by: u.email, launched_at: now(), released_at: null });
    i.external_id = iLaunch(org.id, project.id, i.id, { sku: sku.id, kind: sku.kind, gpu_type: sku.gpu_type, gpus: sku.gpus, gpu_fraction: sku.gpu_fraction,
      region, billing_sku: sku.billing_sku, pricing: sku.pricing });
    i.launched_at = now();
    allocate(org.id, project.id, "instance", i.id, region, sku.gpu_type, gpus, sku.billing_sku, i.launched_at, sku.pricing === "preemptible");
    P.audit(u, "instance.launch", i.id, { after: { sku: sku.id, region } });
    return instanceOut(i);
  }, 201);
  R.get(`${B}/instances`, (r) => {
    const u = user(r);
    const projectId = pq(r); r.check();
    const project = P.require(u, projectId, "read", INSTANCE_SERVICE);
    return { items: where("platform_instances", (i) => i.organisation_id === u.organisation_id && i.project_id === project.id)
      .sort((a, b) => a.launched_at - b.launched_at).map(instanceOut) };
  });
  const getInstance = (u: Row, projectId: string, id: string) => {
    const i = find("platform_instances", (x) => x.id === id && x.organisation_id === u.organisation_id && x.project_id === projectId);
    if (!i) deny("not_found", "Instance not found", 404);
    return i;
  };
  R.get(`${B}/instances/{instance_id}`, (r) => {
    const u = user(r);
    const projectId = pq(r); r.check();
    P.require(u, projectId, "read", INSTANCE_SERVICE);
    return instanceOut(getInstance(u, projectId, r.params.instance_id));
  });
  R.del(`${B}/instances/{instance_id}`, (r) => {
    const u = user(r);
    const projectId = pq(r); r.check();
    P.require(u, projectId, "create", INSTANCE_SERVICE);
    const i = getInstance(u, projectId, r.params.instance_id);
    if (i.status === "running") {
      iEnd(i.external_id, "released");
      i.status = "released"; i.released_at = now();
      endAllocation(u.organisation_id, i.id, i.released_at);
      P.audit(u, "instance.release", i.id);
    }
    return instanceOut(i);
  });

  // reservations and quotas
  R.post(`${B}/reservations`, (r) => {
    const u = user(r);
    const body = r.body(ReservationIn); r.check();
    P.requireOrgAdmin(u);
    const [region] = place(u.organisation_id, null, body.region);
    if (!(body.gpu_type in catRegion(region)!.pools)) deny("not_offered_in_region", `No ${body.gpu_type} pool in ${region}`, 422);
    const org = byId("organisations", u.organisation_id)!;
    preempt(check(org, region, body.gpu_type, body.gpus, "reservation"));
    let start = Date.now() / 1000;
    if (body.start_month) {
      const [y, m] = body.start_month.split("-").map(Number);
      const d = new Date(start * 1000);
      const ahead = (y * 12 + m - 1) - (d.getUTCFullYear() * 12 + d.getUTCMonth());
      if (ahead < 0 || ahead > 12) deny("invalid_request", "start_month must be this month or one of the next 12", 422);
      if (ahead > 0) start = Date.UTC(y, m - 1, 1) / 1000;
    }
    const res = insert("platform_reservations", { id: uuid(), organisation_id: org.id, region, gpu_type: body.gpu_type, gpus: body.gpus, months: body.months,
      starts_at: start, ends_at: start + 30 * body.months * 86400, status: "active", created_by: u.email, created_at: stamp() });
    P.audit(u, "reservation.create", res.id, { after: { region, gpu_type: body.gpu_type, gpus: body.gpus, months: body.months, starts_at: iso(start) } });
    return reservationOut(res);
  }, 201);
  R.get(`${B}/reservations`, (r) => {
    const u = user(r);
    P.requireOrgAdmin(u);
    activeReservations(u.organisation_id);
    return { items: where("platform_reservations", (x) => x.organisation_id === u.organisation_id).sort((a, b) => a.created_at - b.created_at).map(reservationOut) };
  });
  R.get(`${B}/capacity`, (r) => {
    const u = user(r);
    P.requireOrgAdmin(u);
    const org = byId("organisations", u.organisation_id)!;
    const pools: Row[] = [];
    for (const reg of cat.regions as Row[]) for (const g of sortedStrings(Object.keys(reg.pools))) {
      const h = holdings(reg.id, g)[org.id] ?? H();
      if (h.reserved || h.in_use || h.preemptible) pools.push({ region: reg.id, gpu_type: g, reserved: h.reserved, in_use: h.in_use, preemptible: h.preemptible, held: held(h) });
    }
    const quotas: Row = {};
    for (const q of where("platform_tenant_quotas", (x) => x.organisation_id === org.id)) quotas[q.gpu_type] = q.max_gpus;
    return { gpu_quota_total: org.gpu_quota_total, quotas_by_gpu_type: quotas, held_total: tenantHeld(org.id, null), pools };
  });

  // marketplace
  R.get(`${B}/marketplace`, (r) => {
    user(r);
    return { catalogue_version: cat.version, items: (cat.skus as Row[]).filter((s) => s.product === "marketplace" && s.status === "active").map(skuDump) };
  });
  R.post(`${B}/marketplace/purchases`, (r) => {
    const u = user(r);
    const body = r.body(PurchaseIn); r.check();
    P.requireOrgAdmin(u);
    const sku = catSku(body.sku_id);
    if (!sku || sku.product !== "marketplace" || sku.status !== "active") deny("invalid_request", `Unknown marketplace SKU ${body.sku_id}`, 422);
    const [region] = place(u.organisation_id, null, body.region || sku.regions[0], sku);
    const ref = body.order_ref || `mkt-${hexToken(6)}`;
    const existing = find("platform_orders", (o) => o.order_ref === ref);
    if (existing) {
      if (existing.organisation_id !== u.organisation_id) deny("already_exists", "Order reference in use", 409);
      const ent = find("platform_marketplace_entitlements", (e) => e.order_id === existing.id)!;
      return { order: orderOut(existing), entitlement: entitlementOut(ent) };
    }
    const order = insert("platform_orders", { id: uuid(), organisation_id: u.organisation_id, order_ref: ref, kind: "marketplace", status: "completed",
      created_by: u.email, created_at: stamp(), detail: { sku_id: sku.id, partner: sku.partner, region, list_price: sku.list_price, catalogue_version: cat.version } });
    const ent = insert("platform_marketplace_entitlements", { id: uuid(), organisation_id: u.organisation_id, sku_id: sku.id, region, order_id: order.id,
      status: "active", created_by: u.email, created_at: stamp() });
    pbilling().subscriptions.push({ tenant_id: u.organisation_id, sku: sku.billing_sku, monthly_price: sku.list_price, order_id: order.id });
    P.audit(u, "marketplace.purchase", order.id, { after: { sku: sku.id, region } });
    return { order: orderOut(order), entitlement: entitlementOut(ent) };
  }, 201);
  R.get(`${B}/marketplace/entitlements`, (r) => {
    const u = user(r);
    return { items: where("platform_marketplace_entitlements", (e) => e.organisation_id === u.organisation_id).map(entitlementOut) };
  });
  // contract (products/platform/contract.py)
  R.get(`${B}/contract`, (r) => {
    const u = user(r);
    P.requireOrgAdmin(u);
    const org = byId("organisations", u.organisation_id)!;
    const order = tenantOrder(org.id);
    const reserved: Record<string, number> = {};
    for (const x of activeReservations(org.id)) reserved[`${x.region}|${x.gpu_type}`] = (reserved[`${x.region}|${x.gpu_type}`] ?? 0) + x.gpus;
    const pools: Row[] = [];
    for (const reg of cat.regions as Row[]) for (const g of sortedStrings(Object.keys(reg.pools))) {
      const h = holdings(reg.id, g)[org.id] ?? H();
      if (h.reserved || h.in_use || h.preemptible) pools.push({ region: reg.id, gpu_type: g, reserved: h.reserved, in_use: h.in_use, preemptible: h.preemptible, held: held(h) });
    }
    const heldBy: Record<string, number> = {};
    for (const a of where("platform_allocations", (x) => x.organisation_id === org.id && x.ended_at === null)) heldBy[a.project_id] = (heldBy[a.project_id] ?? 0) + a.gpus;
    const projects = where("projects", (p) => p.organisation_id === org.id).sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
    const allocated = projects.reduce((n, p) => n + (p.gpu_quota ?? 0), 0);
    const [inUseTotal, inUseProjects] = Sv.organisationInUse(org.id);
    return {
      order: order ? contractOrderOut(order, org) : null,
      committed: committedOf(org),
      reserved: { gpus: Object.values(reserved).reduce((n, x) => n + x, 0),
        pools: sortedStrings(Object.keys(reserved)).map((k) => ({ region: k.split("|")[0], gpu_type: k.split("|")[1], gpus: reserved[k] })) },
      allocated_to_projects: { gpus: allocated, projects: projects.map((p) => ({ id: p.id, name: p.name, gpu_quota: p.gpu_quota, held: round(heldBy[p.id] ?? 0, 2) })) },
      unallocated: org.gpu_quota_total - allocated,
      // one ledger (docs/CAPACITY-LEDGER.md): per project max(cluster, workloads) + direct; `pools` is the regional pool view
      in_use: { gpus: inUseTotal, projects: inUseProjects, pools },
      sign_off: order ? signOffOut(signOffOf(org.id, order.id)) : null,
    };
  });
  R.post(`${B}/contract/accept`, (r) => {
    const u = user(r);
    P.requireOrgAdmin(u);
    const org = byId("organisations", u.organisation_id)!;
    const order = requireTenantOrder(org.id);
    const digest = termsSha(contractTerms(org, order));
    const existing = signOffOf(org.id, order.id);
    if (existing) {
      if (existing.terms_sha256 !== digest) deny("terms_changed", "The contract terms changed after they were signed", 409);
      return signOffOut(existing);
    }
    const at = stamp();
    const [text, signature, key] = signPayload({ organisation_id: org.id, order_id: order.id, order_ref: order.order_ref, terms_sha256: digest,
      signed_by: u.email, signed_at: iso(at) });
    const s = insert("platform_contract_signoffs", { id: uuid(), organisation_id: org.id, order_id: order.id, signed_by: u.email, signed_at: at,
      terms_sha256: digest, payload: text, signature, key_id: key });
    P.audit(u, "contract.accept", s.id, { order_id: order.id });
    return signOffOut(s);
  });
  R.post(`${B}/contract/verify`, (r) => {
    const u = user(r);
    P.requireOrgAdmin(u);
    const org = byId("organisations", u.organisation_id)!;
    const order = requireTenantOrder(org.id);
    const s = signOffOf(org.id, order.id);
    if (!s) return { valid: false, reason: "not_signed", signature_valid: false, terms_match: false };
    let signed: Row = {};
    try { signed = JSON.parse(s.payload); } catch { /* an unreadable payload does not verify */ }
    const history = keyHistory();
    const known = history.some((k) => k.key_id === s.key_id);
    const signatureValid = known && verifyWith(s.key_id, s.payload, s.signature) && signed.terms_sha256 === s.terms_sha256;
    const termsMatch = s.terms_sha256 === termsSha(contractTerms(org, order));
    const reason = signatureValid && termsMatch ? null : !known ? "unknown_key" : !signatureValid ? "signature_invalid" : "terms_changed";
    const status = history.find((k) => k.key_id === s.key_id)?.status ?? "unknown";
    return { valid: signatureValid && termsMatch, reason, signature_valid: signatureValid, terms_match: termsMatch, key_id: s.key_id,
      key_status: status, key_history: history, signed_at: iso(s.signed_at) };
  });
  R.get(`${B}/orders`, (r) => {
    const u = user(r);
    P.requireOrgAdmin(u);
    return { items: where("platform_orders", (o) => o.organisation_id === u.organisation_id).sort((a, b) => a.created_at - b.created_at).map(orderOut) };
  });

  // sovereignty
  R.get(`${B}/sovereignty`, (r) => {
    const u = user(r);
    return { items: where("platform_sovereignty", (p) => p.organisation_id === u.organisation_id).map(policyOut) };
  });
  R.put(`${B}/projects/{project_id}/sovereignty`, (r) => {
    const u = user(r);
    const body = r.body(SovereigntyIn); r.check();
    P.requireOrgAdmin(u);
    const project = P.getProject(u, r.params.project_id);
    const p = setPolicy(u.organisation_id, project.id, body, u.email);
    P.audit(u, "sovereignty.set", project.id, { after: { sovereign: body.sovereign, control_plane_region: p.control_plane_region } });
    return policyOut(p);
  });
  R.post(`${B}/sovereignty/evidence`, (r) => {
    const u = user(r);
    P.requireOrgAdmin(u);
    const resources: Row[] = [];
    for (const d of where("platform_clusters", (x) => x.organisation_id === u.organisation_id && x.deleted_at === null))
      resources.push({ kind: "cluster", id: d.cluster_id, project_id: d.project_id, region: d.region, control_plane_region: d.control_plane_region });
    for (const i of where("platform_instances", (x) => x.organisation_id === u.organisation_id && x.status === "running"))
      resources.push({ kind: "instance", id: i.id, project_id: i.project_id, region: i.region, control_plane_region: i.region });
    for (const e of where("platform_enclaves", (x) => x.organisation_id === u.organisation_id && x.status === "running"))
      resources.push({ kind: "enclave", id: e.id, project_id: e.project_id, region: e.region, control_plane_region: e.region });
    const findings = resources.map((res) => {
      const policy = sovereignty(u.organisation_id, res.project_id);
      const countries = new Set([catRegion(res.region)!.country, catRegion(res.control_plane_region)!.country]);
      const ok = !policy || (countries.size === 1 && countries.has(SOVEREIGN));
      return { ...res, sovereign: !!policy, countries: sortedStrings(countries), compliant: ok };
    });
    const detail = { catalogue_version: cat.version, policy: policyOut(sovereignty(u.organisation_id, null)),
      project_policies: where("platform_sovereignty", (p) => p.organisation_id === u.organisation_id && p.project_id !== null).map(policyOut),
      resources: findings, generated_at: A.pyIso(Date.now() / 1000) };
    const ev = insert("platform_assurance_evidence", { id: uuid(), organisation_id: u.organisation_id, kind: "data_residency",
      status: findings.every((f) => f.compliant) ? "compliant" : "non_compliant", detail, created_by: u.email, created_at: stamp() });
    P.audit(u, "sovereignty.evidence", ev.id, { status: ev.status });
    return evidenceOut(ev);
  }, 201);
  R.get(`${B}/sovereignty/evidence`, (r) => {
    const u = user(r);
    P.requireOrgAdmin(u);
    return { items: where("platform_assurance_evidence", (e) => e.organisation_id === u.organisation_id).sort((a, b) => a.created_at - b.created_at).map(evidenceOut) };
  });

  // confidential AI
  R.post(`${B}/enclaves`, (r) => {
    const u = user(r);
    const projectId = pq(r); const body = r.body(EnclaveIn); r.check();
    confidential();
    const project = P.require(u, projectId, "create", ENCLAVE_SERVICE);
    const sku = catSku(body.sku_id);
    if (!sku || sku.product !== "confidential_ai") deny("invalid_request", `Unknown enclave SKU ${body.sku_id}`, 422);
    const [region] = place(u.organisation_id, project.id, body.region, sku);
    requireProjectQuota(project, 1, "direct");
    const org = byId("organisations", u.organisation_id)!;
    preempt(check(org, region, sku.gpu_type, 1));
    const e = insert("platform_enclaves", { id: uuid(), organisation_id: org.id, project_id: project.id, name: body.name, sku_id: sku.id, region,
      status: "running", external_id: null, created_by: u.email, created_at: stamp(), deleted_at: null });
    e.external_id = eCreate(org.id, project.id, e.id, region);
    allocate(org.id, project.id, "enclave", e.id, region, sku.gpu_type, 1, sku.billing_sku, now());
    P.audit(u, "enclave.create", e.id, { after: { region } });
    return enclaveOut(e);
  }, 201);
  R.get(`${B}/enclaves`, (r) => {
    const u = user(r);
    const projectId = pq(r); r.check();
    confidential();
    const project = P.require(u, projectId, "read", ENCLAVE_SERVICE);
    return { items: where("platform_enclaves", (e) => e.organisation_id === u.organisation_id && e.project_id === project.id).map(enclaveOut) };
  });
  const getEnclave = (u: Row, projectId: string, id: string) => {
    const e = find("platform_enclaves", (x) => x.id === id && x.organisation_id === u.organisation_id && x.project_id === projectId);
    if (!e) deny("not_found", "Enclave not found", 404);
    return e;
  };
  R.get(`${B}/enclaves/{enclave_id}/attestation`, (r) => {
    const u = user(r);
    const projectId = pq(r), nonce = r.q("nonce", str({ min: 8, max: 128 })); r.check();
    confidential();
    P.require(u, projectId, "read", ENCLAVE_SERVICE);
    const e = getEnclave(u, projectId, r.params.enclave_id);
    if (e.status !== "running") deny("not_found", "Enclave not found", 404);
    return { enclave_id: e.id, evidence: eAttest(e.external_id, nonce) };
  });
  R.del(`${B}/enclaves/{enclave_id}`, (r) => {
    const u = user(r);
    const projectId = pq(r); r.check();
    confidential();
    P.require(u, projectId, "create", ENCLAVE_SERVICE);
    const e = getEnclave(u, projectId, r.params.enclave_id);
    if (e.status === "running") {
      enclaves().enclaves[e.external_id].deleted = true;
      endAllocation(u.organisation_id, e.id, now());
      e.status = "deleted"; e.deleted_at = stamp();
      P.audit(u, "enclave.delete", e.id);
    }
    return enclaveOut(e);
  });

  // billing views
  R.get(`${B}/billing/shadow-invoice`, (r) => {
    const u = user(r);
    const [s, e] = periodQ(r); r.check();
    P.requireOrgAdmin(u);
    const [start, end] = period(s, e);
    return shadowInvoice(u.organisation_id, start, end);
  });
  R.get(`${B}/billing/invoice-check`, (r) => {
    const u = user(r);
    const [s, e] = periodQ(r); r.check();
    P.requireOrgAdmin(u);
    const [start, end] = period(s, e);
    return invoiceCheck(byId("organisations", u.organisation_id)!, start, end);
  });
  R.get(`${B}/billing/reconciliation`, (r) => {
    const u = user(r);
    P.requireOrgAdmin(u);
    return { items: where("platform_reconciliation_runs", (x) => x.organisation_id === u.organisation_id).sort((a, b) => a.period_start - b.period_start).map(runOut) };
  });
  R.get(`${B}/billing/invoices`, (r) => {
    const u = user(r);
    P.requireOrgAdmin(u);
    return { items: [...(pbilling().issued[u.organisation_id] ?? [])] };
  });
}

// internal.py
export function registerInternal(R: Router) {
  const I = "/v1/internal/platform";
  const op = (r: Req) => P.operator(r);
  const orgOr404 = (id: string) => { const o = byId("organisations", id); if (!o) deny("not_found", "Organisation not found", 404); return o; };
  R.post(`${I}/orders`, (r) => {
    op(r);
    const body = r.body(OrderIn); r.check();
    const unknown = body.skus.filter((s: string) => !catSku(s) || catSku(s)!.status === "retired");
    if (unknown.length) deny("invalid_request", `Unknown SKUs: ${pyList(unknown)}`, 422);
    const services = new Set<string>([...body.services, ...body.skus.map((s: string) => catSku(s)!.service_key).filter(Boolean), "observability", "security"]);
    const known = new Set(tbl("services").map((s) => s.key));
    const bad = [...services].filter((s) => !known.has(s));
    if (bad.length) deny("invalid_request", `Unknown services: ${pyList(sortedStrings(bad))}`, 422);
    let order = find("platform_orders", (o) => o.order_ref === body.order_ref);
    if (order && order.status === "completed") return orderOut(order);
    let org = find("organisations", (o) => o.name === body.customer_name);
    if (org && (!order || order.organisation_id !== org.id)) deny("already_exists", "An organisation with this name exists", 409);
    if (!org) {
      org = insert("organisations", { id: uuid(), name: body.customer_name, gpu_quota_total: body.gpu_quota_total, billing_mode: body.billing_mode, rafay_org_id: null });
      order = insert("platform_orders", { id: uuid(), organisation_id: org.id, order_ref: body.order_ref, kind: "tenant", status: "in_progress",
        created_by: "operator", created_at: stamp(), detail: { skus: body.skus, catalogue_version: cat.version,
          tenancy: body.tenancy, connectivity: body.connectivity } });
    }
    const tenantId = org.id;
    org.rafay_org_id = A.orchCreateOrg(tenantId);
    const b = pbilling();
    b.accounts[tenantId] ??= { account_id: "ba-" + tenantId, tenant_id: tenantId, name: body.customer_name, billing_mode: body.billing_mode, rafay_org_id: org.rafay_org_id };
    if (!find("users", (x) => x.email === body.admin_email)) insert("users", { id: uuid(), organisation_id: org.id, email: body.admin_email, is_org_admin: true });
    const have = new Set(where("entitlements", (e) => e.organisation_id === org!.id).map((e) => e.service_key));
    for (const k of sortedStrings([...services].filter((s) => !have.has(s)))) insert("entitlements", { id: uuid(), organisation_id: org.id, service_key: k, status: "active" });
    if (body.sovereign) setPolicy(org.id, null, { sovereign: true, control_plane_region: null }, "operator");
    order!.status = "completed";
    order!.detail = { ...order!.detail, tenant_id: tenantId, rafay_org_id: org.rafay_org_id, billing_account_id: b.accounts[tenantId].account_id,
      services: sortedStrings(services), sovereign: body.sovereign, tenancy: body.tenancy, connectivity: body.connectivity,
      deployment_profile: body.connectivity === "airgapped" ? "airgapped" : body.tenancy };
    P.auditAs(org.id, "operator", "order.complete", order!.id, { order_ref: body.order_ref });
    return orderOut(order!);
  }, 201);
  R.get(`${I}/orders/{order_id}`, (r) => {
    op(r);
    const o = byId("platform_orders", r.params.order_id);
    if (!o) deny("not_found", "Order not found", 404);
    return orderOut(o);
  });
  R.put(`${I}/organisations/{org_id}/quotas`, (r) => {
    op(r);
    const body = r.body(QuotaIn); r.check();
    const orgId = r.params.org_id;
    orgOr404(orgId);
    remove("platform_tenant_quotas", (q) => q.organisation_id === orgId);
    for (const [g, limit] of Object.entries(body.quotas) as [string, number][]) {
      if (limit < 0) deny("invalid_request", "Quotas are not negative", 422);
      insert("platform_tenant_quotas", { organisation_id: orgId, gpu_type: g, max_gpus: limit });
    }
    P.auditAs(orgId, "operator", "quota.set", orgId, { after: body.quotas });
    return { organisation_id: orgId, quotas: body.quotas };
  });
  R.put(`${I}/organisations/{org_id}/sovereignty`, (r) => {
    op(r);
    const body = r.body(SovereigntyIn); r.check();
    orgOr404(r.params.org_id);
    const p = setPolicy(r.params.org_id, null, body, "operator");
    P.auditAs(r.params.org_id, "operator", "sovereignty.set", r.params.org_id, { after: { sovereign: body.sovereign } });
    return policyOut(p);
  });
  const sku = () => ad("pf_sku_studio", () => ({ history: [] as Row[] }));
  R.post(`${I}/catalogue/publish`, (r) => {
    op(r);
    const h = sku().history;
    const rec = { version: cat.version, checksum: cat.checksum, skus: sortedStrings((cat.skus as Row[]).filter((s) => s.status !== "retired").map((s) => s.id)) };
    if (!h.length || h[h.length - 1].checksum !== cat.checksum) h.push(rec);
    return h[h.length - 1];
  });
  R.get(`${I}/catalogue/published`, (r) => {
    op(r);
    const h = sku().history;
    const pub = h.length ? h[h.length - 1] : null;
    return { catalogue_version: cat.version, checksum: cat.checksum, published: pub, in_step: !!(pub && pub.checksum === cat.checksum) };
  });
  R.post(`${I}/reconcile`, (r) => {
    op(r);
    const body = r.body(ReconcileIn, false) ?? { day: null, start: null, end: null, organisation_ids: null };
    r.check();
    return { runs: runDaily(body.day, body.organisation_ids, body.start, body.end).map(runOut) };
  });
  R.get(`${I}/reconciliation-runs`, (r) => {
    op(r);
    const orgId = r.q("organisation_id", str(), null); r.check();
    return { items: where("platform_reconciliation_runs", (x) => !orgId || x.organisation_id === orgId).sort((a, b) => a.period_start - b.period_start).map(runOut) };
  });
  R.post(`${I}/invoices`, (r) => {
    op(r);
    const body = r.body(InvoiceIn); r.check();
    orgOr404(body.organisation_id);
    return issueInvoice(body.organisation_id, body.start, body.end);
  });
  R.post(`${I}/drills/node-failure`, (r) => {
    op(r);
    const body = r.body(DrillIn); r.check();
    const d = find("platform_clusters", (x) => x.cluster_id === (body.cluster_id || ""));
    if (!d) deny("not_found", "Cluster not found", 404);
    return { cluster_id: d.cluster_id, failed_node: cFailNode(d.external_id) };
  });
  R.post(`${I}/drills/region-outage`, (r) => {
    op(r);
    const body = r.body(DrillIn); r.check();
    if (!catRegion(body.region || "")) deny("not_found", "Region not found", 404);
    cFailRegion(body.region);
    return { region: body.region, status: "down" };
  });
  R.post(`${I}/drills/region-restore`, (r) => {
    op(r);
    const body = r.body(DrillIn); r.check();
    cRestoreRegion(body.region);
    return { region: body.region, status: "up" };
  });
}

// Each reconciler pass (platform/__init__.reconcile).
export function reconcile() {
  for (const d of where("platform_clusters", () => true)) {
    const c = byId("clusters", d.cluster_id);
    if (c && c.status !== "deleted") refresh(c, d);
  }
  const today = Math.floor(Date.now() / 86400000);
  if (S.last.platform_day !== today) { runDaily(); S.last.platform_day = today; }
}

export function init() {
  A.COMPUTE_SOURCES.push(computeSource);
  A.LIST_PRICE_HOOKS.push(platformListPrice);
  A.EXTRA_LIST_SKUS.push(() => sortedStrings(new Set((cat.skus as Row[]).filter((s) => s.unit === "GPU-hour").map((s) => s.billing_sku))));
  Sv.RESOURCE_NAMES.push(["platform_instances", "gpu_instance"]);
}
