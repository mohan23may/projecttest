"use client";
// Managed clusters (Project C: C.2 create, C.7 upgrade and rollback, C.12 regions and fail-over).
import { useState } from "react";
import { api, qs } from "@/lib/api";
import { when } from "@/lib/format";
import { Catalogue, PlatformCluster, Regions, send } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, ErrorBox, Field, inputCls, Loading, PageHeader, Section, Table } from "@/components/ui";

export default function Clusters() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const list = useLoad(() => api<{ items: PlatformCluster[] }>(`/v1/platform/clusters${q}`), [q]);
  const cat = useLoad(() => api<Catalogue>("/v1/platform/catalogue"), []);
  const regions = useLoad(() => api<Regions>("/v1/platform/regions"), []);
  const act = useAction(list.reload);
  const canFor = (type: string) => can(type === "slurm" ? "slurm" : "k8s", "create");
  const shapes = (cat.data?.cluster_shapes ?? []).filter((s) => canFor(s.type));
  const versions = cat.data?.kubernetes_versions;

  const [name, setName] = useState("train-k8s");
  const [shape, setShape] = useState("");
  const [region, setRegion] = useState("");
  const [nodes, setNodes] = useState<number | "">("");
  const [version, setVersion] = useState("");
  const chosen = shape || shapes[0]?.id || "";
  const shapeObj = shapes.find((s) => s.id === chosen);

  const create = () => act.run(() => api(`/v1/platform/clusters${q}`, send("POST", { name, shape: chosen, region: region || undefined,
    version: version || undefined, nodes: nodes === "" ? undefined : nodes })));
  const change = (c: PlatformCluster, path: string, body?: unknown) =>
    act.run(() => api(`/v1/platform/clusters/${c.id}${path}${q}`, send(path ? "POST" : "DELETE", body)));
  const newer = (v: string) => (versions?.supported ?? []).filter((s) => s.localeCompare(v, undefined, { numeric: true }) > 0);

  return (
    <>
      <PageHeader title="Clusters" subtitle="Managed Kubernetes and Slurm clusters from the catalogue's shapes. Upgrades keep the previous version for rollback." />
      <ErrorBox error={list.error || cat.error || act.error} />
      {shapes.length > 0 && <Card className="mb-6">
        <h2 className="mb-3 text-base font-semibold">Create a cluster</h2>
        <div className="grid gap-4 sm:grid-cols-3 lg:grid-cols-5">
          <Field label="Name" htmlFor="cname"><input id="cname" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Shape" htmlFor="cshape" hint={shapeObj && `${shapeObj.type}, ${shapeObj.gpus_per_node} × ${shapeObj.gpu_type} per node`}>
            <select id="cshape" className={inputCls} value={chosen} onChange={(e) => setShape(e.target.value)}>
              {shapes.map((s) => <option key={s.id} value={s.id}>{s.id}</option>)}</select></Field>
          <Field label="Nodes" htmlFor="cnodes" hint={shapeObj && `${shapeObj.min_nodes} to ${shapeObj.max_nodes}; default ${shapeObj.nodes}`}>
            <input id="cnodes" type="number" className={inputCls} value={nodes} placeholder={String(shapeObj?.nodes ?? "")}
              onChange={(e) => setNodes(e.target.value === "" ? "" : Number(e.target.value))} /></Field>
          <Field label="Region" htmlFor="cregion">
            <select id="cregion" className={inputCls} value={region} onChange={(e) => setRegion(e.target.value)}>
              <option value="">Default ({regions.data?.default_region ?? "…"})</option>
              {(regions.data?.regions ?? []).filter((r) => !shapeObj || r.gpu_types.includes(shapeObj.gpu_type))
                .map((r) => <option key={r.id} value={r.id}>{r.name} ({r.id})</option>)}</select></Field>
          <Field label="Kubernetes version" htmlFor="cversion">
            <select id="cversion" className={inputCls} value={version} onChange={(e) => setVersion(e.target.value)}>
              <option value="">Default ({versions?.default ?? "…"})</option>
              {(versions?.supported ?? []).map((v) => <option key={v}>{v}</option>)}</select></Field>
        </div>
        <div className="mt-3"><Button onClick={create} disabled={act.busy || !chosen || name.length < 2}>Create cluster</Button></div>
      </Card>}
      <Section title="Clusters in this project">
        {list.loading ? <Loading /> : <Table rows={list.data?.items ?? []} caption="Clusters" empty="No clusters in this project." columns={[
          { label: "Cluster", render: (c) => <><p className="font-medium">{c.name}</p><p className="text-xs text-muted">{c.shape} · {c.type}</p></> },
          { label: "Size", render: (c) => `${c.nodes} nodes · ${c.gpus} × ${c.gpu_type}` },
          { label: "Version", render: (c) => <>{c.version}{c.previous_version && <p className="text-xs text-muted">previous {c.previous_version}</p>}</> },
          { label: "Region", render: (c) => <>{c.region}<p className="text-xs text-muted">control plane {c.control_plane_region}</p></> },
          { label: "Status", render: (c) => <Badge value={c.status} /> },
          { label: "Created", render: (c) => when(c.created_at) },
          { label: "", render: (c) => canFor(c.type) && c.status !== "deleted" && <ClusterActions c={c} busy={act.busy} newer={newer(c.version)}
            regions={(regions.data?.regions ?? []).filter((r) => r.id !== c.region && r.gpu_types.includes(c.gpu_type)).map((r) => r.id)}
            onScale={(n) => change(c, "/scale", { nodes: n })} onUpgrade={(v) => change(c, "/upgrade", { version: v })}
            onRollback={() => change(c, "/rollback")} onFailover={(r) => change(c, "/failover", { region: r })} onDelete={() => change(c, "")} /> },
        ]} />}
      </Section>
    </>
  );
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
    <div className="flex min-w-72 flex-col gap-1.5">
      <div className="flex gap-1.5">
        <label className="sr-only" htmlFor={`n-${c.id}`}>Nodes</label>
        <input id={`n-${c.id}`} type="number" min={1} className="w-16 rounded-md border border-line px-2 py-1 text-sm" value={n} onChange={(e) => setN(Number(e.target.value))} />
        <Button variant="secondary" disabled={busy || !ready || n === c.nodes} onClick={() => onScale(n)}>Scale</Button>
        <label className="sr-only" htmlFor={`v-${c.id}`}>Version</label>
        <select id={`v-${c.id}`} className="rounded-md border border-line px-2 py-1 text-sm" value={v} onChange={(e) => setV(e.target.value)}>
          <option value="">Upgrade to…</option>{newer.map((x) => <option key={x}>{x}</option>)}</select>
        <Button variant="secondary" disabled={busy || !v || !upgradable} onClick={() => { onUpgrade(v); setV(""); }}>Upgrade</Button>
      </div>
      <div className="flex gap-1.5">
        <Button variant="secondary" disabled={busy || !upgradable || !(c.previous_version || c.status === "upgrade_failed")} onClick={onRollback}>Roll back</Button>
        <label className="sr-only" htmlFor={`r-${c.id}`}>Fail over to</label>
        <select id={`r-${c.id}`} className="rounded-md border border-line px-2 py-1 text-sm" value={r} onChange={(e) => setR(e.target.value)}>
          <option value="">Fail over to…</option>{regions.map((x) => <option key={x}>{x}</option>)}</select>
        <Button variant="secondary" disabled={busy || !r || !movable} onClick={() => { onFailover(r); setR(""); }}>Fail over</Button>
        <Button variant="danger" disabled={busy} onClick={onDelete}>Delete</Button>
      </div>
    </div>
  );
}
