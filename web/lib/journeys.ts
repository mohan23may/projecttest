"use client";
// Guided journeys (docs/REDESIGN.md section 2). The API computes them at GET /v1/projects/{id}/journeys; until that
// route answers, the console derives the same steps from the existing list routes. Nothing new is stored.
import { useEffect, useState } from "react";
import { ApiError, ApiKey, Dataset, Endpoint, Evaluation, Job, Model, Page, Usage, api, qs } from "./api";
import { BmAllocation, Instance, PlatformCluster, RoutingRule } from "./platform";
import type { StepState } from "@/components/ui";

export type JourneyStep = { key: string; title: string; state: StepState; reason: string; href: string; action_label: string };
export type Journey = { key: string; title: string; description: string; steps: JourneyStep[] };
export type Journeys = { journeys: Journey[]; source: "api" | "console" };

export const JOURNEY_KEYS = ["trained-model", "ready-made", "fine-tune", "gpus", "scale"] as const;
export const JOURNEY_META: Record<string, { title: string; description: string; icon: "registry" | "catalogue" | "tune" | "gpu" | "trend"; outcome: string }> = {
  "trained-model": { title: "I have a trained model", description: "Bring your weights, pick how to serve them, protect and test the endpoint, then go live.", icon: "registry", outcome: "A protected endpoint serving your model" },
  "ready-made": { title: "Use a ready-made model", description: "Pick an NVIDIA NIM or open model, serve it serverless or dedicated, and call it from code.", icon: "catalogue", outcome: "An API you can call in minutes" },
  "fine-tune": { title: "Fine-tune on my data", description: "Upload examples, train a LoRA adapter, evaluate it against the base model and approve it.", icon: "tune", outcome: "An approved model version" },
  gpus: { title: "I need GPUs", description: "Bare-metal servers, a Kubernetes or Slurm cluster, or a single GPU instance, in the region you need.", icon: "gpu", outcome: "Compute you can SSH or kubectl into" },
  scale: { title: "Scale my inference", description: "Move a deployment up a tier, add autoscaling and routing, and check what it costs.", icon: "trend", outcome: "Inference that keeps up with demand" },
};

type Can = (service: string | string[], action?: string) => boolean;
const INFERENCE = ["inference", "serverless"];

async function maybe<T>(ok: boolean, load: () => Promise<T>): Promise<T | null> {
  if (!ok) return null;
  try { return await load(); } catch { return null; }
}

// Turns a list of steps with done flags into states: the first open step is current, later ones are to do, and a
// step whose service the project cannot use is blocked.
type Raw = { key: string; title: string; done: boolean; blocked?: string | false; reasonDone: string; reasonTodo: string; href: string; action_label: string };
function resolve(raw: Raw[]): JourneyStep[] {
  let current = false;
  return raw.map((r) => {
    let state: StepState;
    if (r.done) state = "done";
    else if (r.blocked) state = "blocked";
    else if (!current) { state = "current"; current = true; }
    else state = "todo";
    const reason = state === "done" ? r.reasonDone : state === "blocked" ? (r.blocked as string) : r.reasonTodo;
    return { key: r.key, title: r.title, state, reason, href: r.href, action_label: r.action_label };
  });
}

