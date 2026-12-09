// products/guide: journey states derived from what the project already has (nothing stored).
/* eslint-disable @typescript-eslint/no-explicit-any */
import { Router, Row } from "./core";
import * as P from "./perm";
import { byId, where } from "./state";

const count = (P0: Row, table: string, pred: (r: Row) => boolean = () => true) =>
  where(table, (r) => r.organisation_id === P0.organisation_id && r.project_id === P0.id && pred(r)).length;

export function facts(p: Row) {
  const own = (m: Row) => m.source !== "catalogue";
  const ownIds = new Set(where("models", (m) => m.organisation_id === p.organisation_id && m.project_id === p.id && own(m)).map((m) => m.id));
  const ownVersion = (v: Row) => ownIds.has(v.model_id);
  const ownVersionIds = new Set(where("model_versions", ownVersion).map((v) => v.id));
  // The project's own clusters (routes.py _own_clusters): managed clusters created in it, and clusters attached to it
  // and to no other project. A shared cluster it only has a namespace on is the organisation's.
  const pcs = where("project_clusters", (pc) => pc.project_id === p.id)
    .map((pc) => byId("clusters", pc.cluster_id)).filter((c): c is Row => !!c && c.organisation_id === p.organisation_id && c.status !== "deleted")
    .filter((c) => {
      const managed = where("platform_clusters", (d) => d.cluster_id === c.id && d.organisation_id === p.organisation_id)[0]?.project_id ?? null;
      const others = where("project_clusters", (pc) => pc.cluster_id === c.id && pc.project_id !== p.id).length;
      return managed === p.id || (managed === null && others === 0);
    });
  const tiers: Record<string, number> = {};
  for (const d of where("deployments", (d) => d.organisation_id === p.organisation_id && d.project_id === p.id && d.status !== "deleted"))
    tiers[d.tier] = (tiers[d.tier] ?? 0) + 1;
  const tiersSorted = Object.fromEntries(Object.entries(tiers).sort(([a], [b]) => (a < b ? -1 : 1)));   // GROUP BY order
  return {
    datasets_ready: count(p, "datasets", (d) => d.status === "ready"),
    jobs: count(p, "training_jobs"),
    jobs_running: count(p, "training_jobs", (j) => ["queued", "running"].includes(j.status)),
    jobs_done: count(p, "training_jobs", (j) => j.status === "succeeded"),
    own_models: count(p, "models", own),
    own_versions: count(p, "model_versions", ownVersion),
    approved: count(p, "model_versions", (v) => ownVersion(v) && ["approved", "canary", "live"].includes(v.stage)),
    live: count(p, "model_versions", (v) => ownVersion(v) && v.stage === "live"),
    evaluations: count(p, "evaluations", (e) => e.status === "succeeded"),
    endpoints: count(p, "endpoints", (e) => e.status !== "deleted"),
    own_routes: count(p, "endpoint_routes", (r) => ownVersionIds.has(r.model_version_id)),
    routes: count(p, "endpoint_routes"),
    keys: count(p, "api_keys", (k) => k.revoked_at == null),
    bare_metal: count(p, "bare_metal_allocations", (a) => a.status === "allocated"),
    clusters: pcs.filter((c) => c.status === "ready").length,
    clusters_any: pcs.length,
    usage_events: count(p, "usage_events"),
    services: P.projectServiceKeys(p.id),
    tiers: tiersSorted,
    guardrails: count(p, "gateway_guardrails") > 0,
    routing_rules: count(p, "inference_routing_rules"),
    instances: count(p, "platform_instances", (i) => i.status === "running"),
  };
}
type Facts = ReturnType<typeof facts>;
type RawStep = [string, string, boolean, string, string, string, string, string | null];

