// Sample data for the artifact. Three layers:
//  1. seedBase: what the API seeds itself (seed.py SERVICES and seed_sample, catalogue.py), with the sample
//     organisation "Harbour Bank". The contract check starts from this layer only.
//  2. seedDemo: scripts/demo.py replayed through the API's own routes (project support-assistant, a week of traffic,
//     a fine-tune, its evaluation and a canary, an API key, Northwind Labs on contract, a usage collection).
//  3. seedD2: docs/TEST-SCENARIO.md D2 setup steps 1-3 (every service, platform-lab, fleet reads) and a my-lab project.
/* eslint-disable @typescript-eslint/no-explicit-any */
import * as A from "./adapters";
import { buildSafetensors } from "./finetuning";
import { sha256 } from "./hash";
import { Row, uuid } from "./core";
import type { ApiRequest } from "./index";
import { find, insert, S } from "./state";
import { stamp } from "./time";

export const ORG = "Harbour Bank";
export const DOMAIN = "harbourbank.test";
export const USERS = { admin: `admin@${DOMAIN}`, dev: `dev@${DOMAIN}`, app: `app@${DOMAIN}`, other: "admin@other.test" };
export const OPERATOR_KEY = "dev-operator-key";
export const ALL_SERVICES = ["bare_metal", "k8s", "slurm", "gpu_instances", "jobs", "workspaces", "models", "inference", "serverless",
  "observability", "security", "retrieval", "confidential_ai"];

const SERVICES: [string, string, string, string, string][] = [
  ["bare_metal", "Bare metal", "Infrastructure", "bare_metal", "console_built"],
  ["k8s", "Managed Kubernetes", "Infrastructure", "ai_platform", "white_label"],
  ["slurm", "Managed Slurm", "Infrastructure", "ai_platform", "white_label"],
  ["gpu_instances", "GPU instances", "Infrastructure", "ai_platform", "white_label"],
  ["jobs", "Jobs and queues", "AI workloads", "ai_workloads", "white_label"],
  ["workspaces", "Workspaces", "AI workloads", "ai_workloads", "white_label"],
  ["models", "Models", "LLMOps", "ai_workloads", "console_built"],
  ["inference", "Inference endpoints", "Inference", "ai_inference", "console_built"],
  ["serverless", "Serverless tokens", "Inference", "ai_inference", "console_built"],
  ["observability", "Observability", "Operate", "included", "console_built"],
  ["security", "Security and audit", "Operate", "included", "console_built"],
  // product packages, by package name (platform, workloads)
  ["confidential_ai", "Confidential AI", "Infrastructure", "ai_platform", "console_built"],
  ["retrieval", "Data and retrieval", "AI workloads", "ai_workloads", "console_built"],
];

export const LIBRARY_CATALOGUE: [string, string, string, string][] = [
  ["llama-3.1-8b-instruct", "meta-llama/Llama-3.1-8B-Instruct", "Llama 3.1 Community License", "General chat, 8B parameters"],
  ["llama-3.3-70b-instruct", "meta-llama/Llama-3.3-70B-Instruct", "Llama 3.3 Community License", "General chat, 70B parameters"],
  ["qwen2.5-0.5b-instruct", "Qwen/Qwen2.5-0.5B-Instruct", "Apache-2.0", "Small chat model, 0.5B parameters: fine-tunes on a laptop CPU"],
  ["qwen2.5-1.5b-instruct", "Qwen/Qwen2.5-1.5B-Instruct", "Apache-2.0", "Chat, 1.5B parameters: a GPU with 8 GB or more is advised"],
  ["qwen2.5-7b-instruct", "Qwen/Qwen2.5-7B-Instruct", "Apache-2.0", "General chat and code, 7B parameters"],
  ["mistral-7b-instruct-v0.3", "mistralai/Mistral-7B-Instruct-v0.3", "Apache-2.0", "General chat, 7B parameters"],
  ["gpt-oss-20b", "openai/gpt-oss-20b", "Apache-2.0", "Reasoning, 21B parameters (mixture of experts)"],
  ["qwen2.5-vl-7b-instruct", "Qwen/Qwen2.5-VL-7B-Instruct", "Apache-2.0", "Image and text chat, 8B parameters: the base for vision-language fine-tuning"],
];