export async function deriveJourneys(projectId: string, can: Can): Promise<Journey[]> {
  const q = qs({ project_id: projectId, limit: 100 });
  const models = can("models"), inference = can(INFERENCE);
  const [ms, ds, js, evs, eps, keys, rts, usage, clusters, bms, insts] = await Promise.all([
    maybe(models, () => api<Page<Model>>(`/v1/models${q}`)),
    maybe(models, () => api<Page<Dataset>>(`/v1/datasets${q}`)),
    maybe(models, () => api<Page<Job>>(`/v1/training-jobs${q}`)),
    maybe(models, () => api<Page<Evaluation>>(`/v1/evaluations${q}`)),
    maybe(inference, () => api<Page<Endpoint>>(`/v1/endpoints${q}`)),
    maybe(inference, () => api<Page<ApiKey>>(`/v1/api-keys${q}`)),
    maybe(inference, () => api<{ items: RoutingRule[] }>(`/v1/inference/routes${qs({ project_id: projectId })}`)),
    maybe(true, () => api<Usage>(`/v1/usage${qs({ project_id: projectId })}`)),
    maybe(can(["k8s", "slurm"]), () => api<{ items: PlatformCluster[] }>(`/v1/platform/clusters${qs({ project_id: projectId })}`)),
    maybe(can("bare_metal"), () => api<Page<BmAllocation>>(`/v1/bare-metal${qs({ project_id: projectId })}`)),
    maybe(can("gpu_instances"), () => api<{ items: Instance[] }>(`/v1/platform/instances${qs({ project_id: projectId })}`)),
  ]);
  const own = (ms?.items ?? []).filter((m) => m.source !== "catalogue");
  const ownNames = new Set(own.map((m) => m.name));
  const ownVersion = own.find((m) => m.latest_version);
  const approved = own.some((m) => ["approved", "canary", "live"].includes(m.latest_version?.stage ?? ""));
  const endpoints = eps?.items ?? [];
  const served = endpoints.filter((e) => e.routes.length > 0);
  const ownServed = served.find((e) => e.routes.some((r) => ownNames.has(r.model_name)));
  const dedicated = endpoints.find((e) => e.type !== "serverless");
  const liveKeys = (keys?.items ?? []).filter((k) => !k.revoked_at);
  const tokens = usage?.totals.tokens ?? 0;
  const readyData = (ds?.items ?? []).filter((d) => d.status === "ready");
  const jobs = js?.items ?? [];
  const doneJob = jobs.find((j) => j.status === "succeeded");
  const runningJob = jobs.find((j) => ["queued", "running"].includes(j.status));
  const passed = (evs?.items ?? []).find((e) => e.gate_passed);
  const compute = [...(clusters?.items ?? []).filter((c) => c.status !== "deleted"), ...(bms?.items ?? []).filter((b) => b.status !== "released"),
    ...(insts?.items ?? []).filter((i) => !i.released_at)];
  const readyCompute = compute.find((c) => ["ready", "running", "allocated", "accepted", "active"].includes(c.status));
  const noModels = !models && "The Models service is not enabled in this project.";
  const noInference = !inference && "Inference is not enabled in this project.";
  const noCompute = !can(["k8s", "slurm", "bare_metal", "gpu_instances"]) && "No compute service is enabled in this project.";

  return [
    { key: "trained-model", ...meta("trained-model"), steps: resolve([
      { key: "bring", title: "Bring the model", done: !!ownVersion, blocked: noModels, href: "/registry?tab=models", action_label: "Open the registry",
        reasonDone: `${ownVersion?.name} v${ownVersion?.latest_version?.version} is in the registry.`, reasonTodo: "Register weights from a registry URI or a Hugging Face repo; the licence is checked." },
      { key: "serve", title: "Choose how to serve it", done: !!ownServed, blocked: noInference, href: "/deployments?tab=new&source=model_version", action_label: "Start a deployment",
        reasonDone: `Served on ${ownServed?.name}.`, reasonTodo: "Pick a tier: serverless, dedicated, shared fleet (llm-d) or your own bare metal." },
      { key: "size", title: "Size it", done: !!ownServed && ownServed.type !== "serverless", blocked: noInference, href: "/deployments?tab=new&step=3", action_label: "Get a GPU plan",
        reasonDone: `${ownServed?.gpu_type ?? "GPU"} with ${ownServed?.min_replicas}–${ownServed?.max_replicas} replicas.`, reasonTodo: "Enter the expected load; the plan recommends GPUs, tensor parallelism and replicas." },
      { key: "protect", title: "Protect it", done: liveKeys.length > 0, blocked: noInference, href: "/gateway?tab=guardrails", action_label: "Set up the gateway",
        reasonDone: `${liveKeys.length} active API key${liveKeys.length === 1 ? "" : "s"}.`, reasonTodo: "Add a gateway route, guardrails and an API key." },
      { key: "test", title: "Test it", done: tokens > 0 && !!ownServed, blocked: noInference, href: "/playground", action_label: "Open the playground",
        reasonDone: "Requests have reached the endpoint.", reasonTodo: "Chat with the endpoint in the playground; nothing you type is stored." },
      { key: "live", title: "Go live", done: tokens > 0 && !!ownServed && ownServed.routes.some((r) => ownNames.has(r.model_name) && r.traffic_percent === 100), blocked: noInference,
        href: "/deployments?tab=endpoints", action_label: "Shift traffic", reasonDone: "Your model takes all traffic.", reasonTodo: "Promote the canary to 100% and watch usage." },
    ]) },
    { key: "ready-made", ...meta("ready-made"), steps: resolve([
      { key: "pick", title: "Pick from the catalogue", done: served.length > 0, blocked: noInference, href: "/model-catalogue", action_label: "Browse models",
        reasonDone: `${served[0]?.routes[0]?.model_name ?? "A model"} is serving.`, reasonTodo: "Choose an NVIDIA NIM or an open model, filtered by task." },
      { key: "tier", title: "Serverless or dedicated", done: served.length > 0, blocked: noInference, href: "/deployments?tab=new", action_label: "Choose a tier",
        reasonDone: `${served.length} endpoint${served.length === 1 ? "" : "s"} serving.`, reasonTodo: "Serverless bills per token; dedicated reserves GPUs for you." },
      { key: "key", title: "Gateway and key", done: liveKeys.length > 0, blocked: noInference, href: "/gateway?tab=keys", action_label: "Create a key",
        reasonDone: `${liveKeys.length} active key${liveKeys.length === 1 ? "" : "s"}${(rts?.items.length ?? 0) ? `, ${rts?.items.length} route${rts?.items.length === 1 ? "" : "s"}` : ""}.`, reasonTodo: "Create an API key; limits and routes are optional." },
      { key: "try", title: "Try it", done: tokens > 0, blocked: noInference, href: "/playground", action_label: "Open the playground",
        reasonDone: "Tokens have been served this month.", reasonTodo: "Send a first message in the playground." },
      { key: "code", title: "Call it from code", done: tokens > 0 && liveKeys.length > 0, blocked: noInference, href: "/deployments?tab=serverless", action_label: "Get the snippet",
        reasonDone: "Calls are arriving with your key.", reasonTodo: "Copy the curl, Python or Anthropic-style snippet." },
    ]) },
    { key: "fine-tune", ...meta("fine-tune"), steps: resolve([
      { key: "data", title: "Upload data", done: readyData.length > 0, blocked: noModels, href: "/data?tab=datasets", action_label: "Upload a dataset",
        reasonDone: `${readyData[0]?.name} validated${readyData[0]?.rows ? `, ${readyData[0].rows} rows` : ""}.`, reasonTodo: "Upload JSONL chat examples or documents; validation keeps counts, never content." },
      { key: "base", title: "Pick a base model", done: jobs.length > 0, blocked: noModels, href: "/fine-tune?tab=jobs", action_label: "Choose a base model",
        reasonDone: `Base model ${jobs[0]?.base_model}.`, reasonTodo: "Start from a catalogue model with an approved licence." },
      { key: "train", title: "Train", done: !!doneJob, blocked: noModels, href: "/fine-tune?tab=jobs", action_label: runningJob ? "Follow the job" : "Start a job",
        reasonDone: `LoRA job succeeded on ${doneJob?.gpu_count} × ${doneJob?.gpu_type}.`, reasonTodo: runningJob ? `A job is ${runningJob.status}.` : "Run a LoRA job; it registers a candidate version." },
      { key: "evaluate", title: "Evaluate against the base", done: !!passed, blocked: noModels, href: "/evaluate?tab=evaluations", action_label: "See evaluations",
        reasonDone: `Gate passed on ${passed?.suite}.`, reasonTodo: "Compare the candidate with its base model; the gate must pass." },
      { key: "approve", title: "Approve", done: approved, blocked: noModels, href: "/registry?tab=models", action_label: "Approve the version",
        reasonDone: "A version is approved for deployment.", reasonTodo: "Approve the candidate in the model registry." },
      { key: "handover", title: "Deploy it", done: !!ownServed, blocked: noInference, href: "/journey/trained-model", action_label: "Continue: I have a trained model",
        reasonDone: `Serving on ${ownServed?.name}.`, reasonTodo: "Hands over to the trained-model journey, step 2." },
    ]) },
    { key: "gpus", ...meta("gpus"), steps: resolve([
      { key: "purpose", title: "What for", done: compute.length > 0, blocked: noCompute, href: "/journey/gpus?step=purpose", action_label: "Choose",
        reasonDone: "Compute is running in this project.", reasonTodo: "Training, inference or both decides the shape we suggest." },
      { key: "shape", title: "Shape", done: compute.length > 0, blocked: noCompute, href: "/clusters", action_label: "Choose a shape",
        reasonDone: `${compute.length} resource${compute.length === 1 ? "" : "s"}: ${compute.map((c) => c.name).slice(0, 2).join(", ")}.`, reasonTodo: "Bare-metal servers, a Kubernetes cluster, Slurm or a single GPU instance." },
      { key: "region", title: "Region and sovereignty", done: compute.length > 0, blocked: noCompute, href: "/capacity?tab=regions", action_label: "Pick a region",
        reasonDone: "Region chosen at creation.", reasonTodo: "Keep data in-country with a sovereign region." },
      { key: "reserve", title: "Reserve or on demand", done: compute.length > 0, blocked: noCompute, href: "/capacity?tab=quotas", action_label: "Compare",
        reasonDone: "Running on the project's quota.", reasonTodo: "Reserve capacity for a term, or pay on demand." },
      { key: "access", title: "Access", done: !!readyCompute, blocked: noCompute, href: compute.some((c) => "nodes" in c && "term" in c) ? "/bare-metal" : "/clusters", action_label: "Get access",
        reasonDone: `${readyCompute?.name} is ${readyCompute?.status}.`, reasonTodo: "Download the kubeconfig or add an SSH key." },
    ]) },
    { key: "scale", ...meta("scale"), steps: resolve([
      { key: "current", title: "Current deployment", done: served.length > 0, blocked: noInference || (!served.length && "Deploy a model first; this journey starts from a running endpoint."), href: "/deployments?tab=endpoints", action_label: "See endpoints",
        reasonDone: `${served.length} endpoint${served.length === 1 ? "" : "s"} serving${dedicated ? `, ${dedicated.name} on ${dedicated.gpu_type}` : ""}.`, reasonTodo: "" },
      { key: "tier", title: "Move up a tier", done: !!dedicated && dedicated.max_replicas > 1, blocked: noInference, href: "/deployments?tab=new&tier=shared", action_label: "Plan the move",
        reasonDone: `${dedicated?.name} scales to ${dedicated?.max_replicas} replicas.`, reasonTodo: "Dedicated to a shared llm-d fleet, or self-managed on bare metal." },
      { key: "routing", title: "Autoscaling and routing", done: (rts?.items.length ?? 0) > 0, blocked: noInference, href: "/gateway?tab=routes", action_label: "Add a route",
        reasonDone: `${rts?.items.length} gateway route${rts?.items.length === 1 ? "" : "s"}.`, reasonTodo: "Route by model alias with weights and a fallback." },
      { key: "cost", title: "Cost check", done: false, blocked: false, href: "/usage", action_label: "Open usage",
        reasonDone: "", reasonTodo: "Compare spend with the plan's estimate." },
    ]) },
  ];
}

