"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, Project, signOut } from "@/lib/api";
import { useUser } from "@/lib/useUser";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, ErrorBox, Field, InfoTip, inputCls, Loading, NumberInput, PageHeader, Table, Tag } from "@/components/ui";
import { Icon, Logo } from "@/components/icons";
import { requestAssistant } from "@/components/Assistant";
import type { Workflows } from "@/lib/assistant";
import type { Contract } from "@/lib/platform";

// The services the organisation's plan includes (GET /v1/organisation/entitlements), grouped by layer in this order.
type Entitlement = { key: string; name: string; layer: string; package: string; screens: string; entitled: boolean };
const LAYERS = ["Infrastructure", "AI workloads", "LLMOps", "Inference", "Operate"];
const APPLICATION_SERVICES = ["inference", "serverless"];

function NewProject({ onCreated }: { onCreated: (p: Project) => void }) {
  const clusters = useLoad(() => api<{ id: string; name: string; gpu_type: string }[]>("/v1/clusters"), []);
  const groups = useLoad(() => api<{ id: string; name: string }[]>("/v1/groups"), []);
  const plan = useLoad(() => api<Entitlement[]>("/v1/organisation/entitlements"), []);
  const [name, setName] = useState("my-lab");
  const [quota, setQuota] = useState<number | "">(8);
  // Every entitled service starts ticked; the admin unticks what the project does not need.
  const [unticked, setUnticked] = useState<string[]>([]);
  // The cluster the project runs on: the shared serving cluster unless the admin picks another.
  const [picked, setPicked] = useState("");
  const clusterId = picked || (clusters.data?.find((c) => c.name === "shared-serve") ?? clusters.data?.[0])?.id || "";
  const [err, setErr] = useState<unknown>(null);
  const entitled = (plan.data ?? []).filter((e) => e.entitled);
  const services = entitled.map((e) => e.key).filter((k) => !unticked.includes(k));
  const layers = [...LAYERS, ...entitled.map((e) => e.layer).filter((l, i, all) => !LAYERS.includes(l) && all.indexOf(l) === i)]
    .map((layer) => ({ layer, items: entitled.filter((e) => e.layer === layer) })).filter((g) => g.items.length);
  const create = async () => {
    const g = Object.fromEntries((groups.data ?? []).map((x) => [x.name, x.id]));
    const apps = APPLICATION_SERVICES.filter((k) => services.includes(k));
    const grants = [
      ...(g["ML engineering"] ? [{ principal_type: "group", principal_id: g["ML engineering"], role: "developer" }] : []),
      ...(g["Applications"] && apps.length ? [{ principal_type: "group", principal_id: g["Applications"], role: "inference_user", services: apps }] : []),
    ];
    try {
      onCreated(await api<Project>("/v1/projects", { method: "POST", body: JSON.stringify({ name, environment: "development",
        cluster_id: clusterId, gpu_quota: quota, services, grants }) }));
    } catch (e) { setErr(e); }
  };
  return (
    <Card className="mb-6">
      <h2 className="mb-3 text-base font-semibold">New project</h2>
      <ErrorBox error={err || clusters.error || groups.error || plan.error} />
      <div className="grid gap-4 sm:grid-cols-[2fr_1fr_1.5fr_auto] sm:items-end">
        <Field label="Name" htmlFor="pname"><input id="pname" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="GPU quota" htmlFor="pquota"><NumberInput id="pquota" className={inputCls} value={quota} onChange={setQuota} /></Field>
        <Field label="Cluster" htmlFor="pcluster"><select id="pcluster" className={inputCls} value={clusterId} onChange={(e) => setPicked(e.target.value)}>
          {(clusters.data ?? []).map((c) => <option key={c.id} value={c.id}>{c.name} · {c.gpu_type}</option>)}</select></Field>
        <Button onClick={create} disabled={name.length < 2 || !clusterId || !plan.data || quota === "" || quota < 1}>Create</Button>
      </div>
      <fieldset className="mt-5">
        <legend className="flex items-center gap-2 text-sm font-medium"><span>Services <span className="font-normal text-muted">· {services.length} of {entitled.length} in your plan</span></span>
          <InfoTip label="About services">Default roles: ML engineering is developer; Applications is inference and serverless only. Only services in
            your plan are offered; change a project&apos;s services later in its settings.</InfoTip></legend>
        {plan.loading && !plan.data ? <Loading rows={2} /> : !entitled.length ? <p className="mt-2 text-sm text-muted">Your organisation&apos;s plan has no services yet.</p> : (
          <div className="mt-3 grid gap-x-6 gap-y-4 sm:grid-cols-2 lg:grid-cols-5">
            {layers.map(({ layer, items }) => (
              <div key={layer} role="group" aria-label={layer}>
                <p className="mb-2 text-2xs font-medium text-muted">{layer}</p>
                <div className="space-y-2 text-sm">{items.map((e) => (
                  <label key={e.key} className="flex items-center gap-2"><input type="checkbox" checked={services.includes(e.key)}
                    onChange={(ev) => setUnticked(ev.target.checked ? unticked.filter((k) => k !== e.key) : [...unticked, e.key])} />{e.name}</label>))}</div>
              </div>
            ))}
          </div>
        )}
      </fieldset>
    </Card>
  );
}

