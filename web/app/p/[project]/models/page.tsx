"use client";
import { useState } from "react";
import { api, Model, Page, qs, Version } from "@/lib/api";
import { when } from "@/lib/format";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, ErrorBox, Loading, PageHeader, Table } from "@/components/ui";

export default function Models() {
  const { project, can } = useProject();
  const [open, setOpen] = useState<string | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const q = { project_id: project.id };
  const { data, error, loading, reload } = useLoad(() => api<Page<Model>>(`/v1/models${qs({ ...q, limit: 100 })}`), [project.id]);
  const versions = useLoad(() => open ? api<Page<Version>>(`/v1/models/${open}/versions${qs(q)}`) : Promise.resolve(null), [open]);
  const stage = async (id: string, action: string) => {
    try { await api(`/v1/model-versions/${id}/${action}${qs(q)}`, { method: "POST" }); setErr(null); versions.reload(); reload(); }
    catch (e) { setErr(e); }
  };
  return (
    <>
      <PageHeader title="Models" subtitle="Catalogue models are shared by every organisation; your models belong to this project." />
      <ErrorBox error={error || err} />
      {loading ? <Loading /> : (
        <Table rows={data?.items ?? []} caption="Models" columns={[
          { label: "Model", render: (m) => <button className="font-medium text-teal underline" onClick={() => setOpen(open === m.id ? null : m.id)}>{m.name}</button> },
          { label: "Source", render: (m) => m.source.replace("_", "-") },
          { label: "Base", render: (m) => <span className="text-muted">{m.base_model ?? "–"}</span> },
          { label: "Latest version", render: (m) => m.latest_version ? <>v{m.latest_version.version} <Badge value={m.latest_version.stage} /></> : "–" },
          { label: "Licence", render: (m) => m.license ?? "–" },
        ]} />
      )}
      {open && versions.data && (
        <section className="mt-6">
          <h2 className="mb-2 text-base font-semibold">Versions of {data?.items.find((m) => m.id === open)?.name}</h2>
          <Table rows={versions.data.items} caption="Versions" columns={[
            { label: "Version", render: (v) => `v${v.version}` },
            { label: "Stage", render: (v) => <Badge value={v.stage} /> },
            { label: "Kind", render: (v) => v.kind },
            { label: "Artifact", render: (v) => <code className="text-xs">{v.artifact_uri}</code> },
            { label: "Registered", render: (v) => `${when(v.created_at)} by ${v.created_by}` },
            { label: "", render: (v) => can("models", "create") && (
              <div className="flex gap-1.5">
                {v.stage === "candidate" && <Button variant="secondary" onClick={() => stage(v.id, "approve")}>Approve</Button>}
                {["candidate", "approved"].includes(v.stage) && <Button variant="secondary" onClick={() => stage(v.id, "reject")}>Reject</Button>}
                {["approved", "rejected", "candidate"].includes(v.stage) && <Button variant="secondary" onClick={() => stage(v.id, "archive")}>Archive</Button>}
              </div>) },
          ]} />
        </section>
      )}
    </>
  );
}
