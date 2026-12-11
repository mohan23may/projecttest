// The core routers (app/routers): projects, internal, models, endpoints, API keys, playground, datasets, training
// jobs, evaluations, usage and dev.
/* eslint-disable @typescript-eslint/no-explicit-any */
import * as A from "./adapters";
import { bool, def, deny, dict, int, iso, json, list, MAX_LIMIT, noContent, nullable, num, obj, opt, page, parseTime, pyList,
  Req, Reply, Router, Row, sortedStrings, str, uuid, any as anyS } from "./core";
import { fromB64, utf8 } from "./hash";
import { checkDeployable, LifecycleError } from "./infcatalogue";
import * as P from "./perm";
import * as Sv from "./services";
import { byId, find, insert, remove, S, tbl, where } from "./state";
import { stamp } from "./time";
import { convertDocuments, DOCUMENT_EXTENSIONS, FORMAT_KIND, validateJsonl } from "./documents";

const NAME = "^[a-z0-9][a-z0-9-]*$";
const limitQ = (r: Req) => r.q("limit", int({ ge: 1, le: MAX_LIMIT }), 50);

// ------------------------------------------------------------------ schemas (schemas.py)

export const GrantIn = obj({ principal_type: str({ pattern: "^(group|user)$" }), principal_id: str(),
  role: str({ pattern: "^(project_admin|developer|inference_user|viewer)$" }), services: opt(list(str())) });
const NewCluster = obj({ name: str(), type: str({ pattern: "^(kubernetes|slurm)$" }), gpu_type: str(), gpu_count: int({ gt: 0 }) });
export const ProjectIn = obj({ name: str({ min: 2, max: 40, pattern: NAME }),
  environment: def(str({ pattern: "^(production|development|sandbox)$" }), "development"), cluster_id: opt(str()),
  new_cluster: opt(NewCluster), gpu_quota: def(int({ ge: 0 }), 0), monthly_budget: opt(int({ ge: 0 })),
  services: { s: list(str()), factory: () => [] }, grants: { s: list(GrantIn), factory: () => [] } });
const ServicesIn = obj({ services: list(str()) });
const GroupIn = obj({ name: str(), member_emails: { s: list(str()), factory: () => [] } });
const OrgIn = obj({ name: str(), gpu_quota_total: int({ ge: 0 }), billing_mode: def(str({ pattern: "^(usage|contract)$" }), "usage"),
  admin_email: str() });
const EntitlementsIn = obj({ services: list(str()) });
const ModelIn = obj({ name: str({ min: 2, max: 64, pattern: "^[a-z0-9][a-z0-9._-]*$" }),
  source: def(str({ pattern: "^(uploaded|fine_tuned)$" }), "uploaded"), base_model: opt(str({ max: 200 })),
  description: opt(str({ max: 500 })) });
const ModelVersionIn = obj({ artifact_uri: str({ min: 3, max: 500, pattern: "^(s3://|hf://|mlflow-artifacts:/|runs:/|models:/)" }),
  kind: def(str({ pattern: "^(full|lora)$" }), "full") });
export const EndpointIn = obj({ name: str({ min: 2, max: 40, pattern: NAME }),
  type: def(str({ pattern: "^(serverless|dedicated|batch)$" }), "dedicated"), gpu_type: opt(str()),
  gpus_per_replica: def(int({ ge: 1, le: 16 }), 1), min_replicas: def(int({ ge: 0, le: 64 }), 1),
  max_replicas: def(int({ ge: 1, le: 64 }), 1), engine: def(str({ pattern: "^(vllm|nim)$" }), "vllm"),
  routing: opt(str({ pattern: "^(direct|dynamo)$" })) });
const DeployIn = obj({ model_version_id: str(), strategy: def(str({ pattern: "^(replace|canary)$" }), "replace"),
  traffic_percent: opt(int({ ge: 1, le: 100 })) });
const ApiKeyIn = obj({ name: str({ min: 1, max: 60 }), scopes: { s: list(str()), factory: () => ["inference"] } });
const ChatIn = obj({ endpoint_id: str(), messages: list(dict(), { min: 1, max: 50 }), max_tokens: def(int({ ge: 1, le: 4096 }), 256),
  temperature: def(num({ ge: 0, le: 2 }), 0.7) });
const DatasetIn = obj({ name: str({ min: 2, max: 60, pattern: "^[a-z0-9][a-z0-9._-]*$" }),
  format: def(str({ pattern: "^(jsonl|documents|preference|prompts|text|multimodal)$" }), "jsonl"), filename: opt(str({ max: 255 })), uri: opt(str({ max: 500 })),
  classification: def(str({ pattern: "^(public|internal|confidential|restricted)$" }), "internal") });
export const Hyperparams = obj({ epochs: def(int({ ge: 1, le: 20 }), 3), learning_rate: def(num({ gt: 0, le: 1e-2 }), 2e-4),
  batch_size: def(int({ ge: 1, le: 256 }), 8), lora_rank: def(int({ ge: 1, le: 256 }), 16), lora_alpha: def(int({ ge: 1, le: 512 }), 32),
  max_seq_length: def(int({ ge: 128, le: 32768 }), 2048), max_steps: def(int({ ge: 0, le: 1_000_000 }), 0) }, { forbid: true });
export const defaultHyperparams = () => ({ epochs: 3, learning_rate: 2e-4, batch_size: 8, lora_rank: 16, lora_alpha: 32,
  max_seq_length: 2048, max_steps: 0 });
const TrainingJobIn = obj({ base_model_version_id: str(), dataset_id: str(),
  output_model_name: str({ min: 2, max: 64, pattern: "^[a-z0-9][a-z0-9._-]*$" }), method: def(str({ pattern: "^lora$" }), "lora"),
  hyperparams: { s: Hyperparams, factory: defaultHyperparams }, gpu_type: str(), gpu_count: def(int({ ge: 1, le: 64 }), 1) });
const EvaluationIn = obj({ model_version_id: str(), baseline_version_id: opt(str()),
  suite: def(str({ pattern: "^(general|reasoning|truthfulness)$" }), "general"), max_regression: opt(num({ ge: 0, le: 0.5 })) });
const ProjectPatch = obj({ require_eval_gate: opt(bool()), auto_approve: opt(bool()),
  default_eval_suite: opt(str({ pattern: "^(general|reasoning|truthfulness|none)$" })), max_regression: opt(num({ ge: 0, le: 0.5 })) },
{ forbid: true });
const CollectIn = obj({ organisation_ids: opt(list(str())), start: { s: nullable(str()), default: null, alias: "from" },
  end: { s: nullable(str()), default: null, alias: "to" } });
