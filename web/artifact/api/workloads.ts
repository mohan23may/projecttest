// products/workloads: managed Slurm (MockSlurm, MockSharedFs), training templates and Kueue queues (MockKueueCluster),
// workspaces (MockJupyterHub), experiment tracking (MockTracking), registry versions and fine-tunes, and retrieval
// (HashingEmbedder over JSON vectors). Routes are registered in the API's order: slurm, jobs, workspaces, workspace
// internal, models, retrieval.
/* eslint-disable @typescript-eslint/no-explicit-any */
import * as A from "./adapters";
import { def, deny, dict, int, iso, list, MAX_LIMIT, noContent, num, obj, opt, page, parseTime, plain, Req, Router, Row,
  round, Schema, str, union, uuid, wall } from "./core";
import { fromB64, sha256, sha256Bytes } from "./hash";
import * as D from "./documents";
import * as P from "./perm";
import * as Sv from "./services";
import { defaultHyperparams, EndpointIn, Hyperparams } from "./routes_core";
import { ad, byId, find, insert, remove, where } from "./state";
import * as FT from "./finetuning";
import { BUSY, etaText, readiness } from "./platform";
import { stamp } from "./time";


const NAME = "^[a-z0-9][a-z0-9-]*$";
const SLURM_QUEUED = 2, SLURM_RUNNING = 30, JOB_RUNNING = 30;
const MAX_UPLOAD_MB = 100;
const tsOf = (v: number | null | undefined) => (v ? v : null);

// ------------------------------------------------------------------ common.py

function load(table: string, id: string, project: Row, what: string, extra: Row = {}): Row {
  const r = find(table, (x) => x.id === id && x.organisation_id === project.organisation_id && x.project_id === project.id &&
    Object.entries(extra).every(([k, v]) => x[k] === v));
  if (!r) deny("not_found", `${what} not found`, 404);
  return r;
}

function attachedKubernetes(project: Row, clusterId: string | null = null): [Row, string] {
  let rows = where("project_clusters", (pc) => pc.project_id === project.id)
    .map((pc) => [byId("clusters", pc.cluster_id), pc.namespace] as [Row, string])
    .filter(([c]) => c && c.organisation_id === project.organisation_id && (!clusterId || c.id === clusterId))
    .sort((a, b) => (a[0].name < b[0].name ? -1 : a[0].name > b[0].name ? 1 : 0));
  rows = rows.filter(([c]) => c.type === "kubernetes" || clusterId);
  if (!rows.length) deny("no_cluster", clusterId ? "Cluster not found in this project" : "No Kubernetes cluster is attached to the project", clusterId ? 404 : 409);
  const [cluster, namespace] = rows[0];
  if (cluster.type !== "kubernetes") deny("invalid_request", "This needs a Kubernetes cluster", 422);
  if (cluster.status !== "ready") {
    // A managed cluster's row is refreshed from the ClusterAdapter only when it is read: read it now.
    const [status, eta] = readiness(cluster);
    if (BUSY.includes(status)) {
      const when = etaText(eta);
      deny("cluster_not_ready", `Cluster ${cluster.name} is still ${status.replace(/_/g, " ")}` + (when ? `; ${when}` : "") + ". Try again when it is ready.", 409);
    }
    if (status !== "ready") deny("cluster_not_ready", `Cluster ${cluster.name} is ${status.replace(/_/g, " ")}`, 409);
  }
  return [cluster, namespace];
}

export function unixName(email: string): string {
  const local = email.split("@")[0].toLowerCase().replace(/[^a-z0-9]/g, "").slice(0, 16) || "user";
  return `${local}-${sha256(email).slice(0, 6)}`;
}

const pid = (r: Req) => r.q("project_id");
const lim = (r: Req) => r.q("limit", int({ ge: 1, le: MAX_LIMIT }), 50);
const cur = (r: Req) => r.q("cursor", str(), null);
const asc = (...keys: string[]) => (a: Row, b: Row) => { for (const k of keys) { if (a[k] < b[k]) return -1; if (a[k] > b[k]) return 1; } return 0; };
const newest = (a: Row, b: Row) => b.created_at - a.created_at || (a.id < b.id ? -1 : 1);

// ------------------------------------------------------------------ a small YAML dumper (yaml.safe_dump_all, sort_keys=False)

