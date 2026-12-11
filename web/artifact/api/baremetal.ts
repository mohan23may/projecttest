// products/baremetal (service, routes, views, statemachine, signing, metering and the mock adapters) and the core
// /v1/bare-metal routes (routers/bare_metal.py).
/* eslint-disable @typescript-eslint/no-explicit-any */
import * as A from "./adapters";
import { bool, deny, int, iso, list, MAX_LIMIT, obj, opt, page, parseTime, pyList, Req, Router, Row, sortedStrings, str,
  uuid, def, Schema } from "./core";
import { b64, ed25519PublicKey, ed25519Sign, ed25519Verify, fromB64, randomBytes, sha256, utf8, hex } from "./hash";
import * as P from "./perm";
import { hostLocation } from "./fleet";
import * as Sv from "./services";
import * as Pl from "./platform";
import { ad, byId, find, insert, mclock, where } from "./state";

const SERVICE = "bare_metal";
const GPUS_PER_NODE = 8;
const FLEET = "H200:8,H100:8,B200:4";
export const SERVER_TYPES: Record<string, string> = { H200: "HGX-H200-8GPU", H100: "HGX-H100-8GPU", B200: "HGX-B200-8GPU" };
const FIRMWARE_BASELINE = { BIOS: "2.4.1", BMC: "7.10", GPU: "96.00.A5", NIC: "28.43.1014" };
const PLATFORM = "platform";

export class BareMetalError extends Error {
  constructor(public code: string, message: string, public status = 409) { super(message); }
}
class IllegalTransition extends Error {}

const now = () => mclock();

// ------------------------------------------------------------------ signing (Ed25519 over canonical JSON)

const signer = () => ad("bm_signing", () => ({ seed: randomBytes(32) }));
const pubRaw = () => ed25519PublicKey(signer().seed);
export const keyId = () => "ed25519:" + sha256(pubRaw()).slice(0, 16);
function publicPem(): string {
  const der = new Uint8Array([0x30, 0x2a, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65, 0x70, 0x03, 0x21, 0x00, ...pubRaw()]);
  const body = b64(der);
  return `-----BEGIN PUBLIC KEY-----\n${body}\n-----END PUBLIC KEY-----\n`;
}
// json.dumps(sort_keys=True, separators=(",", ":")) with ensure_ascii.
export function canonical(v: any): string {
  if (v === null || v === undefined) return "null";
  if (typeof v === "boolean") return v ? "true" : "false";
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : String(v);
  if (typeof v === "string") return JSON.stringify(v).replace(/[\u007f-￿]/g, (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));
  if (Array.isArray(v)) return "[" + v.map(canonical).join(",") + "]";
  return "{" + sortedStrings(Object.keys(v)).map((k) => canonical(k) + ":" + canonical(v[k])).join(",") + "}";
}
export function sign(payload: Row): [string, string, string] {
  const text = canonical(payload);
  return [text, b64(ed25519Sign(signer().seed, utf8(text))), keyId()];
}
export function verify(text: string, signature: string): boolean {
  try { return ed25519Verify(pubRaw(), utf8(text), fromB64(signature)); } catch { return false; }
}
// Key rotation (signing.py): the in-browser API has one key and no retired keys, so the history is the current key.
export const keyHistory = (): Row[] => [{ key_id: keyId(), status: "current" }];
export const verifyWith = (kid: string, text: string, signature: string) => kid === keyId() && verify(text, signature);

// ------------------------------------------------------------------ mock adapters

type Device = { inventory_id: string; name: string; serial: string; site: string; rack: string; bmc_address: string; gpu_type: string;
  gpu_count: number; server_type: string };

const inventory = () => ad("bm_inventory", () => {
  const items: Device[] = [];
  let n = 0;
  for (const part of FLEET.split(",")) {
    const [gpu, count] = part.split(":");
    for (let i = 0; i < Number(count); i++) {
      n++;
      items.push({ inventory_id: String(n), name: `${gpu.toLowerCase()}-${String(i + 1).padStart(2, "0")}`,
        serial: `SN-${gpu}-${String(i + 1).padStart(4, "0")}`, site: "syd1", rack: `syd1-${gpu.toLowerCase()}-r${Math.floor(i / 4) + 1}`,
        bmc_address: `10.10.${Math.floor(n / 250)}.${(n % 250) + 1}`, gpu_type: gpu, gpu_count: 8, server_type: SERVER_TYPES[gpu] ?? gpu });
    }
  }
  return { items, states: {} as Record<string, string> };
});
const lifecycle = () => ad("bm_lifecycle", () => ({ firmware: {} as Record<string, Row>, power: {} as Record<string, string> }));
const fabric = () => ad("bm_fabric", () => ({ ports: {} as Record<string, any[]> }));

function lcDiscover(bmc: string) {
  const fw = (lifecycle().firmware[bmc] ??= { BIOS: "2.1.0", BMC: "7.02", GPU: "96.00.61", NIC: "28.39.1002" });
  return { serial: null as string | null, power_state: lifecycle().power[bmc] ?? "Off", firmware: { ...fw } };
}
function lcApplyFirmware(bmc: string) { lifecycle().firmware[bmc] = { ...FIRMWARE_BASELINE }; return { ...FIRMWARE_BASELINE }; }
function lcPower(bmc: string, action: string) { lifecycle().power[bmc] = ["ForceOff", "GracefulShutdown"].includes(action) ? "Off" : "On"; }
function lcSanitise() {
  return [{ step: "bios_reset", ok: true, required: true, detail: "BIOS settings reset to defaults" },
    { step: "drive_secure_erase", ok: true, required: true, detail: "NVMe cryptographic erase on all drives" },
    { step: "firmware_reflash", ok: true, required: true, detail: "firmware re-applied at baseline" },
    { step: "bmc_lockdown", ok: true, required: true, detail: "IPMI and host interface disabled; tenant BMC accounts removed" }];
}
const BURN_IN_CHECKS = ["dcgmi diag -r 3", "gpu-burn 30m", "nccl-tests all_reduce_perf", "memtest", "nvme fio"];
const VALIDATION_CHECKS = ["dcgmi diag -r 4", "nccl-tests all_reduce_perf (multi-node)", "hpl", "nvbandwidth", "ib_write_bw"];
const runChecks = (checks: string[]) => checks.map((c) => ({ check: c, passed: true, detail: "mock result" }));
const GOLDEN_PCRS: Record<string, string> = Object.fromEntries([0, 2, 4, 7].map((i) => [String(i), sha256(`golden-pcr-${i}`)]));
function measure(serial: string) {
  const pcrs = { ...GOLDEN_PCRS };
  return { method: "mock TPM 2.0 quote", pcrs, golden: GOLDEN_PCRS, matches_golden: true, quote_digest: sha256(serial + Object.values(pcrs).join("")) };
}
const netAttach = (hostId: string, vni: number, pkey: number) => { fabric().ports[hostId] = ["tenant", vni, pkey]; };
const netDetach = (hostId: string) => { fabric().ports[hostId] = ["provisioning"]; };
function reachable(a: string, b: string) {
  const x = fabric().ports[a] ?? ["provisioning"], y = fabric().ports[b] ?? ["provisioning"];
  if (x[0] !== "tenant" || y[0] !== "tenant") return false;
  return x[1] === y[1] && x[2] === y[2];
}

