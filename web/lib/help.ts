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
  "/fine-tune": { text: ["A LoRA job trains an adapter on top of a catalogue model and registers a candidate version with its lineage.",
    "Training templates run distributed jobs through the project's queue; experiments track runs in MLflow."],
    links: [{ label: "Evaluate", href: "/evaluate" }, { label: "Workloads and queues", href: "/workloads" }] },
  "/evaluate": { text: ["The candidate is scored against its base model on the same suite. The gate passes when no task regresses beyond the allowed margin.",
    "Fine-tune and promote runs train, evaluate and promote as one pipeline."],
    links: [{ label: "Model registry", href: "/registry" }] },
  "/registry": { text: ["Your models and their versions, with the dataset and job each came from. A version is approved before it can be deployed.",
    "LoRA adapters let many fine-tunes share one base deployment."],
    links: [{ label: "Deploy a version", href: "/deployments?tab=new&source=model_version" }] },
  "/model-catalogue": { text: ["NVIDIA NIM microservices are optimised containers with tested GPU profiles. Open models run on vLLM.",
    "Each card says which deployment tiers it supports. Deploy opens the wizard with the model selected."],
    links: [{ label: "New deployment", href: "/deployments?tab=new" }, { label: "Use a ready-made model", href: "/journey/ready-made" }] },
  "/deployments": { text: ["Four tiers: serverless (per token), dedicated GPUs (per GPU-hour), a shared llm-d fleet for several models, or self-managed on your bare metal.",
    "The plan step sizes GPUs from your expected load and renders the Kubernetes objects it will create."],
    links: [{ label: "Model catalogue", href: "/model-catalogue" }, { label: "AI gateway", href: "/gateway" }] },
  "/gateway": { text: ["Every request passes the gateway: routes pick a deployment by alias, with weights and a fallback; limits apply per key.",
    "Guardrails follow NeMo Guardrails: input rails before the model, output rails after. The test box does not store your text."],
    links: [{ label: "Playground", href: "/playground" }, { label: "API keys", href: "/gateway?tab=keys" }] },
  "/playground": { text: ["Chat with a deployment through the gateway. The console proxies each request and stores no prompts or replies.",
    "Token counts and latency show how the deployment behaves before you send real traffic."],
    links: [{ label: "Call it from code", href: "/deployments?tab=serverless" }] },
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
    "Lines the billing platform has not rated yet show as pending and are left out of the total."],
    links: [{ label: "Capacity", href: "/capacity" }] },
  "/capacity": { text: ["Quotas cap what the organisation holds per GPU type; reservations hold capacity for a term at a lower price.",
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
