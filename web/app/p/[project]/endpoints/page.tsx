"use client";
import { useState } from "react";
import { api, Endpoint, Model, Page, qs, Version } from "@/lib/api";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, EmptyState, ErrorBox, Field, inputCls, LinkButton, Loading, PageHeader, SideSheet, Table, TextLink } from "@/components/ui";

type Deployable = { id: string; label: string };

// Approved or live versions: the newest versions of your own models, and the catalogue's base models.
async function deployable(projectId: string): Promise<Deployable[]> {
  const q = { project_id: projectId };
  const models = (await api<Page<Model>>(`/v1/models${qs({ ...q, limit: 100 })}`)).items;
  const out: Deployable[] = [];
  for (const m of models.filter((m) => m.source !== "catalogue")) {
    const vs = (await api<Page<Version>>(`/v1/models/${m.id}/versions${qs(q)}`)).items;
    for (const v of vs.filter((v) => ["approved", "live", "canary"].includes(v.stage)))
      out.push({ id: v.id, label: `${m.name} v${v.version} (fine-tuned from ${m.base_model}, ${v.stage})` });
  }
  for (const m of models.filter((m) => m.source === "catalogue" && m.latest_version && ["approved", "live"].includes(m.latest_version.stage)))
    out.push({ id: m.latest_version!.id, label: `${m.name} (base model)` });
  return out;
}