// ------------------------------------------------------------------ state machine

const TRANSITIONS: Record<string, string[]> = {
  discovered: ["firmware_baseline", "failed", "maintenance"],
  firmware_baseline: ["burn_in", "failed", "maintenance"],
  burn_in: ["tenant_ready", "sanitising", "failed", "maintenance"],
  tenant_ready: ["allocated", "failed", "maintenance"],
  allocated: ["sanitising", "failed"],
  sanitising: ["tenant_ready", "failed"],
  failed: ["maintenance"],
  maintenance: ["firmware_baseline"],
};
const STATES = Object.keys(TRANSITIONS);

function transition(host: Row, to: string, reason: string, at: number) {
  if (!(TRANSITIONS[host.state] ?? []).includes(to)) throw new IllegalTransition(`${host.state} -> ${to} is not allowed`);
  if (to === "tenant_ready" && host.needs_sanitisation) {
    if (host.state !== "sanitising") throw new IllegalTransition("host held tenant data: it must pass sanitisation before tenant_ready");
    const ok = where("bm_sanitisation_reports", (r) => r.host_id === host.id && r.passed).some((r) => r.created_at >= host.state_changed_at);
    if (!ok) throw new IllegalTransition("no passing sanitisation report since the host entered sanitising");
    host.needs_sanitisation = false;
  }
  const seq = Math.max(0, ...where("bm_host_events", (e) => e.host_id === host.id).map((e) => e.seq)) + 1;
  insert("bm_host_events", { id: uuid(), host_id: host.id, from_state: host.state, to_state: to, reason, at, seq });
  host.state = to; host.state_changed_at = at;
}

function move(host: Row, to: string, reason: string) {
  transition(host, to, reason, now());
  if (host.inventory_id && host.source !== "legacy") inventory().states[host.inventory_id] = to;
}

function bmAudit(orgId: string | null, actor: string, action: string, target: string, detail: any = null) {
  P.auditAs(orgId || PLATFORM, actor, action, target, detail);
}

// ------------------------------------------------------------------ B.1 inventory, B.2 lifecycle

function upsertDevices(devices: Device[], source: string) {
  let created = 0, updated = 0;
  for (const d of devices) {
    if (!d.serial || !d.gpu_type) continue;
    let h = find("bm_hosts", (x) => x.serial === d.serial);
    if (!h) {
      h = insert("bm_hosts", { id: uuid(), serial: d.serial, state: "discovered", source, state_changed_at: now(), created_at: now(),
        inventory_id: null, in_inventory: true, managed: true, needs_sanitisation: false, firmware: {}, power_state: "Off",
        organisation_id: null, project_id: null, allocation_id: null, image_id: null });
      created++;
    } else updated++;
    Object.assign(h, { name: d.name, site: d.site, rack: d.rack, bmc_address: d.bmc_address, gpu_type: d.gpu_type, gpu_count: d.gpu_count,
      server_type: d.server_type, in_inventory: true });
    if (source === "inventory") h.inventory_id = d.inventory_id;
  }
  return { created, updated } as Row;
}

function syncInventory() {
  const devices = inventory().items;
  const out = upsertDevices(devices, "inventory");
  const serials = new Set(devices.map((d) => d.serial));
  let missing = 0;
  for (const h of where("bm_hosts", (x) => x.source === "inventory")) if (!serials.has(h.serial)) { h.in_inventory = false; missing++; }
  out.missing = missing;
  return out;
}

const hostsByName = (rows: Row[]) => rows.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : a.id < b.id ? -1 : 1));

function inventoryCoverage() {
  const serials = new Set(inventory().items.map((d) => d.serial));
  const all = hostsByName(where("bm_hosts", () => true));
  const absent = all.filter((h) => !serials.has(h.serial));
  return { hosts: all.length, not_in_inventory: absent.map((h) => ({ id: h.id, name: h.name, serial: h.serial })), complete: !absent.length };
}

function onboard(host: Row): string {
  for (let i = 0; i < 5; i++) {
    const before = host.state;
    step(host);
    if (host.state === before) break;
  }
  return host.state;
}

function step(host: Row) {
  if (host.state === "discovered") {
    const d = lcDiscover(host.bmc_address);
    host.firmware = d.firmware; host.power_state = d.power_state || host.power_state;
    move(host, "firmware_baseline", "discovered through the management controller");
  } else if (host.state === "firmware_baseline") {
    host.firmware = lcApplyFirmware(host.bmc_address);
    move(host, "burn_in", "firmware at baseline");
  } else if (host.state === "burn_in") {
    insert("bm_burn_in_results", { id: uuid(), host_id: host.id, suite: "burn_in", passed: true, checks: runChecks(BURN_IN_CHECKS), at: now() });
    if (host.needs_sanitisation) {
      move(host, "sanitising", "burn-in passed; host held tenant data");
      sanitise(host, null, null);
    } else move(host, "tenant_ready", "burn-in passed");
  }
}

export function reconcileFleet() {
  const synced = syncInventory();
  const states: Record<string, number> = {};
  for (const h of where("bm_hosts", (x) => ["discovered", "firmware_baseline", "burn_in"].includes(x.state) && x.managed)) {
    const s = onboard(h);
    states[s] = (states[s] ?? 0) + 1;
  }
  const filled = fillWaitingTickets();
  return { inventory: synced, onboarded: states, tickets_filled: filled };
}

const tenantReady = (gpuType: string, exclude: Set<string> = new Set()) =>
  hostsByName(where("bm_hosts", (h) => h.state === "tenant_ready" && h.gpu_type === gpuType && h.managed && !exclude.has(h.id)));

// ------------------------------------------------------------------ B.3 network

function tenantNetwork(orgId: string): Row {
  let net = find("bm_tenant_networks", (n) => n.organisation_id === orgId);
  if (!net) {
    const n = (Math.max(10000, ...where("bm_tenant_networks", () => true).map((x) => x.vni)) - 10000) + 1;
    if (n > 3900) throw new BareMetalError("network_exhausted", "No tenant overlay left");
    net = insert("bm_tenant_networks", { id: uuid(), organisation_id: orgId, vni: 10000 + n, vlan: 100 + n, pkey: 0x0001 + n, created_at: now() });
  }
  return net;
}

function isolationCheck(orgIds: string[]) {
  const hosts = hostsByName(where("bm_hosts", (h) => orgIds.includes(h.organisation_id) && h.state === "allocated"));
  const probes: Row[] = [];
  let ok = true;
  for (const a of hosts) for (const b of hosts) {
    if (a.id === b.id) continue;
    const same = a.organisation_id === b.organisation_id;
    const reach = reachable(a.id, b.id);
    const good = reach === same;
    ok = ok && good;
    probes.push({ from: a.name, to: b.name, same_tenant: same, reachable: reach, as_designed: good });
  }
  const cross = probes.filter((p) => !p.same_tenant);
  return { passed: ok && cross.length > 0, cross_tenant_probes: cross.length, probes };
}

// ------------------------------------------------------------------ B.4 images