const ClockIn = obj({ offset_seconds: num({ ge: 0, le: 90 * 86400 }) });

// ------------------------------------------------------------------ helpers

function projectOut(p: Row) {
  const clusters = where("project_clusters", (pc) => pc.project_id === p.id).map((pc) => {
    const c = byId("clusters", pc.cluster_id)!;
    return { id: c.id, name: c.name, namespace: pc.namespace };
  });
  return { id: p.id, name: p.name, environment: p.environment, status: p.status, gpu_quota: p.gpu_quota,
    monthly_budget: p.monthly_budget, services: sortedStrings(P.projectServiceKeys(p.id)), clusters };
}

function freeQuota(org: Row, exclude: string | null = null) {
  return org.gpu_quota_total - where("projects", (p) => p.organisation_id === org.id && p.id !== exclude).reduce((n, p) => n + p.gpu_quota, 0);
}

const ProjectQuotaIn = obj({ gpu_quota: int({ ge: 0, le: 100000 }) }, { forbid: true });

const settingsOut = (s: Row) => ({ require_eval_gate: s.require_eval_gate, auto_approve: s.auto_approve,
  default_eval_suite: s.default_eval_suite, max_regression: s.max_regression });

function checkPrincipal(orgId: string, g: Row) {
  const o = byId(g.principal_type === "group" ? "groups" : "users", g.principal_id);
  if (!o || o.organisation_id !== orgId) deny("not_found", `${g.principal_type} not found`, 404);
}

const servicesSorted = () => [...tbl("services")].sort((a, b) =>
  a.layer < b.layer ? -1 : a.layer > b.layer ? 1 : a.name < b.name ? -1 : a.name > b.name ? 1 : 0);

export function modelOut(m: Row) {
  const latest = Sv.latestVersion(m);
  return { id: m.id, name: m.name, source: m.source, base_model: m.base_model, description: m.description, license: m.license,
    project_id: m.project_id, created_at: iso(m.created_at), latest_version: latest ? versionOut(latest) : null };
}
export const versionOut = (v: Row) => ({ id: v.id, model_id: v.model_id, version: v.version, registry_version: v.registry_version,
  artifact_uri: v.artifact_uri, kind: v.kind, stage: v.stage, created_at: iso(v.created_at), created_by: v.created_by });

export function endpointOut(e: Row) {
  const canary = Sv.canaryOf(e);
  const routes = Sv.routesOf(e).map((r) => {
    const v = byId("model_versions", r.model_version_id)!;
    const m = byId("models", v.model_id)!;
    return { model_version_id: v.id, model_id: m.id, model_name: m.name, base_model: m.base_model ?? null, version: v.version, kind: v.kind, traffic_percent: r.traffic_percent,
      role: canary && v.id === canary.canary_version_id ? "canary" : "stable" };
  });
  return { id: e.id, project_id: e.project_id, name: e.name, type: e.type, gpu_type: e.gpu_type, gpus_per_replica: e.gpus_per_replica,
    min_replicas: e.min_replicas, max_replicas: e.max_replicas, engine: e.engine, routing: e.routing, status: e.status, url: e.url,
    model: e.model_name, routes, canary: canary ? { canary_version_id: canary.canary_version_id, stable_version_id: canary.stable_version_id,
      started_at: iso(canary.started_at), started_by: canary.started_by } : null, created_at: iso(e.created_at), created_by: e.created_by };
}

export function loadEndpoint(user: Row, projectId: string, endpointId: string, action: string): [Row, Row] {
  const project = P.getProject(user, projectId);
  const e = find("endpoints", (x) => x.id === endpointId && x.organisation_id === user.organisation_id && x.project_id === project.id &&
    x.status !== "deleted");
  if (!e) {
    P.requireAny(user, projectId, "read", ["inference", "serverless"]);
    deny("not_found", "Endpoint not found", 404);
  }
  P.require(user, projectId, action, P.ENDPOINT_SERVICE[e.type]);
  return [project, e];
}

const keyOut = (k: Row) => ({ id: k.id, name: k.name, last_four: k.last_four, scopes: k.scopes, created_at: iso(k.created_at),
  created_by: k.created_by, revoked_at: iso(k.revoked_at) });

const datasetOut = (d: Row) => ({ id: d.id, project_id: d.project_id, name: d.name, uri: d.uri, format: d.format,
  kind: FORMAT_KIND[d.format] ?? "chat", rows: d.rows,
  size_bytes: d.size_bytes, status: d.status, validation: d.validation, classification: d.classification ?? "internal", created_at: iso(d.created_at), created_by: d.created_by });

export function jobOut(j: Row) {
  return { id: j.id, project_id: j.project_id, status: j.status, message: j.message, method: j.method, hyperparams: j.hyperparams,
    gpu_type: j.gpu_type, gpu_count: j.gpu_count, gpu_seconds: j.gpu_seconds, base_model: j.base_model,
    base_model_version_id: j.base_model_version_id, dataset_id: j.dataset_id, model_id: j.model_id, model_version_id: j.model_version_id,
    output_uri: j.output_uri, created_at: iso(j.created_at), started_at: iso(j.started_at), finished_at: iso(j.finished_at),
    created_by: j.created_by, progress: j.external_id ? A.trainStatus(j.external_id).metrics ?? {} : {} };
}

export const evaluationOut = (e: Row) => ({ id: e.id, project_id: e.project_id, model_version_id: e.model_version_id,
  baseline_version_id: e.baseline_version_id, suite: e.suite, tasks: e.tasks, status: e.status, message: e.message, results: e.results,
  gate_passed: e.gate_passed, max_regression: e.max_regression, created_at: iso(e.created_at), started_at: iso(e.started_at),
  finished_at: iso(e.finished_at), created_by: e.created_by });

export const projectPrefix = (p: Row) => `s3://${A.DATASET_BUCKET}/${p.organisation_id}/${p.id}/`;

function loadDataset(project: Row, id: string) {
  const d = find("datasets", (x) => x.id === id && x.organisation_id === project.organisation_id && x.project_id === project.id);
  if (!d) deny("not_found", "Dataset not found", 404);
  return d;
}