const PLAIN_BAD = /^(?:[-?:,[\]{}#&*!|>'"%@`]|$)|[:#]\s|\s$|^\s|: |\s#|:$/;
const RESERVED = /^(?:~|null|Null|NULL|true|True|TRUE|false|False|FALSE|yes|Yes|YES|no|No|NO|on|On|ON|off|Off|OFF|y|Y|n|N|[-+]?(?:\.[0-9]+|[0-9][0-9_]*)(?:\.[0-9_]*)?(?:[eE][-+]?[0-9]+)?|0x[0-9a-fA-F_]+|0o?[0-7_]+|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)|<<|=)$/;
function scalar(v: any): string {
  if (v === null || v === undefined) return "null";
  if (typeof v === "boolean") return v ? "true" : "false";
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : String(v);
  const s = String(v);
  if (s === "" || RESERVED.test(s) || PLAIN_BAD.test(s) || /^-\s|^-$/.test(s) || /[\n\t]/.test(s)) return "'" + s.replace(/'/g, "''") + "'";
  return s;
}
const isMap = (v: any) => v && typeof v === "object" && !Array.isArray(v);
function dumpNode(v: any, indent: number): string[] {
  const pad = " ".repeat(indent);
  if (isMap(v)) {
    const keys = Object.keys(v);
    if (!keys.length) return [pad + "{}"];
    const out: string[] = [];
    for (const k of keys) {
      const x = v[k];
      if (isMap(x) && Object.keys(x).length) { out.push(`${pad}${scalar(k)}:`); out.push(...dumpNode(x, indent + 2)); }
      else if (Array.isArray(x) && x.length) { out.push(`${pad}${scalar(k)}:`); out.push(...dumpNode(x, indent)); }
      else out.push(`${pad}${scalar(k)}: ${isMap(x) ? "{}" : Array.isArray(x) ? "[]" : scalar(x)}`);
    }
    return out;
  }
  if (Array.isArray(v)) {
    if (!v.length) return [pad + "[]"];
    const out: string[] = [];
    for (const x of v) {
      if ((isMap(x) && Object.keys(x).length) || (Array.isArray(x) && x.length)) {
        const inner = dumpNode(x, indent + 2);
        out.push(`${pad}- ${inner[0].slice(indent + 2)}`, ...inner.slice(1));
      } else out.push(`${pad}- ${isMap(x) ? "{}" : Array.isArray(x) ? "[]" : scalar(x)}`);
    }
    return out;
  }
  return [pad + scalar(v)];
}
export const toYaml = (docs: any[]) => docs.map((d, i) => (i ? "---\n" : "") + dumpNode(d, 0).join("\n") + "\n").join("");

// ------------------------------------------------------------------ templates.py

const GPU_RESOURCE = "nvidia.com/gpu", GPU_LABEL = "nvidia.com/gpu.product";
const GPU_PRODUCTS: Row = { H200: "NVIDIA-H200", H100: "NVIDIA-H100-80GB-HBM3", B200: "NVIDIA-B200", L40S: "NVIDIA-L40S" };
const RUNTIME_PATCH_MANAGER = "console.platform.example/templates";   // owner of the console's TrainJob runtime patch
const GPU_TOLERATION = { key: GPU_RESOURCE, operator: "Exists", effect: "NoSchedule" };
export const CATALOGUE = [
  { key: "pytorch-ddp", name: "PyTorch DDP", kind: "TrainJob", framework: "pytorch",
    description: "Data-parallel training with torch.distributed (DDP) on Kubeflow Trainer",
    defaults: { image: "pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime", command: ["python", "/workspace/train.py"], nodes: 2, gpus_per_node: 8 } },
  { key: "pytorch-fsdp", name: "PyTorch FSDP", kind: "TrainJob", framework: "pytorch",
    description: "Fully sharded data parallel training for models that do not fit on one GPU, on Kubeflow Trainer",
    defaults: { image: "pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime", command: ["python", "/workspace/train_fsdp.py", "--fsdp-sharding", "FULL_SHARD"],
      nodes: 2, gpus_per_node: 8 } },
  { key: "ray-train", name: "Ray Train", kind: "RayJob", framework: "ray",
    description: "Ray Train on a KubeRay cluster created for the job and removed when it ends",
    defaults: { image: "rayproject/ray:2.40.0-py311-gpu", command: ["python", "/workspace/train_ray.py"], nodes: 2, gpus_per_node: 8 } },
];
const BY_KEY: Record<string, Row> = Object.fromEntries(CATALOGUE.map((t) => [t.key, t]));
class TemplateError extends Error {}

const labels = (p: Row) => ({ "app.kubernetes.io/managed-by": "console", "console/job-id": p.job_id, "kueue.x-k8s.io/queue-name": p.queue,
  "kueue.x-k8s.io/priority-class": p.priority_class });
function resources(gpus: number, cpu = 12, mem = 120) {
  const n = Math.max(gpus, 1);
  return { limits: { [GPU_RESOURCE]: gpus, cpu: cpu * n, memory: `${mem * n}Gi` }, requests: { [GPU_RESOURCE]: gpus, cpu: cpu * n, memory: `${mem * n}Gi` } };
}
const trainjob = (t: Row, p: Row) => ({
  apiVersion: "trainer.kubeflow.org/v1alpha1", kind: "TrainJob", metadata: { name: p.name, namespace: p.namespace, labels: labels(p) },
  spec: { suspend: true, runtimeRef: { apiGroup: "trainer.kubeflow.org", kind: "ClusterTrainingRuntime", name: "torch-distributed" },
    trainer: { image: p.image, command: [...p.command], numNodes: p.nodes, resourcesPerNode: resources(p.gpus_per_node),
      env: [{ name: "NCCL_DEBUG", value: "WARN" }, ...(t.key === "pytorch-fsdp" ? [{ name: "FSDP_SHARDING_STRATEGY", value: "FULL_SHARD" }] : [])] },
    // Trainer v2.4.0 runtimePatches (kubeflow/trainer@v2.4.0 pkg/apis/trainer/v1alpha1/trainjob_types.go:124, :329-347)
    runtimePatches: [{ manager: RUNTIME_PATCH_MANAGER, trainingRuntimeSpec: { template: { spec: {
      replicatedJobs: [{ name: "node", template: { spec: { template: { spec: {
        nodeSelector: { [GPU_LABEL]: GPU_PRODUCTS[p.gpu_type] ?? p.gpu_type } } } } } }] } } } }] } });
const rayPod = (p: Row, gpus: number, role: string) => ({ spec: { containers: [{ name: `ray-${role}`, image: p.image, resources: resources(gpus, 8, 64) }],
  ...(gpus ? { nodeSelector: { [GPU_LABEL]: GPU_PRODUCTS[p.gpu_type] ?? p.gpu_type } } : {}) } });
const rayjob = (_t: Row, p: Row) => ({
  apiVersion: "ray.io/v1", kind: "RayJob", metadata: { name: p.name, namespace: p.namespace, labels: labels(p) },
  spec: { suspend: true, entrypoint: p.command.join(" "), shutdownAfterJobFinishes: true, ttlSecondsAfterFinished: 600,
    rayClusterSpec: { rayVersion: "2.40.0", headGroupSpec: { rayStartParams: { "dashboard-host": "0.0.0.0" }, template: rayPod(p, 0, "head") },
      workerGroupSpecs: [{ groupName: "gpu", replicas: p.nodes, minReplicas: p.nodes, maxReplicas: p.nodes, rayStartParams: {},
        template: rayPod(p, p.gpus_per_node, "worker") }] } } });

function paramsFor(key: string, given: Row, o: Row): Row {
  const t = BY_KEY[key];
  if (!t) throw new TemplateError(`Unknown template ${key}`);
  const p: Row = { ...t.defaults, ...Object.fromEntries(Object.entries(given).filter(([, v]) => v != null)) };
  if (!Array.isArray(p.command) || !p.command.length || !p.command.every((c: any) => typeof c === "string"))
    throw new TemplateError("command must be a non-empty list of strings");
  if (!(p.nodes >= 1 && p.nodes <= 64) || !(p.gpus_per_node >= 1 && p.gpus_per_node <= 8)) throw new TemplateError("nodes must be 1-64 and gpus_per_node 1-8");
  return { ...p, nodes: Math.trunc(p.nodes), gpus_per_node: Math.trunc(p.gpus_per_node), ...o };
}
const renderTemplate = (key: string, p: Row) => (BY_KEY[key].kind === "TrainJob" ? trainjob : rayjob)(BY_KEY[key], p);
function gpusOf(m: Row): number {
  const spec = m.spec;
  if (m.kind === "TrainJob") return spec.trainer.numNodes * (spec.trainer.resourcesPerNode.requests[GPU_RESOURCE] ?? 0);
  const c = spec.rayClusterSpec;
  const groups: [number, Row][] = [[1, c.headGroupSpec], ...c.workerGroupSpecs.map((g: Row) => [g.replicas, g] as [number, Row])];
  let total = 0;
  for (const [n, g] of groups) for (const k of g.template.spec.containers) total += n * (k.resources?.requests?.[GPU_RESOURCE] ?? 0);
  return total;
}

// ------------------------------------------------------------------ kueue.py

const KAPI = "kueue.x-k8s.io/v1beta1";
export const PRIORITY_CLASSES: Record<string, number> = { low: 100, normal: 1000, high: 10000 };
const cqName = (projectId: string) => `cq-${projectId.replace(/-/g, "").slice(0, 12)}`;
const LOCAL_QUEUE = "default";
const KUEUE_COHORT = "gpu-pool";
const kquota = (name: string, amount: number | string) => ({ name, nominalQuota: amount, borrowingLimit: 0, lendingLimit: amount });
function kueueRender(projectId: string, namespace: string, gpuType: string, quota: number): Row[] {
  const flavor = `gpu-${gpuType.toLowerCase()}`;
  return [
    { apiVersion: KAPI, kind: "ResourceFlavor", metadata: { name: flavor },
      spec: { nodeLabels: { [GPU_LABEL]: GPU_PRODUCTS[gpuType] ?? gpuType }, tolerations: [{ ...GPU_TOLERATION }] } },
    // In cohort gpu-pool: lends its idle quota (lendingLimit = quota), never borrows (borrowingLimit 0), takes lent
    // capacity back by preemption (kubernetes-sigs/kueue@v0.17.8 apis/kueue/v1beta1/clusterqueue_types.go:79,235-259,483).
    { apiVersion: KAPI, kind: "ClusterQueue", metadata: { name: cqName(projectId), labels: { "console/project-id": projectId } },
      spec: { cohort: KUEUE_COHORT, namespaceSelector: { matchLabels: { "kubernetes.io/metadata.name": namespace } }, queueingStrategy: "BestEffortFIFO",
        preemption: { withinClusterQueue: "Never", reclaimWithinCohort: "Any" },
        resourceGroups: [{ coveredResources: ["cpu", "memory", GPU_RESOURCE], flavors: [{ name: flavor, resources: [
          kquota("cpu", quota * 16), kquota("memory", `${quota * 160}Gi`), kquota(GPU_RESOURCE, quota)] }] }] } },
    { apiVersion: KAPI, kind: "LocalQueue", metadata: { name: LOCAL_QUEUE, namespace }, spec: { clusterQueue: cqName(projectId) } },
    ...Object.entries(PRIORITY_CLASSES).map(([name, value]) => ({ apiVersion: KAPI, kind: "WorkloadPriorityClass", metadata: { name }, value,
      description: `${name} priority for batch jobs` })),
  ];
}

// ------------------------------------------------------------------ MockKueueCluster (adapters/kube.py)

const kube = () => ad("wl_kube", () => ({ clusters: {} as Record<string, Row> }));
const refOf = (m: Row) => `${m.kind}/${m.metadata.namespace ?? ""}/${m.metadata.name}`;
const kc = (cluster: string) => (kube().clusters[cluster] ??= { cq: {}, lq: {}, pc: {}, jobs: {}, t: wall() });
const cqOf = (c: Row, job: Row) => c.lq[`${job.manifest.metadata.namespace}|${job.manifest.metadata.labels?.["kueue.x-k8s.io/queue-name"]}`];
function advance(c: Row, now: number) {
  let t = c.t;
  for (;;) {
    const jobs = Object.values(c.jobs) as Row[];
    for (const j of jobs) if (j.admitted !== null && j.finished === null && j.admitted + JOB_RUNNING <= t) j.finished = j.admitted + JOB_RUNNING;
    for (const [cq, quota] of Object.entries(c.cq) as [string, number][]) {
      const active = Object.entries(c.jobs as Record<string, Row>).filter(([, j]) => cqOf(c, j) === cq && j.finished === null);
      let free = quota - active.filter(([, j]) => j.admitted !== null).reduce((n, [, j]) => n + j.gpus, 0);
      const pending = active.filter(([, j]) => j.admitted === null && j.submitted <= t)
        .sort(([ka, a], [kb, b]) => b.priority - a.priority || a.submitted - b.submitted || (ka < kb ? -1 : 1));
      for (const [, j] of pending) if (j.gpus <= free) { j.admitted = t; free -= j.gpus; }
    }
    const up = jobs.filter((j) => j.admitted !== null && j.finished === null).map((j) => j.admitted + JOB_RUNNING);
    const nxt = up.length ? Math.min(...up) : null;
    if (nxt === null || nxt > now) break;
    t = nxt;
  }
  c.t = Math.max(c.t, now);
}
function kubeApply(cluster: string, m: Row): string {
  const c = kc(cluster), now = wall();
  advance(c, now);
  const md = m.metadata;
  if (m.kind === "ClusterQueue") c.cq[md.name] = m.spec.resourceGroups[0].flavors[0].resources.find((r: Row) => r.name === GPU_RESOURCE).nominalQuota;
  else if (m.kind === "LocalQueue") c.lq[`${md.namespace}|${md.name}`] = m.spec.clusterQueue;
  else if (m.kind === "WorkloadPriorityClass") c.pc[md.name] = m.value;
  else if (m.kind === "TrainJob" || m.kind === "RayJob") {
    const key = refOf(m);
    if (!c.jobs[key]) {
      c.jobs[key] = { manifest: m, gpus: gpusOf(m), priority: c.pc[md.labels?.["kueue.x-k8s.io/priority-class"]] ?? 0, submitted: now, admitted: null, finished: null, deleted: null };
      advance(c, now);
    }
  }
  return refOf(m);
}
function kubeStatus(cluster: string, ext: string): Row {
  const c = kc(cluster);
  advance(c, wall());
  const j = c.jobs[ext];
  if (!j) return { state: "failed", admitted_at: null, finished_at: null, message: "Not found" };
  if (j.deleted !== null) return { state: "cancelled", admitted_at: j.admitted, finished_at: j.deleted, message: null };
  if (j.admitted === null) return { state: "queued", admitted_at: null, finished_at: null, message: cqOf(c, j) in c.cq ? null : "LocalQueue or ClusterQueue does not exist" };
  if (j.finished === null) return { state: "running", admitted_at: j.admitted, finished_at: null, message: null };
  return { state: "succeeded", admitted_at: j.admitted, finished_at: j.finished, message: null };
}
function kubeDelete(cluster: string, ext: string) {
  const c = kc(cluster);
  advance(c, wall());
  const j = c.jobs[ext];
  if (j && j.finished === null && j.deleted === null) j.deleted = j.finished = wall();
}

// ------------------------------------------------------------------ MockSlurm and MockSharedFs (adapters/slurm.py)

const SLURM_TERMINAL = ["COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "NODE_FAIL", "OUT_OF_MEMORY", "PREEMPTED", "BOOT_FAIL", "DEADLINE"];
const SLURM_ACTIVE = ["PENDING", "RUNNING", "CONFIGURING", "COMPLETING", "SUSPENDED"];
const slurm = () => ad("wl_slurm", () => ({ clusters: {} as Record<string, Row>, next: 1000, volumes: {} as Record<string, Row> }));
function slurmState(j: Row): Row {
  const now = j.cancelled_at !== null ? j.cancelled_at : wall();
  const start = j.submitted + SLURM_QUEUED, limit = j.spec.time_limit_minutes * 60, run = Math.min(SLURM_RUNNING, limit), end = start + run;
  if (now < start) return { state: j.cancelled_at !== null ? "CANCELLED" : "PENDING", start: null, end: null, elapsed: 0 };
  if (now < end) return j.cancelled_at !== null ? { state: "CANCELLED", start, end: now, elapsed: Math.trunc(now - start) }
    : { state: "RUNNING", start, end: null, elapsed: Math.trunc(now - start) };
  return { state: SLURM_RUNNING > limit ? "TIMEOUT" : "COMPLETED", start, end, elapsed: Math.trunc(run) };
}
function slurmCluster(ext: string) {
  const c = slurm().clusters[ext];
  if (!c || c.deleted) throw new Error(`Unknown Slurm cluster ${ext}`);
  return c;
}
function slurmAccounting(ext: string, start: number, end: number): Row[] {
  const c = slurm().clusters[ext];
  if (!c) return [];
  const out: Row[] = [];
  for (const [id, j] of Object.entries(c.jobs as Record<string, Row>)) {
    const st = slurmState(j);
    if (st.start === null || st.start >= end || (st.end !== null && st.end <= start)) continue;
    out.push({ job_id: Number(id), name: j.spec.name, comment: `console:${j.spec.console_job_id}`, state: st.state, start: st.start, end: st.end,
      elapsed: st.elapsed, gpus: j.spec.nodes * j.spec.gpus_per_node });
  }
  return out;
}

// ------------------------------------------------------------------ slurm_routes.py

const PartitionIn = obj({ name: str({ min: 1, max: 30, pattern: NAME }), nodes: int({ ge: 1, le: 256 }), gpus_per_node: int({ ge: 0, le: 8 }),
  max_time_minutes: def(int({ ge: 1, le: 14 * 24 * 60 }), 24 * 60) });
const SlurmClusterIn = obj({ name: str({ min: 2, max: 30, pattern: NAME }), host_cluster_id: str(), partitions: opt(list(PartitionIn)),
  shared_fs_gb: def(int({ ge: 10, le: 1_000_000 }), 1024) });
const SlurmJobIn = obj({ name: str({ min: 1, max: 60, pattern: "^[A-Za-z0-9][A-Za-z0-9._-]*$" }), script: str({ min: 3, max: 64000 }),
  partition: opt(str()), nodes: def(int({ ge: 1, le: 256 }), 1), gpus_per_node: def(int({ ge: 0, le: 8 }), 1),
  time_limit_minutes: def(int({ ge: 1, le: 14 * 24 * 60 }), 60) });

function slurmClusterOut(c: Row, email: string | null = null) {
  let login = null;
  if (c.login_host) { const who = email ? unixName(email) : "<user>"; login = { host: c.login_host, port: c.login_port, ssh: `ssh -p ${c.login_port} ${who}@${c.login_host}` }; }
  return { id: c.id, project_id: c.project_id, name: c.name, host_cluster_id: c.host_cluster_id, gpu_type: c.gpu_type, partitions: c.partitions,
    status: c.status, login, shared_fs: c.shared_fs, created_at: iso(c.created_at), created_by: c.created_by };
}
function slurmJobOut(j: Row) {
  const gpus = j.nodes * j.gpus_per_node;
  return { id: j.id, cluster_id: j.cluster_id, name: j.name, partition: j.partition, nodes: j.nodes, gpus_per_node: j.gpus_per_node, gpus,
    time_limit_minutes: j.time_limit_minutes, slurm_job_id: j.slurm_job_id, state: j.state, elapsed_seconds: j.elapsed_seconds,
    gpu_seconds: j.elapsed_seconds * gpus, script_sha256: j.script_sha256, script_bytes: j.script_bytes, started_at: iso(j.started_at),
    ended_at: iso(j.ended_at), created_at: iso(j.created_at), created_by: j.created_by };
}
function getSlurmCluster(project: Row, id: string) {
  const c = load("wl_slurm_clusters", id, project, "Slurm cluster");
  if (c.status === "deleted") deny("not_found", "Slurm cluster not found", 404);
  return c;
}
function slurmRefresh(c: Row, j: Row) {
  if (!SLURM_ACTIVE.includes(j.state) || j.slurm_job_id === null) return;
  const job = slurm().clusters[c.external_id]?.jobs[j.slurm_job_id];
  const st = job ? slurmState(job) : { state: "FAILED", start: null, end: null, elapsed: 0 };
  j.state = st.state; j.elapsed_seconds = st.elapsed;
  j.started_at = j.started_at || tsOf(st.start);
  j.ended_at = j.ended_at || (SLURM_TERMINAL.includes(st.state) ? tsOf(st.end) : null);
}

function registerSlurm(R: Router) {
  const B = "/v1/workloads/slurm", SVC = "slurm";
  R.post(`${B}/clusters`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(SlurmClusterIn); r.check();
    const project = P.require(u, p0, "create", SVC);
    const [host, namespace] = attachedKubernetes(project, body.host_cluster_id);
    if (find("wl_slurm_clusters", (c) => c.organisation_id === project.organisation_id && c.project_id === project.id && c.name === body.name))
      deny("already_exists", "A Slurm cluster with this name exists in the project", 409);
    let parts: Row[];
    if (body.partitions?.length) parts = body.partitions;
    else { const per = Math.min(8, host.gpu_count); parts = [{ name: "gpu", nodes: Math.max(1, Math.floor(host.gpu_count / Math.max(per, 1))), gpus_per_node: per, max_time_minutes: 24 * 60 }]; }
    if (new Set(parts.map((p) => p.name)).size !== parts.length) deny("invalid_request", "Partition names must be unique", 422);
    if (parts.reduce((n, p) => n + p.nodes * p.gpus_per_node, 0) > host.gpu_count) deny("invalid_request", `Partitions need more GPUs than ${host.name} has (${host.gpu_count})`, 422);
    const c = insert("wl_slurm_clusters", { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, host_cluster_id: host.id, name: body.name,
      gpu_type: host.gpu_type, partitions: parts, status: "provisioning", external_id: null, login_host: null, login_port: 22, shared_fs: null,
      created_at: stamp(), created_by: u.email, deleted_at: null });
    const vol = { volume_id: "vol-" + uuid().replace(/-/g, "").slice(0, 10), export: `nfs://vast-mock.internal/tenants/${project.organisation_id}/${project.id}/${body.name}`,
      mount_path: "/shared", size_gb: body.shared_fs_gb };
    slurm().volumes[vol.volume_id] = { ...vol, deleted: false };
    c.shared_fs = { ...vol };
    const ext = "slinky-" + c.id.slice(0, 8);
    slurm().clusters[ext] ??= { jobs: {}, deleted: false, partitions: parts };
    Object.assign(c, { external_id: ext, status: "ready", login_host: `login.${body.name}.${namespace}.slurm.internal`, login_port: 22 });
    P.audit(u, "slurm_cluster.create", c.id, { after: { name: c.name, host_cluster_id: host.id, partitions: parts } });
    return slurmClusterOut(c, u.email);
  }, 201);
  R.get(`${B}/clusters`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const l = lim(r), cu = cur(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    return page(where("wl_slurm_clusters", (c) => c.organisation_id === u.organisation_id && c.project_id === project.id && c.status !== "deleted")
      .sort(asc("name", "id")), l, cu, (c) => slurmClusterOut(c, u.email));
  });
  R.get(`${B}/clusters/{cluster_id}`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    const c = getSlurmCluster(project, r.params.cluster_id);
    return { ...slurmClusterOut(c, u.email), live_partitions: slurmCluster(c.external_id).partitions.map((p: Row) => ({ ...p })) };
  });
  R.del(`${B}/clusters/{cluster_id}`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "create", SVC);
    const c = getSlurmCluster(project, r.params.cluster_id);
    const jobs = where("wl_slurm_jobs", (j) => j.organisation_id === project.organisation_id && j.cluster_id === c.id && SLURM_ACTIVE.includes(j.state));
    for (const j of jobs) slurmRefresh(c, j);
    if (jobs.some((j) => SLURM_ACTIVE.includes(j.state))) { (r as any).commit?.(); deny("jobs_active", "Cancel or wait for the cluster's jobs first", 409); }
    const sc = slurm().clusters[c.external_id]; if (sc) sc.deleted = true;
    if (c.shared_fs && slurm().volumes[c.shared_fs.volume_id]) slurm().volumes[c.shared_fs.volume_id].deleted = true;
    c.status = "deleted"; c.deleted_at = stamp();
    P.audit(u, "slurm_cluster.delete", c.id);
    return slurmClusterOut(c);
  });
  R.post(`${B}/clusters/{cluster_id}/jobs`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(SlurmJobIn); r.check();
    const project = P.require(u, p0, "create", SVC);
    const c = getSlurmCluster(project, r.params.cluster_id);
    if (c.status !== "ready") deny("cluster_not_ready", `Slurm cluster is ${c.status}`, 409);
    const part = c.partitions.find((p: Row) => p.name === (body.partition || c.partitions[0].name));
    if (!part) deny("invalid_request", `No partition ${body.partition}`, 422);
    if (body.nodes > part.nodes || body.gpus_per_node > part.gpus_per_node) deny("invalid_request", `Partition ${part.name} has ${part.nodes} nodes with ${part.gpus_per_node} GPUs each`, 422);
    if (body.time_limit_minutes > part.max_time_minutes) deny("invalid_request", `Partition ${part.name} allows at most ${part.max_time_minutes} minutes`, 422);
    if (!body.script.startsWith("#!")) deny("invalid_request", "A batch script starts with #! (for example #!/bin/bash)", 422);
    const raw = new TextEncoder().encode(body.script);
    const j = insert("wl_slurm_jobs", { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, cluster_id: c.id, name: body.name,
      partition: part.name, nodes: body.nodes, gpus_per_node: body.gpus_per_node, time_limit_minutes: body.time_limit_minutes,
      script_sha256: sha256(raw), script_bytes: raw.length, slurm_job_id: null, state: "PENDING", elapsed_seconds: 0, started_at: null,
      ended_at: null, created_at: stamp(), created_by: u.email });
    const sc = slurmCluster(c.external_id), S = slurm();
    S.next += 1;
    sc.jobs[S.next] = { spec: { console_job_id: j.id, name: body.name, partition: part.name, nodes: body.nodes, gpus_per_node: body.gpus_per_node,
      time_limit_minutes: body.time_limit_minutes, user: unixName(u.email) }, submitted: wall(), cancelled_at: null };
    j.slurm_job_id = S.next;
    slurmRefresh(c, j);
    P.audit(u, "slurm_job.submit", j.id, { after: { cluster_id: c.id, slurm_job_id: j.slurm_job_id, nodes: j.nodes, gpus_per_node: j.gpus_per_node } });
    return slurmJobOut(j);
  }, 201);
  R.get(`${B}/clusters/{cluster_id}/jobs`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const l = lim(r), cu = cur(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    const c = getSlurmCluster(project, r.params.cluster_id);
    const rows = where("wl_slurm_jobs", (j) => j.organisation_id === u.organisation_id && j.project_id === project.id && j.cluster_id === c.id);
    for (const j of rows) slurmRefresh(c, j);
    return page(rows.sort(newest), l, cu, slurmJobOut);
  });
  R.get(`${B}/clusters/{cluster_id}/jobs/{job_id}`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    const c = getSlurmCluster(project, r.params.cluster_id);
    const j = load("wl_slurm_jobs", r.params.job_id, project, "Slurm job", { cluster_id: c.id });
    slurmRefresh(c, j);
    return slurmJobOut(j);
  });
  R.post(`${B}/clusters/{cluster_id}/jobs/{job_id}/cancel`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "create", SVC);
    const c = getSlurmCluster(project, r.params.cluster_id);
    const j = load("wl_slurm_jobs", r.params.job_id, project, "Slurm job", { cluster_id: c.id });
    slurmRefresh(c, j);
    if (!SLURM_ACTIVE.includes(j.state)) deny("not_cancellable", `Job is ${j.state}`, 409);
    const sj = slurm().clusters[c.external_id]?.jobs[j.slurm_job_id];
    if (sj && sj.cancelled_at === null && ["PENDING", "RUNNING"].includes(slurmState(sj).state)) sj.cancelled_at = wall();
    slurmRefresh(c, j);
    P.audit(u, "slurm_job.cancel", j.id, { after: { state: j.state } });
    return slurmJobOut(j);
  });
  const dt: Schema = (v, loc, errs) => {
    const t = typeof v === "string" ? parseTime(v) : null;
    if (t === null) { errs.push({ type: "datetime_from_date_parsing", loc, msg: "Input should be a valid datetime or date, invalid character in year", input: v, ctx: { error: "invalid character in year" } }); return undefined; }
    return t;
  };
  R.get(`${B}/clusters/{cluster_id}/accounting`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const s = r.q("from", dt), e = r.q("to", dt); r.check();
    const project = P.require(u, p0, "read", SVC);
    const c = getSlurmCluster(project, r.params.cluster_id);
    const rows = slurmAccounting(c.external_id, s, e).map((x) => ({ slurm_job_id: x.job_id, name: x.name, state: x.state, start: iso(tsOf(x.start)),
      end: iso(tsOf(x.end)), elapsed_seconds: x.elapsed, gpus: x.gpus, gpu_seconds: x.elapsed * x.gpus }));
    return { cluster_id: c.id, jobs: rows, gpu_seconds: rows.reduce((n, x) => n + x.gpu_seconds, 0) };
  });
}

