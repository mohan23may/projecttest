// The console's information architecture (docs/REDESIGN.md section 1): five lifecycle groups, at most 16 entries.
// Screens that used to be separate entries are tabs of their parent. A tab names the services that allow it (from
// /me/access, SPEC.md 15.4); an entry is allowed when any of its tabs is. `admin` tabs are for organisation admins.
import type { IconName } from "@/components/icons";

// `rafay` names the Rafay product behind a tab (SPEC.md 17.2): the console shows it as a Rafay screen, so customers and
// the operator can see which screens are Rafay's (white-labelled or read through an adapter) and which AI Cloud built.
export type NavTab = { key: string; label: string; services?: string[]; admin?: boolean; legacy?: string; aliases?: string[]; rafay?: string };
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
    { label: "Fine-tune", href: "/fine-tune", icon: "tune", description: "Train and adapt open models on your data.", tabs: [
      { key: "fine-tunes", label: "Fine-tunes", services: ["models"] },
      { key: "compare", label: "Compare runs", services: ["models"] },
      { key: "new", label: "New fine-tune", services: ["models"] },
      { key: "weights", label: "Import weights", services: ["models"] },
      { key: "jobs", label: "Jobs", services: ["models"], legacy: "/jobs" },
      { key: "templates", label: "Training templates", services: ["jobs"], legacy: "/training" },
      { key: "experiments", label: "Experiments", services: ["models"], legacy: "/experiments" },
    ] },
    { label: "Evaluate", href: "/evaluate", icon: "evaluate", description: "Score tuned models against their base and promote them.", tabs: [
      { key: "evaluations", label: "Evaluations", services: ["models"], legacy: "/evaluations" },
      { key: "promote", label: "Fine-tune and promote", services: ["models"], legacy: "/fine-tunes" },
    ] },
    { label: "Model registry", href: "/registry", icon: "registry", description: "Your models, versions, adapters, lineage and the inference optimiser.", tabs: [
      { key: "models", label: "Models and versions", services: ["models"], legacy: "/models" },
      { key: "adapters", label: "LoRA adapters", services: ["inference"], legacy: "/adapters" },
      { key: "onboarding", label: "Onboarding runs", services: ["inference"], legacy: "/onboarding" },
      // Build > Inference optimiser: a tab here (not a 17th entry), beside onboarding, which runs its quantisation recipe.
      { key: "optimiser", label: "Inference optimiser", services: ["inference"], legacy: "/optimiser" },
    ] },
  ] },
  { group: "Deploy", entries: [
    { label: "Model library", href: "/model-catalogue", icon: "catalogue", description: "Models you can try or deploy.", tabs: [
      { key: "library", label: "All models", services: INFERENCE, aliases: ["nim", "open", "yours", "serverless"] },
    ] },
    { label: "Deployments", href: "/deployments", icon: "deploy", description: "Serve a model on the tier that fits.", tabs: [
      { key: "list", label: "Deployments", services: INFERENCE },
      { key: "new", label: "New deployment", services: INFERENCE },
      { key: "endpoints", label: "Endpoints", services: INFERENCE, legacy: "/endpoints" },
      { key: "serverless", label: "Serverless", services: INFERENCE, legacy: "/serverless" },
      { key: "batch", label: "Batch", services: INFERENCE, legacy: "/batch" },
    ] },
    { label: "AI gateway", href: "/gateway", icon: "gateway", description: "One compatible endpoint for every deployment.", tabs: [
      { key: "overview", label: "Overview", services: INFERENCE },
      { key: "keys", label: "Keys and policies", services: INFERENCE, legacy: "/keys", rafay: "Token Factory: API keys, quotas and rate limits" },
      { key: "tiers", label: "Service tiers", services: INFERENCE },
      { key: "routing", label: "Routing and fallback", services: INFERENCE, legacy: "/routing", aliases: ["routes"] },
      { key: "caching", label: "Caching", services: INFERENCE, aliases: ["cache"] },
      { key: "guardrails", label: "Guardrails", services: INFERENCE },
      { key: "connect", label: "Connect", services: INFERENCE },
    ] },
    { label: "Playground", href: "/playground", icon: "playground", description: "Chat with a model, compare two and copy the code.", tabs: [
      { key: "chat", label: "Chat", services: INFERENCE },
      { key: "compare", label: "Compare", services: INFERENCE },
    ] },
  ] },
  { group: "Compute", entries: [
    { label: "Bare metal", href: "/bare-metal", icon: "server", description: "Order servers and follow acceptance and break-fix.", tabs: [
      { key: "servers", label: "Servers and images", services: ["bare_metal"] },
      { key: "operator", label: "Operator view", admin: true, legacy: "/operator" },
    ] },
    { label: "Clusters", href: "/clusters", icon: "cluster", description: "Managed Kubernetes, Slurm and single GPU instances.", tabs: [
      { key: "kubernetes", label: "Kubernetes", services: ["k8s", "slurm"], rafay: "Managed Kubernetes" },
      { key: "slurm", label: "Slurm", services: ["slurm"], legacy: "/slurm", rafay: "Managed Slurm" },
      { key: "instances", label: "GPU instances", services: ["gpu_instances"], legacy: "/instances", rafay: "GPU instances (SKU Studio)" },
    ] },
    { label: "Workloads", href: "/workloads", icon: "workloads", description: "Queues, Slurm jobs and interactive workspaces.", tabs: [
      { key: "queues", label: "Queues", services: ["jobs"], legacy: "/queues", rafay: "Jobs and queues" },
      { key: "workspaces", label: "Workspaces", services: ["workspaces"], legacy: "/workspaces", rafay: "Developer Hub workspaces" },
    ] },
  ] },
  { group: "Operate", entries: [
    { label: "Usage and billing", href: "/usage", icon: "billing", description: "Usage, invoices, reconciliation and SKUs.", tabs: [
      { key: "usage", label: "Usage", rafay: "Usage Metering and Token Factory meters, read through the MeteringAdapter" },
      { key: "invoices", label: "Invoices and reconciliation", admin: true, legacy: "/billing" },
      { key: "skus", label: "Catalogue and SKUs", legacy: "/catalogue", rafay: "SKU Studio" },
    ] },
    { label: "GPU utilisation", href: "/utilisation", icon: "gpu", description: "How busy your GPUs are and what idle time costs.", tabs: [
      { key: "overview", label: "Overview" },
      { key: "tokens", label: "Token economics" },
    ] },
    { label: "Capacity", href: "/capacity", icon: "capacity", description: "Contract, quotas, forecast and regions.", tabs: [
      { key: "contract", label: "Contract and capacity", admin: true },
      { key: "quotas", label: "Quotas and reservations", admin: true },
      { key: "forecast", label: "Forecast" },
      { key: "pipeline", label: "Pipeline" },
      { key: "regions", label: "Regions and sovereignty", legacy: "/regions" },
    ] },
    { label: "Settings", href: "/settings", icon: "settings", description: "Services, members, marketplace and confidential AI.", tabs: [
      { key: "project", label: "Project and members" },
      { key: "marketplace", label: "Marketplace", legacy: "/marketplace" },
      { key: "confidential", label: "Confidential AI", services: ["confidential_ai"], legacy: "/confidential" },
    ] },
  ] },
];

// An entry is a Rafay entry when every one of its tabs is a Rafay screen.
export const isRafayEntry = (e: NavEntry) => e.tabs.length > 0 && e.tabs.every((t) => !!t.rafay);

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
