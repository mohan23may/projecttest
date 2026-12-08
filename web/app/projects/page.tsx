"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, Project, signOut } from "@/lib/api";
import { useUser } from "@/lib/useUser";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, ErrorBox, Field, inputCls, Loading, PageHeader, Table } from "@/components/ui";
import { Logo } from "@/components/icons";

const SERVICES = [["models", "Models and fine-tuning"], ["inference", "Dedicated inference"], ["k8s", "Kubernetes"]];

function NewProject({ onCreated }: { onCreated: (p: Project) => void }) {
  const clusters = useLoad(() => api<{ id: string; name: string; gpu_type: string }[]>("/v1/clusters"), []);
  const groups = useLoad(() => api<{ id: string; name: string }[]>("/v1/groups"), []);
  const [name, setName] = useState("my-lab");
  const [quota, setQuota] = useState(8);
  const [services, setServices] = useState<string[]>(["models", "inference", "k8s"]);
  const [err, setErr] = useState<unknown>(null);
  const create = async () => {
    const g = Object.fromEntries((groups.data ?? []).map((x) => [x.name, x.id]));
    const grants = [
      ...(g["ML engineering"] ? [{ principal_type: "group", principal_id: g["ML engineering"], role: "developer" }] : []),
      ...(g["Applications"] ? [{ principal_type: "group", principal_id: g["Applications"], role: "inference_user", services: ["inference"] }] : []),
    ];
    try {
      onCreated(await api<Project>("/v1/projects", { method: "POST", body: JSON.stringify({ name, environment: "development",
        cluster_id: clusters.data?.[0]?.id, gpu_quota: quota, services, grants }) }));
    } catch (e) { setErr(e); }
  };
  return (
    <Card className="mb-6">
      <h2 className="mb-3 text-[15px] font-semibold">New project</h2>
      <ErrorBox error={err || clusters.error || groups.error} />
      <div className="grid gap-4 md:grid-cols-[2fr_1fr_3fr_auto] md:items-end">
        <Field label="Name" htmlFor="pname"><input id="pname" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="GPU quota" htmlFor="pquota"><input id="pquota" type="number" min={1} className={inputCls} value={quota} onChange={(e) => setQuota(Number(e.target.value))} /></Field>
        <fieldset><legend className="text-[13px] font-medium">Services</legend>
          <div className="mt-3 flex flex-wrap gap-3 text-[13px]">{SERVICES.map(([k, label]) => (
            <label key={k} className="flex items-center gap-1.5"><input type="checkbox" checked={services.includes(k)}
              onChange={(e) => setServices(e.target.checked ? [...services, k] : services.filter((s) => s !== k))} />{label}</label>))}</div>
        </fieldset>
        <Button onClick={create} disabled={name.length < 2 || !clusters.data?.length}>Create</Button>
      </div>
      <p className="mt-2 text-xs text-muted">The ML engineering group gets the developer role; Applications gets inference only. Uses cluster {clusters.data?.[0]?.name ?? "–"}.</p>
    </Card>
  );
}

export default function Projects() {
  const router = useRouter();
  const user = useUser();
  const { data, error, loading, reload } = useLoad(() => api<Project[]>("/v1/projects"), []);
  const org = useLoad(() => api<{ name: string; billing_mode: string; gpu_quota_total: number; gpu_quota_free: number; is_org_admin: boolean }>("/v1/organisation"), []);
  return (
    <div className="min-h-screen">
      <header className="flex h-14 items-center justify-between border-b border-line bg-white px-6">
        <Link href="/projects" className="flex items-center gap-2.5"><Logo size={26} /><span className="text-[15px] font-semibold tracking-tight text-ink">AI Cloud</span></Link>
        <div className="flex items-center gap-3 text-[13px] text-muted">
          <span className="hidden sm:inline">{user}</span>
          <Button variant="secondary" icon="logout" onClick={() => { signOut(); router.push("/"); }}>Sign out</Button>
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-6 py-10">
        <PageHeader title="Projects" subtitle={org.data ? `${org.data.name} · ${org.data.billing_mode} billing · ${org.data.gpu_quota_free} of ${org.data.gpu_quota_total} GPUs unallocated` : undefined} />
        <ErrorBox error={error} />
        {org.data?.is_org_admin && <NewProject onCreated={(p) => { reload(); router.push(`/p/${p.id}`); }} />}
        {loading ? <Loading /> : (
          <Table rows={data ?? []} caption="Projects" onRowClick={(p) => router.push(`/p/${p.id}`)}
            empty="No projects you can see yet. An organisation admin creates them (sign in as admin@harbourbank.test)."
            columns={[
              { label: "Project", render: (p) => <Link className="font-semibold text-ink hover:text-accent" href={`/p/${p.id}`}>{p.name}</Link> },
              { label: "Environment", render: (p) => <Badge value={p.environment} tone={p.environment === "production" ? "ok" : "warn"} /> },
              { label: "Services", render: (p) => <span className="block max-w-xs truncate text-muted" title={p.services.join(", ")}>{p.services.length} enabled · {p.services.slice(0, 3).join(", ")}{p.services.length > 3 ? "…" : ""}</span> },
              { label: "Clusters", render: (p) => p.clusters.map((c) => c.name).join(", ") || "Serverless only" },
              { label: "GPU quota", render: (p) => p.gpu_quota, align: "right" },
            ]} />
        )}
      </main>
    </div>
  );
}