// ------------------------------------------------------------------ jobs_routes.py

const TemplateParams = obj({ image: opt(str({ max: 300 })), command: opt(list(str(), { max: 50 })), nodes: opt(int({ ge: 1, le: 64 })),
  gpus_per_node: opt(int({ ge: 1, le: 8 })) }, { forbid: true });
const emptyParams = () => ({ image: null, command: null, nodes: null, gpus_per_node: null });
const PRIO = "^(low|normal|high)$";
const WorkloadJobIn = obj({ name: str({ min: 2, max: 40, pattern: NAME }), template: str(), params: { s: TemplateParams, factory: emptyParams },
  priority_class: def(str({ pattern: PRIO }), "normal") });
const RenderIn = obj({ name: def(str({ min: 2, max: 40, pattern: NAME }), "example"), params: { s: TemplateParams, factory: emptyParams },
  priority_class: def(str({ pattern: PRIO }), "normal") });
const QueueIn = obj({ gpu_quota: int({ ge: 0, le: 4096 }) });
const JOB_ACTIVE = ["queued", "running"];

const wjobOut = (j: Row) => ({ id: j.id, project_id: j.project_id, name: j.name, template: j.template, kind: j.kind, params: j.params,
  priority_class: j.priority_class, gpu_type: j.gpu_type, gpus: j.gpus, status: j.status, message: j.message, admitted_at: iso(j.admitted_at),
  finished_at: iso(j.finished_at), created_at: iso(j.created_at), created_by: j.created_by });