function validateDataset(d: Row) {
  let source: Row | null = null;
  if (d.format === "documents") {
    const raw = A.storageBytes(d.uri);
    if (!raw) deny("upload_missing", "Nothing has been uploaded to the dataset's location yet", 409);
    let res;
    try { res = convertDocuments(d.uri.split("/").pop()!, raw); } catch (e) { deny("invalid_upload", (e as Error).message, 422); }
    const src = d.uri;
    d.uri = src.slice(0, src.lastIndexOf("/")) + ".jsonl";
    A.storagePut(d.uri, utf8(res.records.map((r: Row) => JSON.stringify(r)).join("\n")));
    d.format = "jsonl";
    source = { source_uri: src, ...res.report };
  }
  const size = A.storageSize(d.uri);
  if (size === null) deny("upload_missing", "Nothing has been uploaded to the dataset's location yet", 409);
  const text = new TextDecoder().decode(A.storageBytes(d.uri));
  const kind = FORMAT_KIND[d.format] ?? "chat";
  const project = byId("projects", d.project_id)!;
  const result: Row = validateJsonl(text.split(/\r\n|\r|\n/).filter((_, i, a) => !(i === a.length - 1 && a[i] === "")), kind,
    projectPrefix(project), kind === "multimodal" ? (uri: string) => A.storageSize(uri) !== null : null);
  if (source) result.documents = source;
  d.size_bytes = size; d.rows = result.valid_rows; d.validation = result;
  d.status = result.error_count === 0 ? "ready" : "invalid";
}

function utcWindow(r: Req): [number, number] {
  const f = r.q("from", str(), null), t = r.q("to", str(), null);
  const pf = f == null ? null : parseTime(f), pt = t == null ? null : parseTime(t);
  if (f != null && pf === null) r.errors.push({ type: "datetime_from_date_parsing", loc: ["query", "from"], msg: "Input should be a valid datetime or date", input: f });
  if (t != null && pt === null) r.errors.push({ type: "datetime_from_date_parsing", loc: ["query", "to"], msg: "Input should be a valid datetime or date", input: t });
  return [pf ?? NaN, pt ?? NaN];
}

function window(start: number, end: number): [number, number] {
  const e = Number.isNaN(end) ? Date.now() / 1000 : end;
  let s = start;
  if (Number.isNaN(s)) { const d = new Date(e * 1000); s = Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1) / 1000; }
  if (s >= e) deny("invalid_request", "`from` must be before `to`", 422);
  if (e - s > 366 * 86400) deny("invalid_request", "The window is at most 366 days", 422);
  return [s, e];
}

function usageScope(user: Row, projectId: string | null): Set<string> {
  if (projectId) { P.require(user, projectId, "read"); return new Set([projectId]); }
  P.requireOrgAdmin(user);
  return new Set(where("projects", (p) => p.organisation_id === user.organisation_id).map((p) => p.id));
}