// The assistant (docs/ASSISTANT.md) works inside a project; from here it is started with a project and an intent,
// which opens that project with the panel open and the intent planned. The intent stays in this tab's memory.
function AskAssistant({ projects }: { projects: Project[] }) {
  const router = useRouter();
  const workflows = useLoad(() => api<Workflows>("/v1/assistant/workflows"), []);
  const [pid, setPid] = useState("");
  const [text, setText] = useState("");
  const project = pid || projects[0]?.id || "";
  const examples = (workflows.data?.workflows ?? []).map((w) => w.examples[0]).filter(Boolean).slice(0, 3);
  // With no project picked, a project the intent names ("risk data" → risk-models) is used, else the first.
  const named = (intent: string) => projects.find((p) => {
    const word = p.name.split("-")[0].toLowerCase();
    return word.length >= 4 && new RegExp(`\\b${word.replace(/[^a-z0-9]/g, "")}\\b`).test(intent.toLowerCase());
  })?.id;
  const go = (intent: string) => {
    const target = pid || named(intent) || project;
    if (!target) return;
    requestAssistant(target, intent);
    router.push(`/p/${target}`);
  };
  if (!projects.length) return null;
  return (
    <Card className="mb-6">
      <div className="flex items-start gap-3">
        <span className="mt-0.5 text-accent"><Icon name="sparkles" size={18} /></span>
        <div className="min-w-0 flex-1">
          <h2 className="text-base font-semibold">Ask the assistant</h2>
          <div className="mt-1 flex items-center gap-2 text-sm text-muted"><p>Describe a goal. The assistant plans the steps; you commit each one.</p>
            <InfoTip label="About the assistant">It plans the steps in the project you pick, with options and why at each decision, and opens each page
              with the form filled in. It changes nothing: you commit with the page&apos;s own button. Inside a project it is the Assistant button at
              the top right (Alt+Shift+A).</InfoTip></div>
          <form className="mt-3 grid gap-3 sm:grid-cols-[12rem_1fr_auto] sm:items-end" onSubmit={(e) => { e.preventDefault(); go(text); }}>
            <Field label="Project" htmlFor="aproject"><select id="aproject" className={inputCls} value={project} onChange={(e) => setPid(e.target.value)}>
              {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
            <Field label="What do you want to do?" htmlFor="aintent"><input id="aintent" className={inputCls} value={text} onChange={(e) => setText(e.target.value)}
              placeholder="For example: I'm onboarding my risk data into the clusters" /></Field>
            <Button type="submit" icon="sparkles">{text.trim() ? "Plan" : "Open assistant"}</Button>
          </form>
          {examples.length > 0 && <div className="mt-3 flex flex-wrap gap-2">{examples.map((x) => (
            <button key={x} type="button" onClick={() => go(x)} className="rounded-full border border-line bg-white px-3 py-1 text-xs text-body hover:border-accent hover:text-accent">{x}</button>))}</div>}
          <p className="mt-2 text-2xs text-muted">Not stored or logged.</p>
        </div>
      </div>
    </Card>
  );
}

export default function Projects() {
  const router = useRouter();
  const user = useUser();
  const { data, error, loading, reload } = useLoad(() => api<Project[]>("/v1/projects"), []);
  const plan = useLoad(() => api<Entitlement[]>("/v1/organisation/entitlements"), []);
  const names = Object.fromEntries((plan.data ?? []).map((e) => [e.key, e.name]));
  const org = useLoad(() => api<{ name: string; billing_mode: string; gpu_quota_total: number; gpu_quota_free: number; is_org_admin: boolean }>("/v1/organisation"), []);
  const admin = !!org.data?.is_org_admin;
  // Organisation admins: the contract's state, for the sign-off banner (products/platform/contract.py).
  const contract = useLoad(() => admin ? api<Contract>("/v1/platform/contract") : Promise.resolve(null), [admin]);
  const contractHref = data?.length ? `/p/${data[0].id}/capacity?tab=contract` : null;
  const unallocated = org.data ? `${org.data.gpu_quota_free} of ${org.data.gpu_quota_total} GPUs unallocated` : "";
  return (
    <div className="min-h-screen">
      <header className="flex h-14 items-center justify-between border-b border-line bg-white px-6">
        <Link href="/projects" className="flex items-center gap-3"><Logo size={26} /><span className="text-lg font-semibold tracking-tight text-ink">AI Cloud</span></Link>
        <div className="flex items-center gap-3 text-sm text-muted">
          <span className="hidden sm:inline">{user}</span>
          <Button variant="secondary" icon="logout" onClick={() => { void signOut().then(() => router.push("/")); }}>Sign out</Button>
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-8 py-8">
        <PageHeader title="Projects" subtitle={org.data ? <>{org.data.name} · {org.data.billing_mode} billing · {admin && contractHref
          ? <Link href={contractHref} className="text-accent hover:underline" data-testid="projects-unallocated">{unallocated}</Link> : unallocated}</> : undefined} />
        <ErrorBox error={error} />
        {admin && contract.data?.order && !contract.data.sign_off && contractHref && (
          <div data-testid="projects-contract-banner" className="mb-6 flex items-center gap-3 rounded-lg border border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-900">
            <Icon name="warning" size={16} className="shrink-0" />
            <span className="flex-1">Your contract is awaiting sign-off.</span>
            <Link href={contractHref} className="font-medium text-amber-900 underline">Review and sign</Link>
          </div>)}
        {data && <AskAssistant projects={data} />}
        {org.data?.is_org_admin && <NewProject onCreated={(p) => { reload(); router.push(`/p/${p.id}`); }} />}
        {loading ? <Loading /> : (
          <Table rows={data ?? []} caption="Projects" onRowClick={(p) => router.push(`/p/${p.id}`)}
            empty="No projects you can see yet. An organisation admin creates them (sign in as admin@harbourbank.test)."
            columns={[
              { label: "Project", render: (p) => <Link className="font-semibold text-ink hover:text-accent" href={`/p/${p.id}`}>{p.name}</Link> },
              { label: "Environment", render: (p) => <Badge value={p.environment} tone={p.environment === "production" ? "ok" : "warn"} /> },
              { label: "Services", render: (p) => <div className="flex min-w-[14rem] flex-wrap items-center gap-1" title={p.services.map((k) => names[k] ?? k).join(", ")}>
                <span className="mr-1 text-xs text-muted">{p.services.length} enabled</span>
                {p.services.slice(0, 3).map((k) => <Tag key={k}>{names[k] ?? k}</Tag>)}
                {p.services.length > 3 && <span className="text-2xs text-muted">+{p.services.length - 3}</span>}</div> },
              { label: "Clusters", render: (p) => p.clusters.map((c) => c.name).join(", ") || "Serverless only" },
              { label: "GPU quota", render: (p) => p.gpu_quota, align: "right" },
            ]} />
        )}
      </main>
    </div>
  );
}
