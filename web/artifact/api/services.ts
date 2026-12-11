// app/services: lifecycle, registry queries, training, evaluation, usage report and the usage ledger.
/* eslint-disable @typescript-eslint/no-explicit-any */
import * as A from "./adapters";
import { deny, isoDate, iso, round, Row, uuid } from "./core";
import { LifecycleError } from "./infcatalogue";
import { auditAs } from "./perm";
import { byId, find, insert, remove, S, tbl, where } from "./state";
import { stamp } from "./time";

export { LifecycleError };

export const raise = (e: unknown): never => {
  if (e instanceof LifecycleError) deny(e.code, e.message, e.status);
  throw e;
};

// ------------------------------------------------------------------ lifecycle

export const SERVING_STAGES = ["approved", "canary", "live"];

export const chooseRouting = (maxReplicas: number, requested: string | null) => requested || (maxReplicas > 1 ? "dynamo" : "direct");

// One capacity ledger (app/services/capacity.py, docs/CAPACITY-LEDGER.md): in_use = max(cluster, workloads) + direct.
// cluster: platform clusters (platform_allocations kind cluster); workloads: dedicated and batch endpoints and queued or
// running training jobs, which run on those clusters; direct: instances, enclaves and allocated bare-metal nodes (the
// bare_metal platform_allocations row is for pool accounting and is not counted again).
export type Ledger = { cluster: number; workloads: number; direct: number };
const r2 = (x: number) => Math.round(x * 100) / 100;
export const ledgerInUse = (l: Ledger) => Math.max(l.cluster, l.workloads) + l.direct;
export const ledgerOut = (l: Ledger) => ({ cluster_gpus: r2(l.cluster), workload_gpus: r2(l.workloads), direct_gpus: r2(l.direct), in_use: r2(ledgerInUse(l)) });
export function projectLedger(project: Row): Ledger {
  const org = project.organisation_id, pid = project.id;
  let workloads = 0, direct = 0, cluster = 0;
  for (const e of where("endpoints", (e) => e.organisation_id === org && e.project_id === pid && e.type !== "serverless" && e.status !== "deleted"))
    workloads += e.max_replicas * e.gpus_per_replica;
  for (const j of where("training_jobs", (j) => j.organisation_id === org && j.project_id === pid && ["queued", "running"].includes(j.status)))
    workloads += j.gpu_count;
  for (const a of where("bare_metal_allocations", (a) => a.organisation_id === org && a.project_id === pid && a.status === "allocated"))
    direct += a.nodes * a.gpus_per_node;
  for (const a of where("platform_allocations", (a) => a.organisation_id === org && a.project_id === pid && a.ended_at == null)) {
    if (a.resource_kind === "cluster") cluster += a.gpus;
    else if (a.resource_kind !== "bare_metal") direct += a.gpus;
  }
  return { cluster, workloads, direct };
}
export function fits(project: Row, gpus: number, kind: "cluster" | "workload" | "direct"): boolean {
  const l = projectLedger(project);
  const after = { cluster: l.cluster + (kind === "cluster" ? gpus : 0), workloads: l.workloads + (kind === "workload" ? gpus : 0),
    direct: l.direct + (kind === "direct" ? gpus : 0) };
  return ledgerInUse(after) <= project.gpu_quota;
}
export function organisationInUse(orgId: string): [number, Row[]] {
  const rows: Row[] = [];
  for (const p of where("projects", (p) => p.organisation_id === orgId).sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0))) {
    const l = projectLedger(p);
    if (ledgerInUse(l)) rows.push({ project_id: p.id, name: p.name, ...ledgerOut(l) });
  }
  return [r2(rows.reduce((t, r) => t + r.in_use, 0)), rows];
}
export const gpusInUse = (project: Row): number => ledgerInUse(projectLedger(project));

export const hasCluster = (project: Row) => where("project_clusters", (pc) => pc.project_id === project.id).length > 0;

export function createEndpoint(project: Row, user: Row, body: Row): Row {
  if (body.min_replicas > body.max_replicas) throw new LifecycleError(422, "invalid_request", "min_replicas is more than max_replicas");
  if (body.type !== "serverless") {
    if (!hasCluster(project))
      throw new LifecycleError(409, "no_cluster", "Dedicated and batch endpoints need a cluster attached to the project (SPEC.md 15.2)");
    if (!body.gpu_type) throw new LifecycleError(422, "invalid_request", "gpu_type is required for dedicated and batch endpoints");
    if (!fits(project, body.max_replicas * body.gpus_per_replica, "workload"))
      throw new LifecycleError(403, "quota_exceeded", "The endpoint needs more GPUs than the project has left");
  }
  const routing = chooseRouting(body.max_replicas, body.routing ?? null);
  const e = insert("endpoints", { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, name: body.name,
    type: body.type, gpu_type: body.type !== "serverless" ? body.gpu_type : null, gpus_per_replica: body.gpus_per_replica,
    min_replicas: body.min_replicas, max_replicas: body.max_replicas, engine: body.engine ?? "vllm", routing, status: "provisioning",
    url: null, model_name: `${project.name}/${body.name}`, external_id: null, created_at: stamp(), created_by: user.email, deleted_at: null });
  e.external_id = A.servingCreate({ endpoint_id: e.id, organisation_id: project.organisation_id, project_id: project.id,
    name: body.name, type: body.type, gpu_type: e.gpu_type, gpus_per_replica: body.gpus_per_replica, min_replicas: body.min_replicas,
    max_replicas: body.max_replicas, engine: e.engine, routing });
  e.status = A.servingStatus(e.external_id).state;
  return e;
}