function steps(raw: RawStep[]): Row[] {
  const out: Row[] = [];
  let currentSeen = false;
  for (const [key, title, done, whyDone, whyTodo, href, action, blocked] of raw) {
    let state: string, reason: string;
    if (done) { state = "done"; reason = whyDone; }
    else if (blocked) { state = "blocked"; reason = blocked; }
    else if (!currentSeen) { state = "current"; reason = whyTodo; currentSeen = true; }
    else { state = "todo"; reason = whyTodo; }
    out.push({ key, title, state, reason, href, action_label: action });
  }
  return out;
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

function journeys(f: Facts): Row[] {
  const serving = f.services.has("inference") || f.services.has("serverless");
  const noServing = serving ? null : "Inference is not enabled in this project. A project admin can enable it.";
  const noModels = f.services.has("models") ? null : "Models and fine-tuning are not enabled in this project.";
  const anyTier = Object.values(f.tiers).reduce((a, b) => a + b, 0);
  const ownDeployed = f.own_routes > 0 || ["dedicated", "shared", "bare_metal"].some((t) => f.tiers[t]);
  const prot = f.guardrails || f.routing_rules > 0;
  const tierList = Object.entries(f.tiers).map(([t, n]) => `${n} ${t.replace(/_/g, " ")}`).join(", ");
  const compute = f.clusters_any > 0 || f.bare_metal > 0 || f.instances > 0;
  const trained: RawStep[] = [
    ["bring", "Bring your model", f.own_versions > 0,
      `${plural(f.own_models, "model")} in the registry with ${plural(f.own_versions, "version")}.`,
      "Register weights from object storage, a Hugging Face repo or a finished fine-tuning job.",
      "/registry?tab=onboarding", "Register a model", noModels],
    ["tier", "Choose how to serve it", ownDeployed,
      "Deployed: " + (tierList || `${plural(f.own_routes, "route")} to your versions`) + ".",
      "Pick serverless, a dedicated vLLM or NIM endpoint, a shared llm-d fleet or your own bare metal. The planner sizes the GPUs and prices it.",
      "/deployments?tab=new", "Plan a deployment", noServing],
    ["protect", "Protect it at the gateway", prot,
      "Guardrails or routing rules are set for this project.",
      "Turn on input and output guardrails (jailbreak, content safety, PII masking) and add a route with a fallback.",
      "/gateway?tab=guardrails", "Set guardrails", noServing],
    ["key", "Create an API key", f.keys > 0, `${plural(f.keys, "active key")}.`,
      "Create a key with per-key token limits for the application that will call the model.",
      "/gateway?tab=keys", "Create a key", noServing],
    ["test", "Test it", f.usage_events > 0 && f.routes > 0, "Requests have reached the gateway.",
      "Send a few prompts in the playground, or compare it with the base model side by side.",
      "/playground", "Open the playground", noServing],
    ["live", "Go live", f.live > 0, "A version of your model is live.",
      "Promote the canary to 100% of traffic once the evaluation and test look right.",
      "/deployments?tab=endpoints", "Promote", noServing],
  ];
  const readyMade: RawStep[] = [
    ["pick", "Pick a model", anyTier > 0 || f.routes > 0,
      "A catalogue model is deployed or reachable.",
      "Browse NVIDIA NIM microservices and open models by task: chat, embedding, reranking, vision, safety.",
      "/model-catalogue", "Browse the catalogue", noServing],
    ["tier", "Serverless or dedicated", anyTier > 0 || f.endpoints > 0,
      `${plural(f.endpoints, "endpoint")} in this project.`,
      "Serverless bills per token on a shared pool; dedicated reserves GPUs for you and bills per GPU-hour.",
      "/deployments?tab=new", "Choose a tier", noServing],
    ["protect", "Gateway and key", f.keys > 0, `${plural(f.keys, "active key")}.`,
      "Create an API key and decide its rate and token limits; guardrails are optional.",
      "/gateway?tab=keys", "Create a key", noServing],
    ["try", "Try it", f.usage_events > 0, "Requests have reached the gateway.",
      "Chat with the model in the playground.", "/playground", "Open the playground", noServing],
    ["code", "Call it from your code", f.usage_events > 0, "Your application is calling the gateway.",
      "Copy the OpenAI- or Anthropic-format snippet with your key and the model name.",
      "/deployments?tab=serverless", "Get the code", noServing],
  ];
  const finetune: RawStep[] = [
    ["data", "Upload your data", f.datasets_ready > 0, `${plural(f.datasets_ready, "dataset")} validated.`,
      "Upload chat examples as JSONL. The console checks the format and counts rows; the content is not stored here.",
      "/data", "Upload a dataset", noModels],
    ["base", "Pick a base model and train", f.jobs > 0,
      plural(f.jobs, "job") + (f.jobs_running ? `, ${f.jobs_running} running` : "") + ".",
      "Choose a base model and GPUs; LoRA is the default and costs least.", "/fine-tune", "Start a job",
      noModels ? noModels : (f.datasets_ready ? null : "Upload a dataset first.")],
    ["evaluate", "Evaluate against the base", f.evaluations > 0, `${plural(f.evaluations, "evaluation")} finished.`,
      "Compare the new version with the base model on your test set before anyone uses it.",
      "/evaluate", "Run an evaluation", noModels ? noModels : (f.jobs_done ? null : "Wait for a training job to finish.")],
    ["approve", "Approve the version", f.approved > 0, `${plural(f.approved, "version")} approved.`,
      "Approve the version that passed so it can be deployed.", "/registry", "Review versions", noModels],
    ["deploy", "Deploy it", ownDeployed, "Your fine-tuned model is serving.",
      "Continue with \"I have a trained model\" from step 2.", "/journey/trained-model", "Continue", noServing],
  ];
  const shape = [f.clusters_any && plural(f.clusters_any, "cluster"), f.bare_metal && plural(f.bare_metal, "bare-metal allocation"),
    f.instances && plural(f.instances, "GPU instance")].filter(Boolean).join(", ") + ".";
  const gpus: RawStep[] = [
    ["purpose", "Say what it is for", compute,
      "The project has compute.", "Training, inference or both decides the shape: whole servers, a cluster or one GPU.",
      "/journey/gpus", "Choose", null],
    ["shape", "Choose the shape", compute, shape,
      "Bare-metal servers, a managed Kubernetes or Slurm cluster, or a single GPU instance.",
      "/clusters", "Create compute", null],
    ["region", "Region and sovereignty", f.clusters_any > 0 || f.bare_metal > 0, "Placed in a region.",
      "Pick the region that meets your data-residency rules.", "/capacity?tab=regions", "Check regions", null],
    ["term", "Reserve or on demand", f.bare_metal > 0 || f.clusters_any > 0, "Capacity is held for the project.",
      "Reserved terms cost less per hour; on demand can be released at any time.", "/capacity", "See quotas", null],
    ["access", "Get access", f.clusters > 0 || f.bare_metal > 0 || f.instances > 0, "Compute is ready to use.",
      "Download the kubeconfig, add an SSH key or open a workspace.", "/clusters", "Connect", null],
  ];
  const scale: RawStep[] = [
    ["current", "Start from a deployment", f.endpoints > 0, `${plural(f.endpoints, "endpoint")} to scale.`,
      "Deploy a model first.", "/deployments?tab=new", "Deploy", noServing],
    ["tier", "Move up a tier", Boolean(f.tiers.shared || f.tiers.bare_metal),
      "Running on a shared llm-d fleet or your own bare metal.",
      "Move several models onto one llm-d pool with KV-cache-aware routing, or run them yourself on bare metal.",
      "/deployments?tab=new&tier=shared", "Plan the move", noServing ? noServing : (f.endpoints ? null : "Deploy a model first.")],
    ["autoscale", "Autoscaling and routing", f.routing_rules > 0, `${plural(f.routing_rules, "routing rule")}.`,
      "Route by task or price with a fallback chain, and set replica limits.", "/gateway?tab=routes", "Add a route", noServing],
    ["cost", "Check the cost", f.usage_events > 0, "Usage is being reported.",
      "See GPU-hours and tokens by day and compare tiers.", "/usage", "Open usage", null],
  ];
  const J: [string, string, string, RawStep[]][] = [
    ["trained-model", "I have a trained model", "Serve a model you trained, safely, at the right size and price.", trained],
    ["ready-made", "Use a ready-made model", "Start with an NVIDIA NIM or open model, serverless or dedicated.", readyMade],
    ["fine-tune", "Fine-tune on my data", "Teach a base model your tone and answers, then evaluate it.", finetune],
    ["gpus", "I need GPUs", "Bare-metal servers, a managed cluster or a single GPU.", gpus],
    ["scale", "Scale my inference", "From one endpoint to a multi-tenant llm-d fleet or your own bare metal.", scale],
  ];
  return J.map(([key, title, description, raw]) => {
    const s = steps(raw);
    return { key, title, description, steps: s, done: s.filter((x) => x.state === "done").length, total: s.length };
  });
}

export function register(R: Router) {
  R.get("/v1/projects/{project_id}/journeys", (r) => {
    const user = P.currentUser(r);
    const project = P.require(user, r.params.project_id, "read");
    const j = journeys(facts(project));
    const first = (pred: (x: Row) => boolean) => {
      for (const x of j) if (pred(x)) for (const s of x.steps) if (s.state === "current") return { journey: x.key, ...s };
      return null;
    };
    return { journeys: j, next: first((x) => 0 < x.done && x.done < x.total) ?? first(() => true) };
  });
}
