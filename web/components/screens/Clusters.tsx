"use client";
// Managed clusters (Project C: C.2 create, C.7 upgrade and rollback, C.12 regions and fail-over).
import { useState } from "react";
import { api, qs } from "@/lib/api";
import { when } from "@/lib/format";
import { Catalogue, PlatformCluster, Regions, send } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, EmptyState, ErrorBox, Field, inputCls, KeyValue, Loading, PageHeader, Section, SideSheet, Table } from "@/components/ui";
import { DraftBanner } from "@/components/Assistant";
import { useDraft } from "@/lib/assistant";

export default function Clusters() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const list = useLoad(() => api<{ items: PlatformCluster[] }>(`/v1/platform/clusters${q}`), [q]);
  const cat = useLoad(() => api<Catalogue>("/v1/platform/catalogue"), []);
  const regions = useLoad(() => api<Regions>("/v1/platform/regions"), []);
  // The organisation's shared clusters this project is placed on (a namespace each), as well as the managed ones it created.
  const shared = useLoad(() => api<{ id: string; name: string; type: string; gpu_type: string; gpu_count: number; status: string }[]>("/v1/clusters"), []);
  const managedNames = new Set((list.data?.items ?? []).map((c) => c.name));
  const placed = (project.clusters ?? []).filter((pc) => !managedNames.has(pc.name)).map((pc) => ({ ...pc, info: shared.data?.find((c) => c.id === pc.id) }));
  const act = useAction(list.reload);
  const canFor = (type: string) => can(type === "slurm" ? "slurm" : "k8s", "create");
  const shapes = (cat.data?.cluster_shapes ?? []).filter((s) => canFor(s.type));
  const versions = cat.data?.kubernetes_versions;

  const [creating, setCreating] = useState(false);
  const [manage, setManage] = useState<PlatformCluster | null>(null);
  const [name, setName] = useState("train-k8s");
  const [shape, setShape] = useState("");
  const [region, setRegion] = useState("");
  const [nodes, setNodes] = useState<number | "">("");
  const [version, setVersion] = useState("");
  // The assistant's draft (docs/ASSISTANT.md) opens this sheet filled in; Create cluster commits.
  const d = useDraft("cluster", (f) => {
    if (typeof f.name === "string") setName(f.name);
    if (typeof f.shape === "string") setShape(f.shape);
    if (typeof f.region === "string") setRegion(f.region);
    setCreating(true);
  });
  const chosen = shape || shapes[0]?.id || "";
  const shapeObj = shapes.find((s) => s.id === chosen);

  const create = async () => { const r = await act.run(() => api(`/v1/platform/clusters${q}`, send("POST", { name, shape: chosen, region: region || undefined,
    version: version || undefined, nodes: nodes === "" ? undefined : nodes }))); if (r !== undefined) setCreating(false); };
  const change = (c: PlatformCluster, path: string, body?: unknown) =>
    act.run(() => api(`/v1/platform/clusters/${c.id}${path}${q}`, send(path ? "POST" : "DELETE", body)));
  const newer = (v: string) => (versions?.supported ?? []).filter((s) => s.localeCompare(v, undefined, { numeric: true }) > 0);

  return (
    <>
      <PageHeader title="Clusters" subtitle="Managed Kubernetes and Slurm clusters from the catalogue's shapes. Upgrades keep the previous version for rollback."
        actions={shapes.length > 0 && <Button icon="plus" onClick={() => setCreating(true)}>New cluster</Button>} />
      <ErrorBox error={list.error || cat.error || (creating || manage ? null : act.error)} />
      {!list.loading && placed.length > 0 && <Section title="Shared cluster this project runs on" description="The organisation's cluster where this project's deployments and jobs run, in their own namespace.">
        <Table rows={placed} caption="Shared clusters" columns={[
          { label: "Cluster", render: (c) => <><p className="font-medium text-ink">{c.name}</p><p className="text-xs text-muted">{c.info?.type ?? "kubernetes"} · shared</p></> },
          { label: "GPUs", render: (c) => c.info ? `${c.info.gpu_count} × ${c.info.gpu_type}` : "—" },
          { label: "Namespace", render: (c) => <code className="text-xs">{c.namespace}</code> },
          { label: "Status", render: (c) => c.info ? <Badge value={c.info.status} /> : "—" },
        ]} />
      </Section>}
      <Section title="Managed clusters in this project">
        {list.loading ? <Loading /> : <Table rows={list.data?.items ?? []} caption="Managed clusters" onRowClick={setManage} maxColumns={6}
          empty={<EmptyState icon="cluster" title="No managed clusters yet" text="Create managed Kubernetes or Slurm from a catalogue shape; scale, upgrade and fail over from here."
            action={shapes.length ? <Button icon="plus" onClick={() => setCreating(true)}>New cluster</Button> : undefined} />} columns={[
          { label: "Cluster", render: (c) => <><p className="font-medium text-ink">{c.name}</p><p className="text-xs text-muted">{c.shape} · {c.type}</p></> },
          { label: "Status", render: (c) => <ClusterStatus c={c} /> },
          { label: "Size", render: (c) => `${c.nodes} ${c.nodes === 1 ? "node" : "nodes"} · ${c.gpus} × ${c.gpu_type}` },
          { label: "Version", render: (c) => <>{c.version}{c.previous_version && <p className="text-xs text-muted">previous {c.previous_version}</p>}</> },
          { label: "Region", render: (c) => <>{c.region}<p className="text-xs text-muted">control plane {c.control_plane_region}</p></> },
          { label: "", render: (c) => canFor(c.type) && c.status !== "deleted" && <Button variant="secondary" onClick={() => setManage(c)}>Manage</Button> },
        ]} />}
      </Section>
      {creating && <SideSheet title="New cluster" subtitle="From a catalogue shape, in the region you choose." onClose={() => setCreating(false)}
        footer={<div className="flex justify-end gap-2"><Button variant="secondary" onClick={() => setCreating(false)}>Cancel</Button>
          <Button onClick={create} disabled={act.busy || !chosen || name.length < 2}>{act.busy ? "Creating…" : "Create cluster"}</Button></div>}>
        <ErrorBox error={act.error} />
        <DraftBanner draft={d.draft} committed={false} onDismiss={d.dismiss} commit="Create cluster" />
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name" htmlFor="cname" suggested={d.has("name")}><input id="cname" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Shape" htmlFor="cshape" suggested={d.has("shape")} hint={shapeObj && `${shapeObj.type}, ${shapeObj.gpus_per_node} × ${shapeObj.gpu_type} per node`}>
            <select id="cshape" className={inputCls} value={chosen} onChange={(e) => setShape(e.target.value)}>
              {shapes.map((s) => <option key={s.id} value={s.id}>{s.id}</option>)}</select></Field>
          <Field label="Nodes" htmlFor="cnodes" hint={shapeObj && `${shapeObj.min_nodes} to ${shapeObj.max_nodes}; default ${shapeObj.nodes}`}>
            <input id="cnodes" type="number" className={inputCls} value={nodes} placeholder={String(shapeObj?.nodes ?? "")}
              onChange={(e) => setNodes(e.target.value === "" ? "" : Number(e.target.value))} /></Field>
          <Field label="Region" htmlFor="cregion" suggested={d.has("region")}>
            <select id="cregion" className={inputCls} value={region} onChange={(e) => setRegion(e.target.value)}>
              <option value="">Default ({regions.data?.default_region ?? "…"})</option>
              {(regions.data?.regions ?? []).filter((r) => !shapeObj || r.gpu_types.includes(shapeObj.gpu_type))
                .map((r) => <option key={r.id} value={r.id}>{r.name} ({r.id})</option>)}</select></Field>
          <Field label="Kubernetes version" htmlFor="cversion">
            <select id="cversion" className={inputCls} value={version} onChange={(e) => setVersion(e.target.value)}>
              <option value="">Default ({versions?.default ?? "…"})</option>
              {(versions?.supported ?? []).map((v) => <option key={v}>{v}</option>)}</select></Field>
        </div>
      </SideSheet>}
      {manage && (() => { const c = list.data?.items.find((x) => x.id === manage.id) ?? manage; return (
        <SideSheet title={c.name} subtitle={`${c.shape} · ${c.type} · created ${when(c.created_at)}`} onClose={() => setManage(null)}>
          <ErrorBox error={act.error} />
          <KeyValue items={[["Status", <ClusterStatus key="s" c={c} />], ["Size", `${c.nodes} ${c.nodes === 1 ? "node" : "nodes"} · ${c.gpus} × ${c.gpu_type}`],
            ["Version", `${c.version}${c.previous_version ? ` (previous ${c.previous_version})` : ""}`], ["Region", `${c.region} · control plane ${c.control_plane_region}`], ["Created by", c.created_by]]} />
          {canFor(c.type) && c.status !== "deleted" && <div className="mt-6"><h3 className="mb-3 text-[13px] font-semibold">Change</h3>
            <ClusterActions c={c} busy={act.busy} newer={newer(c.version)}
            regions={(regions.data?.regions ?? []).filter((r) => r.id !== c.region && r.gpu_types.includes(c.gpu_type)).map((r) => r.id)}
            onScale={(n) => change(c, "/scale", { nodes: n })} onUpgrade={(v) => change(c, "/upgrade", { version: v })}
            onRollback={() => change(c, "/rollback")} onFailover={(r) => change(c, "/failover", { region: r })} onDelete={() => { change(c, ""); setManage(null); }} /></div>}
        </SideSheet>); })()}
    </>
  );
}