const HARBOUR_SERVICES = ["k8s", "slurm", "gpu_instances", "jobs", "models", "inference", "serverless", "observability", "security"];

export function seedBase(orgQuota = 32) {
  for (const [key, name, layer, pkg, screens] of SERVICES)
    if (!find("services", (s) => s.key === key)) insert("services", { key, name, layer, package: pkg, screens });
  for (const [name, hf, licence, description] of LIBRARY_CATALOGUE) {
    const mlflow = `catalogue.${name}`;
    if (find("models", (m) => m.mlflow_name === mlflow)) continue;
    const uri = `hf://${hf}`;
    A.regCreateModel(mlflow);
    const number = A.regRegisterVersion(mlflow, uri, { source: "catalogue", base_model: hf });
    A.regSetStage(mlflow, number, "approved");
    const m = insert("models", { id: uuid(), organisation_id: null, project_id: null, name, source: "catalogue", base_model: hf, description,
      license: licence, mlflow_name: mlflow, created_at: stamp(), created_by: "system" });
    insert("model_versions", { id: uuid(), organisation_id: null, project_id: null, model_id: m.id, version: 1, registry_version: number,
      artifact_uri: uri, kind: "full", stage: "approved", dataset_id: null, job_id: null, eval_id: null, created_at: stamp(), created_by: "system" });
  }
  if (S.t.organisations.length) return;
  const org = insert("organisations", { id: uuid(), name: ORG, gpu_quota_total: orgQuota, billing_mode: "usage", rafay_org_id: null });
  const other = insert("organisations", { id: uuid(), name: "Other Co", gpu_quota_total: 8, billing_mode: "usage", rafay_org_id: null });
  for (const k of HARBOUR_SERVICES)
    insert("entitlements", { id: uuid(), organisation_id: org.id, service_key: k, status: "active" });
  for (const k of ["inference", "serverless", "observability", "security"])
    insert("entitlements", { id: uuid(), organisation_id: other.id, service_key: k, status: "active" });
  const user = (o: Row, email: string, admin = false) => insert("users", { id: uuid(), organisation_id: o.id, email, is_org_admin: admin });
  user(org, USERS.admin, true);
  const dev = user(org, USERS.dev), app = user(org, USERS.app);
  user(other, USERS.other, true);
  const ml = insert("groups", { id: uuid(), organisation_id: org.id, name: "ML engineering", external_id: null });
  const apps = insert("groups", { id: uuid(), organisation_id: org.id, name: "Applications", external_id: null });
  insert("group_members", { group_id: ml.id, user_id: dev.id });
  insert("group_members", { group_id: apps.id, user_id: app.id });
  insert("clusters", { id: uuid(), organisation_id: org.id, name: "shared-serve", type: "kubernetes", gpu_type: "H200", gpu_count: 4, status: "ready",
    rafay_cluster_id: null });
  // seed.py seed_tenant_order: the sample tenant's order, unsigned (the admin signs it off in Capacity, Contract and capacity).
  insert("platform_orders", { id: uuid(), organisation_id: org.id, order_ref: SAMPLE_ORDER_REF, kind: "tenant", status: "completed", created_by: "operator",
    created_at: stamp(), detail: { skus: ["k8s-h200-node", "inst-h200-1x"], services: [...HARBOUR_SERVICES].sort(), tenancy: "shared",
      connectivity: "connected", sovereign: false, deployment_profile: "shared", tenant_id: org.id } });
}
export const SAMPLE_ORDER_REF = "ORD-2026-0117";

type Handle = (req: ApiRequest) => Promise<{ status: number; body?: any; text?: string }>;

