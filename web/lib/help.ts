// Short contextual help for each console page, shown in the guide panel. Deterministic text, no model calls.
// Keys are the nav entry hrefs ("" is Home); links are console paths relative to the project.
export type Help = { text: string[]; links: { label: string; href: string }[] };

export const HELP: Record<string, Help> = {
  "": { text: ["Start from a journey: each one is a short list of steps worked out from what already exists in this project.",
    "A step done anywhere in the console is ticked here, so you can leave and come back."],
    links: [{ label: "Use a ready-made model", href: "/journey/ready-made" }, { label: "Fine-tune on my data", href: "/journey/fine-tune" }] },
  "/journey": { text: ["Each step says why it is done or what is missing. The button opens the screen that completes it.",
    "Steps marked with a lock need a service that is not enabled in this project; a project admin can enable it in Settings."],
    links: [{ label: "Settings", href: "/settings" }] },
  "/data": { text: ["Datasets are JSONL chat examples or documents. Validation keeps counts and line numbers, never content.",
    "Retrieval collections chunk and embed your documents for retrieval-augmented generation."],
    links: [{ label: "Fine-tune on my data", href: "/journey/fine-tune" }] },
  "/fine-tune": { text: ["Pick an objective, a method and a base model. The estimate is priced from the rate card before launch.",
    "Objectives: SFT, DPO, RFT with graders, distillation, continued pre-training and vision SFT. Methods: LoRA, QLoRA or full.",
    "A fine-tune records its curves and checkpoints, is gated by a benchmark and optionally an LLM judge, and can deploy any checkpoint. Imported weights must be safetensors with pinned hashes and a licence.",
    "Each run reports its measures: tokens per second in all and per GPU, step time, model FLOPs utilisation (MFU), goodput with the time lost to queueing, checkpoints and restarts, DCGM utilisation and memory, time to finish and cost per 1M training tokens, plus findings with the value that triggered each. Compare runs puts a project's runs side by side.",
    "Training templates run distributed jobs through the project's queue; experiments track runs in MLflow."],
    links: [{ label: "Evaluate", href: "/evaluate" }, { label: "Workloads and queues", href: "/workloads" }] },
  "/evaluate": { text: ["The candidate is scored against its base model on the same suite. The gate passes when no task regresses beyond the allowed margin.",
    "Fine-tune and promote runs train, evaluate and promote as one pipeline."],
    links: [{ label: "Model registry", href: "/registry" }] },
  "/registry": { text: ["Your models and their versions, with the dataset and job each came from. A version is approved before it can be deployed.",
    "LoRA adapters let many fine-tunes share one base deployment."],
    links: [{ label: "Deploy a version", href: "/deployments?tab=new&source=model_version" }] },
  "/model-catalogue": { text: ["The model library brings serverless models, NVIDIA NIM microservices, open models on vLLM and your own versions together. Filter by source or task, or search.",
    "Try opens the playground with the model chosen; Deploy opens the wizard. Prices are the published serverless prices per 1M tokens."],
    links: [{ label: "Playground", href: "/playground" }, { label: "New deployment", href: "/deployments?tab=new" }, { label: "Use a ready-made model", href: "/journey/ready-made" }] },
  "/deployments": { text: ["Four tiers: serverless (per token), dedicated GPUs (per GPU-hour), a shared llm-d fleet for several models, or self-managed on your bare metal.",
    "Open a deployment for its metrics, autoscaling (minimum 0 scales to zero), the rendered manifests and the plan notes."],
    links: [{ label: "Model library", href: "/model-catalogue" }, { label: "AI gateway", href: "/gateway" }] },
  "/gateway": { text: ["Every request passes the gateway. Overview shows requests, tokens, latency and refusals by model, key and tier, from the gateway's own records.",
    "Latency and goodput: time to first token, inter-token latency and time per output token at p50 and p95, output speed per request, and goodput, the share of requests that met the objective set for the project, a tier or a key. Cost per 1M tokens per model comes from the rate card.",
    "Keys and policies limit models, rates and spend per key; service tiers decide who is shed first under load; routes fall back along a chain; caching shows cached-token savings.",
    "Guardrails follow NeMo Guardrails: input rails before the model, output rails after. The test box does not store your text."],
    links: [{ label: "Connect", href: "/gateway?tab=connect" }, { label: "Keys and policies", href: "/gateway?tab=keys" }, { label: "Playground", href: "/playground" }] },
  "/playground": { text: ["Chat with a serverless model, a deployment or a route through the gateway, with streaming. Nothing you type or receive is stored; the key stays in this tab's memory.",
    "Compare sends the same prompt to two models side by side. View code shows the same request as curl, Python or JavaScript."],
    links: [{ label: "Call it from code", href: "/gateway?tab=connect" }, { label: "Model library", href: "/model-catalogue" }] },
  "/bare-metal": { text: ["Whole GPU servers on your own network overlay, billed per node-hour from acceptance. You choose the image.",
    "The acceptance report is signed; verify it before you accept the servers."],
    links: [{ label: "I need GPUs", href: "/journey/gpus" }, { label: "Capacity", href: "/capacity" }] },
  "/clusters": { text: ["Managed Kubernetes and Slurm from the catalogue's shapes. Upgrades keep the previous version for rollback.",
    "GPU instances are single containers or VMs with whole or fractional GPUs."],
    links: [{ label: "I need GPUs", href: "/journey/gpus" }, { label: "Workloads", href: "/workloads" }] },
  "/workloads": { text: ["Kueue admits jobs when the project's GPU quota has room, higher priority first.",
    "Workspaces are JupyterLab servers; GPU profiles count against quota while running."],
    links: [{ label: "Clusters", href: "/clusters" }] },
  "/usage": { text: ["Usage comes from the metering pipeline and amounts from the billing platform; the console does not count tokens or invent prices.",
    "Spend, GPU-hours by day and tokens by model add up the metered lines for the period. Lines the billing platform has not rated yet show as pending and are left out of the total."],
    links: [{ label: "Capacity", href: "/capacity" }] },
  "/capacity": { text: ["Quotas cap what the organisation holds per GPU type; reservations hold capacity for a term at a lower price.",
    "The forecast adds the projects' pipeline, weighted by likelihood, to today's metered run rate and compares it with supply month by month.",
    "A sovereign project keeps its control plane and data in one country, with recorded evidence."],
    links: [{ label: "Usage and billing", href: "/usage" }] },
  "/settings": { text: ["Services enabled in this project decide which screens its members can use. Roles come from groups.",
    "Marketplace blueprints and confidential AI enclaves are added here."],
    links: [{ label: "Home", href: "" }] },
};

export function helpFor(rel: string): Help {
  const path = rel.split("?")[0];
  if (path.startsWith("/journey")) return HELP["/journey"];
  const key = Object.keys(HELP).filter((k) => k && (path === k || path.startsWith(k + "/"))).sort((a, b) => b.length - a.length)[0];
  return HELP[key ?? ""] ?? HELP[""];
}