function csv(rows: Row[], columns: string[]): string {
  const cell = (v: any) => {
    if (v === null || v === undefined) return "";
    let s = typeof v === "number" ? pyFloat(v) : typeof v === "boolean" ? (v ? "True" : "False") : String(v);
    if (/[",\r\n]/.test(s)) s = `"${s.replace(/"/g, '""')}"`;
    return s;
  };
  return [columns.join(","), ...rows.map((r) => columns.map((c) => cell(r[c])).join(","))].join("\r\n") + "\r\n";
}

function pyFloat(v: number): string {
  if (Number.isInteger(v) && Math.abs(v) < 1e16) return String(v);
  return String(v);
}

// ------------------------------------------------------------------ routes

export function register(R: Router) {
  // session.py (mock mode: no token, so no expiry)
  R.get("/v1/me", (r) => {
    const user = P.currentUser(r);
    const org = byId("organisations", user.organisation_id)!;
    return { email: user.email, organisation: { id: org.id, name: org.name }, is_org_admin: user.is_org_admin,
      auth_mode: "mock", token_expires_at: null };
  });
  R.post("/v1/auth/sign-out", (r) => {
    const user = P.currentUser(r);
    P.audit(user, "auth.sign_out", `user:${user.id}`, { auth_mode: "mock" });
    return noContent();
  });
  // projects.py
  R.get("/v1/organisation", (r) => {
    const user = P.currentUser(r);
    const org = byId("organisations", user.organisation_id)!;
    return { id: org.id, name: org.name, billing_mode: org.billing_mode, gpu_quota_total: org.gpu_quota_total,
      gpu_quota_free: freeQuota(org), is_org_admin: user.is_org_admin };
  });
  R.get("/v1/organisation/entitlements", (r) => {
    const user = P.currentUser(r);
    const ent = P.entitledKeys(user.organisation_id);
    return servicesSorted().map((s) => ({ key: s.key, name: s.name, layer: s.layer, package: s.package, screens: s.screens, entitled: ent.has(s.key) }));
  });
  R.get("/v1/projects", (r) => {
    const user = P.currentUser(r);
    return where("projects", (p) => p.organisation_id === user.organisation_id).sort((a, b) => (a.name < b.name ? -1 : 1))
      .filter((p) => user.is_org_admin || P.bindingsFor(user, p.id).length).map(projectOut);
  });
  R.post("/v1/projects", (r) => {
    const user = P.currentUser(r);
    const body = r.body(ProjectIn);
    r.check();
    return createProject(user, body);
  }, 201);
  R.get("/v1/projects/{project_id}", (r) => {
    const user = P.currentUser(r);
    const project = P.require(user, r.params.project_id, "read");
    return { ...projectOut(project), settings: settingsOut(Sv.settingsFor(project)) };
  });
  R.patch("/v1/projects/{project_id}", (r) => {
    const user = P.currentUser(r);
    const body = r.body(ProjectPatch);
    r.check();
    const project = P.require(user, r.params.project_id, "manage");
    const s = Sv.settingsFor(project);
    const before = settingsOut(s);
    for (const [k, v] of Object.entries(body)) if (v !== null) s[k] = k === "default_eval_suite" && v === "none" ? null : v;
    P.audit(user, "project.settings", project.id, { before, after: settingsOut(s) });
    return { ...projectOut(project), settings: settingsOut(s) };
  });
  // PATCH /v1/projects/{id}/quota (docs/CAPACITY-LEDGER.md): organisation admins only; at most what the organisation
  // has unallocated plus the project's current quota; not below what the project holds now or its Kueue queue quota.
  R.patch("/v1/projects/{project_id}/quota", (r) => {
    const user = P.currentUser(r);
    const body = r.body(ProjectQuotaIn);
    r.check();
    P.requireOrgAdmin(user);
    const project = P.require(user, r.params.project_id, "read");
    const org = byId("organisations", user.organisation_id)!;
    const free = freeQuota(org, project.id);
    if (body.gpu_quota > free) deny("quota_exceeded", `The organisation has ${free} GPUs to allocate to this project`);
    const held = Sv.ledgerInUse(Sv.projectLedger(project));
    if (body.gpu_quota < held) deny("quota_below_use", `The project holds ${held} GPUs now; release some before lowering its quota`, 409);
    const queue = find("wl_queue_settings", (q) => q.organisation_id === org.id && q.project_id === project.id);
    if (queue && body.gpu_quota < queue.gpu_quota) deny("quota_below_queue", `The project's Kueue queue has ${queue.gpu_quota} GPUs; lower it first`, 409);
    const before = project.gpu_quota;
    if (body.gpu_quota !== before) {
      project.gpu_quota = body.gpu_quota;
      P.audit(user, "project.quota", project.id, { before: { gpu_quota: before }, after: { gpu_quota: body.gpu_quota }, held });
    }
    return { ...projectOut(project), gpu_quota_free: freeQuota(org), in_use: Sv.ledgerOut(Sv.projectLedger(project)) };
  });
  R.put("/v1/projects/{project_id}/services", (r) => {
    const user = P.currentUser(r);
    const body = r.body(ServicesIn);
    r.check();
    return setServices(user, r.params.project_id, body.services);
  });
  R.get("/v1/clusters", (r) => {
    const user = P.currentUser(r);
    return where("clusters", (c) => c.organisation_id === user.organisation_id).sort((a, b) => (a.name < b.name ? -1 : 1))
      .map((c) => ({ id: c.id, name: c.name, type: c.type, gpu_type: c.gpu_type, gpu_count: c.gpu_count, status: c.status }));
  });
  R.get("/v1/groups", (r) => {
    const user = P.currentUser(r);
    return where("groups", (g) => g.organisation_id === user.organisation_id).sort((a, b) => (a.name < b.name ? -1 : 1))
      .map((g) => ({ id: g.id, name: g.name }));
  });
  R.post("/v1/groups", (r) => {
    const user = P.currentUser(r);
    const body = r.body(GroupIn);
    r.check();
    P.requireOrgAdmin(user);
    const g = insert("groups", { id: uuid(), organisation_id: user.organisation_id, name: body.name, external_id: null });
    for (const email of body.member_emails) {
      const m = find("users", (u) => u.email === email && u.organisation_id === user.organisation_id);
      if (!m) deny("not_found", `User not found: ${email}`, 404);
      insert("group_members", { group_id: g.id, user_id: m.id });
    }
    return { id: g.id, name: g.name };
  }, 201);
  R.get("/v1/projects/{project_id}/role-bindings", (r) => {
    const user = P.currentUser(r);
    P.require(user, r.params.project_id, "manage");
    return where("role_bindings", (b) => b.project_id === r.params.project_id).map((b) => ({ id: b.id, principal_type: b.principal_type,
      principal_id: b.principal_id, role: b.role, services: b.services }));
  });
  R.post("/v1/projects/{project_id}/role-bindings", (r) => {
    const user = P.currentUser(r);
    const body = r.body(GrantIn);
    r.check();
    const project = P.require(user, r.params.project_id, "manage");
    checkPrincipal(user.organisation_id, body);
    const b = insert("role_bindings", { id: uuid(), project_id: project.id, ...body });
    P.audit(user, "access.grant", project.id, body);
    return { id: b.id };
  }, 201);
  R.del("/v1/projects/{project_id}/role-bindings/{binding_id}", (r) => {
    const user = P.currentUser(r);
    const project = P.require(user, r.params.project_id, "manage");
    const b = byId("role_bindings", r.params.binding_id);
    if (!b || b.project_id !== project.id) deny("not_found", "Binding not found", 404);
    remove("role_bindings", (x) => x.id === b.id);
    P.audit(user, "access.revoke", project.id, { binding: b.id });
    return noContent();
  });
  R.get("/v1/me/access", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    r.check();
    const project = P.getProject(user, projectId);
    if (!user.is_org_admin && !P.bindingsFor(user, project.id).length) deny("not_found", "Project not found", 404);
    const ent = P.entitledKeys(user.organisation_id), enabled = P.projectServiceKeys(project.id);
    const services = servicesSorted().map((s) => {
      let state: string, actions: string[];
      if (!ent.has(s.key)) { state = "not_in_plan"; actions = []; }
      else if (!enabled.has(s.key) && s.package !== "included") { state = "not_enabled"; actions = []; }
      else { actions = sortedStrings(P.allowedActions(user, project, s.key)); state = actions.length ? "allowed" : "no_access"; }
      return { key: s.key, name: s.name, layer: s.layer, screens: s.screens, state, actions };
    });
    return { project_id: project.id, is_org_admin: user.is_org_admin, services };
  });

  // internal.py
  R.post("/v1/internal/organisations", (r) => {
    P.operator(r);
    const body = r.body(OrgIn);
    r.check();
    if (find("organisations", (o) => o.name === body.name)) deny("already_exists", "Organisation exists", 409);
    const o = insert("organisations", { id: uuid(), name: body.name, rafay_org_id: A.orchCreateOrg(body.name), gpu_quota_total: body.gpu_quota_total,
      billing_mode: body.billing_mode });
    insert("users", { id: uuid(), organisation_id: o.id, email: body.admin_email, is_org_admin: true });
    for (const k of ["observability", "security"]) insert("entitlements", { id: uuid(), organisation_id: o.id, service_key: k, status: "active" });
    return { id: o.id, name: o.name };
  }, 201);
  R.put("/v1/internal/organisations/{org_id}/entitlements", (r) => {
    P.operator(r);
    const body = r.body(EntitlementsIn);
    r.check();
    return setEntitlements(r.params.org_id, body.services);
  });
  R.post("/v1/internal/usage/collect", (r) => {
    P.operator(r);
    const body = r.body(CollectIn, false) ?? { organisation_ids: null, start: null, end: null };
    r.check();
    return Sv.ledgerRun(body.organisation_ids, body.start ? parseTime(body.start) : null, body.end ? parseTime(body.end) : null);
  });
  R.get("/v1/internal/runtimes", (r) => { P.operator(r); return { runtimes: [], known_kinds: ["dynamo", "llm-d", "nemo", "nim", "triton", "vllm"] }; });

  // models.py
  R.get("/v1/models", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id"), source = r.q("source", str({ pattern: "^(catalogue|fine_tuned|uploaded)$" }), null);
    const limit = limitQ(r), cursor = r.q("cursor", str(), null);
    r.check();
    const project = P.require(user, projectId, "read", "models");
    return page(Sv.modelsQuery(project, source), limit, cursor, modelOut);
  });
  R.post("/v1/models", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    const body = r.body(ModelIn);
    r.check();
    const project = P.require(user, projectId, "create", "models");
    if (find("models", (m) => m.organisation_id === project.organisation_id && m.project_id === project.id && m.name === body.name))
      deny("already_exists", "A model with this name exists in the project", 409);
    const m = Sv.createModel(project, user, body);
    P.audit(user, "model.create", m.id, { name: m.name, source: m.source });
    return modelOut(m);
  }, 201);
  const modelOr404 = (project: Row, id: string) => { const m = Sv.getModel(project, id); if (!m) deny("not_found", "Model not found", 404); return m; };
  R.get("/v1/models/{model_id}", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    r.check();
    const project = P.require(user, projectId, "read", "models");
    return modelOut(modelOr404(project, r.params.model_id));
  });
  R.get("/v1/models/{model_id}/versions", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id"), limit = limitQ(r), cursor = r.q("cursor", str(), null);
    r.check();
    const project = P.require(user, projectId, "read", "models");
    return page(Sv.versionsQuery(modelOr404(project, r.params.model_id)), limit, cursor, versionOut);
  });
  R.post("/v1/models/{model_id}/versions", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    const body = r.body(ModelVersionIn);
    r.check();
    const project = P.require(user, projectId, "create", "models");
    const m = modelOr404(project, r.params.model_id);
    if (m.source !== "uploaded") deny("invalid_request", `Versions of a ${m.source} model cannot be uploaded`, 409);
    const v = Sv.registerVersion(m, user.email, { artifact_uri: body.artifact_uri, kind: body.kind });
    P.audit(user, "model_version.register", v.id, { model_id: m.id, version: v.version, stage: "candidate" });
    return versionOut(v);
  }, 201);
  R.get("/v1/model-versions/{version_id}", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    r.check();
    const project = P.require(user, projectId, "read", "models");
    const v = Sv.getVersion(project, r.params.version_id);
    if (!v) deny("not_found", "Model version not found", 404);
    const m = byId("models", v.model_id)!;
    const endpoints = where("endpoint_routes", (er) => er.model_version_id === v.id && er.organisation_id === project.organisation_id &&
      er.project_id === project.id).map((er) => { const e = byId("endpoints", er.endpoint_id)!; return { id: e.id, name: e.name, traffic_percent: er.traffic_percent }; });
    return { ...versionOut(v), model: { id: m.id, name: m.name, source: m.source },
      lineage: { base_model: m.base_model, dataset_id: v.dataset_id, job_id: v.job_id, evaluation_id: v.eval_id, endpoints } };
  });
  // Approve and reject are decisions: they need `manage`, and the approver may not be the version's author (separation
  // of duties). Archive needs `create` (routers/models.py).
  const stageChange = (change: (v: Row, s: Row) => void, action = "create", notAuthor = false) => (r: Req) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    r.check();
    const project = P.require(user, projectId, action, "models");
    const v = Sv.getVersion(project, r.params.version_id);
    if (!v) deny("not_found", "Model version not found", 404);
    if (notAuthor && v.created_by === user.email)
      deny("separation_of_duties", "The author of a model version cannot approve it; ask another project admin");
    const before = v.stage;
    try { change(v, Sv.settingsFor(project)); } catch (e) { Sv.raise(e); }
    P.audit(user, "model_version.stage", v.id, { before, after: v.stage });
    return versionOut(v);
  };
  R.post("/v1/model-versions/{version_id}/approve", stageChange((v, s) => Sv.approve(v, s), "manage", true));
  R.post("/v1/model-versions/{version_id}/reject", stageChange((v) => Sv.reject(v), "manage"));
  R.post("/v1/model-versions/{version_id}/archive", stageChange((v) => Sv.archive(v)));

  // endpoints.py
  const SERVICES = ["inference", "serverless"];
  R.get("/v1/endpoints", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id"), limit = limitQ(r), cursor = r.q("cursor", str(), null);
    r.check();
    const [project, readable] = P.requireAny(user, projectId, "read", SERVICES);
    const types = Object.entries(P.ENDPOINT_SERVICE).filter(([, s]) => readable.includes(s)).map(([t]) => t);
    const rows = where("endpoints", (e) => e.organisation_id === user.organisation_id && e.project_id === project.id && e.status !== "deleted" &&
      types.includes(e.type)).sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : a.id < b.id ? -1 : 1));
    return page(rows, limit, cursor, endpointOut);
  });
  R.post("/v1/endpoints", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    const body = r.body(EndpointIn);
    r.check();
    const project = P.require(user, projectId, "create", P.ENDPOINT_SERVICE[body.type]);
    if (find("endpoints", (e) => e.organisation_id === user.organisation_id && e.project_id === project.id && e.name === body.name && e.status !== "deleted"))
      deny("already_exists", "An endpoint with this name exists in the project", 409);
    let e: Row;
    try { e = Sv.createEndpoint(project, user, body); } catch (x) { Sv.raise(x); }
    P.audit(user, "endpoint.create", e!.id, { after: { name: e!.name, type: e!.type, routing: e!.routing } });
    return endpointOut(e!);
  }, 201);
  R.get("/v1/endpoints/{endpoint_id}", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    r.check();
    return endpointOut(loadEndpoint(user, projectId, r.params.endpoint_id, "read")[1]);
  });
  const split = (e: Row) => Object.fromEntries(Sv.routesOf(e).map((x) => [x.model_version_id, x.traffic_percent]));
  R.post("/v1/endpoints/{endpoint_id}/deploy", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    const body = r.body(DeployIn);
    r.check();
    const [project, e] = loadEndpoint(user, projectId, r.params.endpoint_id, "create");
    const v = Sv.getVersion(project, body.model_version_id);
    if (!v) deny("not_found", "Model version not found", 404);
    const before = split(e);
    let auto = false;
    try {
      checkDeployable(byId("models", v.model_id)!);
      auto = Sv.deploy(e, v, byId("models", v.model_id)!, Sv.settingsFor(project), body.strategy, body.traffic_percent, user.email);
    } catch (x) { Sv.raise(x); }
    if (auto) P.audit(user, "model_version.stage", v.id, { before: "candidate", after: "approved", reason: "require_eval_gate is off" });
    P.audit(user, "endpoint.deploy", e.id, { before, after: split(e), strategy: body.strategy });
    return endpointOut(e);
  });
  for (const action of ["promote", "rollback"]) {
    R.post(`/v1/endpoints/{endpoint_id}/${action}`, (r) => {
      const user = P.currentUser(r);
      const projectId = r.q("project_id");
      r.check();
      const [, e] = loadEndpoint(user, projectId, r.params.endpoint_id, "create");
      const before = split(e);
      try { (action === "promote" ? Sv.promote : Sv.rollback)(e); } catch (x) { Sv.raise(x); }
      P.audit(user, `endpoint.${action}`, e.id, { before, after: split(e) });
      return endpointOut(e);
    });
  }
  R.del("/v1/endpoints/{endpoint_id}", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    r.check();
    const [, e] = loadEndpoint(user, projectId, r.params.endpoint_id, "create");
    Sv.deleteEndpoint(e);
    P.audit(user, "endpoint.delete", e.id, { before: { status: "ready" }, after: { status: "deleted" } });
    return noContent();
  });

  // api_keys.py
  const SCOPE_ACTION: Record<string, string> = { inference: "use" };
  const isManager = (user: Row, project: Row, services: string[]) => services.some((s) => P.can(user, project, "manage", s));
  R.get("/v1/api-keys", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id"), limit = limitQ(r), cursor = r.q("cursor", str(), null);
    r.check();
    const [project, readable] = P.requireAny(user, projectId, "read", SERVICES);
    const mgr = isManager(user, project, readable);
    const rows = where("api_keys", (k) => k.organisation_id === user.organisation_id && k.project_id === project.id && (mgr || k.created_by === user.email))
      .sort((a, b) => b.created_at - a.created_at);
    return page(rows, limit, cursor, keyOut);
  });
  R.post("/v1/api-keys", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    const body = r.body(ApiKeyIn);
    r.check();
    // A key carries only scopes whose action its creator holds: `inference` calls models and needs `use`.
    const unknown = body.scopes.filter((s: string) => !(s in SCOPE_ACTION));
    if (unknown.length || !body.scopes.length) deny("invalid_request", `Unknown scopes: ${pyList(sortedStrings(new Set(unknown)))}`, 422);
    const [project] = P.requireAny(user, projectId, "read", SERVICES);
    for (const scope of sortedStrings(new Set(body.scopes as string[])))
      if (!SERVICES.some((s) => P.can(user, project, SCOPE_ACTION[scope], s))) deny("role_not_allowed", `Your role does not allow keys with the '${scope}' scope`);
    const scopes = sortedStrings(new Set(body.scopes));
    const created = A.gwCreateKey(project.organisation_id, project.id, body.name, scopes);
    const k = insert("api_keys", { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, name: body.name,
      last_four: created.secret.slice(-4), scopes, external_id: created.external_id, created_at: stamp(), created_by: user.email, revoked_at: null });
    P.audit(user, "api_key.create", k.id, { after: { name: k.name, last_four: k.last_four } });
    return { ...keyOut(k), secret: created.secret };
  }, 201);
  R.del("/v1/api-keys/{key_id}", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    r.check();
    const [project, readable] = P.requireAny(user, projectId, "read", SERVICES);
    const k = find("api_keys", (x) => x.id === r.params.key_id && x.organisation_id === user.organisation_id && x.project_id === project.id);
    if (!k) deny("not_found", "API key not found", 404);
    if (!isManager(user, project, readable) && k.created_by !== user.email) deny("role_not_allowed", "Only a project admin can revoke another user's key");
    if (k.revoked_at == null) {
      A.gwRevokeKey(k.external_id);
      k.revoked_at = stamp();
      P.audit(user, "api_key.revoke", k.id, { before: { revoked: false }, after: { revoked: true } });
    }
    return noContent();
  });

  // playground.py
  R.post("/v1/playground/chat", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    const body = r.body(ChatIn);
    r.check();
    const [, e] = loadEndpoint(user, projectId, body.endpoint_id, "use");
    if (!Sv.routesOf(e).length) deny("not_deployed", "Deploy a model version to this endpoint first", 409);
    try { return A.gwChat(e.model_name, body.messages); } catch (x) {
      if (x instanceof A.GatewayError) deny(x.code, x.message, x.status >= 500 ? 502 : x.status);
      throw x;
    }
  });

  // datasets.py
  R.get("/v1/datasets", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id"), limit = limitQ(r), cursor = r.q("cursor", str(), null);
    r.check();
    const project = P.require(user, projectId, "read", "models");
    return page(where("datasets", (d) => d.organisation_id === user.organisation_id && d.project_id === project.id)
      .sort((a, b) => b.created_at - a.created_at), limit, cursor, datasetOut);
  });
  R.post("/v1/datasets", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    const body = r.body(DatasetIn);
    r.check();
    const project = P.require(user, projectId, "create", "models");
    if (find("datasets", (d) => d.organisation_id === user.organisation_id && d.project_id === project.id && d.name === body.name))
      deny("already_exists", "A dataset with this name exists in the project", 409);
    const prefix = projectPrefix(project);
    if (body.uri != null && (!body.uri.startsWith(prefix) || body.uri.includes(".."))) deny("uri_outside_project", `Point only to data under ${prefix}`, 422);
    const d = { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, name: body.name, uri: body.uri || "",
      format: body.format, rows: null, size_bytes: null, status: "awaiting_upload", validation: null, classification: body.classification, created_at: stamp(), created_by: user.email };
    let upload: Row | null = null;
    if (body.format === "documents") {
      const name = (body.filename ?? "").replace(/\\/g, "/").split("/").pop() ?? "";
      const dot = name.lastIndexOf(".");
      const ext = dot > 0 ? name.slice(dot).toLowerCase() : "";
      if (!DOCUMENT_EXTENSIONS.includes(ext) || body.uri != null)
        deny("invalid_request", `documents need a filename ending in one of ${pyList([...DOCUMENT_EXTENSIONS].sort())}`, 422);
      insert("datasets", d);
      d.uri = `${prefix}datasets/${d.id}/source${ext}`;
      const t = A.uploadUrl(d.uri);
      upload = { url: t.url, method: "PUT", expires_at: t.expires_at };
    } else if (body.uri == null) {
      insert("datasets", d);
      d.uri = `${prefix}datasets/${d.id}.jsonl`;
      const t = A.uploadUrl(d.uri);
      upload = { url: t.url, method: "PUT", expires_at: t.expires_at };
    } else {
      insert("datasets", d);
      try { validateDataset(d); } catch (e) { remove("datasets", (x) => x.id === d.id); throw e; }
    }
    P.audit(user, "dataset.create", d.id, { after: { name: d.name, status: d.status, classification: d.classification } });
    return { ...datasetOut(d), upload };
  }, 201);
  R.get("/v1/datasets/{dataset_id}", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    r.check();
    return datasetOut(loadDataset(P.require(user, projectId, "read", "models"), r.params.dataset_id));
  });
  R.post("/v1/datasets/{dataset_id}/complete", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    r.check();
    const project = P.require(user, projectId, "create", "models");
    const d = loadDataset(project, r.params.dataset_id);
    const before = d.status;
    const snapshot = { ...d };
    try { validateDataset(d); } catch (e) { Object.assign(d, snapshot); throw e; }
    P.audit(user, "dataset.validate", d.id, { before, after: d.status });
    return datasetOut(d);
  });

  // training_jobs.py
  const loadJob = (project: Row, id: string) => {
    const j = find("training_jobs", (x) => x.id === id && x.organisation_id === project.organisation_id && x.project_id === project.id);
    if (!j) deny("not_found", "Training job not found", 404);
    return j;
  };
  R.get("/v1/training-jobs", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id"), limit = limitQ(r), cursor = r.q("cursor", str(), null);
    r.check();
    const project = P.require(user, projectId, "read", "models");
    return page(where("training_jobs", (j) => j.organisation_id === user.organisation_id && j.project_id === project.id)
      .sort((a, b) => b.created_at - a.created_at), limit, cursor, jobOut);
  });
  R.post("/v1/training-jobs", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    const body = r.body(TrainingJobIn);
    r.check();
    const project = P.require(user, projectId, "create", "models");
    let job: Row;
    try { job = Sv.trainSubmit(project, user, body); } catch (e) { Sv.raise(e); }
    P.audit(user, "training_job.create", job!.id, { after: { status: job!.status, gpu_count: job!.gpu_count, dataset_id: job!.dataset_id, model_id: job!.model_id } });
    return jobOut(job!);
  }, 201);
  R.get("/v1/training-jobs/{job_id}", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    r.check();
    const job = loadJob(P.require(user, projectId, "read", "models"), r.params.job_id);
    Sv.trainReconcile(job);
    return jobOut(job);
  });
  R.post("/v1/training-jobs/{job_id}/cancel", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    r.check();
    const job = loadJob(P.require(user, projectId, "create", "models"), r.params.job_id);
    try { Sv.trainCancel(job); } catch (e) { Sv.raise(e); }
    P.audit(user, "training_job.cancel", job.id, { after: { status: job.status } });
    return jobOut(job);
  });
  R.get("/v1/training-jobs/{job_id}/logs", (r): Reply => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    r.check();
    const external = loadJob(P.require(user, projectId, "read", "models"), r.params.job_id).external_id;
    return { status: 200, contentType: "text/event-stream", headers: { "cache-control": "no-cache" }, stream: logStream(external) };
  });

  // evaluations.py
  R.post("/v1/evaluations", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    const body = r.body(EvaluationIn);
    r.check();
    const project = P.require(user, projectId, "create", "models");
    const v = Sv.getVersion(project, body.model_version_id);
    if (!v) deny("not_found", "Model version not found", 404);
    let baseline: Row | undefined;
    if (body.baseline_version_id) {
      baseline = Sv.getVersion(project, body.baseline_version_id);
      if (!baseline) deny("not_found", "Baseline version not found", 404);
    }
    let ev: Row;
    try { ev = Sv.evalSubmit(project, user.email, v, baseline, body.suite, body.max_regression); } catch (e) { Sv.raise(e); }
    return evaluationOut(ev!);
  }, 201);
  R.get("/v1/evaluations", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id"), mv = r.q("model_version_id", str(), null), limit = limitQ(r), cursor = r.q("cursor", str(), null);
    r.check();
    const project = P.require(user, projectId, "read", "models");
    return page(where("evaluations", (e) => e.organisation_id === user.organisation_id && e.project_id === project.id && (!mv || e.model_version_id === mv))
      .sort((a, b) => b.created_at - a.created_at), limit, cursor, evaluationOut);
  });
  R.get("/v1/evaluations/{evaluation_id}", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id");
    r.check();
    const project = P.require(user, projectId, "read", "models");
    const ev = find("evaluations", (e) => e.id === r.params.evaluation_id && e.organisation_id === user.organisation_id && e.project_id === project.id);
    if (!ev) deny("not_found", "Evaluation not found", 404);
    Sv.evalReconcile(ev);
    return evaluationOut(ev);
  });

  // usage.py
  R.get("/v1/usage", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id", str(), null);
    const [f, t] = utcWindow(r);
    const groupBy = r.q("group_by", str({ pattern: "^(sku|service|resource|day|project|meter)$" }), "sku");
    r.check();
    const scope = usageScope(user, projectId);
    const [s, e] = window(f, t);
    const rep = Sv.usageReport(byId("organisations", user.organisation_id)!, scope, s, e);
    return { ...rep, group_by: groupBy, groups: Sv.group(rep.lines, groupBy) };
  });
  R.get("/v1/usage/export", (r): Reply => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id", str(), null);
    const [f, t] = utcWindow(r);
    const format = r.q("format", str({ pattern: "^(csv|focus)$" }), "csv");
    r.check();
    const scope = usageScope(user, projectId);
    const [s, e] = window(f, t);
    const org = byId("organisations", user.organisation_id)!;
    const rep = Sv.usageReport(org, scope, s, e);
    let rows: Row[], columns: string[];
    if (format === "focus") {
      rows = Sv.focusRows(rep, org);
      columns = rows.length ? Object.keys(rows[0]) : ["BillingAccountId", "SubAccountId", "ServiceCategory", "SkuId", "ConsumedQuantity",
        "ConsumedUnit", "PricingQuantity", "PricingUnit", "ListCost", "BilledCost", "ChargePeriodStart", "ChargePeriodEnd"];
    } else {
      rows = rep.lines;
      columns = ["day", "project", "service_key", "resource_kind", "resource_name", "meter", "quantity", "unit", "sku", "pricing_quantity",
        "pricing_unit", "unit_price", "amount"];
    }
    const headers: Record<string, string> = { "content-disposition": `attachment; filename="usage-${format}.csv"`, "x-data-as-of": rep.data_as_of ?? "" };
    if (format === "focus") headers["x-focus-version"] = Sv.FOCUS_VERSION;
    return { status: 200, text: csv(rows, columns), contentType: "text/csv; charset=utf-8", headers };
  });
  // The rate card follows the billing mode (contract customers see none) and the role: organisation admins and members
  // who can create billable resources see it; inference users and viewers do not (routers/usage.py).
  R.get("/v1/prices", (r) => {
    const user = P.currentUser(r);
    const org = byId("organisations", user.organisation_id)!;
    if (!user.is_org_admin && !where("projects", (p) => p.organisation_id === org.id).some((p) => P.allowedActions(user, p, null).has("create")))
      deny("role_not_allowed", "Prices are shown to organisation admins and members who can create resources");
    return Sv.rateCard(org);
  });

}