export function settingsFor(project: Row): Row {
  let s = find("project_settings", (x) => x.project_id === project.id);
  if (!s) s = insert("project_settings", { project_id: project.id, organisation_id: project.organisation_id, require_eval_gate: true,
    auto_approve: false, default_eval_suite: null, max_regression: 0.0 });
  return s;
}

export const routesOf = (e: Row) => where("endpoint_routes", (r) => r.organisation_id === e.organisation_id && r.endpoint_id === e.id)
  .sort((a, b) => b.traffic_percent - a.traffic_percent);
export const canaryOf = (e: Row) => find("endpoint_canaries", (c) => c.endpoint_id === e.id);

export function restage(versionId: string) {
  const v = byId("model_versions", versionId);
  if (!v || v.organisation_id == null || !SERVING_STAGES.includes(v.stage)) return;
  const routes = where("endpoint_routes", (r) => r.model_version_id === v.id);
  const canaryEps = new Set(where("endpoint_canaries", (c) => c.canary_version_id === v.id).map((c) => c.endpoint_id));
  if (routes.some((r) => !canaryEps.has(r.endpoint_id))) v.stage = "live";
  else if (routes.length) v.stage = "canary";
  else v.stage = "approved";
}

export function checkDeployableStage(version: Row, settings: Row): boolean {
  if (SERVING_STAGES.includes(version.stage)) return false;
  if (version.stage === "candidate" && !settings.require_eval_gate) { version.stage = "approved"; return true; }
  if (version.stage === "candidate")
    throw new LifecycleError(409, "version_not_approved", `Version ${version.version} is a candidate; it must pass evaluation and be approved first`);
  throw new LifecycleError(409, "version_not_deployable", `Version ${version.version} is ${version.stage}`);
}

const route = (v: Row, m: Row, pct: number) => ({ model_version_id: v.id, artifact_uri: v.artifact_uri, kind: v.kind,
  base_model: m.base_model, traffic_percent: pct });

function publish(e: Row) {
  e.url = A.GATEWAY_URL;
  A.gwPublish(e.id, e.url, e.model_name, e.organisation_id, e.project_id);
}

export function deploy(endpoint: Row, version: Row, model: Row, settings: Row, strategy = "replace", traffic: number | null = null,
                       actor = "console"): boolean {
  if (endpoint.status !== "ready") throw new LifecycleError(409, "endpoint_not_ready", `Endpoint is ${endpoint.status}`);
  if (canaryOf(endpoint)) throw new LifecycleError(409, "canary_in_progress", "Promote or roll back the canary on this endpoint first");
  const current = routesOf(endpoint);
  if (strategy === "canary") {
    if (traffic == null || !(traffic >= 1 && traffic <= 99)) throw new LifecycleError(422, "invalid_request", "A canary needs traffic_percent from 1 to 99");
    if (current.length !== 1) throw new LifecycleError(409, "no_stable_route", "A canary needs one stable version on the endpoint; deploy with replace first");
    if (current[0].model_version_id === version.id) throw new LifecycleError(409, "already_serving", "This version already serves the endpoint");
  } else if (!(traffic == null || traffic === 100)) {
    throw new LifecycleError(422, "invalid_request", "replace always sends 100 percent; use strategy canary for a split");
  }
  const auto = checkDeployableStage(version, settings);
  if (strategy === "replace") {
    A.servingSetRoutes(endpoint.external_id, [route(version, model, 100)]);
    const ids = new Set(current.map((r) => r.id));
    remove("endpoint_routes", (r) => ids.has(r.id));
    insert("endpoint_routes", { id: uuid(), organisation_id: endpoint.organisation_id, project_id: endpoint.project_id,
      endpoint_id: endpoint.id, model_version_id: version.id, traffic_percent: 100 });
  } else {
    const stable = current[0];
    const sv = byId("model_versions", stable.model_version_id)!;
    const sm = byId("models", sv.model_id)!;
    A.servingSetRoutes(endpoint.external_id, [route(sv, sm, 100 - traffic!), route(version, model, traffic!)]);
    stable.traffic_percent = 100 - traffic!;
    insert("endpoint_routes", { id: uuid(), organisation_id: endpoint.organisation_id, project_id: endpoint.project_id,
      endpoint_id: endpoint.id, model_version_id: version.id, traffic_percent: traffic });
    insert("endpoint_canaries", { endpoint_id: endpoint.id, organisation_id: endpoint.organisation_id, project_id: endpoint.project_id,
      canary_version_id: version.id, stable_version_id: sv.id, started_at: stamp(), started_by: actor });
  }
  for (const vid of new Set([...current.map((r) => r.model_version_id), version.id])) restage(vid);
  publish(endpoint);
  return auto;
}