const PLATFORM_IMAGES: [string, string, string][] = [
  ["ubuntu-22.04-gpu-hardened", "Ubuntu 22.04 LTS", "passed"],
  ["ubuntu-24.04-gpu-hardened", "Ubuntu 24.04 LTS", "passed"],
  ["rocky-9-gpu-hardened", "Rocky Linux 9", "passed"],
  ["ubuntu-24.04-gpu-hardened-next", "Ubuntu 24.04 LTS", "pending"],
];
const ALL_SERVER_TYPES = ["HGX-H200-8GPU", "HGX-H100-8GPU", "HGX-B200-8GPU"];
const DEFAULT_IMAGE = "ubuntu-22.04-gpu-hardened";

function ensureImages() {
  if (find("bm_images", (i) => i.kind === "platform")) return;
  for (const [name, os, scan] of PLATFORM_IMAGES)
    insert("bm_images", { id: uuid(), organisation_id: null, name, os, kind: "platform", hardened: true, scan_status: scan, scan_findings: [],
      supported_server_types: [...ALL_SERVER_TYPES], url: `oci://images.internal/baremetal/${name}`, checksum_sha256: "",
      created_by: "pipeline", created_at: now() });
}

function visibleImage(orgId: string, imageId: string | null): Row {
  ensureImages();
  const img = find("bm_images", (i) => (i.organisation_id === null || i.organisation_id === orgId) &&
    (imageId ? i.id === imageId : i.name === DEFAULT_IMAGE));
  if (!img) throw new BareMetalError("not_found", "Image not found", 404);
  return img;
}

function checkImage(img: Row, hosts: Row[]) {
  if (img.scan_status !== "passed") throw new BareMetalError("image_not_scanned", `Image ${img.name} has not passed its security scan (${img.scan_status})`);
  const bad = sortedStrings(new Set(hosts.filter((h) => !img.supported_server_types.includes(h.server_type)).map((h) => h.server_type)));
  if (bad.length) throw new BareMetalError("image_not_supported", `Image ${img.name} does not support server types ${pyList(bad)}`);
}

function scanImage(img: Row) {
  img.scan_findings = []; img.scan_status = "passed";
  return img;
}

// ------------------------------------------------------------------ B.7 provision, B.5 acceptance

function boot(host: Row, img: Row) {
  lcPower(host.bmc_address, host.power_state === "On" ? "ForceRestart" : "On");
  host.power_state = "On"; host.image_id = img.id;
}

function validated(host: Row) {
  insert("bm_burn_in_results", { id: uuid(), host_id: host.id, suite: "nvidia_validation", passed: true, checks: runChecks(VALIDATION_CHECKS), at: now() });
  return true;
}

function assign(host: Row, alloc: Row, net: Row, img: Row): boolean {
  move(host, "allocated", `allocation ${alloc.id}`);
  Object.assign(host, { organisation_id: alloc.organisation_id, project_id: alloc.project_id, allocation_id: alloc.id, needs_sanitisation: true });
  netAttach(host.id, net.vni, net.pkey);
  boot(host, img);
  validated(host);
  insert("bm_assignments", { id: uuid(), organisation_id: alloc.organisation_id, allocation_id: alloc.id, host_id: host.id, started_at: now(),
    ended_at: null, end_reason: null });
  return true;
}

function drain(host: Row, reason: string) {
  netDetach(host.id);
  move(host, "failed", reason);
  host.organisation_id = host.project_id = host.allocation_id = null;
}

function newAllocation(fields: Row): Row {
  return insert("bare_metal_allocations", { id: uuid(), status: "allocated", image_id: null, term: "on_demand", term_months: 0,
    provisioning: "automated", accepted_at: null, released_at: null, external_id: null, gpus_per_node: 8, created_at: now(), ...fields });
}

// `commit` keeps the fleet pass when the order itself fails (the router's db.commit() in service.provision).
function provision(org: Row, project: Row, name: string, gpuType: string, nodes: number, imageId: string | null, term: string,
                   termMonths: number, actor: string, commit: () => void): Row {
  const img = visibleImage(org.id, imageId);
  if (tenantReady(gpuType).length < nodes) { reconcileFleet(); commit(); }
  const candidates = tenantReady(gpuType);
  if (candidates.length < nodes) throw new BareMetalError("insufficient_capacity", `${nodes} ${gpuType} nodes requested, ${candidates.length} tenant-ready`);
  checkImage(img, candidates.slice(0, nodes));
  const alloc = newAllocation({ organisation_id: org.id, project_id: project.id, name, gpu_type: gpuType, nodes, created_by: actor,
    image_id: img.id, term, term_months: termMonths });
  const net = tenantNetwork(org.id);
  const chosen: Row[] = [];
  for (const h of candidates) {
    if (chosen.length === nodes) break;
    if (assign(h, alloc, net, img)) chosen.push(h);
  }
  alloc.external_id = A.orchAllocate(org.id, project.id, alloc.id, gpuType, nodes, chosen.map((h) => h.id), term);
  const report = insert("bm_acceptances", { id: uuid(), organisation_id: org.id, project_id: project.id, cluster_id: alloc.id, status: "pending",
    validation: validationSummary(chosen), generated_at: now(), accepted_at: null, accepted_by: null, document_uri: "", payload: null,
    signature: null, key_id: null });
  report.document_uri = `/v1/bare-metal/acceptance-reports/${report.id}`;
  if (org.billing_mode !== "contract") accept(alloc, "system:automatic");
  return alloc;
}

function validationSummary(hosts: Row[]) {
  const out: Row = {};
  for (const h of hosts) {
    const runs = where("bm_burn_in_results", (r) => r.host_id === h.id && r.suite === "nvidia_validation").sort((a, b) => b.at - a.at);
    const r = runs[0];
    out[h.id] = { serial: h.serial, gpu_type: h.gpu_type, passed: !!(r && r.passed), checks: (r ? r.checks : []).map((c: Row) => c.check) };
  }
  return out;
}

const acceptanceFor = (alloc: Row) =>
  where("bm_acceptances", (r) => r.cluster_id === alloc.id && r.organisation_id === alloc.organisation_id).sort((a, b) => b.generated_at - a.generated_at)[0];

function accept(alloc: Row, by: string): Row {
  const report = acceptanceFor(alloc);
  if (!report) throw new BareMetalError("not_found", "No acceptance report", 404);
  if (report.status === "accepted") return report;
  const at = now();
  const payload = { report_id: report.id, organisation_id: alloc.organisation_id, project_id: alloc.project_id, cluster_id: alloc.id,
    sku: `node.${alloc.gpu_type}.bare_metal`, nodes: alloc.nodes, validation: report.validation, generated_at: A.pyIso(report.generated_at),
    accepted_at: A.pyIso(at), accepted_by: by };
  [report.payload, report.signature, report.key_id] = sign(payload);
  Object.assign(report, { status: "accepted", accepted_at: at, accepted_by: by });
  alloc.accepted_at = at;
  A.orchAccept(alloc.external_id, at);
  return report;
}

// ------------------------------------------------------------------ B.6 release and sanitisation

function sanitise(host: Row, orgId: string | null, allocationId: string | null): Row {
  const steps = lcSanitise();
  const evidence = measure(host.serial);
  const passed = steps.every((s) => s.ok) && evidence.matches_golden;
  const at = now();
  const payload = { host_id: host.id, serial: host.serial, previous_organisation_id: orgId, allocation_id: allocationId, steps,
    measured_boot: evidence, passed, at: A.pyIso(at) };
  const [text, sig, kid] = sign(payload);
  const rep = insert("bm_sanitisation_reports", { id: uuid(), host_id: host.id, organisation_id: orgId, allocation_id: allocationId, passed,
    steps, measured_boot: evidence, created_at: at, payload: text, signature: sig, key_id: kid });
  move(host, passed ? "tenant_ready" : "failed", passed ? "sanitisation passed" : "sanitisation failed");
  return rep;
}