// dev.py (mounted: every adapter is a mock). Registered after the product routes, as in main.py.
export function registerDev(R: Router) {
  R.put("/v1/dev/storage/{path:path}", (r) => {
    const expires = r.q("expires", int()), signature = r.q("signature");
    r.check();
    const uri = "s3://" + r.params.path;
    if (expires < Date.now() / 1000 || signature !== A.storageSign(uri, expires)) deny("signature_invalid", "Upload URL is invalid or expired", 403);
    const body = r.raw ?? new Uint8Array();
    if (body.length > 500 * 1024 * 1024) deny("too_large", "Development storage accepts up to 500 MB (MAX_UPLOAD_MB)", 413);
    A.storagePut(uri, body);
    return { uri, size_bytes: body.length };
  });
  R.put("/v1/dev/clock", (r) => {
    const body = r.body(ClockIn);
    r.check();
    S.offset = body.offset_seconds;
    return { offset_seconds: body.offset_seconds };
  });
  void json; void anyS; void fromB64;
}

function logStream(external: string): ReadableStream<Uint8Array> {
  const enc = new TextEncoder();
  let sent = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;
  const deadline = Date.now() + 3600_000;
  return new ReadableStream<Uint8Array>({
    start(controller) {
      const tick = () => {
        try {
          const lines = A.trainLogs(external);
          for (const line of lines.slice(sent)) controller.enqueue(enc.encode(`data: ${line}\n\n`));
          sent = Math.max(sent, lines.length);
          const state = A.trainStatus(external).state;
          if (A.TERMINAL.includes(state) || Date.now() > deadline) {
            controller.enqueue(enc.encode(`event: end\ndata: ${state}\n\n`));
            controller.close();
            return;
          }
          timer = setTimeout(tick, 1000);
        } catch (e) { try { controller.error(e); } catch { /* closed */ } }
      };
      tick();
    },
    cancel() { if (timer) clearTimeout(timer); },
  });
}