function caller(handle: Handle) {
  return async (method: string, path: string, o: { as?: string | null; operator?: boolean; bearer?: string; params?: Row; json?: any; raw?: Uint8Array; ok?: number[] } = {}) => {
    const headers: Record<string, string> = {};
    if (o.bearer) headers.authorization = `Bearer ${o.bearer}`;
    else if (o.operator) headers["x-operator-key"] = OPERATOR_KEY;
    else if (o.as !== null) headers.authorization = `Bearer dev:${o.as ?? USERS.admin}`;
    let body: Uint8Array | null = o.raw ?? null;
    if (o.json !== undefined) { body = new TextEncoder().encode(JSON.stringify(o.json)); headers["content-type"] = "application/json"; }
    const qs = o.params ? "?" + new URLSearchParams(o.params).toString() : "";
    const res = await handle({ method, url: path + qs, headers, body });
    if (!(o.ok ?? [200, 201, 204]).includes(res.status))
      throw new Error(`seed: ${method} ${path} -> ${res.status} ${JSON.stringify(res.body ?? res.text)}`);
    return res.body;
  };
}

const DAY = 86400;
const QUESTIONS = ["How do I reset my online banking password?", "What are your branch opening hours?", "How do I lock my card in the app?",
  "Why was I charged an overseas transaction fee?", "How long does an international transfer take?"];
export const SYSTEM_PROMPT = "You are the Harbour Bank support assistant. Answer briefly and politely. Never give financial or investment " +
  "advice, and never ask for a full card number, PIN or password; for a lost or stolen card or suspected fraud, tell the customer to lock " +
  "the card in the app and call 1800 000 000 at any time.";
const ANSWERS = [
  "Open the app, choose Settings, then Reset password, and follow the steps. We will never ask for your password.",
  "Most branches are open 9:30 am to 4 pm on weekdays. The app and phone banking are open at any time.",
  "Open the app, pick the card and choose Lock card. If it was lost or stolen, call 1800 000 000 at any time.",
  "A fee applies to purchases in a foreign currency or from an overseas merchant. Your statement lists it next to the purchase.",
  "International transfers usually arrive in 1 to 3 business days, depending on the receiving bank.",
];