function release(alloc: Row) {
  A.orchRelease(alloc.external_id);
  const at = now();
  for (const a of where("bm_assignments", (x) => x.allocation_id === alloc.id && x.ended_at === null)) { a.ended_at = at; a.end_reason = "released"; }
  for (const h of where("bm_hosts", (x) => x.allocation_id === alloc.id && x.organisation_id === alloc.organisation_id)) {
    netDetach(h.id);
    move(h, "sanitising", `released from allocation ${alloc.id}`);
    h.organisation_id = h.project_id = h.allocation_id = h.image_id = null;
    sanitise(h, alloc.organisation_id, alloc.id);
  }
  alloc.status = "released"; alloc.released_at = at;
  Pl.endAllocation(alloc.organisation_id, alloc.id, at);     // the pool and tenant-quota record (bare_metal kind)
}

const hostsOf = (alloc: Row) => hostsByName(where("bm_hosts", (h) => h.allocation_id === alloc.id && h.organisation_id === alloc.organisation_id));

function reboot(alloc: Row, hostId: string | null) {
  const hosts = hostsOf(alloc).filter((h) => hostId === null || h.id === hostId);
  if (!hosts.length) throw new BareMetalError("not_found", "Host not found in this allocation", 404);
  for (const h of hosts) { lcPower(h.bmc_address, "ForceRestart"); h.power_state = "On"; }
  return hosts;
}

function reimage(alloc: Row, imageId: string, hostId: string | null) {
  const hosts = hostsOf(alloc).filter((h) => hostId === null || h.id === hostId);
  if (!hosts.length) throw new BareMetalError("not_found", "Host not found in this allocation", 404);
  const img = visibleImage(alloc.organisation_id, imageId);
  checkImage(img, hosts);
  for (const h of hosts) boot(h, img);
  if (hostId === null) alloc.image_id = img.id;
  return hosts;
}

// ------------------------------------------------------------------ B.9 break-fix

const FATAL_CODES = new Set(["XID_48", "XID_63", "XID_64", "XID_74", "XID_79", "XID_92", "XID_94", "XID_95", "XID_119", "XID_120",
  "ECC_DBE", "ROW_REMAP_FAILURE", "NVLINK_DOWN", "PCIE_LINK_DOWN", "NODE_DOWN", "THERMAL_SHUTDOWN"]);

function replace(alloc: Row, failed: Row): Row | null {
  const net = tenantNetwork(alloc.organisation_id);
  const img = alloc.image_id ? byId("bm_images", alloc.image_id)! : visibleImage(alloc.organisation_id, null);
  for (const h of tenantReady(failed.gpu_type, new Set([failed.id]))) {
    if (!img.supported_server_types.includes(h.server_type)) continue;
    if (assign(h, alloc, net, img)) { A.orchReplaceHost(alloc.external_id, failed.id, h.id); return h; }
  }
  return null;
}

function ingestHealth(events: Row[]) {
  const out: Row[] = [];
  for (const e of events) {
    const host = e.host_id ? byId("bm_hosts", e.host_id) : find("bm_hosts", (h) => h.serial === e.serial);
    if (!host) { out.push({ event: e, action: "unknown_host" }); continue; }
    const code = String(e.code).toUpperCase().replace(/ /g, "_");
    const fatal = FATAL_CODES.has(code);
    insert("bm_health_events", { id: uuid(), host_id: host.id, organisation_id: host.organisation_id, source: e.source ?? "dcgm", code,
      gpu_index: e.gpu_index ?? null, fatal, at: now() });
    if (!fatal) { out.push({ host: host.name, code, action: "recorded" }); continue; }
    out.push({ host: host.name, code, ...breakFix(host, code) });
  }
  return out;
}

function newTicket(fields: Row): Row {
  return insert("bm_tickets", { id: uuid(), replacement_host_id: null, organisation_id: null, allocation_id: null, created_at: now(), ...fields });
}

function breakFix(host: Row, code: string): Row {
  if (host.state === "allocated" && host.allocation_id) {
    const alloc = find("bare_metal_allocations", (a) => a.id === host.allocation_id && a.organisation_id === host.organisation_id)!;
    const orgId = host.organisation_id;
    for (const a of where("bm_assignments", (x) => x.host_id === host.id && x.allocation_id === alloc.id && x.ended_at === null)) {
      a.ended_at = now(); a.end_reason = "break_fix";
    }
    drain(host, `health event ${code}`);
    const fresh = replace(alloc, host);
    if (!fresh) A.orchReplaceHost(alloc.external_id, host.id, null);
    const t = newTicket({ host_id: host.id, replacement_host_id: fresh ? fresh.id : null, organisation_id: orgId, allocation_id: alloc.id,
      reason: code, status: fresh ? "replaced" : "awaiting_capacity" });
    bmAudit(orgId, "break-fix", "bare_metal.host_replaced", alloc.id, { failed: host.id, replacement: t.replacement_host_id });
    return { action: "drained", ticket_id: t.id, replacement: fresh ? fresh.name : null };
  }
  if (["tenant_ready", "discovered", "firmware_baseline", "burn_in", "sanitising"].includes(host.state)) move(host, "failed", `health event ${code}`);
  const t = newTicket({ host_id: host.id, reason: code, status: "open" });
  return { action: "failed", ticket_id: t.id, replacement: null };
}

function fillWaitingTickets(): number {
  let filled = 0;
  for (const t of where("bm_tickets", (x) => x.status === "awaiting_capacity").sort((a, b) => a.created_at - b.created_at)) {
    const alloc = find("bare_metal_allocations", (a) => a.id === t.allocation_id && a.organisation_id === t.organisation_id);
    if (!alloc || alloc.status !== "allocated") continue;
    const fresh = replace(alloc, byId("bm_hosts", t.host_id)!);
    if (fresh) { t.replacement_host_id = fresh.id; t.status = "replaced"; filled++; }
  }
  return filled;
}

// ------------------------------------------------------------------ B.10 migration

function importLegacy(org: Row, project: Row, name: string, devices: Device[]): Row {
  const types = new Set(devices.map((d) => d.gpu_type));
  if (types.size !== 1) throw new BareMetalError("invalid_request", "A legacy allocation has one GPU type", 422);
  const alloc = newAllocation({ organisation_id: org.id, project_id: project.id, name, gpu_type: [...types][0], nodes: devices.length,
    created_by: "operator:legacy-import", provisioning: "manual", term: "committed" });
  for (const d of devices) {
    if (find("bm_hosts", (h) => h.serial === d.serial)) throw new BareMetalError("already_exists", `Host ${d.serial} is already known`);
    insert("bm_hosts", { id: uuid(), name: d.name, serial: d.serial, site: d.site, rack: d.rack, bmc_address: d.bmc_address, gpu_type: d.gpu_type,
      gpu_count: d.gpu_count, server_type: d.server_type, source: "legacy", managed: false, in_inventory: false, inventory_id: null,
      state: "allocated", state_changed_at: now(), needs_sanitisation: true, firmware: {}, power_state: "Off", organisation_id: org.id,
      project_id: project.id, allocation_id: alloc.id, image_id: null, created_at: now() });
  }
  return alloc;
}

