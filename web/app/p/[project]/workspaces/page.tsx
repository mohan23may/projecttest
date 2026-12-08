"use client";
// Notebook workspaces on JupyterHub (A2.3), with the project's idle-cull setting.
import { useState } from "react";
import { api, Page, qs } from "@/lib/api";
import { when } from "@/lib/format";
import { send, Workspace } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { useUser } from "@/lib/useUser";
import { Badge, Button, Card, ErrorBox, Field, inputCls, Loading, PageHeader, Section, Table } from "@/components/ui";

export default function Workspaces() {
  const { project, can } = useProject();
  const user = useUser();
  const q = qs({ project_id: project.id });
  const list = useLoad(() => api<Page<Workspace>>(`/v1/workloads/workspaces${q}`), [q]);
  const opts = useLoad(() => api<{ images: { key: string; name: string; image: string }[]; profiles: { key: string; gpus: number }[] }>(`/v1/workloads/workspaces/images${q}`), [q]);
  const settings = useLoad(() => api<{ idle_cull_minutes: number }>(`/v1/workloads/workspaces/settings${q}`), [q]);
  const act = useAction(() => { list.reload(); settings.reload(); });
  const canCreate = can("workspaces", "create");
  const canManage = can("workspaces", "manage");
  const [name, setName] = useState("analysis");
  const [profile, setProfile] = useState("cpu");
  const [image, setImage] = useState("pytorch");
  const [cull, setCull] = useState<number | "">("");

  return (
    <>
      <PageHeader title="Workspaces" subtitle="JupyterLab servers for interactive work. GPU profiles count against the project's GPU quota while running." />
      <ErrorBox error={list.error || opts.error || act.error} />
      <div className="mb-6 grid gap-4 lg:grid-cols-[2fr_1fr]">
        {canCreate && <Card>
          <h2 className="mb-3 text-base font-semibold">New workspace</h2>
          <div className="grid gap-4 sm:grid-cols-3">
            <Field label="Name" htmlFor="wname"><input id="wname" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field>
            <Field label="Profile" htmlFor="wprof"><select id="wprof" className={inputCls} value={profile} onChange={(e) => setProfile(e.target.value)}>
              {(opts.data?.profiles ?? []).map((p) => <option key={p.key} value={p.key}>{p.key} ({p.gpus} GPU{p.gpus === 1 ? "" : "s"})</option>)}</select></Field>
            <Field label="Image" htmlFor="wimg"><select id="wimg" className={inputCls} value={image} onChange={(e) => setImage(e.target.value)}>
              {(opts.data?.images ?? []).map((i) => <option key={i.key} value={i.key}>{i.name}</option>)}</select></Field>
          </div>
          <div className="mt-3"><Button disabled={act.busy || name.length < 2}
            onClick={() => act.run(() => api(`/v1/workloads/workspaces${q}`, send("POST", { name, profile, image })))}>Start workspace</Button></div>
        </Card>}
        <Card>
          <h2 className="mb-3 text-base font-semibold">Idle culling</h2>
          <p className="mb-3 text-sm">{settings.data ? (settings.data.idle_cull_minutes ? `Stopped after ${settings.data.idle_cull_minutes} minutes idle.` : "Never stopped automatically.") : "…"}</p>
          {canManage && <div className="flex items-end gap-2">
            <div className="flex-1"><Field label="Minutes (0 = never)" htmlFor="wcull"><input id="wcull" type="number" min={0} className={inputCls} value={cull}
              placeholder={String(settings.data?.idle_cull_minutes ?? "")} onChange={(e) => setCull(e.target.value === "" ? "" : Number(e.target.value))} /></Field></div>
            <Button variant="secondary" disabled={act.busy || cull === ""} onClick={() => act.run(() => api(`/v1/workloads/workspaces/settings${q}`, send("PUT", { idle_cull_minutes: cull })))}>Save</Button>
          </div>}
        </Card>
      </div>
      <Section title="Workspaces">
        {list.loading ? <Loading /> : <Table rows={list.data?.items ?? []} caption="Workspaces" empty="No workspaces in this project." columns={[
          { label: "Workspace", render: (w) => <><p className="font-medium">{w.name}</p><p className="text-xs text-muted">{w.owner}</p></> },
          { label: "Profile", render: (w) => `${w.profile} · ${w.image}` },
          { label: "Status", render: (w) => <Badge value={w.status} /> },
          { label: "Open", render: (w) => w.url ? <a className="font-medium text-accent hover:underline" href={w.url} target="_blank" rel="noreferrer">JupyterLab</a> : "–" },
          { label: "Created", render: (w) => when(w.created_at) },
          { label: "", render: (w) => canCreate && (w.owner === user || canManage) && (w.status === "stopped"
            ? <Button variant="secondary" disabled={act.busy} onClick={() => act.run(() => api(`/v1/workloads/workspaces/${w.id}/start${q}`, send("POST")))}>Start</Button>
            : <Button variant="danger" disabled={act.busy} onClick={() => act.run(() => api(`/v1/workloads/workspaces/${w.id}/stop${q}`, send("POST")))}>Stop</Button>) },
        ]} />}
      </Section>
    </>
  );
}