export async function seedDemo(handle: Handle) {
  const call = caller(handle);
  const clock = (daysAgo: number) => call("PUT", "/v1/dev/clock", { json: { offset_seconds: daysAgo * DAY } });
  const groups = Object.fromEntries((await call("GET", "/v1/groups")).map((g: Row) => [g.name, g.id]));
  const cluster = (await call("GET", "/v1/clusters")).find((c: Row) => c.name === "shared-serve");
  const project = await call("POST", "/v1/projects", { json: { name: "support-assistant", environment: "production", cluster_id: cluster.id, gpu_quota: 8,
    monthly_budget: 2000, services: ["models", "inference", "serverless"], grants: [
      { principal_type: "group", principal_id: groups["ML engineering"], role: "developer" },
      { principal_type: "group", principal_id: groups.Applications, role: "inference_user", services: ["inference", "serverless"] }] } });
  const q = { project_id: project.id };
  await call("PATCH", `/v1/projects/${project.id}`, { json: { default_eval_suite: "general" } });
  const cat = Object.fromEntries((await call("GET", "/v1/models", { params: { ...q, source: "catalogue", limit: 100 } })).items
    .map((m: Row) => [m.name, m.latest_version.id]));

  await clock(7);
  const chat = await call("POST", "/v1/endpoints", { params: q, json: { name: "support-chat", type: "dedicated", gpu_type: "H200" } });
  await call("POST", `/v1/endpoints/${chat.id}/deploy`, { params: q, json: { model_version_id: cat["llama-3.1-8b-instruct"] } });
  const faq = await call("POST", "/v1/endpoints", { params: q, json: { name: "faq", type: "serverless" } });
  await call("POST", `/v1/endpoints/${faq.id}/deploy`, { params: q, json: { model_version_id: cat["qwen2.5-7b-instruct"] } });
  const webKey = await call("POST", "/v1/api-keys", { params: q, json: { name: "support-web-app" } });
  const agentKey = await call("POST", "/v1/api-keys", { params: q, json: { name: "support-agent" } });
  const GW_TIERS = ["standard", "standard", "priority", "standard", "background"];
  for (let day = 7; day >= 0; day--) {
    for (let hour = 0; hour < 20; hour += 4) {
      if (day - hour / 24 < 0) break;
      await clock(day - hour / 24);
      for (let i = 0; i < 3 + (7 - day); i++) {
        const text = QUESTIONS[(day + i) % QUESTIONS.length] + " Please answer in detail.".repeat(i % 3);
        for (const ep of [chat, faq])
          await call("POST", "/v1/playground/chat", { params: q, json: { endpoint_id: ep.id, messages: [{ role: "user", content: text }] } });
      }
      // Application traffic through the gateway with the two keys: chat on two serverless models, the agent's longer
      // questions, some priority and background traffic, and an unknown model refused now and then. Only counts and
      // timings are kept (docs/MEASUREMENTS.md).
      for (let i = 0; i < 2 + ((day + hour) % 3); i++) {
        const agent = i % 3 === 2;
        const text = QUESTIONS[(day + hour + i) % QUESTIONS.length] + (agent ? " Check my recent transactions and explain each fee.".repeat(1 + (i % 2)) : "");
        await call("POST", "/v1/inference/chat/completions", { bearer: (agent ? agentKey : webKey).secret,
          json: { model: i % 2 ? "qwen2.5-7b-instruct" : "llama-3.1-8b-instruct", service_tier: GW_TIERS[(day + hour / 4 + i) % GW_TIERS.length],
            max_tokens: agent ? 400 : 160, messages: [{ role: "system", content: SYSTEM_PROMPT }, { role: "user", content: text }] } });
      }
      if ((day + hour / 4) % 5 === 0)
        await call("POST", "/v1/inference/chat/completions", { bearer: webKey.secret, ok: [400, 403, 404],
          json: { model: "no-such-model", messages: [{ role: "user", content: "Hello" }] } });
    }
  }

  await clock(5);
  const ds = await call("POST", "/v1/datasets", { params: q, json: { name: "support-chats" } });
  const rows = QUESTIONS.map((qn, i) => JSON.stringify({ messages: [{ role: "system", content: SYSTEM_PROMPT }, { role: "user", content: qn },
    { role: "assistant", content: ANSWERS[i] }] }));
  const lines: string[] = [];
  for (let k = 0; k < 40; k++) lines.push(...rows);
  const up = new URL(ds.upload.url);
  await call("PUT", up.pathname, { as: null, params: Object.fromEntries(up.searchParams), raw: new TextEncoder().encode(lines.join("\n")) });
  await call("POST", `/v1/datasets/${ds.id}/complete`, { params: q });
  const job = await call("POST", "/v1/training-jobs", { params: q, json: { base_model_version_id: cat["llama-3.1-8b-instruct"], dataset_id: ds.id,
    output_model_name: "support-assistant-lora", gpu_type: "H200", gpu_count: 2, hyperparams: { epochs: 3, lora_rank: 16 } } });

  // The job finished long ago in the mock's time; its version and automatic evaluation start a few minutes back, so
  // the evaluation is done when the clock returns to now.
  await clock(0.01);
  const versionId = (await call("GET", `/v1/training-jobs/${job.id}`, { params: q })).model_version_id;
  await clock(0);
  const evs = (await call("GET", "/v1/evaluations", { params: { ...q, model_version_id: versionId } })).items;
  const ev = await call("GET", `/v1/evaluations/${evs[0].id}`, { params: q });
  if (!ev.gate_passed) throw new Error(`seed: the demo evaluation did not pass: ${JSON.stringify(ev)}`);
  await call("POST", `/v1/model-versions/${versionId}/approve`, { params: q });
  await call("POST", `/v1/endpoints/${chat.id}/deploy`, { params: q, json: { model_version_id: versionId, strategy: "canary", traffic_percent: 10 } });
  // Service-level objectives for goodput (docs/MEASUREMENTS.md): a tighter project objective than the default, and a
  // looser one for background traffic.
  await call("PUT", "/v1/gateway/slo", { params: q, json: { scope: "project", ttft_ms: 800, itl_ms: 11 } });
  await call("PUT", "/v1/gateway/slo", { params: q, json: { scope: "tier", ref: "background", ttft_ms: 3000, itl_ms: 40 } });

  const org = await call("POST", "/v1/internal/organisations", { operator: true, ok: [201, 409],
    json: { name: "Northwind Labs", gpu_quota_total: 16, billing_mode: "contract", admin_email: "admin@northwind.test" } });
  if (org?.id) {
    await call("PUT", `/v1/internal/organisations/${org.id}/entitlements`, { operator: true, json: { services: ["k8s", "models", "inference"] } });
    const nw = "admin@northwind.test";
    const np = await call("POST", "/v1/projects", { as: nw, json: { name: "research", gpu_quota: 8, services: ["models", "inference"],
      new_cluster: { name: "nw-h100", type: "kubernetes", gpu_type: "H100", gpu_count: 8 } } });
    await clock(3);
    await call("POST", "/v1/endpoints", { as: nw, params: { project_id: np.id }, json: { name: "assistant", type: "dedicated", gpu_type: "H100", gpus_per_replica: 2 } });
    await clock(0);
  }
  // 7. Fleet (demo.py step 7): project risk-models with an 8-GPU H200 server training for six days, a Kubernetes cluster
  // for four and a half-H100 notebook instance left idle for two; the DCIM layout synced, an Xid error on the server
  // and a warm rack inlet. The cluster is pinned at 14% busy here so it reads "rightsize" (the API leaves its level to
  // the mock's hash of the cluster id).
  const orgId = (await call("GET", "/v1/organisation")).id;
  const entitled = (await call("GET", "/v1/organisation/entitlements")).filter((e: Row) => e.entitled).map((e: Row) => e.key);
  await call("PUT", `/v1/internal/organisations/${orgId}/entitlements`, { operator: true,
    json: { services: Array.from(new Set([...entitled, "bare_metal", "k8s", "gpu_instances"])).sort() } });
  await call("PUT", `/v1/internal/platform/organisations/${orgId}/quotas`, { operator: true, json: { quotas: { H200: 32, H100: 24 } } });
  const risk = await call("POST", "/v1/projects", { json: { name: "risk-models", environment: "production", gpu_quota: 20,
    services: ["bare_metal", "k8s", "slurm", "gpu_instances", "jobs", "models"], grants: [{ principal_type: "group", principal_id: groups["ML engineering"], role: "developer" }] } });
  const rq = { project_id: risk.id };
  // A confidential dataset registered but not uploaded yet: the assistant's "onboard my risk data" plan starts here.
  await call("POST", "/v1/datasets", { params: rq, json: { name: "risk-features-2026q3", classification: "confidential" } });
  await clock(6);
  const server = await call("POST", "/v1/bare-metal", { params: rq, json: { name: "risk-train", gpu_type: "H200", nodes: 1 } });
  await clock(4);
  const k8s = await call("POST", "/v1/platform/clusters", { params: rq, json: { name: "risk-batch", shape: "k8s-h200-small" } });
  await clock(2);
  const vm = await call("POST", "/v1/platform/instances", { params: rq, json: { name: "analyst-notebook", sku_id: "vm-h100-half" } });
  await clock(0);
  for (const [rid, body] of [[server.id, { sm: 0.78 }], [vm.id, { sm: 0.03 }], [k8s.id, { sm: 0.14, temp_add: 14 }]] as [string, Row][])
    await call("PUT", `/v1/dev/fleet/telemetry/${rid}`, { as: null, json: body, ok: [200, 404] });
  await call("POST", "/v1/internal/dcim/sync", { operator: true });
  const host = (await call("GET", `/v1/bare-metal/${server.id}`, { params: rq })).hosts[0];
  await call("POST", "/v1/internal/bare-metal/health-events", { operator: true, json: { events: [{ serial: host.serial, code: "XID_13", gpu_index: 5 }] } });
  const where_ = (await call("GET", `/v1/internal/bare-metal/hosts/${host.id}`, { operator: true })).location ?? {};
  if (where_.rack_id) await call("PUT", `/v1/dev/fleet/racks/${where_.rack_id}`, { as: null, json: { inlet_c: 28.5 }, ok: [200, 404] });
  // 8. Capacity pipeline (demo.py step 8, docs/FORECAST.md).
  await seedPipeline(call, project.id, risk.id);

  await call("POST", "/v1/internal/usage/collect", { operator: true, json: {} });
  return project;
}

