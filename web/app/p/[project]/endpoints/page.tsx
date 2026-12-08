"use client";
import { useState } from "react";
import { api, Endpoint, Page, qs } from "@/lib/api";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, ErrorBox, Loading, PageHeader, Table } from "@/components/ui";

export default function Endpoints() {
  const { project, can } = useProject();
  const [err, setErr] = useState<unknown>(null);
  const q = qs({ project_id: project.id });
  const { data, error, loading, reload } = useLoad(() => api<Page<Endpoint>>(`/v1/endpoints${q}`), [q]);
  const act = async (id: string, action: "promote" | "rollback") => {
    try { await api(`/v1/endpoints/${id}/${action}${q}`, { method: "POST" }); setErr(null); reload(); } catch (e) { setErr(e); }
  };
  return (
    <>
      <PageHeader title="Endpoints" subtitle="Routes and traffic split. Customers call the gateway with the model name shown." />
      <ErrorBox error={error || err} />
      {loading ? <Loading /> : <Table rows={data?.items ?? []} caption="Endpoints" columns={[
        { label: "Endpoint", render: (e) => <><p className="font-medium">{e.name}</p><code className="text-xs text-muted">model: {e.model}</code></> },
        { label: "Type", render: (e) => `${e.type}${e.gpu_type ? ` · ${e.gpu_type}` : ""}` },
        { label: "Replicas", render: (e) => e.type === "serverless" ? "shared pool" : `${e.min_replicas}–${e.max_replicas} · ${e.routing}` },
        { label: "Status", render: (e) => <Badge value={e.status} /> },
        { label: "Traffic", render: (e) => e.routes.length ? (
          <div className="min-w-56">
            <div className="flex h-2.5 overflow-hidden rounded bg-grid" aria-hidden>
              {e.routes.map((r) => <span key={r.model_version_id} style={{ width: `${r.traffic_percent}%` }}
                className={`${r.role === "canary" ? "bg-amber-500" : "bg-mark"} border-r-2 border-white last:border-0`} />)}
            </div>
            <ul className="mt-1.5 text-xs">{e.routes.map((r) => <li key={r.model_version_id}>
              <span className={`mr-1 inline-block h-2 w-2 rounded-sm ${r.role === "canary" ? "bg-amber-500" : "bg-mark"}`} />
              {r.model_name} v{r.version} · {r.traffic_percent}% · {r.role}</li>)}</ul>
          </div>) : <span className="text-muted">nothing deployed</span> },
        { label: "", render: (e) => e.canary && can(e.type === "serverless" ? "serverless" : "inference", "create") && (
          <div className="flex gap-1.5">
            <Button onClick={() => act(e.id, "promote")}>Promote</Button>
            <Button variant="secondary" onClick={() => act(e.id, "rollback")}>Roll back</Button>
          </div>) },
      ]} />}
    </>
  );
}