function finishCanary(endpoint: Row, keep: string): [string, string] {
  const canary = canaryOf(endpoint);
  if (!canary) throw new LifecycleError(409, "no_canary", "There is no canary on this endpoint");
  const kv = byId("model_versions", keep)!;
  A.servingSetRoutes(endpoint.external_id, [route(kv, byId("models", kv.model_id)!, 100)]);
  for (const r of routesOf(endpoint)) {
    if (r.model_version_id === keep) r.traffic_percent = 100;
    else remove("endpoint_routes", (x) => x.id === r.id);
  }
  const pair: [string, string] = [canary.canary_version_id, canary.stable_version_id];
  remove("endpoint_canaries", (c) => c.endpoint_id === endpoint.id);
  for (const v of pair) restage(v);
  return pair;
}

export const promote = (e: Row) => finishCanary(e, canaryOf(e)?.canary_version_id ?? "");
export const rollback = (e: Row) => finishCanary(e, canaryOf(e)?.stable_version_id ?? "");

export function deleteEndpoint(e: Row) {
  A.gwUnpublish(e.id);
  A.servingDelete(e.external_id);
  remove("endpoint_canaries", (c) => c.endpoint_id === e.id);
  const previous = routesOf(e);
  const ids = new Set(previous.map((r) => r.id));
  remove("endpoint_routes", (r) => ids.has(r.id));
  for (const r of previous) restage(r.model_version_id);
  e.status = "deleted";
  e.url = null;
  e.deleted_at = stamp();
}

function own(v: Row) {
  if (v.organisation_id == null) throw new LifecycleError(409, "catalogue_version", "Catalogue versions are managed by AI Cloud console");
}

export function latestEvaluation(v: Row): Row | undefined {
  return where("evaluations", (e) => e.organisation_id === v.organisation_id && e.model_version_id === v.id && e.status === "succeeded")
    .sort((a, b) => (b.finished_at ?? 0) - (a.finished_at ?? 0))[0];
}

export function approve(v: Row, settings: Row) {
  own(v);
  if (v.stage !== "candidate") throw new LifecycleError(409, "invalid_stage", `Only a candidate can be approved; this version is ${v.stage}`);
  if (settings.require_eval_gate) {
    const ev = latestEvaluation(v);
    if (!ev || !ev.gate_passed) throw new LifecycleError(409, "eval_gate_not_passed", "The latest evaluation has not passed the gate");
  }
  v.stage = "approved";
}
export function reject(v: Row) {
  own(v);
  if (!["candidate", "approved"].includes(v.stage)) throw new LifecycleError(409, "invalid_stage", `A ${v.stage} version cannot be rejected`);
  v.stage = "rejected";
}
export function archive(v: Row) {
  own(v);
  if (where("endpoint_routes", (r) => r.model_version_id === v.id).length)
    throw new LifecycleError(409, "version_in_use", "Remove the version from its endpoints first");
  if (v.stage === "archived") throw new LifecycleError(409, "invalid_stage", "Already archived");
  v.stage = "archived";
}

// ------------------------------------------------------------------ registry (services/registry.py)

const visible = (project: Row) => (m: Row) =>
  (m.organisation_id === project.organisation_id && m.project_id === project.id) || (m.source === "catalogue" && m.organisation_id == null);

export function modelsQuery(project: Row, source: string | null = null): Row[] {
  return where("models", (m) => visible(project)(m) && (!source || m.source === source))
    .sort((a, b) => (a.source < b.source ? -1 : a.source > b.source ? 1 : a.name < b.name ? -1 : a.name > b.name ? 1 : a.id < b.id ? -1 : 1));
}
export const getModel = (project: Row, id: string) => find("models", (m) => m.id === id && visible(project)(m));
export const versionsQuery = (model: Row) => where("model_versions", (v) => v.model_id === model.id).sort((a, b) => b.version - a.version);
export function getVersion(project: Row, id: string): Row | undefined {
  const v = byId("model_versions", id);
  if (!v) return undefined;
  const m = byId("models", v.model_id);
  return m && visible(project)(m) ? v : undefined;
}
export const latestVersion = (m: Row) => versionsQuery(m)[0];

export function createModel(project: Row, user: Row, o: { name: string; source: string; base_model: string | null; description: string | null }): Row {
  const m = { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, name: o.name, source: o.source,
    base_model: o.base_model, description: o.description, license: null, mlflow_name: `${project.id}.${o.name}`, created_at: stamp(),
    created_by: user.email };
  A.regCreateModel(m.mlflow_name);
  return insert("models", m);
}