const queueOut = (s: Row, inUse: number) => ({ cluster_queue: cqName(s.project_id), local_queue: LOCAL_QUEUE, namespace: s.namespace, gpu_type: s.gpu_type,
  gpu_quota: s.gpu_quota, gpus_admitted: inUse, borrowing: false, queueing_strategy: "BestEffortFIFO", priority_classes: PRIORITY_CLASSES,
  applied_at: iso(s.applied_at) });

function queueSettings(project: Row, persist = true): [Row, Row] {
  const [cluster, namespace] = attachedKubernetes(project);
  let s = find("wl_queue_settings", (x) => x.project_id === project.id);
  if (!s) {
    s = { project_id: project.id, organisation_id: project.organisation_id, namespace, gpu_type: cluster.gpu_type, gpu_quota: project.gpu_quota, applied_at: null };
    if (persist) insert("wl_queue_settings", s);
  }
  return [s, cluster];
}
const queueManifests = (s: Row) => kueueRender(s.project_id, s.namespace, s.gpu_type, s.gpu_quota);
function ensureApplied(project: Row): [Row, Row] {
  const [s, cluster] = queueSettings(project);
  if (s.applied_at === null) { for (const m of queueManifests(s)) kubeApply(cluster.id, m); s.applied_at = stamp(); }
  return [s, cluster];
}
function jobRefresh(clusterId: string, j: Row) {
  if (!JOB_ACTIVE.includes(j.status) || !j.external_id) return;
  const st = kubeStatus(clusterId, j.external_id);
  j.status = st.state; j.message = st.message;
  j.admitted_at = j.admitted_at || tsOf(st.admitted_at);
  j.finished_at = j.finished_at || tsOf(st.finished_at);
}
const projectJobs = (project: Row) => where("wl_jobs", (j) => j.organisation_id === project.organisation_id && j.project_id === project.id);
const refreshProject = (project: Row, clusterId: string) => projectJobs(project).filter((j) => JOB_ACTIVE.includes(j.status)).forEach((j) => jobRefresh(clusterId, j));
const inUse = (project: Row) => projectJobs(project).filter((j) => j.status === "running").reduce((n, j) => n + j.gpus, 0);

