// The console's information architecture (docs/REDESIGN.md section 1): five lifecycle groups, at most 16 entries.
// Screens that used to be separate entries are tabs of their parent. A tab names the services that allow it (from
// /me/access, SPEC.md 15.4); an entry is allowed when any of its tabs is. `admin` tabs are for organisation admins.
import type { IconName } from "@/components/icons";

export type NavTab = { key: string; label: string; services?: string[]; admin?: boolean; legacy?: string; aliases?: string[] };
export type NavEntry = { label: string; href: string; icon: IconName; description: string; tabs: NavTab[] };
export type NavGroup = { group: string; entries: NavEntry[] };

const INFERENCE = ["inference", "serverless"];

export const NAV: NavGroup[] = [
  { group: "", entries: [
    { label: "Home", href: "", icon: "home", description: "Journeys, the next step and project health.", tabs: [] },
  ] },
  { group: "Build", entries: [
    { label: "Data", href: "/data", icon: "data", description: "Training datasets and retrieval collections.", tabs: [
      { key: "datasets", label: "Datasets", services: ["models"], legacy: "/datasets" },
      { key: "retrieval", label: "Retrieval collections", services: ["retrieval"], legacy: "/retrieval" },
    ] },
    { label: "Fine-tune", href: "/fine-tune", icon: "tune", description: "SFT, DPO, RFT, distillation and pre-training on open models; imported weights; jobs and experiments.", tabs: [
      { key: "fine-tunes", label: "Fine-tunes", services: ["models"] },
      { key: "compare", label: "Compare runs", services: ["models"] },
      { key: "new", label: "New fine-tune", services: ["models"] },
      { key: "weights", label: "Import weights", services: ["models"] },
      { key: "jobs", label: "Jobs", services: ["models"], legacy: "/jobs" },
      { key: "templates", label: "Training templates", services: ["jobs"], legacy: "/training" },
      { key: "experiments", label: "Experiments", services: ["models"], legacy: "/experiments" },
    ] },
    { label: "Evaluate", href: "/evaluate", icon: "evaluate", description: "Scores against the base model, and the train-evaluate-promote pipeline.", tabs: [
      { key: "evaluations", label: "Evaluations", services: ["models"], legacy: "/evaluations" },
      { key: "promote", label: "Fine-tune and promote", services: ["models"], legacy: "/fine-tunes" },
    ] },
    { label: "Model registry", href: "/registry", icon: "registry", description: "Your models, versions and lineage, LoRA adapters and onboarding runs.", tabs: [
      { key: "models", label: "Models and versions", services: ["models"], legacy: "/models" },
      { key: "adapters", label: "LoRA adapters", services: ["inference"], legacy: "/adapters" },
      { key: "onboarding", label: "Onboarding runs", services: ["inference"], legacy: "/onboarding" },
    ] },
  ] },
  { group: "Deploy", entries: [
    { label: "Model library", href: "/model-catalogue", icon: "catalogue", description: "Serverless models, NVIDIA NIM microservices, open models and your own: try one in the playground or deploy it.", tabs: [
      { key: "library", label: "All models", services: INFERENCE, aliases: ["nim", "open", "yours", "serverless"] },
    ] },
    { label: "Deployments", href: "/deployments", icon: "deploy", description: "Serve a model on the tier that fits: serverless, dedicated, shared fleet or bare metal.", tabs: [
      { key: "list", label: "Deployments", services: INFERENCE },
      { key: "new", label: "New deployment", services: INFERENCE },
      { key: "endpoints", label: "Endpoints", services: INFERENCE, legacy: "/endpoints" },
      { key: "serverless", label: "Serverless", services: INFERENCE, legacy: "/serverless" },
      { key: "batch", label: "Batch", services: INFERENCE, legacy: "/batch" },
    ] },
    { label: "AI gateway", href: "/gateway", icon: "gateway", description: "One OpenAI- and Anthropic-compatible endpoint in front of every deployment: keys and policies, service tiers, routing with fallback, prompt caching and guardrails.", tabs: [
      { key: "overview", label: "Overview", services: INFERENCE },
      { key: "keys", label: "Keys and policies", services: INFERENCE, legacy: "/keys" },
      { key: "tiers", label: "Service tiers", services: INFERENCE },
      { key: "routing", label: "Routing and fallback", services: INFERENCE, legacy: "/routing", aliases: ["routes"] },
      { key: "caching", label: "Caching", services: INFERENCE, aliases: ["cache"] },
      { key: "guardrails", label: "Guardrails", services: INFERENCE },
      { key: "connect", label: "Connect", services: INFERENCE },
    ] },
    { label: "Playground", href: "/playground", icon: "playground", description: "Chat with any model through the gateway, see tokens and latency, compare two models and copy the code.", tabs: [
      { key: "chat", label: "Chat", services: INFERENCE },
      { key: "compare", label: "Compare", services: INFERENCE },
    ] },
  ] },
  { group: "Compute", entries: [
    { label: "Bare metal", href: "/bare-metal", icon: "server", description: "Order servers, pick hardened images and follow acceptance and break-fix.", tabs: [
      { key: "servers", label: "Servers and images", services: ["bare_metal"] },
      { key: "operator", label: "Operator view", admin: true, legacy: "/operator" },
    ] },
    { label: "Clusters", href: "/clusters", icon: "cluster", description: "Managed Kubernetes, Slurm and single GPU instances.", tabs: [
      { key: "kubernetes", label: "Kubernetes", services: ["k8s", "slurm"] },
      { key: "slurm", label: "Slurm", services: ["slurm"], legacy: "/slurm" },
      { key: "instances", label: "GPU instances", services: ["gpu_instances"], legacy: "/instances" },
    ] },
    { label: "Workloads", href: "/workloads", icon: "workloads", description: "Queues, Slurm jobs and interactive workspaces.", tabs: [
      { key: "queues", label: "Queues", services: ["jobs"], legacy: "/queues" },
      { key: "workspaces", label: "Workspaces", services: ["workspaces"], legacy: "/workspaces" },
    ] },
  ] },
  { group: "Operate", entries: [
    { label: "Usage and billing", href: "/usage", icon: "billing", description: "Usage, invoices and reconciliation, and the SKUs behind the prices.", tabs: [
      { key: "usage", label: "Usage" },
      { key: "invoices", label: "Invoices and reconciliation", admin: true, legacy: "/billing" },
      { key: "skus", label: "Catalogue and SKUs", legacy: "/catalogue" },
    ] },
    { label: "GPU utilisation", href: "/utilisation", icon: "gpu", description: "How busy the GPUs you hold are, what idle time costs, what to change, and tokens per GPU-hour.", tabs: [
      { key: "overview", label: "Overview" },
      { key: "tokens", label: "Token economics" },
    ] },
    { label: "Capacity", href: "/capacity", icon: "capacity", description: "GPU quotas, reservations, the demand forecast and pipeline, regions and sovereignty.", tabs: [
      { key: "quotas", label: "Quotas and reservations", admin: true },
      { key: "forecast", label: "Forecast" },
      { key: "pipeline", label: "Pipeline" },
      { key: "regions", label: "Regions and sovereignty", legacy: "/regions" },
    ] },
    { label: "Settings", href: "/settings", icon: "settings", description: "Project services, members and roles, marketplace and confidential AI.", tabs: [
      { key: "project", label: "Project and members" },
      { key: "marketplace", label: "Marketplace", legacy: "/marketplace" },
      { key: "confidential", label: "Confidential AI", services: ["confidential_ai"], legacy: "/confidential" },
    ] },
  ] },
];

export const ENTRIES = NAV.flatMap((g) => g.entries.map((e) => ({ ...e, group: g.group })));

// The entry (and tab) a console path belongs to, including the old routes that now live as tabs.
export function locate(rel: string): { entry: (typeof ENTRIES)[number]; tab?: NavTab } | null {
  if (rel === "" || rel === "/") return { entry: ENTRIES[0] };
  const path = rel.split("?")[0];
  for (const entry of ENTRIES) {
    const legacy = entry.tabs.find((t) => t.legacy && (path === t.legacy || path.startsWith(t.legacy + "/")));
    if (legacy) return { entry, tab: legacy };
  }
  const entry = ENTRIES.find((e) => e.href && (path === e.href || path.startsWith(e.href + "/")));
  return entry ? { entry } : null;
}