export function registerVersion(model: Row, actor: string, o: { artifact_uri: string; kind: string; dataset_id?: string | null; job_id?: string | null }): Row {
  const tags: Row = { source: model.source, kind: o.kind, project_id: model.project_id ?? "" };
  if (o.job_id) tags.job_id = o.job_id;
  if (o.dataset_id) tags.dataset_id = o.dataset_id;
  const number = A.regRegisterVersion(model.mlflow_name, o.artifact_uri, tags);
  A.regSetStage(model.mlflow_name, number, "candidate");
  const highest = Math.max(0, ...where("model_versions", (v) => v.model_id === model.id).map((v) => v.version));
  return insert("model_versions", { id: uuid(), organisation_id: model.organisation_id, project_id: model.project_id, model_id: model.id,
    version: highest + 1, registry_version: number, artifact_uri: o.artifact_uri, kind: o.kind, stage: "candidate",
    dataset_id: o.dataset_id ?? null, job_id: o.job_id ?? null, eval_id: null, created_at: stamp(), created_by: actor });
}

// ------------------------------------------------------------------ training (services/training.py)

export const baseOf = (model: Row, version: Row) => (model.source === "catalogue" && model.base_model ? model.base_model : version.artifact_uri);

// `hyperparams` replaces body.hyperparams (already checked by finetuning.ts); `prepare(job)` adds TrainingJobSpec fields.
export function trainSubmit(project: Row, user: Row, body: Row, hyperparams: Row | null = null, prepare: ((job: Row) => Row) | null = null): Row {
  if (!hasCluster(project)) throw new LifecycleError(409, "no_cluster", "Fine-tuning needs a cluster attached to the project (SPEC.md 15.2)");
  const dataset = find("datasets", (d) => d.id === body.dataset_id && d.organisation_id === project.organisation_id && d.project_id === project.id);
  if (!dataset) throw new LifecycleError(404, "not_found", "Dataset not found");
  if (dataset.status !== "ready") throw new LifecycleError(409, "dataset_not_ready", `Dataset is ${dataset.status}`);
  const bv = getVersion(project, body.base_model_version_id);
  if (!bv) throw new LifecycleError(404, "not_found", "Base model version not found");
  if (bv.kind !== "full") throw new LifecycleError(422, "invalid_request", "Fine-tune from a full model, not from a LoRA adapter");
  const bm = byId("models", bv.model_id)!;
  const base = baseOf(bm, bv);
  if (!fits(project, body.gpu_count, "workload"))
    throw new LifecycleError(403, "quota_exceeded", "The job needs more GPUs than the project has left");
  let output = find("models", (m) => m.organisation_id === project.organisation_id && m.project_id === project.id && m.name === body.output_model_name);
  if (!output) output = createModel(project, user, { name: body.output_model_name, source: "fine_tuned", base_model: base,
    description: `Fine-tuned from ${bm.name} v${bv.version}` });
  else if (output.source !== "fine_tuned" || output.base_model !== base)
    throw new LifecycleError(409, "already_exists", "A different model already has this name in the project");
  const job = insert("training_jobs", { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, model_id: output.id,
    dataset_id: dataset.id, base_model: base, base_model_version_id: bv.id, method: body.method, hyperparams: hyperparams ?? body.hyperparams,
    gpu_type: body.gpu_type, gpu_count: body.gpu_count, status: "queued", message: null, external_id: null, output_uri: "",
    started_at: null, finished_at: null, gpu_seconds: 0, model_version_id: null, created_at: stamp(), created_by: user.email });
  job.output_uri = `s3://${A.ARTIFACT_BUCKET}/${project.organisation_id}/${project.id}/jobs/${job.id}/adapter`;
  job.external_id = A.trainSubmit({ organisation_id: project.organisation_id, project_id: project.id, job_id: job.id, base_model: base,
    dataset_uri: dataset.uri, method: job.method, hyperparams: job.hyperparams, gpu_type: job.gpu_type, gpu_count: job.gpu_count,
    output_uri: job.output_uri, ...(prepare ? prepare(job) : {}) });
  return job;
}

export function trainReconcile(job: Row, withEvals = true) {
  if (A.TERMINAL.includes(job.status) && !(job.status === "succeeded" && job.model_version_id == null)) return;
  const st = A.trainStatus(job.external_id);
  const before = job.status;
  job.status = st.state; job.gpu_seconds = st.gpu_seconds; job.message = st.message;
  job.started_at = job.started_at || st.started_at || null;
  job.finished_at = job.finished_at || st.finished_at || null;
  if (before !== job.status) auditAs(job.organisation_id, "reconciler", "training_job.status", job.id, { before, after: job.status });
  if (job.status === "succeeded" && job.model_version_id == null) {
    const existing = find("model_versions", (v) => v.job_id === job.id);
    if (existing) { job.model_version_id = existing.id; return; }
    const model = byId("models", job.model_id)!;
    const v = registerVersion(model, "reconciler", { artifact_uri: st.artifact_uri || job.output_uri, kind: job.method === "lora" ? "lora" : "full", dataset_id: job.dataset_id, job_id: job.id });
    job.model_version_id = v.id;
    job.message = null;
    auditAs(job.organisation_id, "reconciler", "model_version.register", v.id,
      { model_id: model.id, version: v.version, stage: "candidate", job_id: job.id, dataset_id: job.dataset_id });
    if (withEvals) evalStartDefault(v);
  }
}