function registerJobs(R: Router) {
  const B = "/v1/workloads", SVC = "jobs";
  R.get(`${B}/templates`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    P.require(u, p0, "read", SVC);
    return { items: CATALOGUE };
  });
  R.post(`${B}/templates/{key}/render`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(RenderIn); r.check();
    const project = P.require(u, p0, "read", SVC);
    const key = r.params.key;
    const [s] = queueSettings(project, false);
    let m: Row;
    try {
      const p = paramsFor(key, body.params, { job_id: "preview", name: body.name, namespace: s.namespace, queue: LOCAL_QUEUE, priority_class: body.priority_class, gpu_type: s.gpu_type });
      m = renderTemplate(key, p);
    } catch (e) { if (e instanceof TemplateError) deny("invalid_request", e.message, key in BY_KEY ? 422 : 404); throw e; }
    return { template: key, kind: m.kind, gpus: gpusOf(m), manifest: m, yaml: toYaml([m]) };
  });
  R.get(`${B}/queue`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    const [s, cluster] = queueSettings(project);
    refreshProject(project, cluster.id);
    return queueOut(s, inUse(project));
  });
  R.get(`${B}/queue/manifests`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    const [s] = queueSettings(project);
    return plain(toYaml(queueManifests(s)), "application/yaml");
  });
  R.put(`${B}/queue`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(QueueIn); r.check();
    const project = P.require(u, p0, "manage", SVC);
    if (body.gpu_quota > project.gpu_quota) deny("quota_exceeded", `The queue cannot have more GPUs than the project quota (${project.gpu_quota})`);
    const [s, cluster] = queueSettings(project);
    const before = s.gpu_quota;
    s.gpu_quota = body.gpu_quota;
    for (const m of queueManifests(s)) kubeApply(cluster.id, m);
    s.applied_at = stamp();
    P.audit(u, "queue.update", project.id, { before: { gpu_quota: before }, after: { gpu_quota: s.gpu_quota } });
    return queueOut(s, inUse(project));
  });
  R.post(`${B}/jobs`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(WorkloadJobIn); r.check();
    const project = P.require(u, p0, "create", SVC);
    if (!(body.template in BY_KEY)) deny("not_found", "Template not found", 404);
    const [s, cluster] = ensureApplied(project);
    const j = insert("wl_jobs", { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, name: body.name, template: body.template,
      params: Object.fromEntries(Object.entries(body.params).filter(([, v]) => v != null)), kind: BY_KEY[body.template].kind,
      priority_class: body.priority_class, gpu_type: s.gpu_type, gpus: 0, status: "queued", message: null, external_id: null, admitted_at: null,
      finished_at: null, created_at: stamp(), created_by: u.email });
    let m: Row;
    try {
      m = renderTemplate(body.template, paramsFor(body.template, j.params, { job_id: j.id, name: `${body.name}-${j.id.slice(0, 6)}`, namespace: s.namespace,
        queue: LOCAL_QUEUE, priority_class: body.priority_class, gpu_type: s.gpu_type }));
    } catch (e) { if (e instanceof TemplateError) deny("invalid_request", e.message, 422); throw e; }
    j.gpus = gpusOf(m);
    if (j.gpus > s.gpu_quota) deny("exceeds_queue_quota", `The job needs ${j.gpus} GPUs; the project's queue has ${s.gpu_quota}, so it could never be admitted`, 422);
    j.external_id = kubeApply(cluster.id, m);
    jobRefresh(cluster.id, j);
    P.audit(u, "workload_job.create", j.id, { after: { template: j.template, gpus: j.gpus, priority_class: j.priority_class, status: j.status } });
    return wjobOut(j);
  }, 201);
  R.get(`${B}/jobs`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const status = r.q("status", str(), null); const l = lim(r), cu = cur(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    if (projectJobs(project).some((j) => JOB_ACTIVE.includes(j.status))) { const [, cluster] = queueSettings(project); refreshProject(project, cluster.id); }
    return page(projectJobs(project).filter((j) => !status || j.status === status).sort(newest), l, cu, wjobOut);
  });
  R.get(`${B}/jobs/{job_id}`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    const j = load("wl_jobs", r.params.job_id, project, "Job");
    if (JOB_ACTIVE.includes(j.status)) { const [, cluster] = queueSettings(project); jobRefresh(cluster.id, j); }
    return wjobOut(j);
  });
  R.get(`${B}/jobs/{job_id}/manifest`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    const j = load("wl_jobs", r.params.job_id, project, "Job");
    const [s] = queueSettings(project);
    const p = paramsFor(j.template, j.params, { job_id: j.id, name: `${j.name}-${j.id.slice(0, 6)}`, namespace: s.namespace, queue: LOCAL_QUEUE,
      priority_class: j.priority_class, gpu_type: j.gpu_type });
    return plain(toYaml([renderTemplate(j.template, p)]), "application/yaml");
  });
  R.post(`${B}/jobs/{job_id}/cancel`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "create", SVC);
    const j = load("wl_jobs", r.params.job_id, project, "Job");
    const [, cluster] = queueSettings(project);
    jobRefresh(cluster.id, j);
    if (!JOB_ACTIVE.includes(j.status)) deny("not_cancellable", `Job is ${j.status}`, 409);
    kubeDelete(cluster.id, j.external_id);
    jobRefresh(cluster.id, j);
    P.audit(u, "workload_job.cancel", j.id, { after: { status: j.status } });
    return wjobOut(j);
  });
}

// ------------------------------------------------------------------ workspace_routes.py and MockJupyterHub

export const IMAGES = [
  { key: "pytorch", name: "PyTorch (CUDA 12)", image: "quay.io/jupyter/pytorch-notebook:cuda12-python-3.11" },
  { key: "tensorflow", name: "TensorFlow (CUDA)", image: "quay.io/jupyter/tensorflow-notebook:cuda-python-3.11" },
  { key: "datascience", name: "Data science (CPU)", image: "quay.io/jupyter/datascience-notebook:python-3.11" },
  { key: "ray", name: "Ray", image: "rayproject/ray-ml:2.40.0-py311-gpu" },
];
const PROFILES: Record<string, number> = { cpu: 0, "gpu-1": 1, "gpu-2": 2, "gpu-4": 4 };
const hub = () => ad("wl_hub", () => ({ servers: {} as Record<string, Row> }));
function hubStatus(user: string, server: string): Row {
  const s = hub().servers[`${user}|${server}`];
  if (!s || s.stopped) return { state: "stopped", url: null, last_activity: null };
  return { state: "running", url: `/user/${user}/${server}/`, last_activity: s.last_activity };
}
const WorkspaceIn = obj({ name: str({ min: 2, max: 30, pattern: NAME }), profile: def(str({ pattern: "^(cpu|gpu-1|gpu-2|gpu-4)$" }), "cpu"),
  image: def(str({ pattern: "^(pytorch|tensorflow|datascience|ray)$" }), "pytorch") });
const WorkspaceSettingsIn = obj({ idle_cull_minutes: int({ ge: 0, le: 7 * 24 * 60 }) });
const wsOut = (w: Row) => ({ id: w.id, project_id: w.project_id, name: w.name, owner: w.owner, profile: w.profile, image: w.image, gpus: w.gpus,
  status: w.status, url: w.url, created_at: iso(w.created_at), stopped_at: iso(w.stopped_at) });
function wsRefresh(w: Row) {
  if (w.status === "stopped") return;
  const st = hubStatus(w.hub_user, w.name);
  w.status = st.state; w.url = st.url;
  if (st.state === "stopped" && w.stopped_at === null) w.stopped_at = stamp();
}
function wsSettings(project: Row) {
  return find("wl_workspace_settings", (s) => s.project_id === project.id) ??
    insert("wl_workspace_settings", { project_id: project.id, organisation_id: project.organisation_id, idle_cull_minutes: 60 });
}
function wsStart(project: Row, w: Row) {
  const running = where("wl_workspaces", (x) => x.organisation_id === project.organisation_id && x.project_id === project.id && x.status !== "stopped" && x.id !== w.id)
    .reduce((n, x) => n + x.gpus, 0);
  if (w.gpus && !Sv.fits(project, running + w.gpus, "workload")) deny("quota_exceeded", "The workspace needs more GPUs than the project has left");
  const now = wall();
  hub().servers[`${w.hub_user}|${w.name}`] = { started: now, last_activity: now, options: { profile: w.profile, image: IMAGES.find((i) => i.key === w.image)!.image }, stopped: false };
  const st = hubStatus(w.hub_user, w.name);
  w.status = st.state; w.url = st.url; w.stopped_at = null;
}
function ownOrAdmin(u: Row, project: Row, w: Row) {
  if (w.owner !== u.email && !P.allowedActions(u, project, "workspaces").has("manage"))
    deny("role_not_allowed", "Only the owner or a project admin can change this workspace");
}