// ------------------------------------------------------------------ shared operations (also used by the seed)

export function createProject(user: Row, body: Row) {
  P.requireOrgAdmin(user);
  const org = byId("organisations", user.organisation_id)!;
  const notEntitled = body.services.filter((s: string) => !P.entitledKeys(org.id).has(s));
  if (notEntitled.length) deny("service_not_in_plan", `Not in the organisation plan: ${pyList(sortedStrings(new Set(notEntitled)))}`);
  if (body.cluster_id && body.new_cluster) deny("invalid_request", "Give cluster_id or new_cluster, not both", 422);
  let project = find("projects", (p) => p.organisation_id === org.id && p.name === body.name);
  if (project && project.status === "active") deny("already_exists", "A project with this name exists", 409);
  if (body.gpu_quota > freeQuota(org, project ? project.id : null)) deny("quota_exceeded", "GPU quota is more than the organisation has free");
  if (!project) project = insert("projects", { id: uuid(), organisation_id: org.id, name: body.name, environment: body.environment,
    status: "provisioning", gpu_quota: body.gpu_quota, monthly_budget: body.monthly_budget, rafay_project_id: null, created_at: stamp() });
  project.rafay_project_id = A.orchCreateProject(org.rafay_org_id || org.id, body.name);
  let cluster: Row | undefined;
  if (body.cluster_id) {
    cluster = byId("clusters", body.cluster_id);
    if (!cluster || cluster.organisation_id !== org.id) deny("not_found", "Cluster not found", 404);
  } else if (body.new_cluster) {
    const nc = body.new_cluster;
    cluster = find("clusters", (c) => c.organisation_id === org.id && c.name === nc.name);
    if (!cluster) cluster = insert("clusters", { id: uuid(), organisation_id: org.id, name: nc.name, type: nc.type, gpu_type: nc.gpu_type,
      gpu_count: nc.gpu_count, status: "provisioning", rafay_cluster_id: null });
    cluster.rafay_cluster_id = A.orchCreateCluster(org.rafay_org_id || org.id, nc.name);
  }
  if (cluster && !find("project_clusters", (pc) => pc.project_id === project!.id && pc.cluster_id === cluster!.id))
    insert("project_clusters", { project_id: project.id, cluster_id: cluster.id, namespace: body.name });
  for (const k of body.services)
    if (!find("project_services", (ps) => ps.project_id === project!.id && ps.service_key === k)) insert("project_services", { project_id: project.id, service_key: k });
  const existing = new Set(where("role_bindings", (b) => b.project_id === project!.id).map((b) => `${b.principal_type}|${b.principal_id}|${b.role}`));
  for (const g of body.grants) {
    checkPrincipal(org.id, g);
    if (!existing.has(`${g.principal_type}|${g.principal_id}|${g.role}`))
      insert("role_bindings", { id: uuid(), project_id: project.id, principal_type: g.principal_type, principal_id: g.principal_id, role: g.role,
        services: g.services ?? null });
  }
  project.status = "active";
  P.audit(user, "project.create", project.id, { name: body.name });
  return projectOut(project);
}