export function trainCancel(job: Row) {
  trainReconcile(job);
  if (!["queued", "running"].includes(job.status)) throw new LifecycleError(409, "not_cancellable", `Job is ${job.status}`);
  A.trainCancel(job.external_id);
  trainReconcile(job);
}

// ------------------------------------------------------------------ evaluation (services/evaluation.py)

const target = (v: Row) => ({ artifact_uri: v.artifact_uri, kind: v.kind, base_model: byId("models", v.model_id)!.base_model });

export function defaultBaseline(project: Row, v: Row): Row | undefined {
  if (v.job_id) {
    const job = byId("training_jobs", v.job_id);
    if (job) return getVersion(project, job.base_model_version_id);
  }
  for (const stage of ["live", "approved"]) {
    const other = where("model_versions", (o) => o.model_id === v.model_id && o.id !== v.id && o.stage === stage).sort((a, b) => b.version - a.version)[0];
    if (other) return other;
  }
  return undefined;
}

export function evalSubmit(project: Row, actor: string, v: Row, baseline: Row | undefined, suite: string, maxRegression: number | null): Row {
  if (v.organisation_id == null)
    throw new LifecycleError(409, "catalogue_version", "Catalogue versions are evaluated by AI Cloud console; use one as the baseline");
  if (!["candidate", "approved"].includes(v.stage)) throw new LifecycleError(409, "invalid_stage", `A ${v.stage} version cannot be evaluated`);
  if (!hasCluster(project)) throw new LifecycleError(409, "no_cluster", "Evaluation needs a cluster attached to the project (SPEC.md 15.2)");
  baseline = baseline ?? defaultBaseline(project, v);
  if (!baseline) throw new LifecycleError(422, "baseline_required", "No baseline found; give baseline_version_id");
  if (baseline.id === v.id) throw new LifecycleError(422, "invalid_request", "A version cannot be its own baseline");
  const settings = settingsFor(project);
  const ev = insert("evaluations", { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, model_version_id: v.id,
    baseline_version_id: baseline.id, suite, tasks: [...A.SUITES[suite]], max_regression: maxRegression == null ? settings.max_regression : maxRegression,
    status: "queued", message: null, results: null, gate_passed: null, external_id: null, started_at: null, finished_at: null,
    created_at: stamp(), created_by: actor });
  ev.external_id = A.evalSubmit({ organisation_id: project.organisation_id, project_id: project.id, evaluation_id: ev.id,
    candidate: target(v), baseline: target(baseline), tasks: [...ev.tasks] });
  auditAs(project.organisation_id, actor, "evaluation.create", ev.id, { model_version_id: v.id, baseline_version_id: baseline.id, suite });
  return ev;
}

export function gate(results: Row, tasks: string[], maxRegression: number): [boolean, Row] {
  const rows: Row = {};
  let passed = true;
  for (const t of tasks) {
    const c = results.candidate?.[t], b = results.baseline?.[t];
    const ok = c != null && b != null && c >= b - maxRegression;
    passed = passed && ok;
    rows[t] = { candidate: c ?? null, baseline: b ?? null, delta: c == null || b == null ? null : round(c - b, 4), passed: ok };
  }
  return [passed, rows];
}

export function evalReconcile(ev: Row) {
  if (!["queued", "running"].includes(ev.status)) return;
  const st = A.evalStatus(ev.external_id);
  const before = ev.status;
  ev.status = st.state; ev.message = st.message;
  ev.started_at = ev.started_at || st.started_at || null;
  ev.finished_at = ev.finished_at || st.finished_at || null;
  if (before !== ev.status) auditAs(ev.organisation_id, "reconciler", "evaluation.status", ev.id, { before, after: ev.status });
  if (ev.status === "succeeded") {
    const [passed, rows] = gate(st.results, ev.tasks, ev.max_regression);
    ev.results = { tasks: rows, max_regression: ev.max_regression };
    ev.gate_passed = passed;
    const v = byId("model_versions", ev.model_version_id)!;
    v.eval_id = ev.id;
    const settings = find("project_settings", (s) => s.project_id === ev.project_id);
    const b = v.stage;
    if (v.stage === "candidate") {
      if (!passed) v.stage = "rejected";
      else if (settings && settings.auto_approve) v.stage = "approved";
    }
    if (v.stage !== b) auditAs(ev.organisation_id, "reconciler", "model_version.stage", v.id, { before: b, after: v.stage, evaluation_id: ev.id });
  }
}

export function evalStartDefault(v: Row) {
  const project = byId("projects", v.project_id)!;
  const settings = find("project_settings", (s) => s.project_id === project.id);
  if (!settings || !settings.default_eval_suite) return;
  try { evalSubmit(project, "reconciler", v, undefined, settings.default_eval_suite, null); }
  catch (e) {
    if (e instanceof LifecycleError) auditAs(project.organisation_id, "reconciler", "evaluation.not_started", v.id, { reason: e.code });
    else throw e;
  }
}