// provisioning / ready / error, with how long an operation under way still takes.
const STATUS_GROUP: Record<string, { label: string; tone: "warn" | "ok" | "bad" }> = {
  provisioning: { label: "provisioning", tone: "warn" }, scaling: { label: "scaling", tone: "warn" }, upgrading: { label: "upgrading", tone: "warn" },
  rolling_back: { label: "rolling back", tone: "warn" }, failing_over: { label: "failing over", tone: "warn" }, ready: { label: "ready", tone: "ok" },
  degraded: { label: "degraded", tone: "warn" }, upgrade_failed: { label: "error: upgrade failed", tone: "bad" }, unavailable: { label: "error: unavailable", tone: "bad" },
  failed: { label: "error", tone: "bad" },
};
export function readyIn(seconds: number | null | undefined): string {
  return seconds == null ? "" : `ready in ~${Math.max(1, Math.ceil(seconds / 60))} min`;
}
function ClusterStatus({ c }: { c: PlatformCluster }) {
  const g = STATUS_GROUP[c.status];
  return <span data-testid={`cluster-status-${c.name}`}><Badge value={c.status} tone={g?.tone} label={g?.label} />
    {c.ready_in_seconds != null && <span className="mt-0.5 block text-xs text-muted">{readyIn(c.ready_in_seconds)}</span>}</span>;
}