function registerWorkspaces(R: Router) {
  const B = "/v1/workloads/workspaces", SVC = "workspaces";
  R.get(`${B}/images`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    P.require(u, p0, "read", SVC);
    return { images: IMAGES, profiles: Object.entries(PROFILES).map(([key, gpus]) => ({ key, gpus })) };
  });
  R.get(`${B}/settings`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    return { idle_cull_minutes: wsSettings(P.require(u, p0, "read", SVC)).idle_cull_minutes };
  });
  R.put(`${B}/settings`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(WorkspaceSettingsIn); r.check();
    const project = P.require(u, p0, "manage", SVC);
    const s = wsSettings(project);
    const before = s.idle_cull_minutes;
    s.idle_cull_minutes = body.idle_cull_minutes;
    P.audit(u, "workspace_settings.update", project.id, { before: { idle_cull_minutes: before }, after: { idle_cull_minutes: s.idle_cull_minutes } });
    return { idle_cull_minutes: s.idle_cull_minutes };
  });
  R.post(B, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(WorkspaceIn); r.check();
    const project = P.require(u, p0, "create", SVC);
    if (find("wl_workspaces", (w) => w.organisation_id === project.organisation_id && w.project_id === project.id && w.name === body.name))
      deny("already_exists", "A workspace with this name exists in the project", 409);
    const w = insert("wl_workspaces", { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, name: body.name, owner: u.email,
      hub_user: unixName(u.email), profile: body.profile, image: body.image, gpus: PROFILES[body.profile], status: "starting", url: null,
      created_at: stamp(), stopped_at: null });
    wsStart(project, w);
    P.audit(u, "workspace.create", w.id, { after: { name: w.name, profile: w.profile, image: w.image } });
    return wsOut(w);
  }, 201);
  R.get(B, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const l = lim(r), cu = cur(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    const rows = where("wl_workspaces", (w) => w.organisation_id === u.organisation_id && w.project_id === project.id);
    rows.forEach(wsRefresh);
    return page(rows.sort(asc("name", "id")), l, cu, wsOut);
  });
  R.get(`${B}/{workspace_id}`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    const w = load("wl_workspaces", r.params.workspace_id, project, "Workspace");
    wsRefresh(w);
    return wsOut(w);
  });
  R.post(`${B}/{workspace_id}/stop`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "create", SVC);
    const w = load("wl_workspaces", r.params.workspace_id, project, "Workspace");
    ownOrAdmin(u, project, w);
    const s = hub().servers[`${w.hub_user}|${w.name}`]; if (s) s.stopped = true;
    w.status = "stopped"; w.url = null; w.stopped_at = stamp();
    P.audit(u, "workspace.stop", w.id);
    return wsOut(w);
  });
  R.post(`${B}/{workspace_id}/start`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "create", SVC);
    const w = load("wl_workspaces", r.params.workspace_id, project, "Workspace");
    ownOrAdmin(u, project, w);
    wsRefresh(w);
    if (w.status !== "stopped") deny("already_running", `Workspace is ${w.status}`, 409);
    wsStart(project, w);
    P.audit(u, "workspace.start", w.id);
    return wsOut(w);
  });
}

function registerWorkspaceInternal(R: Router) {
  R.post("/v1/internal/workloads/workspaces/cull", (r) => {
    P.operator(r);
    const now = wall(), stopped: string[] = [];
    for (const w of where("wl_workspaces", (x) => x.status !== "stopped")) {
      const minutes = find("wl_workspace_settings", (s) => s.project_id === w.project_id)?.idle_cull_minutes ?? 60;
      const st = hubStatus(w.hub_user, w.name);
      if (minutes && st.state === "running" && st.last_activity !== null && now - st.last_activity > minutes * 60) {
        hub().servers[`${w.hub_user}|${w.name}`].stopped = true;
        w.status = "stopped"; w.url = null; w.stopped_at = stamp();
        P.auditAs(w.organisation_id, "idle-culler", "workspace.cull", w.id, { idle_cull_minutes: minutes });
        stopped.push(w.id);
      }
    }
    return { stopped };
  });
}

// ------------------------------------------------------------------ models_routes.py (MockTracking, registry versions, fine-tunes)

const tracking = () => ad("wl_tracking", () => ({ experiments: {} as Record<string, Row>, runs: {} as Record<string, Row> }));
function trackingCreate(name: string, tags: Row): string {
  const t = tracking();
  for (const [id, e] of Object.entries(t.experiments)) if (e.name === name) return id;
  const id = String(Object.keys(t.experiments).length + 1);
  t.experiments[id] = { name, tags: { ...tags } };
  return id;
}
const ExperimentIn = obj({ name: str({ min: 2, max: 60, pattern: "^[a-z0-9][a-z0-9._-]*$" }) });
const RunIn = obj({ run_name: str({ min: 1, max: 100 }), params: { s: dict(union(str(), int(), num()), { max: 100 }), factory: () => ({}) },
  metrics: { s: dict(num(), { max: 100 }), factory: () => ({}) } });
export const NewEndpointIn = obj({ name: str({ min: 2, max: 40, pattern: NAME }), gpu_type: str(), gpus_per_replica: def(int({ ge: 1, le: 16 }), 1),
  min_replicas: def(int({ ge: 0, le: 64 }), 1), max_replicas: def(int({ ge: 1, le: 64 }), 1), type: def(str(), "dedicated"),
  engine: def(str(), "vllm"), routing: opt(str()) });
const PromoteIn = obj({ endpoint_id: opt(str()), new_endpoint: opt(NewEndpointIn) });
void EndpointIn;

const expOut = (e: Row) => ({ id: e.id, project_id: e.project_id, name: e.name, mlflow_name: e.mlflow_name, mlflow_experiment_id: e.mlflow_experiment_id,
  created_at: iso(e.created_at), created_by: e.created_by });
function experiment(project: Row, u: Row, name: string) {
  let e = find("wl_experiments", (x) => x.organisation_id === project.organisation_id && x.project_id === project.id && x.name === name);
  if (!e) {
    const mlflow = `${project.organisation_id}/${project.id}/${name}`;
    e = insert("wl_experiments", { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, name, mlflow_name: mlflow,
      mlflow_experiment_id: trackingCreate(mlflow, { organisation_id: project.organisation_id, project_id: project.id }), created_at: stamp(), created_by: u.email });
    P.audit(u, "experiment.create", e.id, { after: { name } });
  }
  return e;
}
const latestEval = (v: Row) => where("evaluations", (e) => e.organisation_id === v.organisation_id && e.model_version_id === v.id).sort((a, b) => b.created_at - a.created_at)[0];
const report = (ev: Row | undefined) => (ev ? { evaluation_id: ev.id, status: ev.status, suite: ev.suite, baseline_version_id: ev.baseline_version_id,
  gate_passed: ev.gate_passed, results: ev.results, finished_at: iso(ev.finished_at) } : null);
export function wlVersionOut(v: Row) {
  const model = byId("models", v.model_id)!;
  let base = null;
  if (v.job_id) {
    const job = byId("training_jobs", v.job_id), bv = job ? byId("model_versions", job.base_model_version_id) : undefined, bm = bv ? byId("models", bv.model_id) : undefined;
    if (bv && bm) base = { model_id: bm.id, model_name: bm.name, version_id: bv.id, version: bv.version, source: bm.source };
  }
  return { id: v.id, model_id: model.id, model_name: model.name, version: v.version, kind: v.kind, stage: v.stage,
    registry: { name: model.mlflow_name, version: v.registry_version }, base, training_job_id: v.job_id, dataset_id: v.dataset_id,
    evaluation: report(latestEval(v)), created_at: iso(v.created_at) };
}
export function ftAdvance(ft: Row) {
  const job = byId("training_jobs", ft.training_job_id)!;
  const wasActive = JOB_ACTIVE.includes(job.status);
  Sv.trainReconcile(job);
  const spec = FT.specRow(ft);
  if (spec && (wasActive || JOB_ACTIVE.includes(job.status) || !spec.metrics_synced)) {
    FT.sync(ft, job);                                    // numeric metrics and checkpoints (docs/FINE-TUNING.md)
    if (!JOB_ACTIVE.includes(job.status)) spec.metrics_synced = true;
  }
  if (job.model_version_id == null) return;
  const version = byId("model_versions", job.model_version_id)!;
  if (["full", "qlora"].includes(ft.method) && version.kind !== "full") version.kind = "full";
  if (ft.evaluation_id == null) {
    const existing = latestEval(version);
    if (existing) ft.evaluation_id = existing.id;
    else if (version.stage === "candidate") {
      try { ft.evaluation_id = Sv.evalSubmit(byId("projects", ft.project_id)!, "fine-tune", version, undefined, ft.eval_suite, ft.max_regression).id; } catch (e) {
        if (!(e instanceof Sv.LifecycleError)) throw e;
        P.auditAs(ft.organisation_id, "fine-tune", "evaluation.not_started", version.id, { reason: e.code });
      }
    }
  }
  if (spec && spec.judge_model && !FT.latestJudge(ft)) FT.startJudge(ft, version, spec.judge_model, "fine-tune");   // LLM-as-judge against the base
  if (ft.evaluation_id) Sv.evalReconcile(byId("evaluations", ft.evaluation_id)!);
  const run = FT.latestJudge(ft);
  if (run && ["queued", "running"].includes(run.status)) FT.reconcileJudge(run);
}
function ftStatus(ft: Row): string {
  const job = byId("training_jobs", ft.training_job_id)!;
  if (ft.endpoint_id) return "promoted";
  if (JOB_ACTIVE.includes(job.status)) return "training";
  if (["failed", "cancelled"].includes(job.status)) return `training_${job.status}`;
  if (job.model_version_id == null) return "registering";
  const ev = ft.evaluation_id ? byId("evaluations", ft.evaluation_id) : undefined;
  if (!ev) return "registered";
  if (JOB_ACTIVE.includes(ev.status)) return "evaluating";
  if (ev.status === "failed") return "evaluation_failed";
  if (!ev.gate_passed) return "rejected";
  const spec = FT.specRow(ft);
  if (spec && spec.min_win_rate != null) {                 // the judge is part of the gate when a minimum is set
    const run = FT.latestJudge(ft);
    if (!run || ["queued", "running"].includes(run.status)) return "evaluating";
    if (run.status === "failed") return "evaluation_failed";
    if ((run.results?.win_rate ?? 0) < spec.min_win_rate) return "rejected";
  }
  return "ready_to_promote";
}
export function ftOut(ft: Row) {
  const job = byId("training_jobs", ft.training_job_id)!;
  const version = job.model_version_id ? byId("model_versions", job.model_version_id) : undefined;
  const spec = FT.specRow(ft), point = FT.latest(ft);
  const total = spec ? spec.total_steps : 0, step = point ? point.step : 0;
  const model = byId("models", job.model_id);
  return { id: ft.id, project_id: ft.project_id, objective: spec ? spec.objective : "sft", method: ft.method, status: ftStatus(ft),
    output_model_name: model ? model.name : null, base_model: job.base_model, dataset_id: job.dataset_id,
    training_job: { id: job.id, status: job.status, gpu_type: job.gpu_type, gpu_count: job.gpu_count, gpu_seconds: job.gpu_seconds, message: job.message,
      started_at: iso(job.started_at), finished_at: iso(job.finished_at) },
    progress: { step, total_steps: total, percent: total ? round(100 * step / total, 1) : null, latest: point },
    spec: FT.specOut(spec), cost: FT.actualCost(ft.organisation_id, job.gpu_type, job.gpu_seconds),
    model_version: version ? wlVersionOut(version) : null, eval_suite: ft.eval_suite,
    evaluation: { held_out_loss: FT.heldOutLoss(ft), judge: FT.judgeOut(FT.latestJudge(ft)), min_win_rate: spec ? spec.min_win_rate : null },
    checkpoints: FT.checkpointsOf(ft).length, endpoint_id: ft.endpoint_id, created_at: iso(ft.created_at), created_by: ft.created_by };
}