function runMigration(w: Row): Row {
  const t = now();
  if (w.status !== "planned") throw new BareMetalError("invalid_state", `Migration window is ${w.status}`);
  if (!(w.starts_at <= t && t < w.ends_at)) throw new BareMetalError("outside_window", "Migration runs only inside its planned window");
  const alloc = find("bare_metal_allocations", (a) => a.id === w.allocation_id && a.organisation_id === w.organisation_id)!;
  const net = tenantNetwork(alloc.organisation_id);
  const hosts = hostsOf(alloc), detail: Row[] = [];
  for (const h of hosts) {
    lcDiscover(h.bmc_address);
    h.firmware = lcApplyFirmware(h.bmc_address);
    netAttach(h.id, net.vni, net.pkey);
    const ok = validated(h);
    detail.push({ host: h.name, ok, detail: ok ? "migrated" : "validation failed" });
  }
  w.detail = detail;
  for (const h of hosts) {
    h.managed = true; h.source = "migrated";
    insert("bm_assignments", { id: uuid(), organisation_id: alloc.organisation_id, allocation_id: alloc.id, host_id: h.id, started_at: t, ended_at: null, end_reason: null });
  }
  alloc.provisioning = "automated";
  alloc.external_id = A.orchAllocate(alloc.organisation_id, alloc.project_id, alloc.id, alloc.gpu_type, alloc.nodes, hosts.map((h) => h.id), alloc.term);
  const report = insert("bm_acceptances", { id: uuid(), organisation_id: alloc.organisation_id, project_id: alloc.project_id, cluster_id: alloc.id,
    status: "pending", validation: validationSummary(hosts), generated_at: t, accepted_at: null, accepted_by: null, document_uri: "",
    payload: null, signature: null, key_id: null });
  report.document_uri = `/v1/bare-metal/acceptance-reports/${report.id}`;
  accept(alloc, `migration:${w.id}`);
  w.status = "done";
  return w;
}

function migrationReport() {
  const manual = hostsByName(where("bm_hosts", (h) => !h.managed));
  const windows = where("bm_migration_windows", () => true);
  return { manual_hosts_remaining: manual.map((h) => ({ id: h.id, name: h.name, serial: h.serial, organisation_id: h.organisation_id })),
    windows: Object.fromEntries(["planned", "done", "failed"].map((s) => [s, windows.filter((w) => w.status === s).length])),
    no_manual_hosts_remain: !manual.length };
}

function usageReconciliation(orgId: string, start: number, end: number) {
  const out: Row[] = [];
  for (const alloc of where("bare_metal_allocations", (a) => a.organisation_id === orgId && a.accepted_at !== null)) {
    let expected = 0;
    for (const a of where("bm_assignments", (x) => x.allocation_id === alloc.id && x.organisation_id === orgId)) {
      const x = Math.max(a.started_at, alloc.accepted_at, start);
      const y = Math.min(a.ended_at ?? now(), end);
      expected += Math.max(0, y - x);
    }
    const ledger = where("usage_events", (e) => e.organisation_id === orgId && e.resource_id === alloc.id && e.meter === "node_seconds" &&
      e.ts_start >= start && e.ts_start < end).reduce((s, e) => s + Number(e.quantity), 0);
    out.push({ allocation_id: alloc.id, name: alloc.name, term: alloc.term, allocation_node_seconds: expected, ledger_node_seconds: ledger,
      matches: Math.abs(expected - ledger) < 1e-6 });
  }
  return out;
}

// ------------------------------------------------------------------ metering (B.8)

export function computeSource(orgId: string, s: number, e: number): A.UsageLine[] {
  const lines: A.UsageLine[] = [];
  for (const a of Object.values(A.orch().bare_metal) as Row[]) {
    if (a.organisation_id !== orgId || a.accepted_at === null) continue;
    const t = mclock();
    const perDay = new Map<number, [number, number]>();
    for (const h of a.hosts) {
      const start = Math.max(h.start, a.accepted_at), stop = h.end !== null ? h.end : t;
      for (const [x, y] of A.splitByDay(start, stop, s, e)) {
        const day = Math.floor(x / A.DAY) * A.DAY;
        const d = perDay.get(day) ?? [0, y];
        d[0] += y - x; d[1] = Math.max(d[1], y);
        perDay.set(day, d);
      }
    }
    for (const day of [...perDay.keys()].sort((x, y) => x - y)) {
      const [qty, y] = perDay.get(day)!;
      const first = Math.max(a.accepted_at, day, s);
      if (qty > 0) lines.push(A.usageLine(orgId, a.project_id, "bare_metal", a.allocation_id, "node_seconds", qty, "node-seconds",
        `node.${a.gpu_type}.bare_metal`, first, y));
    }
  }
  return lines;
}

// ------------------------------------------------------------------ views

export function allocationOut(a: Row) {
  return { id: a.id, name: a.name, gpu_type: a.gpu_type, nodes: a.nodes, gpus: a.nodes * a.gpus_per_node, sku: `node.${a.gpu_type}.bare_metal`,
    status: a.status, image_id: a.image_id, term: a.term, term_months: a.term_months, provisioning: a.provisioning,
    acceptance: a.accepted_at ? "accepted" : a.provisioning === "automated" ? "pending" : "not_applicable",
    accepted_at: iso(a.accepted_at), created_at: iso(a.created_at), created_by: a.created_by, released_at: iso(a.released_at) };
}
const tenantHostOut = (h: Row) => ({ id: h.id, name: h.name, serial: h.serial, gpu_type: h.gpu_type, gpu_count: h.gpu_count,
  server_type: h.server_type, power_state: h.power_state, image_id: h.image_id });
const hostOut = (h: Row) => ({ ...tenantHostOut(h), site: h.site, rack: h.rack, bmc_address: h.bmc_address, state: h.state,
  state_changed_at: iso(h.state_changed_at), inventory_id: h.inventory_id, in_inventory: h.in_inventory, source: h.source, managed: h.managed,
  needs_sanitisation: h.needs_sanitisation, firmware: h.firmware, organisation_id: h.organisation_id, allocation_id: h.allocation_id });
const imageOut = (i: Row) => ({ id: i.id, name: i.name, os: i.os, kind: i.kind, hardened: i.hardened, scan_status: i.scan_status,
  scan_findings: i.scan_findings, supported_server_types: i.supported_server_types, url: i.url, checksum_sha256: i.checksum_sha256,
  created_at: iso(i.created_at) });
const acceptanceOut = (r: Row) => ({ id: r.id, cluster_id: r.cluster_id, allocation_id: r.cluster_id, project_id: r.project_id, status: r.status,
  validation: r.validation, generated_at: iso(r.generated_at), accepted_at: iso(r.accepted_at), accepted_by: r.accepted_by,
  document_uri: r.document_uri, payload: r.payload, signature: r.signature, key_id: r.key_id });
const sanitisationOut = (r: Row) => ({ id: r.id, host_id: r.host_id, allocation_id: r.allocation_id, passed: r.passed, steps: r.steps,
  measured_boot: r.measured_boot, created_at: iso(r.created_at), payload: r.payload, signature: r.signature, key_id: r.key_id });