function ClusterActions({ c, busy, newer, regions, onScale, onUpgrade, onRollback, onFailover, onDelete }: {
  c: PlatformCluster; busy: boolean; newer: string[]; regions: string[]; onScale: (n: number) => void; onUpgrade: (v: string) => void;
  onRollback: () => void; onFailover: (r: string) => void; onDelete: () => void }) {
  const [n, setN] = useState(c.nodes);
  const [v, setV] = useState("");
  const [r, setR] = useState("");
  // The API refuses changes while the cluster is busy; these are the states each action accepts.
  const ready = c.status === "ready";
  const upgradable = ["ready", "upgrade_failed"].includes(c.status);
  const movable = ["ready", "degraded", "unavailable", "upgrade_failed"].includes(c.status);
  return (
    <div className="flex flex-col gap-2">
      <div className="flex gap-1.5">
        <label className="sr-only" htmlFor={`n-${c.id}`}>Nodes</label>
        <input id={`n-${c.id}`} type="number" min={1} className="h-8 w-20 rounded-lg border border-line px-2 text-[13px]" value={n} onChange={(e) => setN(Number(e.target.value))} />
        <Button variant="secondary" disabled={busy || !ready || n === c.nodes} onClick={() => onScale(n)}>Scale</Button>
        <label className="sr-only" htmlFor={`v-${c.id}`}>Version</label>
        <select id={`v-${c.id}`} className="h-8 min-w-0 flex-1 rounded-lg border border-line bg-white px-2 text-[13px]" value={v} onChange={(e) => setV(e.target.value)}>
          <option value="">Upgrade to…</option>{newer.map((x) => <option key={x}>{x}</option>)}</select>
        <Button variant="secondary" disabled={busy || !v || !upgradable} onClick={() => { onUpgrade(v); setV(""); }}>Upgrade</Button>
      </div>
      <div className="flex gap-1.5">
        <Button variant="secondary" disabled={busy || !upgradable || !(c.previous_version || c.status === "upgrade_failed")} onClick={onRollback}>Roll back</Button>
        <label className="sr-only" htmlFor={`r-${c.id}`}>Fail over to</label>
        <select id={`r-${c.id}`} className="h-8 min-w-0 flex-1 rounded-lg border border-line bg-white px-2 text-[13px]" value={r} onChange={(e) => setR(e.target.value)}>
          <option value="">Fail over to…</option>{regions.map((x) => <option key={x}>{x}</option>)}</select>
        <Button variant="secondary" disabled={busy || !r || !movable} onClick={() => { onFailover(r); setR(""); }}>Fail over</Button>
        <Button variant="danger" disabled={busy} onClick={onDelete}>Delete</Button>
      </div>
    </div>
  );
}