function registerModels(R: Router) {
  const B = "/v1/workloads", SVC = "models";
  R.get(`${B}/experiments`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    if (!find("wl_experiments", (e) => e.organisation_id === project.organisation_id && e.project_id === project.id)) experiment(project, u, "default");
    return { items: where("wl_experiments", (e) => e.organisation_id === u.organisation_id && e.project_id === project.id).sort(asc("name")).map(expOut) };
  });
  R.post(`${B}/experiments`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(ExperimentIn); r.check();
    const project = P.require(u, p0, "create", SVC);
    if (find("wl_experiments", (e) => e.organisation_id === project.organisation_id && e.project_id === project.id && e.name === body.name))
      deny("already_exists", "An experiment with this name exists in the project", 409);
    return expOut(experiment(project, u, body.name));
  }, 201);
  R.get(`${B}/experiments/{experiment_id}/runs`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const l = lim(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    const e = load("wl_experiments", r.params.experiment_id, project, "Experiment");
    return { items: Object.values(tracking().runs).filter((x) => x.experiment_id === e.mlflow_experiment_id).sort((a, b) => b.start_time - a.start_time).slice(0, l) };
  });
  R.post(`${B}/experiments/{experiment_id}/runs`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(RunIn); r.check();
    const project = P.require(u, p0, "create", SVC);
    const e = load("wl_experiments", r.params.experiment_id, project, "Experiment");
    const runId = uuid().replace(/-/g, "");
    tracking().runs[runId] = { run_id: runId, experiment_id: e.mlflow_experiment_id, run_name: body.run_name, status: "FINISHED",
      start_time: Math.trunc(wall() * 1000), params: { ...body.params }, metrics: { ...body.metrics }, tags: { "console.user": u.email, "console.project_id": project.id } };
    P.audit(u, "experiment.run", e.id, { run_id: runId });
    return { run_id: runId, experiment_id: e.id };
  }, 201);
  R.get(`${B}/registry/versions`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const l = lim(r), cu = cur(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    return page(where("model_versions", (v) => v.organisation_id === u.organisation_id && v.project_id === project.id).sort(newest), l, cu, wlVersionOut);
  });
  R.post(`${B}/fine-tunes`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(FT.FineTuneIn); r.check();
    const project = P.require(u, p0, "create", SVC);
    const ft = FT.launch(project, u, body);
    const job = byId("training_jobs", ft.training_job_id)!;
    P.audit(u, "fine_tune.create", ft.id, { after: { training_job_id: job.id, objective: body.objective, method: body.method, gpu_count: job.gpu_count,
      eval_suite: body.eval_suite } });
    return ftOut(ft);
  }, 201);
  R.get(`${B}/fine-tunes`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const l = lim(r), cu = cur(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    return page(where("wl_fine_tunes", (f) => f.organisation_id === u.organisation_id && f.project_id === project.id).sort(newest), l, cu, ftOut);
  });
  R.get(`${B}/fine-tunes/{fine_tune_id}`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    const ft = load("wl_fine_tunes", r.params.fine_tune_id, project, "Fine-tune");
    ftAdvance(ft);
    return ftOut(ft);
  });
  R.post(`${B}/fine-tunes/{fine_tune_id}/promote`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(PromoteIn); r.check();
    const project = P.require(u, p0, "create", SVC);
    P.require(u, p0, "create", "inference");
    if ((body.endpoint_id == null) === (body.new_endpoint == null)) deny("invalid_request", "Give endpoint_id or new_endpoint", 422);
    const ft = load("wl_fine_tunes", r.params.fine_tune_id, project, "Fine-tune");
    ftAdvance(ft);
    (r as any).commit?.();
    const state = ftStatus(ft);
    if (state !== "ready_to_promote") deny("not_promotable", `The fine-tune is ${state}; it must be evaluated and pass the gate first`, 409);
    const job = byId("training_jobs", ft.training_job_id)!;
    const version = byId("model_versions", job.model_version_id)!;
    const settings = Sv.settingsFor(project);
    let endpoint: Row | undefined;
    try {
      if (version.stage === "candidate") {
        Sv.approve(version, settings);
        P.audit(u, "model_version.stage", version.id, { before: "candidate", after: "approved", fine_tune_id: ft.id });
      }
      if (body.endpoint_id) {
        endpoint = find("endpoints", (e) => e.id === body.endpoint_id && e.organisation_id === project.organisation_id && e.project_id === project.id && e.status !== "deleted");
        if (!endpoint) deny("not_found", "Endpoint not found", 404);
      } else {
        const ne = body.new_endpoint;
        if (find("endpoints", (e) => e.organisation_id === project.organisation_id && e.project_id === project.id && e.name === ne.name && e.status !== "deleted"))
          deny("already_exists", "An endpoint with this name exists in the project", 409);
        endpoint = Sv.createEndpoint(project, u, { name: ne.name, type: "dedicated", gpu_type: ne.gpu_type, gpus_per_replica: ne.gpus_per_replica,
          min_replicas: ne.min_replicas, max_replicas: ne.max_replicas, engine: "vllm", routing: null });
        P.audit(u, "endpoint.create", endpoint.id, { after: { name: endpoint.name, type: endpoint.type, routing: endpoint.routing } });
      }
      Sv.deploy(endpoint!, version, byId("models", version.model_id)!, settings, "replace", null, u.email);
    } catch (e) { Sv.raise(e); }
    ft.endpoint_id = endpoint!.id;
    P.audit(u, "fine_tune.promote", ft.id, { model_version_id: version.id, endpoint_id: endpoint!.id });
    return { ...ftOut(ft), endpoint: { id: endpoint!.id, name: endpoint!.name, status: endpoint!.status, url: endpoint!.url, model: endpoint!.model_name } };
  });
}

// ------------------------------------------------------------------ retrieval_routes.py (HashingEmbedder, JSON vectors)

const DIMS = 256, EMBEDDER = `hashing-${DIMS}`;
export function embed(s: string): number[] {
  const words = s.toLowerCase().match(/[a-z0-9]+/g) ?? [];
  const v = new Array(DIMS).fill(0);
  for (const f of [...words, ...words.slice(1).map((w, i) => `${words[i]} ${w}`)]) {
    const h = sha256Bytes(f);
    const idx = (((h[0] << 24) >>> 0) + (h[1] << 16) + (h[2] << 8) + h[3]) % DIMS;
    v[idx] += h[4] & 1 ? 1 : -1;
  }
  const norm = Math.sqrt(v.reduce((n, x) => n + x * x, 0));
  return norm ? v.map((x) => round(x / norm, 6)) : v;
}
const CollectionIn = obj({ name: str({ min: 2, max: 60, pattern: "^[a-z0-9][a-z0-9._-]*$" }), chunk_words: def(int({ ge: 20, le: 1000 }), 120) });
const DocumentIn = obj({ filename: str({ min: 1, max: 255 }), content_base64: str() });
const SearchIn = obj({ query: str({ min: 1, max: 4000 }), top_k: def(int({ ge: 1, le: 50 }), 5) });
function colOut(c: Row) {
  const chunks = where("wl_chunks", (x) => x.organisation_id === c.organisation_id && x.collection_id === c.id);
  return { id: c.id, project_id: c.project_id, name: c.name, embedder: c.embedder, dims: c.dims, chunk_words: c.chunk_words,
    documents: new Set(chunks.map((x) => x.document_id)).size, chunks: chunks.length, created_at: iso(c.created_at), created_by: c.created_by };
}
const docOut = (d: Row) => ({ id: d.id, collection_id: d.collection_id, filename: d.filename, size_bytes: d.size_bytes, chunks: d.chunks,
  created_at: iso(d.created_at), created_by: d.created_by });