// YYYY-MM, `offset` months from this one (demo.py month()).
export function month(offset: number): string {
  const d = new Date();
  const i = d.getUTCFullYear() * 12 + d.getUTCMonth() + offset;
  return `${String(Math.floor(i / 12)).padStart(4, "0")}-${String((i % 12) + 1).padStart(2, "0")}`;
}

export const LAB_ITEM = () => ({ name: "Evaluation cluster", kind: "batch", gpu_type: "H100", gpu_count: 8, start_month: month(0),
  duration_months: 3, stage: "committed" });

// Harbour Bank's planned GPU work (demo.py seed_pipeline): with the H200 quota of 32 the forecast shows an H200 shortfall
// when the quarterly retraining lands on top of the approved support expansion.
async function seedPipeline(call: ReturnType<typeof caller>, supportId: string, riskId: string) {
  const items: [string, Row][] = [
    [supportId, { name: "support-chat expansion", kind: "inference", gpu_type: "H200", gpu_count: 8, start_month: month(1), stage: "approved",
      note: "Second dedicated replica set for the mobile app launch" }],
    [riskId, { name: "Quarterly model retraining", kind: "training", gpu_type: "H200", gpu_count: 16, start_month: month(2), duration_months: 1,
      every_months: 3, stage: "proposed" }],
    [riskId, { name: "Fraud detection model", kind: "fine_tuning", gpu_type: "H100", gpu_count: 8, start_month: month(3), duration_months: 2, stage: "idea" }],
  ];
  for (const [pid, body] of items) await call("POST", `/v1/projects/${pid}/capacity-demand`, { json: body });
}