function meta(key: string) {
  return { title: JOURNEY_META[key].title, description: JOURNEY_META[key].description };
}

// One shared load per project for a few seconds, so the home page and the guide panel make one set of requests.
const cache = new Map<string, { at: number; promise: Promise<Journeys> }>();
const listeners = new Set<(projectId: string, j: Journeys) => void>();
export function loadJourneys(projectId: string, can: Can, fresh = false): Promise<Journeys> {
  const hit = cache.get(projectId);
  if (!fresh && hit && Date.now() - hit.at < 15_000) return hit.promise;
  const promise = api<{ journeys: Journey[] }>(`/v1/projects/${projectId}/journeys`)
    .then((r) => ({ journeys: r.journeys, source: "api" as const }))
    .catch(async (e) => {
      if (e instanceof ApiError && e.status !== 404 && e.status !== 405 && e.status !== 501) throw e;
      return { journeys: await deriveJourneys(projectId, can), source: "console" as const };
    });
  cache.set(projectId, { at: Date.now(), promise });
  promise.then((j) => listeners.forEach((l) => l(projectId, j))).catch(() => cache.delete(projectId));
  return promise;
}

export function useJourneys(projectId: string, can: Can) {
  const [data, setData] = useState<Journeys | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    let live = true;
    loadJourneys(projectId, can).then((d) => live && setData(d)).catch((e) => live && setError(e));
    const listen = (pid: string, j: Journeys) => { if (live && pid === projectId) setData(j); };
    listeners.add(listen);
    return () => { live = false; listeners.delete(listen); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId]);
  return { data, error, loading: !data && !error };
}

// The first current step across journeys, preferring the journey on screen (`prefer`), then one already in progress.
// When the journey on screen is complete or blocked, its own state is returned with no step, so the guide does not
// point at another journey's step while this one is shown.
export function nextBestStep(journeys: Journey[], prefer?: string | null): { journey: Journey; step: JourneyStep | null } | null {
  const shown = prefer ? journeys.find((j) => j.key === prefer) : undefined;
  if (shown) return { journey: shown, step: shown.steps.find((s) => s.state === "current") ?? null };
  const started = journeys.filter((j) => j.steps.some((s) => s.state === "done") && j.steps.some((s) => s.state === "current"));
  for (const j of [...started, ...journeys]) {
    const step = j.steps.find((s) => s.state === "current");
    if (step) return { journey: j, step };
  }
  return null;
}

export const progress = (j: Journey) => j.steps.filter((s) => s.state === "done").length;