function split(text: string, words: number) {
  text = D.clean(text);
  const pieces = D.chunks(text, words, Math.max(Math.floor(words / 6), 1));
  return pieces.length ? pieces : text ? [text] : [];
}

function registerRetrieval(R: Router) {
  const B = "/v1/workloads/collections", SVC = "retrieval";
  R.post(B, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(CollectionIn); r.check();
    const project = P.require(u, p0, "create", SVC);
    if (find("wl_collections", (c) => c.organisation_id === project.organisation_id && c.project_id === project.id && c.name === body.name))
      deny("already_exists", "A collection with this name exists in the project", 409);
    const c = insert("wl_collections", { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, name: body.name, embedder: EMBEDDER,
      dims: DIMS, chunk_words: body.chunk_words, created_at: stamp(), created_by: u.email });
    P.audit(u, "collection.create", c.id, { after: { name: c.name, embedder: c.embedder } });
    return colOut(c);
  }, 201);
  R.get(B, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const l = lim(r), cu = cur(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    return page(where("wl_collections", (c) => c.organisation_id === u.organisation_id && c.project_id === project.id).sort(asc("name", "id")), l, cu, colOut);
  });
  R.get(`${B}/{collection_id}`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    return colOut(load("wl_collections", r.params.collection_id, P.require(u, p0, "read", SVC), "Collection"));
  });
  R.del(`${B}/{collection_id}`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "create", SVC);
    const c = load("wl_collections", r.params.collection_id, project, "Collection");
    remove("wl_chunks", (x) => x.organisation_id === c.organisation_id && x.collection_id === c.id);
    remove("wl_documents", (x) => x.organisation_id === c.organisation_id && x.collection_id === c.id);
    remove("wl_collections", (x) => x.id === c.id);
    P.audit(u, "collection.delete", c.id);
    return noContent();
  }, 204);
  R.post(`${B}/{collection_id}/documents`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(DocumentIn); r.check();
    const project = P.require(u, p0, "create", SVC);
    const c = load("wl_collections", r.params.collection_id, project, "Collection");
    if (c.embedder !== EMBEDDER) deny("embedder_changed", `The collection was embedded with ${c.embedder}; re-create it to use ${EMBEDDER}`, 409);
    let raw: Uint8Array;
    if (!/^[A-Za-z0-9+/]*={0,2}$/.test(body.content_base64) || body.content_base64.length % 4) deny("invalid_request", "content_base64 is not valid base64", 422);
    try { raw = fromB64(body.content_base64); } catch { deny("invalid_request", "content_base64 is not valid base64", 422); }
    if (raw.length > MAX_UPLOAD_MB * 1024 * 1024) deny("too_large", `Documents are limited to ${MAX_UPLOAD_MB} MB`, 413);
    let text: string;
    try { [, text] = D.extract(body.filename, raw); } catch (e) {
      const m = String((e as Error).message);
      if (e instanceof SyntaxError) deny("unreadable_document", "The document could not be read", 422);
      deny("unsupported_format", m, 422);
    }
    const pieces = split(text!, c.chunk_words);
    if (!pieces.length) deny("no_text", "No text found in the document", 422);
    const d = insert("wl_documents", { id: uuid(), organisation_id: c.organisation_id, project_id: c.project_id, collection_id: c.id, filename: body.filename,
      size_bytes: raw.length, chunks: pieces.length, created_at: stamp(), created_by: u.email });
    const rows = pieces.map((p, i) => insert("wl_chunks", { id: uuid(), organisation_id: c.organisation_id, project_id: c.project_id, collection_id: c.id,
      document_id: d.id, ordinal: i, text: p, vector: embed(p) }));
    P.audit(u, "collection.ingest", d.id, { collection_id: c.id, filename: d.filename, chunks: d.chunks });
    return { ...docOut(d), chunk_ids: rows.map((x) => x.id) };
  }, 201);
  R.get(`${B}/{collection_id}/documents`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const l = lim(r), cu = cur(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    const c = load("wl_collections", r.params.collection_id, project, "Collection");
    return page(where("wl_documents", (d) => d.organisation_id === u.organisation_id && d.project_id === project.id && d.collection_id === c.id)
      .sort((a, b) => a.created_at - b.created_at || (a.id < b.id ? -1 : 1)), l, cu, docOut);
  });
  R.del(`${B}/{collection_id}/documents/{document_id}`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "create", SVC);
    const c = load("wl_collections", r.params.collection_id, project, "Collection");
    const d = load("wl_documents", r.params.document_id, project, "Document", { collection_id: c.id });
    remove("wl_chunks", (x) => x.organisation_id === d.organisation_id && x.document_id === d.id);
    remove("wl_documents", (x) => x.id === d.id);
    P.audit(u, "collection.document_delete", d.id, { collection_id: c.id });
    return noContent();
  }, 204);
  R.post(`${B}/{collection_id}/search`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(SearchIn); r.check();
    const project = P.require(u, p0, "use", SVC);
    const c = load("wl_collections", r.params.collection_id, project, "Collection");
    const q = embed(body.query);
    const hits = where("wl_chunks", (x) => x.organisation_id === c.organisation_id && x.project_id === c.project_id && x.collection_id === c.id && x.vector)
      .map((x) => [x, q.reduce((n, a, i) => n + a * x.vector[i], 0)] as [Row, number])
      .sort((a, b) => b[1] - a[1] || (a[0].id < b[0].id ? -1 : 1)).slice(0, body.top_k);
    return { collection_id: c.id, results: hits.map(([x, s]) => ({ chunk_id: x.id, document_id: x.document_id, score: round(s, 6) })) };
  });
  R.get(`${B}/{collection_id}/chunks/{chunk_id}`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    const c = load("wl_collections", r.params.collection_id, project, "Collection");
    const ch = load("wl_chunks", r.params.chunk_id, project, "Chunk", { collection_id: c.id });
    return { id: ch.id, collection_id: c.id, document_id: ch.document_id, ordinal: ch.ordinal, text: ch.text };
  });
}

// ------------------------------------------------------------------ usage.py

export function slurmUsage(orgId: string, start: number, end: number): A.UsageLine[] {
  const lines: A.UsageLine[] = [];
  for (const c of where("wl_slurm_clusters", (x) => x.organisation_id === orgId && x.external_id)) {
    const known = new Map(where("wl_slurm_jobs", (j) => j.organisation_id === orgId && j.cluster_id === c.id).map((j) => [j.slurm_job_id, j.id]));
    for (const rec of slurmAccounting(c.external_id, start, end)) {
      if (rec.start === null || !rec.gpus) continue;
      const cid = known.get(rec.job_id);
      const resource = cid && rec.comment === `console:${cid}` ? cid : `slurm:${c.id}:${rec.job_id}`;
      for (const [a, b] of A.splitByDay(rec.start, rec.start + rec.elapsed, start, end))
        lines.push(A.usageLine(orgId, c.project_id, "slurm", resource, "gpu_seconds", (b - a) * rec.gpus, "GPU-seconds", `gpu.${c.gpu_type}.slurm`, a, b));
    }
  }
  return lines;
}

export function jobsUsage(orgId: string, start: number, end: number): A.UsageLine[] {
  const lines: A.UsageLine[] = [];
  for (const c of Object.values(kube().clusters)) {
    advance(c, wall());
    for (const job of Object.values(c.jobs as Record<string, Row>)) {
      const consoleId = job.manifest.metadata.labels?.["console/job-id"];
      if (job.admitted === null || !consoleId) continue;
      const row = find("wl_jobs", (j) => j.id === consoleId && j.organisation_id === orgId);
      if (!row) continue;
      const stop = job.finished !== null ? job.finished : wall();
      for (const [a, b] of A.splitByDay(job.admitted, stop, start, end))
        lines.push(A.usageLine(orgId, row.project_id, "jobs", row.id, "gpu_seconds", (b - a) * job.gpus, "GPU-seconds", `gpu.${row.gpu_type}.jobs`, a, b));
    }
  }
  return lines;
}

export function register(R: Router) {
  registerSlurm(R);
  registerJobs(R);
  registerWorkspaces(R);
  registerWorkspaceInternal(R);
  registerModels(R);
  FT.register(R);
  registerRetrieval(R);
}

export const reconcile = () => FT.reconcile();

export function init() {
  A.COMPUTE_SOURCES.push(slurmUsage, jobsUsage);
  Sv.RESOURCE_NAMES.push(["wl_slurm_jobs", "slurm_job"], ["wl_jobs", "job"], ["wl_workspaces", "workspace"]);
}