export function setServices(user: Row, projectId: string, services: string[]) {
  const project = P.require(user, projectId, "manage");
  const notEntitled = services.filter((s) => !P.entitledKeys(user.organisation_id).has(s));
  if (notEntitled.length) deny("service_not_in_plan", `Not in the organisation plan: ${pyList(sortedStrings(new Set(notEntitled)))}`);
  remove("project_services", (ps) => ps.project_id === project.id);
  for (const k of new Set(services)) insert("project_services", { project_id: project.id, service_key: k });
  P.audit(user, "project.services", project.id, { services: sortedStrings(new Set(services)) });
  return projectOut(project);
}

export function setEntitlements(orgId: string, services: string[]) {
  if (!byId("organisations", orgId)) deny("not_found", "Organisation not found", 404);
  const known = new Set(tbl("services").map((s) => s.key));
  const unknown = services.filter((s) => !known.has(s));
  if (unknown.length) deny("invalid_request", `Unknown services: ${pyList(sortedStrings(new Set(unknown)))}`, 422);
  const wanted = new Set([...services, "observability", "security"]);
  remove("entitlements", (e) => e.organisation_id === orgId);
  for (const k of wanted) insert("entitlements", { id: uuid(), organisation_id: orgId, service_key: k, status: "active" });
  return { organisation_id: orgId, services: sortedStrings(wanted) };
}

export { LifecycleError };
