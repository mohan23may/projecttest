"use client";
// LoRA adapters loaded on a shared base deployment (A1.21). Each adapter is called as `<endpoint model>:<name>`.
import { useState } from "react";
import { api, Endpoint, Page, qs } from "@/lib/api";
import { when } from "@/lib/format";
import { LoraAdapter, RegistryVersion, send } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, ErrorBox, Field, inputCls, Loading, PageHeader, Section, Table } from "@/components/ui";

export default function Adapters() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const list = useLoad(() => api<{ items: LoraAdapter[] }>(`/v1/inference/adapters${q}`), [q]);
  const endpoints = useLoad(() => api<Page<Endpoint>>(`/v1/endpoints${q}`), [q]);
  const versions = useLoad(() => can("models") ? api<Page<RegistryVersion>>(`/v1/workloads/registry/versions${qs({ project_id: project.id, limit: 100 })}`)
    : Promise.resolve(null), [project.id]);
  const act = useAction(list.reload);
  const canCreate = can("inference", "create");
  const bases = (endpoints.data?.items ?? []).filter((e) => e.type === "dedicated" && e.routes.length > 0);
  const loras = (versions.data?.items ?? []).filter((v) => v.kind === "lora");
  const [ep, setEp] = useState("");
  const [ver, setVer] = useState("");
  const [name, setName] = useState("support-tone");
  const chosenEp = ep || bases[0]?.id || "";
  const chosenVer = ver || loras[0]?.id || "";
  const epName = (id: string) => endpoints.data?.items.find((e) => e.id === id)?.name ?? id;

  return (
    <>
      <PageHeader title="LoRA adapters" subtitle="Many fine-tuned adapters on one base deployment. The adapter must be for the base model the endpoint serves." />
      <ErrorBox error={list.error || endpoints.error || act.error} />
      {canCreate && <Card className="mb-6">
        <h2 className="mb-3 text-base font-semibold">Load an adapter</h2>
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Base deployment" htmlFor="aep" hint="Dedicated endpoints with a model deployed.">
            <select id="aep" className={inputCls} value={chosenEp} onChange={(e) => setEp(e.target.value)}>
              {bases.map((e) => <option key={e.id} value={e.id}>{e.name} ({e.routes.map((r) => r.model_name).join(", ")})</option>)}</select></Field>
          <Field label="LoRA version" htmlFor="aver">
            <select id="aver" className={inputCls} value={chosenVer} onChange={(e) => setVer(e.target.value)}>
              {loras.map((v) => <option key={v.id} value={v.id}>{v.model_name} v{v.version} ({v.stage})</option>)}</select></Field>
          <Field label="Adapter name" htmlFor="aname"><input id="aname" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field>
        </div>
        <div className="mt-3"><Button disabled={act.busy || !chosenEp || !chosenVer || name.length < 2}
          onClick={() => act.run(() => api(`/v1/inference/adapters${q}`, send("POST", { endpoint_id: chosenEp, model_version_id: chosenVer, name })))}>Load adapter</Button></div>
      </Card>}
      <Section title="Loaded adapters">
        {list.loading ? <Loading /> : <Table rows={list.data?.items ?? []} caption="Adapters" empty="No adapters loaded." columns={[
          { label: "Call as model", render: (a) => <code className="text-xs font-semibold">{a.model}</code> },
          { label: "Endpoint", render: (a) => epName(a.endpoint_id) },
          { label: "Version", render: (a) => a.version ? `v${a.version}` : "–" },
          { label: "Status", render: (a) => <Badge value={a.status} /> },
          { label: "Loaded", render: (a) => `${when(a.created_at)} by ${a.created_by}` },
          { label: "", render: (a) => canCreate && <Button variant="danger" disabled={act.busy}
            onClick={() => act.run(() => api(`/v1/inference/adapters/${a.id}${q}`, send("DELETE")))}>Unload</Button> },
        ]} />}
      </Section>
    </>
  );
}
