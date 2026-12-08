"use client";
import Link from "next/link";
import { useState } from "react";
import { api, Endpoint, Model, Page, qs, Version } from "@/lib/api";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, ErrorBox, Field, inputCls, Loading, PageHeader, Table } from "@/components/ui";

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
  const [name, setName] = useState("assistant");
  const [gpu, setGpu] = useState("H200");
  const [target, setTarget] = useState<string>("");
  const [version, setVersion] = useState("");
  const [strategy, setStrategy] = useState("replace");
  const [busy, setBusy] = useState(false);
  const canCreate = can("inference", "create");
  const items = data?.items ?? [];
  const chosenEndpoint = target || items[0]?.id || "";
  const chosenVersion = version || versions.data?.[0]?.id || "";

  const run = async (f: () => Promise<unknown>) => {
    setBusy(true);
    try { await f(); setErr(null); reload(); } catch (e) { setErr(e); }
    setBusy(false);
  };
  const create = () => run(async () => {
    const ep = await api<Endpoint>(`/v1/endpoints${q}`, { method: "POST", body: JSON.stringify({ name, gpu_type: gpu, min_replicas: 1, max_replicas: 1 }) });
    setTarget(ep.id);
  });
  const deploy = () => run(() => api(`/v1/endpoints/${chosenEndpoint}/deploy${q}`, { method: "POST",
    body: JSON.stringify({ model_version_id: chosenVersion, strategy, ...(strategy === "canary" ? { traffic_percent: 10 } : {}) }) }));
  const act = (id: string, action: "promote" | "rollback") => run(() => api(`/v1/endpoints/${id}/${action}${q}`, { method: "POST" }));
  const remove = (id: string) => run(() => api(`/v1/endpoints/${id}${q}`, { method: "DELETE" }));

  return (
    <>
      <PageHeader title="Endpoints" subtitle="Routes and traffic split. Customers call the gateway with the model name shown." />
      <ErrorBox error={error || err || versions.error} />
      {canCreate && <div className="mb-6 grid gap-4 lg:grid-cols-2">
        <Card>
          <h2 className="mb-3 text-base font-semibold">1. Create an endpoint</h2>
          <div className="grid gap-4 sm:grid-cols-[2fr_1fr]">
            <Field label="Name" htmlFor="epname" hint="Lower case, digits and dashes.">
              <input id="epname" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field>
            <Field label="GPU" htmlFor="epgpu" hint="1 replica.">
              <select id="epgpu" className={inputCls} value={gpu} onChange={(e) => setGpu(e.target.value)}>
                {["H200", "H100", "B200"].map((g) => <option key={g}>{g}</option>)}</select></Field>
          </div>
          <div className="mt-3"><Button onClick={create} disabled={busy || name.length < 2}>Create endpoint</Button></div>
        </Card>
        <Card>
          <h2 className="mb-3 text-base font-semibold">2. Deploy a model version</h2>
          <div className="grid gap-4">
            <Field label="Endpoint" htmlFor="eptarget">
              <select id="eptarget" className={inputCls} value={chosenEndpoint} onChange={(e) => setTarget(e.target.value)}>
                {items.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select></Field>
            <Field label="Approved version" htmlFor="epversion" hint={<>Only approved versions deploy. Approve on the <Link className="text-teal underline" href={`/p/${project.id}/models`}>Models</Link> page.</>}>
              <select id="epversion" className={inputCls} value={chosenVersion} onChange={(e) => setVersion(e.target.value)}>
                {(versions.data ?? []).map((v) => <option key={v.id} value={v.id}>{v.label}</option>)}</select></Field>
            <Field label="Strategy" htmlFor="epstrategy" hint="Canary sends 10% of traffic to the new version until you promote it.">
              <select id="epstrategy" className={inputCls} value={strategy} onChange={(e) => setStrategy(e.target.value)}>
                <option value="replace">Replace (100%)</option><option value="canary">Canary (10%)</option></select></Field>
          </div>
          <div className="mt-3"><Button onClick={deploy} disabled={busy || !chosenEndpoint || !chosenVersion}>Deploy</Button></div>
        </Card>
      </div>}
      {loading ? <Loading /> : <Table rows={items} caption="Endpoints" columns={[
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
        { label: "", render: (e) => canCreate && (
          <div className="flex flex-wrap gap-1.5">
            {e.routes.length > 0 && <Link className="rounded-md border border-line px-3 py-1.5 text-sm font-medium hover:border-teal" href={`/p/${project.id}/playground`}>Chat</Link>}
            {e.canary && <Button onClick={() => act(e.id, "promote")}>Promote</Button>}
            {e.canary && <Button variant="secondary" onClick={() => act(e.id, "rollback")}>Roll back</Button>}
            <Button variant="danger" onClick={() => remove(e.id)} disabled={busy}>Delete</Button>
          </div>) },
      ]} />}
    </>
  );
}