// ------------------------------------------------------------------ usage view (services/usage.py)

export const FOCUS_VERSION = "1.4";

export const RESOURCE_NAMES: [string, string][] = [];   // [table, kind] from the product packages

function names(orgId: string): Record<string, [string, string]> {
  const out: Record<string, [string, string]> = {};
  for (const e of where("endpoints", (x) => x.organisation_id === orgId)) out[e.id] = ["endpoint", e.name];
  for (const j of where("training_jobs", (x) => x.organisation_id === orgId)) {
    const m = byId("models", j.model_id);
    out[j.id] = ["training_job", `${m ? m.name : "job"} (${j.id.slice(0, 8)})`];
  }
  for (const a of where("bare_metal_allocations", (x) => x.organisation_id === orgId)) out[a.id] = ["bare_metal", a.name];
  for (const c of where("clusters", (x) => x.organisation_id === orgId)) out[c.id] = ["cluster", c.name];
  for (const [table, kind] of RESOURCE_NAMES)
    for (const r of where(table, (x) => x.organisation_id === orgId))
      out[r.id] = [kind, r.name || (r.model ? `${r.model} ${kind.replaceAll("_", " ")}` : r.id.slice(0, 8))];
  return out;
}

// Resources with no console row: the serverless pool (`serverless:<model>`) and anything else by its id.
function fallbackName(resourceId: string): [string, string] {
  if (resourceId.startsWith("serverless:")) return ["serverless", resourceId.slice(resourceId.indexOf(":") + 1)];
  return ["unknown", resourceId.slice(0, 8)];
}

export function usageReport(org: Row, projectIds: Set<string>, start: number, end: number) {
  const showAmounts = org.billing_mode === "usage";
  const events = where("usage_events", (e) => e.organisation_id === org.id && projectIds.has(e.project_id) && e.ts_start < end && e.ts_end > start)
    .sort((a, b) => a.ts_start - b.ts_start || (a.sku < b.sku ? -1 : a.sku > b.sku ? 1 : a.resource_id < b.resource_id ? -1 : a.resource_id > b.resource_id ? 1 : 0));
  const rated: Record<string, Row> = {};
  if (showAmounts) for (const r of where("rated_usage", (r) => r.organisation_id === org.id)) rated[r.event_id] = r;
  const nm = names(org.id);
  const projects: Record<string, string> = {};
  for (const p of where("projects", (p) => p.organisation_id === org.id)) projects[p.id] = p.name;
  const lines = events.map((e) => {
    const r = showAmounts ? rated[e.event_id] : undefined;
    const [kind, name] = nm[e.resource_id] ?? fallbackName(e.resource_id);
    return { event_id: e.event_id, project_id: e.project_id, project: projects[e.project_id] ?? null, service_key: e.service_key,
      resource_id: e.resource_id, resource_kind: kind, resource_name: name, meter: e.meter, quantity: round(Number(e.quantity), 3),
      unit: e.unit, sku: e.sku, day: isoDate(e.ts_start), ts_start: A.pyIso(e.ts_start), ts_end: A.pyIso(e.ts_end),
      pricing_quantity: r ? Number(r.pricing_quantity) : null, pricing_unit: r ? r.pricing_unit : null,
      unit_price: r ? Number(r.unit_price) : null, contract_price: !!(r && r.contract_price), amount: r ? Number(r.amount) : null,
      rating: !showAmounts ? null : r ? "rated" : "pending" };
  });
  const st = find("usage_sync_state", (s) => s.organisation_id === org.id);
  return { organisation_id: org.id, billing_mode: org.billing_mode, currency: showAmounts ? "USD" : null,
    from: A.pyIso(start), to: A.pyIso(end), data_as_of: st?.usage_as_of != null ? A.pyIso(st.usage_as_of) : null,
    collected_at: st?.usage_collected_at != null ? A.pyIso(st.usage_collected_at) : null,
    amounts_as_of: st && showAmounts && st.rated_synced_at != null ? A.pyIso(st.rated_synced_at) : null,
    lines, totals: totals(lines, showAmounts) };
}

function totals(lines: Row[], showAmounts: boolean) {
  const byMeter: Record<string, number> = {};
  for (const l of lines) byMeter[l.meter] = (byMeter[l.meter] ?? 0) + l.quantity;
  const gpu = lines.filter((l) => l.meter === "gpu_seconds").reduce((n, l) => n + l.quantity, 0);
  const tr = lines.filter((l) => l.meter === "gpu_seconds" && l.resource_kind === "training_job").reduce((n, l) => n + l.quantity, 0);
  const nodes = lines.filter((l) => l.meter === "node_seconds").reduce((n, l) => n + l.quantity, 0);
  const tokens = lines.filter((l) => l.unit === "tokens").reduce((n, l) => n + l.quantity, 0);
  const amount = lines.filter((l) => l.amount != null).reduce((n, l) => n + l.amount, 0);
  const bm: Record<string, number> = {};
  for (const k of Object.keys(byMeter).sort()) bm[k] = round(byMeter[k], 3);
  return { by_meter: bm, gpu_hours: round(gpu / 3600, 4), training_gpu_hours: round(tr / 3600, 4),
    serving_gpu_hours: round((gpu - tr) / 3600, 4), node_hours: round(nodes / 3600, 4), tokens: Math.trunc(tokens),
    amount: showAmounts ? round(amount, 6) : null, pending_lines: lines.filter((l) => l.rating === "pending").length };
}