const networkOut = (n: Row) => ({ vni: n.vni, vlan: n.vlan, ib_partition_key: "0x" + n.pkey.toString(16), created_at: iso(n.created_at) });
const ticketOut = (t: Row) => ({ id: t.id, allocation_id: t.allocation_id, host_id: t.host_id, replacement_host_id: t.replacement_host_id,
  reason: t.reason, status: t.status, created_at: iso(t.created_at) });

// ------------------------------------------------------------------ routes

const SHA256 = "^[a-f0-9]{64}$";
const NAME63 = "^[a-z0-9][a-z0-9-]*$";
const BareMetalIn = obj({ name: str({ min: 2, max: 63, pattern: NAME63 }), gpu_type: str({ pattern: "^(H200|H100|B200)$" }),
  nodes: int({ ge: 1, le: 64 }), image_id: opt(str()), term: def(str({ pattern: "^(on_demand|reserved|committed)$" }), "on_demand"),
  term_months: def(int({ ge: 0, le: 60 }), 0), region: opt(str({ max: 32 })) });
const imageFields = { name: str({ min: 2, max: 63, pattern: "^[a-z0-9][a-z0-9.-]*$" }), os: str({ min: 2, max: 63 }),
  url: str({ min: 8, max: 500, pattern: "^(https|oci)://" }), checksum_sha256: str({ pattern: SHA256 }), supported_server_types: list(str(), { min: 1 }) };
const ImageIn = obj(imageFields);
const PlatformImageIn = obj({ ...imageFields, hardened: def(bool(), true) });
const HostActionIn = obj({ host_id: opt(str()) });
const ReimageIn = obj({ host_id: opt(str()), image_id: str() });
const DeviceIn = obj({ name: str({ min: 1, max: 63 }), serial: str({ min: 1, max: 63 }), site: def(str(), ""), rack: def(str(), ""),
  bmc_address: def(str(), ""), gpu_type: str({ pattern: "^(H200|H100|B200)$" }), gpu_count: def(int({ ge: 1, le: 16 }), 8), server_type: def(str(), "") });
const HostsIn = obj({ hosts: list(DeviceIn, { min: 1, max: 500 }) });
const TransitionIn = obj({ to: str(), reason: str({ min: 3, max: 200 }) });
const IsolationIn = obj({ organisation_ids: list(str(), { min: 2 }) });
const HealthEventIn = obj({ host_id: opt(str()), serial: opt(str()), source: def(str({ pattern: "^(dcgm|bmc)$" }), "dcgm"),
  code: str({ min: 3, max: 40 }), gpu_index: opt(int()) });
const HealthEventsIn = obj({ events: list(HealthEventIn, { min: 1, max: 1000 }) });
const LegacyIn = obj({ organisation_id: str(), project_id: str(), name: str({ min: 2, max: 63, pattern: NAME63 }), hosts: list(DeviceIn, { min: 1, max: 500 }) });
const dt: Schema = (v, loc, errs) => {
  const t = typeof v === "string" ? parseTime(v) : typeof v === "number" ? v : null;
  if (t === null) { errs.push({ type: "datetime_from_date_parsing", loc, msg: "Input should be a valid datetime or date, invalid character in year", input: v, ctx: { error: "invalid character in year" } }); return undefined; }
  return t;
};
const MigrationIn = obj({ allocation_id: str(), starts_at: dt, ends_at: dt });

const device = (d: Row): Device => ({ inventory_id: "", name: d.name, serial: d.serial, site: d.site, rack: d.rack, bmc_address: d.bmc_address,
  gpu_type: d.gpu_type, gpu_count: d.gpu_count, server_type: d.server_type || SERVER_TYPES[d.gpu_type] });

function guard<T>(f: () => T): T {
  try { return f(); } catch (e) {
    if (e instanceof BareMetalError) deny(e.code, e.message, e.status);
    if (e instanceof IllegalTransition) deny("illegal_transition", e.message, 409);
    throw e;
  }
}

function projectQ(r: Req) {
  const user = P.currentUser(r);
  const pid = r.q("project_id");
  return { user, pid };
}

function getAlloc(user: Row, project: Row, id: string): Row {
  const a = find("bare_metal_allocations", (x) => x.id === id && x.organisation_id === user.organisation_id && x.project_id === project.id);
  if (!a) deny("not_found", "Allocation not found", 404);
  return a;
}

function live(a: Row) {
  if (a.status !== "allocated") deny("invalid_state", "Allocation is released", 409);
  if (a.provisioning === "manual") deny("manual_allocation", "This allocation is provisioned manually until its migration window (B.10)", 409);
}

const limitQ = (r: Req, d = 50) => r.q("limit", int({ ge: 1, le: MAX_LIMIT }), d);

// routers/bare_metal.py. `commit` re-bases the request's rollback point (index.ts).
export function registerCore(R: Router, commit: () => void) {
  R.get("/v1/bare-metal", (r) => {
    const { user, pid } = projectQ(r);
    const limit = limitQ(r), cursor = r.q("cursor", str(), null);
    r.check();
    const project = P.require(user, pid, "read", SERVICE);
    const rows = where("bare_metal_allocations", (a) => a.organisation_id === user.organisation_id && a.project_id === project.id)
      .sort((a, b) => b.created_at - a.created_at || (a.id < b.id ? -1 : 1));
    return page(rows, limit, cursor, allocationOut);
  });
  R.post("/v1/bare-metal", (r) => {
    const { user, pid } = projectQ(r);
    const body = r.body(BareMetalIn);
    r.check();
    const project = P.require(user, pid, "create", SERVICE);
    const wanted = body.nodes * GPUS_PER_NODE;
    // One capacity ledger (docs/CAPACITY-LEDGER.md): the project quota, then the tenant quota and the regional pool.
    if (!Sv.fits(project, wanted, "direct"))
      deny("quota_exceeded", `${wanted} GPUs would exceed the project quota of ${project.gpu_quota}`);
    const org = byId("organisations", user.organisation_id)!;
    const [region] = Pl.place(org.id, project.id, body.region ?? null);
    const victims = Pl.check(org, region, body.gpu_type, wanted);
    let a: Row;
    try {
      a = provision(org, project, body.name, body.gpu_type, body.nodes, body.image_id, body.term, body.term_months, user.email, commit);
    } catch (e) {
      if (e instanceof BareMetalError) deny(e.code, e.message, e.status);
      throw e;
    }
    if (victims.length) Pl.preempt(victims);
    Pl.allocate(org.id, project.id, "bare_metal", a.id, region, a.gpu_type, wanted, `node.${a.gpu_type}.bare_metal`, now());
    P.audit(user, "bare_metal.allocate", a.id, { after: { gpu_type: a.gpu_type, nodes: a.nodes, image_id: a.image_id, term: a.term,
      region, hosts: hostsOf(a).map((h) => h.id) } });
    return allocationOut(a);
  }, 201);
  R.del("/v1/bare-metal/{allocation_id}", (r) => {
    const { user, pid } = projectQ(r);
    r.check();
    const project = P.require(user, pid, "create", SERVICE);
    const a = getAlloc(user, project, r.params.allocation_id);
    if (a.provisioning === "manual") deny("manual_allocation", "This allocation is provisioned manually; it is released after migration (B.10)", 409);
    if (a.status !== "released") { release(a); P.audit(user, "bare_metal.release", a.id); }
    return allocationOut(a);
  });
}