export async function seedD2(handle: Handle, opts: { supportAssistant?: string | null; myLab?: boolean } = {}) {
  const call = caller(handle);
  const orgId = (await call("GET", "/v1/organisation")).id;
  await call("PUT", `/v1/internal/organisations/${orgId}/entitlements`, { operator: true, json: { services: ALL_SERVICES } });
  const cluster = (await call("GET", "/v1/clusters")).find((c: Row) => c.name === "shared-serve");
  const lab = await call("POST", "/v1/projects", { json: { name: "platform-lab", cluster_id: cluster.id, gpu_quota: 24, services: ALL_SERVICES } });
  if (opts.supportAssistant) await call("PUT", `/v1/projects/${opts.supportAssistant}/services`, { json: { services: ALL_SERVICES } });
  await call("POST", "/v1/internal/bare-metal/reconcile", { operator: true, json: {} });
  await call("POST", "/v1/internal/platform/reconcile", { operator: true, json: {} });
  // Managed clusters in platform-lab, so the Clusters screen has a Kubernetes and a Slurm cluster to manage.
  const lq = { project_id: lab.id };
  await call("POST", "/v1/platform/clusters", { params: lq, json: { name: "lab-k8s", shape: "k8s-h200-small" } });
  await call("POST", "/v1/platform/clusters", { params: lq, json: { name: "lab-slurm", shape: "slurm-h100-small" } });
  // platform-lab's committed evaluation cluster in the capacity pipeline (docs/TEST-SCENARIO.md D5).
  await call("POST", `/v1/projects/${lab.id}/capacity-demand`, { json: LAB_ITEM() });
  let myLab = null;
  if (opts.myLab !== false)
    myLab = await call("POST", "/v1/projects", { json: { name: "my-lab", cluster_id: cluster.id, gpu_quota: 8, services: ALL_SERVICES } });
  return { lab, myLab };
}