export function rateCard(org: Row) {
  const st = find("usage_sync_state", (s) => s.organisation_id === org.id);
  if (org.billing_mode !== "usage") return { billing_mode: org.billing_mode, prices: [], synced_at: null };
  const bySku: Record<string, Row> = {};
  for (const r of where("price_cache", (r) => r.organisation_id == null || r.organisation_id === org.id))
    if (!(r.sku in bySku) || r.organisation_id != null) bySku[r.sku] = r;
  const prices = Object.values(bySku).sort((a, b) => (a.sku < b.sku ? -1 : 1)).map((r) => ({ sku: r.sku, meter: r.meter,
    pricing_unit: r.pricing_unit, unit_price: Number(r.unit_price), currency: r.currency, contract_price: r.organisation_id != null,
    valid_from: r.valid_from != null ? A.pyIso(r.valid_from) : null, valid_to: r.valid_to != null ? A.pyIso(r.valid_to) : null }));
  return { billing_mode: org.billing_mode, prices, synced_at: st?.prices_synced_at != null ? A.pyIso(st.prices_synced_at) : null };
}

export function group(lines: Row[], by: string) {
  const field = ({ sku: "sku", service: "service_key", resource: "resource_name", day: "day", project: "project", meter: "meter" } as Row)[by];
  const acc = new Map<any, Row>();
  for (const l of lines) {
    const k = l[field];
    let g = acc.get(k);
    if (!g) { g = { key: k, quantity_by_unit: {}, amount: null }; acc.set(k, g); }
    g.quantity_by_unit[l.unit] = (g.quantity_by_unit[l.unit] ?? 0) + l.quantity;
    if (l.amount != null) g.amount = (g.amount ?? 0) + l.amount;
  }
  const out = Array.from(acc.values()).map((g) => {
    const q: Row = {};
    for (const [u, v] of Object.entries(g.quantity_by_unit)) q[u] = round(v as number, 3);
    return { key: g.key, quantity_by_unit: q, amount: g.amount == null ? null : round(g.amount, 6) };
  });
  return out.sort((a, b) => (b.amount ?? 0) - (a.amount ?? 0));
}

export function focusRows(rep: Row, org: Row): Row[] {
  const acc = new Map<string, Row>();
  for (const l of rep.lines) {
    const k = JSON.stringify([l.sku, l.project_id, l.day]);
    let row = acc.get(k);
    if (!row) {
      row = { BillingAccountId: org.id, BillingAccountName: org.name, SubAccountId: l.project_id, SubAccountName: l.project,
        ServiceCategory: l.unit === "tokens" || l.service_key === "models" ? "AI and Machine Learning" : "Compute",
        ServiceName: l.service_key, SkuId: l.sku, ConsumedQuantity: 0.0, ConsumedUnit: l.unit,
        PricingQuantity: l.pricing_quantity != null ? 0.0 : null, PricingUnit: l.pricing_unit,
        ListCost: l.amount != null ? 0.0 : null, BilledCost: l.amount != null ? 0.0 : null, BillingCurrency: rep.currency,
        ChargePeriodStart: `${l.day}T00:00:00+00:00`, ChargePeriodEnd: null };
      acc.set(k, row);
    }
    row.ConsumedQuantity += l.quantity;
    if (l.pricing_quantity != null) row.PricingQuantity += l.pricing_quantity;
    if (l.amount != null) {
      row.BilledCost += l.amount;
      row.ListCost = l.contract_price ? null : (row.ListCost ?? 0) + l.amount;
    }
  }
  for (const row of acc.values()) {
    const d = new Date(row.ChargePeriodStart.slice(0, 10) + "T00:00:00Z");
    d.setUTCDate(d.getUTCDate() + 1);
    row.ChargePeriodEnd = d.toISOString().slice(0, 10) + "T00:00:00+00:00";
    for (const k of ["ConsumedQuantity", "PricingQuantity", "ListCost", "BilledCost"]) if (row[k] != null) row[k] = round(row[k], 6);
  }
  return Array.from(acc.values()).sort((a, b) =>
    a.ChargePeriodStart < b.ChargePeriodStart ? -1 : a.ChargePeriodStart > b.ChargePeriodStart ? 1
      : a.SubAccountId < b.SubAccountId ? -1 : a.SubAccountId > b.SubAccountId ? 1 : a.SkuId < b.SkuId ? -1 : a.SkuId > b.SkuId ? 1 : 0);
}

// ------------------------------------------------------------------ ledger (services/ledger.py)