export default function Endpoints() {
  const { project, can } = useProject();
  const [err, setErr] = useState<unknown>(null);
  const q = qs({ project_id: project.id });
  const { data, error, loading, reload } = useLoad(() => api<Page<Endpoint>>(`/v1/endpoints${q}`), [q]);
  const versions = useLoad(() => deployable(project.id), [project.id]);
  const [sheet, setSheet] = useState<"create" | { deploy: string } | null>(null);
  const [name, setName] = useState("assistant");
  const [gpu, setGpu] = useState("H200");
  const [version, setVersion] = useState("");
  const [strategy, setStrategy] = useState("replace");
  const [busy, setBusy] = useState(false);
  const canCreate = can("inference", "create");
  const items = data?.items ?? [];
  const chosenVersion = version || versions.data?.[0]?.id || "";

  const run = async (f: () => Promise<unknown>) => {
    setBusy(true);
    try { await f(); setErr(null); reload(); setBusy(false); return true; } catch (e) { setErr(e); setBusy(false); return false; }
  };
  const create = async () => {
    let id = "";
    if (await run(async () => { id = (await api<Endpoint>(`/v1/endpoints${q}`, { method: "POST", body: JSON.stringify({ name, gpu_type: gpu, min_replicas: 1, max_replicas: 1 }) })).id; }))
      setSheet({ deploy: id });
  };
  const deploy = async (endpoint: string) => {
    if (await run(() => api(`/v1/endpoints/${endpoint}/deploy${q}`, { method: "POST",
      body: JSON.stringify({ model_version_id: chosenVersion, strategy, ...(strategy === "canary" ? { traffic_percent: 10 } : {}) }) }))) setSheet(null);
  };
  const act = (id: string, action: "promote" | "rollback") => run(() => api(`/v1/endpoints/${id}/${action}${q}`, { method: "POST" }));
  const remove = (id: string) => run(() => api(`/v1/endpoints/${id}${q}`, { method: "DELETE" }));
  const target = sheet && sheet !== "create" ? items.find((e) => e.id === sheet.deploy) : undefined;

  return (
    <>
      <PageHeader title="Endpoints" subtitle="Routes and traffic split. Customers call the gateway with the model name shown."
        actions={canCreate && <Button icon="plus" onClick={() => { setErr(null); setSheet("create"); }}>New endpoint</Button>} />
      <ErrorBox error={error || (sheet ? null : err) || versions.error} />
      {loading ? <Loading /> : <Table rows={items} caption="Endpoints"
        empty={<EmptyState icon="deploy" title="No endpoints yet" text="An endpoint serves approved model versions on dedicated GPUs or the serverless pool, with a canary split."
          action={canCreate ? <Button icon="plus" onClick={() => setSheet("create")}>New endpoint</Button> : undefined} />}
        columns={[
          { label: "Endpoint", render: (e) => <><p className="font-medium text-ink">{e.name}</p><code className="text-[11px] text-muted">{e.model}</code></> },
          { label: "Type", render: (e) => <><p>{e.type}{e.gpu_type ? ` · ${e.gpu_type}` : ""}</p><p className="text-xs text-muted">{e.type === "serverless" ? "shared pool" : `${e.min_replicas}–${e.max_replicas} replicas · ${e.routing}`}</p></> },
          { label: "Status", render: (e) => <Badge value={e.status} /> },
          { label: "Traffic", render: (e) => e.routes.length ? (
            <div className="min-w-44">
              <div className="flex h-2 overflow-hidden rounded-full bg-grid" aria-hidden>
                {e.routes.map((r) => <span key={r.model_version_id} style={{ width: `${r.traffic_percent}%` }}
                  className={`${r.role === "canary" ? "bg-amber-500" : "bg-mark"} border-r-2 border-white last:border-0`} />)}
              </div>
              <ul className="mt-1.5 text-xs">{e.routes.map((r) => <li key={r.model_version_id} className="text-body">
                <span className={`mr-1 inline-block h-2 w-2 rounded-sm ${r.role === "canary" ? "bg-amber-500" : "bg-mark"}`} />
                {r.model_name} v{r.version} · {r.traffic_percent}% <span className="text-muted">{r.role}</span></li>)}</ul>
            </div>) : <span className="text-xs text-muted">Nothing deployed</span> },
          { label: "", render: (e) => (
            <div className="flex flex-wrap gap-1.5">
              {e.routes.length > 0 && <LinkButton variant="secondary" href={`/p/${project.id}/playground?model=${encodeURIComponent(e.model)}`}>Try</LinkButton>}
              {canCreate && e.canary && <Button onClick={() => act(e.id, "promote")}>Promote</Button>}
              {canCreate && e.canary && <Button variant="secondary" onClick={() => act(e.id, "rollback")}>Roll back</Button>}
              {canCreate && !e.canary && <Button variant="secondary" onClick={() => { setErr(null); setSheet({ deploy: e.id }); }}>Deploy</Button>}
              {canCreate && <Button variant="ghost" onClick={() => remove(e.id)} disabled={busy}>Delete</Button>}
            </div>) },
        ]} />}
      {sheet === "create" && <SideSheet title="New endpoint" subtitle="One replica to start; deploy an approved version next." onClose={() => setSheet(null)}
        footer={<div className="flex justify-end gap-2"><Button variant="secondary" onClick={() => setSheet(null)}>Cancel</Button>
          <Button onClick={create} disabled={busy || name.length < 2}>{busy ? "Creating…" : "Create endpoint"}</Button></div>}>
        <ErrorBox error={err} />
        <div className="space-y-4">
          <Field label="Name" htmlFor="epname" hint="Lower case, digits and dashes. Clients call it as project/name.">
            <input id="epname" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="GPU" htmlFor="epgpu" hint="Counted against the project's GPU quota.">
            <select id="epgpu" className={inputCls} value={gpu} onChange={(e) => setGpu(e.target.value)}>
              {["H200", "H100", "B200"].map((g) => <option key={g}>{g}</option>)}</select></Field>
          <p className="text-xs text-muted">For tiers, sizing and autoscaling, use <TextLink href={`/p/${project.id}/deployments?tab=new`}>New deployment</TextLink> instead.</p>
        </div>
      </SideSheet>}
      {sheet && sheet !== "create" && <SideSheet title={`Deploy to ${target?.name ?? "endpoint"}`} subtitle="Only approved versions deploy." onClose={() => setSheet(null)}
        footer={<div className="flex justify-end gap-2"><Button variant="secondary" onClick={() => setSheet(null)}>Cancel</Button>
          <Button onClick={() => deploy(sheet.deploy)} disabled={busy || !chosenVersion}>{busy ? "Deploying…" : "Deploy"}</Button></div>}>
        <ErrorBox error={err} />
        <div className="space-y-4">
          <Field label="Approved version" htmlFor="epversion" hint={<>Approve a version in the <TextLink href={`/p/${project.id}/registry`}>model registry</TextLink> first.</>}>
            <select id="epversion" className={inputCls} value={chosenVersion} onChange={(e) => setVersion(e.target.value)}>
              {(versions.data ?? []).map((v) => <option key={v.id} value={v.id}>{v.label}</option>)}</select></Field>
          <Field label="Strategy" htmlFor="epstrategy" hint="Canary sends 10% of traffic to the new version until you promote it.">
            <select id="epstrategy" className={inputCls} value={strategy} onChange={(e) => setStrategy(e.target.value)}>
              <option value="replace">Replace (100%)</option><option value="canary">Canary (10%)</option></select></Field>
        </div>
      </SideSheet>}
    </>
  );
}