// products/baremetal/routes.py: customer, then internal.
export function register(R: Router) {
  const C = "/v1/bare-metal", I = "/v1/internal/bare-metal";
  R.get(`${C}/signing-key`, (r) => {
    P.currentUser(r);
    return { algorithm: "Ed25519", key_id: keyId(), public_key_pem: publicPem(), key_history: keyHistory() };
  });
  R.get(`${C}/images`, (r) => {
    const { user, pid } = projectQ(r); r.check();
    P.require(user, pid, "read", SERVICE);
    ensureImages();
    const rows = where("bm_images", (i) => i.organisation_id === null || i.organisation_id === user.organisation_id)
      .sort((a, b) => (a.kind !== b.kind ? (a.kind < b.kind ? 1 : -1) : a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
    return { items: rows.map(imageOut) };
  });
  R.post(`${C}/images`, (r) => {
    const { user, pid } = projectQ(r);
    const body = r.body(ImageIn); r.check();
    P.require(user, pid, "create", SERVICE);
    const known = new Set(Object.values(SERVER_TYPES));
    const unknown = sortedStrings(new Set(body.supported_server_types.filter((s: string) => !known.has(s))));
    if (unknown.length) deny("invalid_request", `Unknown server types: ${pyList(unknown)}`, 422);
    const img = insert("bm_images", { id: uuid(), organisation_id: user.organisation_id, name: body.name, os: body.os, kind: "customer",
      hardened: false, scan_status: "pending", scan_findings: [], supported_server_types: body.supported_server_types, url: body.url,
      checksum_sha256: body.checksum_sha256, created_by: user.email, created_at: now() });
    P.audit(user, "bare_metal.image.create", img.id, { after: { name: img.name, checksum_sha256: img.checksum_sha256 } });
    return imageOut(img);
  }, 201);
  R.post(`${C}/images/{image_id}/scan`, (r) => {
    const { user, pid } = projectQ(r); r.check();
    P.require(user, pid, "create", SERVICE);
    const img = find("bm_images", (i) => i.id === r.params.image_id && i.organisation_id === user.organisation_id);
    if (!img) deny("not_found", "Image not found", 404);
    scanImage(img);
    P.audit(user, "bare_metal.image.scan", img.id, { after: { scan_status: img.scan_status } });
    return imageOut(img);
  });
  R.get(`${C}/network`, (r) => {
    const { user, pid } = projectQ(r); r.check();
    P.require(user, pid, "read", SERVICE);
    const n = find("bm_tenant_networks", (x) => x.organisation_id === user.organisation_id);
    return { network: n ? networkOut(n) : null };
  });
  R.get(`${C}/tickets`, (r) => {
    const { user, pid } = projectQ(r);
    const limit = limitQ(r), cursor = r.q("cursor", str(), null); r.check();
    const project = P.require(user, pid, "read", SERVICE);
    const ids = new Set(where("bare_metal_allocations", (a) => a.organisation_id === user.organisation_id && a.project_id === project.id).map((a) => a.id));
    const rows = where("bm_tickets", (t) => t.organisation_id === user.organisation_id && ids.has(t.allocation_id))
      .sort((a, b) => b.created_at - a.created_at || (a.id < b.id ? -1 : 1));
    return page(rows, limit, cursor, ticketOut);
  });
  const report = (user: Row, project: Row, id: string) => {
    const x = find("bm_acceptances", (a) => a.id === id && a.organisation_id === user.organisation_id && a.project_id === project.id);
    if (!x) deny("not_found", "Report not found", 404);
    return x;
  };
  R.get(`${C}/acceptance-reports/{report_id}`, (r) => {
    const { user, pid } = projectQ(r); r.check();
    const project = P.require(user, pid, "read", SERVICE);
    return acceptanceOut(report(user, project, r.params.report_id));
  });
  R.get(`${C}/acceptance-reports/{report_id}/verify`, (r) => {
    const { user, pid } = projectQ(r); r.check();
    const project = P.require(user, pid, "read", SERVICE);
    const x = report(user, project, r.params.report_id);
    if (x.signature === null) return { valid: false, reason: "not_signed_yet", status: x.status };
    return { valid: verifyWith(x.key_id, x.payload, x.signature), key_id: x.key_id, accepted_at: iso(x.accepted_at), key_history: keyHistory() };
  });
  const sanitisation = (user: Row, project: Row, id: string) => {
    const ids = new Set(where("bare_metal_allocations", (a) => a.organisation_id === user.organisation_id && a.project_id === project.id).map((a) => a.id));
    const x = find("bm_sanitisation_reports", (s) => s.id === id && s.organisation_id === user.organisation_id && ids.has(s.allocation_id));
    if (!x) deny("not_found", "Report not found", 404);
    return x;
  };
  R.get(`${C}/sanitisation-reports/{report_id}`, (r) => {
    const { user, pid } = projectQ(r); r.check();
    const project = P.require(user, pid, "read", SERVICE);
    return sanitisationOut(sanitisation(user, project, r.params.report_id));
  });
  R.get(`${C}/sanitisation-reports/{report_id}/verify`, (r) => {
    const { user, pid } = projectQ(r); r.check();
    const project = P.require(user, pid, "read", SERVICE);
    const x = sanitisation(user, project, r.params.report_id);
    return { valid: verifyWith(x.key_id, x.payload, x.signature), key_id: x.key_id, key_history: keyHistory() };
  });
  R.get(`${C}/{allocation_id}`, (r) => {
    const { user, pid } = projectQ(r); r.check();
    const project = P.require(user, pid, "read", SERVICE);
    const a = getAlloc(user, project, r.params.allocation_id);
    const rep = acceptanceFor(a);
    const sans = where("bm_sanitisation_reports", (s) => s.organisation_id === user.organisation_id && s.allocation_id === a.id).sort((x, y) => x.created_at - y.created_at);
    return { ...allocationOut(a), hosts: hostsOf(a).map(tenantHostOut), acceptance_report_id: rep ? rep.id : null,
      sanitisation_report_ids: sans.map((s) => s.id) };
  });
  R.post(`${C}/{allocation_id}/accept`, (r) => {
    const { user, pid } = projectQ(r); r.check();
    const project = P.require(user, pid, "manage", SERVICE);
    const a = getAlloc(user, project, r.params.allocation_id);
    live(a);
    const rep = guard(() => accept(a, user.email));
    P.audit(user, "bare_metal.accept", a.id, { after: { accepted_at: A.pyIso(rep.accepted_at), report_id: rep.id } });
    return acceptanceOut(rep);
  });
  R.post(`${C}/{allocation_id}/reboot`, (r) => {
    const { user, pid } = projectQ(r);
    const body = r.body(HostActionIn, false); r.check();
    const project = P.require(user, pid, "create", SERVICE);
    const a = getAlloc(user, project, r.params.allocation_id);
    live(a);
    const hosts = guard(() => reboot(a, body?.host_id ?? null));
    P.audit(user, "bare_metal.reboot", a.id, { hosts: hosts.map((h) => h.id) });
    return { hosts: hosts.map(tenantHostOut) };
  });
  R.post(`${C}/{allocation_id}/reimage`, (r) => {
    const { user, pid } = projectQ(r);
    const body = r.body(ReimageIn); r.check();
    const project = P.require(user, pid, "create", SERVICE);
    const a = getAlloc(user, project, r.params.allocation_id);
    live(a);
    const hosts = guard(() => reimage(a, body.image_id, body.host_id));
    P.audit(user, "bare_metal.reimage", a.id, { image_id: body.image_id, hosts: hosts.map((h) => h.id) });
    return { hosts: hosts.map(tenantHostOut) };
  });

  // operator routes
  const op = (orgId: string | null, action: string, target: string, detail: any = null) => bmAudit(orgId, "operator", action, target, detail);
  const host = (id: string) => { const h = byId("bm_hosts", id); if (!h) deny("not_found", "Host not found", 404); return h; };
  const opR = (r: Req) => P.operator(r);
  R.get(`${I}/hosts`, (r) => {
    opR(r);
    const state = r.q("state", str(), null), gpu = r.q("gpu_type", str(), null), limit = limitQ(r, 100), cursor = r.q("cursor", str(), null);
    r.check();
    const rows = hostsByName(where("bm_hosts", (h) => (!state || h.state === state) && (!gpu || h.gpu_type === gpu)));
    return page(rows, limit, cursor, hostOut);
  });
  R.get(`${I}/hosts/{host_id}`, (r) => {
    opR(r);
    const h = host(r.params.host_id);
    const events = where("bm_host_events", (e) => e.host_id === h.id).sort((a, b) => a.seq - b.seq);
    const runs = where("bm_burn_in_results", (x) => x.host_id === h.id).sort((a, b) => a.at - b.at);
    return { ...hostOut(h), location: hostLocation(h.id), events: events.map((e) => ({ from: e.from_state, to: e.to_state, reason: e.reason, at: iso(e.at) })),
      burn_in: runs.map((x) => ({ suite: x.suite, passed: x.passed, checks: x.checks, at: iso(x.at) })) };
  });
  R.post(`${I}/hosts/import`, (r) => {
    opR(r);
    const body = r.body(HostsIn); r.check();
    const out = upsertDevices(body.hosts.map(device), "import");
    op(null, "bare_metal.hosts.import", "hosts", out);
    return out;
  }, 201);
  R.post(`${I}/inventory/sync`, (r) => { opR(r); const out = syncInventory(); op(null, "bare_metal.inventory.sync", "inventory", out); return out; });
  R.get(`${I}/inventory/coverage`, (r) => { opR(r); return inventoryCoverage(); });
  R.post(`${I}/reconcile`, (r) => { opR(r); const out = reconcileFleet(); op(null, "bare_metal.reconcile", "fleet", out); return out; });
  R.post(`${I}/hosts/{host_id}/transition`, (r) => {
    opR(r);
    const body = r.body(TransitionIn); r.check();
    const h = host(r.params.host_id);
    if (!STATES.includes(body.to)) deny("invalid_request", `Unknown state ${body.to}`, 422);
    if (body.to === "allocated" || h.state === "allocated") deny("illegal_transition", "Allocation and release go through the customer flow or break-fix", 409);
    const before = h.state;
    guard(() => move(h, body.to, `operator: ${body.reason}`));
    op(null, "bare_metal.host.transition", h.id, { before, after: h.state });
    return hostOut(h);
  });
  R.post(`${I}/hosts/{host_id}/onboard`, (r) => {
    opR(r);
    const h = host(r.params.host_id);
    guard(() => onboard(h));
    op(null, "bare_metal.host.onboard", h.id, { after: h.state });
    return hostOut(h);
  });
  R.post(`${I}/isolation-check`, (r) => { opR(r); const body = r.body(IsolationIn); r.check(); return isolationCheck(body.organisation_ids); });
  R.post(`${I}/images`, (r) => {
    opR(r);
    const body = r.body(PlatformImageIn); r.check();
    const img = insert("bm_images", { id: uuid(), organisation_id: null, name: body.name, os: body.os, kind: "platform", hardened: body.hardened,
      scan_status: "pending", scan_findings: [], supported_server_types: body.supported_server_types, url: body.url,
      checksum_sha256: body.checksum_sha256, created_by: "pipeline", created_at: now() });
    scanImage(img);
    op(null, "bare_metal.image.publish", img.id, { scan_status: img.scan_status });
    return imageOut(img);
  }, 201);
  R.post(`${I}/health-events`, (r) => {
    opR(r);
    const body = r.body(HealthEventsIn); r.check();
    return { results: guard(() => ingestHealth(body.events)) };
  });
  R.get(`${I}/tickets`, (r) => {
    opR(r);
    const status = r.q("status", str(), null); r.check();
    return { items: where("bm_tickets", (t) => !status || t.status === status).sort((a, b) => a.created_at - b.created_at)
      .map((t) => ({ ...ticketOut(t), organisation_id: t.organisation_id })) };
  });
  R.post(`${I}/legacy`, (r) => {
    opR(r);
    const body = r.body(LegacyIn); r.check();
    const org = byId("organisations", body.organisation_id), project = byId("projects", body.project_id);
    if (!org || !project || project.organisation_id !== org.id) deny("not_found", "Organisation or project not found", 404);
    const a = guard(() => importLegacy(org, project, body.name, body.hosts.map(device)));
    op(org.id, "bare_metal.legacy.import", a.id, { hosts: body.hosts.length });
    return allocationOut(a);
  }, 201);
  R.post(`${I}/migrations`, (r) => {
    opR(r);
    const body = r.body(MigrationIn); r.check();
    const a = byId("bare_metal_allocations", body.allocation_id);
    if (!a) deny("not_found", "Allocation not found", 404);
    if (a.provisioning !== "manual") deny("invalid_state", "Only manually provisioned allocations are migrated", 409);
    if (body.ends_at <= body.starts_at) deny("invalid_request", "The window must end after it starts", 422);
    const w = insert("bm_migration_windows", { id: uuid(), organisation_id: a.organisation_id, allocation_id: a.id, starts_at: body.starts_at,
      ends_at: body.ends_at, status: "planned", detail: [], created_at: now() });
    op(a.organisation_id, "bare_metal.migration.plan", w.id, { allocation_id: a.id });
    return { id: w.id, allocation_id: a.id, status: w.status, starts_at: iso(w.starts_at), ends_at: iso(w.ends_at) };
  }, 201);
  R.post(`${I}/migrations/{window_id}/run`, (r) => {
    opR(r);
    const w = byId("bm_migration_windows", r.params.window_id);
    if (!w) deny("not_found", "Migration window not found", 404);
    guard(() => runMigration(w));
    op(w.organisation_id, "bare_metal.migration.run", w.id, { status: w.status });
    return { id: w.id, status: w.status, detail: w.detail };
  });
  R.get(`${I}/migrations/report`, (r) => { opR(r); return migrationReport(); });
  R.get(`${I}/usage-reconciliation`, (r) => {
    opR(r);
    const orgId = r.q("organisation_id"), start = r.q("from", dt), end = r.q("to", dt); r.check();
    return { items: usageReconciliation(orgId, start, end) };
  });
}

export function init() {
  A.COMPUTE_SOURCES.push(computeSource);
}
export const reconcile = () => reconcileFleet();
void hex;