function syncState(orgId: string): Row {
  return find("usage_sync_state", (s) => s.organisation_id === orgId) ?? insert("usage_sync_state",
    { organisation_id: orgId, usage_as_of: null, usage_collected_at: null, prices_synced_at: null, rated_synced_at: null });
}

export function defaultWindow(now: number): [number, number] {
  const d = new Date(now * 1000);
  const start = Date.UTC(d.getUTCFullYear(), d.getUTCMonth() - 1, 1) / 1000;
  return [start, now];
}

export function collect(org: Row, start: number, end: number) {
  const compute = A.computeUsage(org.id, start, end), tokens = A.tokenUsage(org.id, start, end);
  const now = Date.now() / 1000;
  const seen = new Map<string, [string, A.UsageLine]>();
  for (const [source, rep] of [["compute", compute], ["tokens", tokens]] as const)
    for (const line of rep.lines) if (line.organisation_id === org.id) seen.set(A.eventKey(line), [source, line]);
  const existing: Record<string, Row> = {};
  for (const e of where("usage_events", (e) => e.organisation_id === org.id)) existing[e.event_id] = e;
  let created = 0, updated = 0;
  for (const [key, [source, line]] of seen) {
    const qty = String(line.quantity);
    const row = existing[key];
    if (!row) {
      insert("usage_events", { event_id: key, organisation_id: org.id, project_id: line.project_id, service_key: line.service_key,
        resource_id: line.resource_id, meter: line.meter, quantity: qty, unit: line.unit, sku: line.sku, ts_start: line.ts_start,
        ts_end: line.ts_end, source, collected_at: now });
      created++;
    } else if (row.quantity !== qty || row.ts_end !== line.ts_end) {
      row.quantity = qty; row.ts_end = line.ts_end; row.collected_at = now;
      updated++;
    }
  }
  const st = syncState(org.id);
  st.usage_as_of = Math.min(compute.as_of, tokens.as_of);
  st.usage_collected_at = now;
  return { events: seen.size, created, updated };
}

export function syncPrices(orgs: Row[]): number {
  const now = Date.now() / 1000;
  const rows: [string | null, A.Price][] = [...A.prices(null).map((p) => [null, p] as [null, A.Price]),
    ...orgs.flatMap((o) => A.prices(o.id).map((p) => [o.id, p] as [string, A.Price]))];
  const ids = new Set(orgs.map((o) => o.id));
  remove("price_cache", (r) => r.organisation_id == null || ids.has(r.organisation_id));
  for (const [orgId, p] of rows)
    insert("price_cache", { id: uuid(), organisation_id: orgId, sku: p.sku, meter: p.meter, pricing_unit: p.pricing_unit,
      units_per_pricing_unit: p.units_per_pricing_unit, unit_price: String(p.unit_price), currency: p.currency, valid_from: p.valid_from,
      valid_to: p.valid_to, synced_at: now });
  for (const o of orgs) syncState(o.id).prices_synced_at = now;
  return rows.length;
}

export function syncRated(org: Row, start: number, end: number) {
  const now = Date.now() / 1000;
  const lines = new Map<string, A.Rated>();
  for (const r of A.ratedLines(org.id, start, end)) if (r.line.organisation_id === org.id) lines.set(r.event_id || A.eventKey(r.line), r);
  const existing: Record<string, Row> = {};
  for (const r of where("rated_usage", (r) => r.organisation_id === org.id)) existing[r.event_id] = r;
  let created = 0, updated = 0;
  for (const [key, r] of lines) {
    const values: Row = { sku: r.line.sku, pricing_quantity: String(r.pricing_quantity), pricing_unit: r.price.pricing_unit,
      unit_price: String(r.price.unit_price), contract_price: !!r.price.organisation_id, amount: String(r.amount), currency: r.price.currency };
    const row = existing[key];
    if (!row) { insert("rated_usage", { event_id: key, organisation_id: org.id, synced_at: now, ...values }); created++; }
    else if (Object.entries(values).some(([k, v]) => row[k] !== v)) { Object.assign(row, values); row.synced_at = now; updated++; }
  }
  syncState(org.id).rated_synced_at = now;
  return { lines: lines.size, created, updated };
}

export function ledgerRun(orgIds: string[] | null = null, start: number | null = null, end: number | null = null) {
  end = end ?? Date.now() / 1000;
  if (start == null) start = defaultWindow(end)[0];
  const orgs = tbl("organisations").filter((o) => !orgIds || orgIds.length === 0 || orgIds.includes(o.id));
  const out: Row = { organisations: orgs.length, usage: {}, rated: {} };
  for (const o of orgs) out.usage[o.id] = collect(o, start, end);
  out.prices = syncPrices(orgs);
  for (const o of orgs) out.rated[o.id] = syncRated(o, start, end);
  return out;
}

export const COLLECT_INTERVAL = 300;
export function ledgerMaybeRun(now: number) {
  if (now - (S.last.ledger ?? 0) < COLLECT_INTERVAL) return false;
  S.last.ledger = now;
  ledgerRun();
  return true;
}

export const isoT = iso;