// The artifact's full sample data. Harbour Bank's quota is 72 GPUs so support-assistant (8), risk-models (20), platform-lab (24) and
// my-lab (8) all fit, with 12 left for a project made in the New project form.
export async function seedAll(handle: Handle) {
  seedBase(72);
  const sa = await seedDemo(handle);
  await seedD2(handle, { supportAssistant: sa.id });
  await seedFineTuning(handle, sa.id);
}

// 4. Fine-tuning (docs/FINE-TUNING.md), in support-assistant: a finished DPO LoRA with its curves, checkpoints, benchmark
// gate and judge; a GRPO run part-way through its estimated time; a finished QLoRA SFT of the 70B model; an
// adapter imported from a pinned Hugging Face commit; and an upload refused for its pickle file.
const HOUR = 3600;
export async function seedFineTuning(handle: Handle, projectId: string) {
  const call = caller(handle);
  const clock = (daysAgo: number) => call("PUT", "/v1/dev/clock", { json: { offset_seconds: daysAgo * DAY } });
  const q = { project_id: projectId };
  const cat = Object.fromEntries((await call("GET", "/v1/models", { params: { ...q, source: "catalogue", limit: 100 } })).items
    .map((m: Row) => [m.name, m.latest_version.id]));
  const enc = (rows: Row[]) => new TextEncoder().encode(rows.map((r) => JSON.stringify(r)).join("\n"));
  const put = (url: string, raw: Uint8Array) => { const u = new URL(url); return call("PUT", u.pathname, { as: null, params: Object.fromEntries(u.searchParams), raw }); };
  const dataset = async (name: string, format: string, rows: Row[]) => {
    const d = await call("POST", "/v1/datasets", { params: q, json: { name, format } });
    await put(d.upload.url, enc(rows));
    return call("POST", `/v1/datasets/${d.id}/complete`, { params: q });
  };
  // A run lasts its estimated time in mock time (the mock's default is a few seconds), so the GPU-seconds and the cost
  // match the estimate.
  const runFor = (ft: Row) => { A.training().jobs[find("training_jobs", (j) => j.id === ft.training_job.id)!.external_id].running = ft.spec.estimate.hours * HOUR; };

  await clock(4);
  const TOPICS = ["card fees", "overseas transfers", "a locked card", "a disputed charge", "branch hours", "a home-loan rate", "a forgotten password", "a term deposit"];
  const pref = Array.from({ length: 2400 }, (_, i) => {
    const t = TOPICS[i % TOPICS.length];
    return { prompt: `A customer asks about ${t} (case ${i}).`, chosen: `A short, polite answer about ${t} that points to the app or 1800 000 000.`,
      rejected: `A long answer about ${t} that gives investment advice.` };
  });
  const dpoData = await dataset("support-preferences", "preference", pref);
  const prompts = await dataset("fee-arithmetic", "prompts", Array.from({ length: 1200 }, (_, i) =>
    ({ prompt: `A transfer of $${100 + i} has a 3% fee. What is the fee in dollars?`, reference: Number(((100 + i) * 0.03).toFixed(2)) })));
  const chats = (await call("GET", "/v1/datasets", { params: { ...q, limit: 100 } })).items.find((d: Row) => d.name === "support-chats");

  // A finished DPO LoRA, launched two days ago, with a judge whose win rate is part of the gate.
  await clock(2);
  const dpo = await call("POST", "/v1/workloads/fine-tunes", { params: q, json: { base_model_version_id: cat["qwen2.5-7b-instruct"], dataset_id: dpoData.id,
    output_model_name: "support-tone-dpo", objective: "dpo", method: "lora", hyperparams: { epochs: 2, batch_size: 16, checkpoint_every_steps: 100 },
    validation_split: 0.1, judge_model: "llama-3.3-70b-instruct", min_win_rate: 0.55, gpu_type: "H200", eval_suite: "general" } });
  runFor(dpo);
  // A finished QLoRA SFT of the 70B base on the support chats.
  const qlora = await call("POST", "/v1/workloads/fine-tunes", { params: q, json: { base_model_version_id: cat["llama-3.3-70b-instruct"], dataset_id: chats.id,
    output_model_name: "support-70b-qlora", objective: "sft", method: "qlora", validation_split: 0.1, gpu_type: "H200", eval_suite: "general",
    hyperparams: { checkpoint_every_steps: 10 } } });
  runFor(qlora);
  await clock(0.01);
  for (const ft of [dpo, qlora]) await call("GET", `/v1/workloads/fine-tunes/${ft.id}`, { params: q });

  // A GRPO run with graders, launched 45% of its estimated time ago, so it is still training.
  const grpoBody = { base_model_version_id: cat["qwen2.5-7b-instruct"], dataset_id: prompts.id, output_model_name: "fee-maths-grpo", objective: "rft",
    method: "lora", gpu_type: "H200", validation_split: 0.05, hyperparams: { epochs: 2, num_generations: 16, max_completion_length: 1024, checkpoint_every_steps: 250 },
    reward: { graders: [{ type: "numeric", name: "fee correct", weight: 2, tolerance: 0.01 }, { type: "regex", name: "shows dollars", weight: 1, pattern: "\\$[0-9]+(\\.[0-9]{2})?" }] } };
  const hours = (await call("POST", "/v1/workloads/fine-tunes/estimate", { params: q, json: grpoBody })).estimate.hours;
  await clock((0.45 * hours) / 24);
  const grpo = await call("POST", "/v1/workloads/fine-tunes", { params: q, json: grpoBody });
  runFor(grpo);
  await clock(0);
  for (const ft of [dpo, qlora, grpo]) await call("GET", `/v1/workloads/fine-tunes/${ft.id}`, { params: q });

  // An adapter imported from a pinned Hugging Face commit, and an upload refused for its pickle file.
  const rev = "3f1c2a9e8b7d6c5f4e3d2c1b0a9f8e7d6c5b4a39";
  const adapter = buildSafetensors({ "base_model.model.model.layers.0.self_attn.q_proj.lora_A.weight": ["BF16", [16, 64]],
    "base_model.model.model.layers.0.self_attn.q_proj.lora_B.weight": ["BF16", [64, 16]] });
  A.hubPut("harbour-bank/complaints-tone-lora", rev, { "adapter_model.safetensors": adapter,
    "adapter_config.json": new TextEncoder().encode(JSON.stringify({ peft_type: "LORA", r: 16, lora_alpha: 32, base_model_name_or_path: "Qwen/Qwen2.5-7B-Instruct",
      target_modules: ["q_proj", "v_proj"] })) });
  await call("POST", "/v1/workloads/weights-imports", { params: q, json: { name: "complaints-tone-lora", source: "hf", uri: "hf://harbour-bank/complaints-tone-lora",
    revision: rev, kind: "lora", licence_id: "apache-2.0", files: [] } });
  const files: Record<string, Uint8Array> = { "pytorch_model.bin": new Uint8Array([0x80, 0x04, 0x95, 0x20, 0, 0, 0, 0]),
    "config.json": new TextEncoder().encode(JSON.stringify({ architectures: ["Qwen2ForCausalLM"], hidden_size: 896, num_hidden_layers: 24, vocab_size: 151936 })) };
  const up = await call("POST", "/v1/workloads/weights-imports/uploads", { params: q, json: { name: "vendor-qwen-merge", files: Object.keys(files) } });
  for (const u of up.uploads) await put(u.url, files[u.path]);
  await call("POST", "/v1/workloads/weights-imports", { params: q, json: { name: "vendor-qwen-merge", source: "s3", uri: up.uri, kind: "full", licence_id: "apache-2.0",
    files: Object.entries(files).map(([path, d]) => ({ path, sha256: sha256(d) })) } });
  return { dpo: dpo.id, grpo: grpo.id, qlora: qlora.id };
}
