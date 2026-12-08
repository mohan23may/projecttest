"use client";
// GPU instances (Project C: C.4 containers and VMs, whole and fractional GPUs; C.8 on-demand, reserved and preemptible).
import { useState } from "react";
import { api, qs } from "@/lib/api";
import { when } from "@/lib/format";
import { Catalogue, Instance, Regions, send, Sku } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, ErrorBox, Field, inputCls, Loading, PageHeader, Section, Table } from "@/components/ui";

const PRICING = [["on_demand", "On demand"], ["reserved", "Reserved (needs a reservation)"], ["preemptible", "Preemptible (can be reclaimed)"]];
const gpuLabel = (s: Sku) => s.gpu_fraction && s.gpu_fraction < 1 ? `${s.gpu_fraction} × ${s.gpu_type} (fractional)` : `${s.gpus} × ${s.gpu_type}`;

export default function Instances() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const list = useLoad(() => api<{ items: Instance[] }>(`/v1/platform/instances${q}`), [q]);
  const cat = useLoad(() => api<Catalogue>("/v1/platform/catalogue"), []);
  const regions = useLoad(() => api<Regions>("/v1/platform/regions"), []);
  const act = useAction(list.reload);
  const canCreate = can("gpu_instances", "create");
  const skus = (cat.data?.skus ?? []).filter((s) => ["gpu_instance", "vm_instance"].includes(s.product));
  const [name, setName] = useState("notebook-gpu");
  const [sku, setSku] = useState("");
  const [region, setRegion] = useState("");
  const chosen = skus.find((s) => s.id === sku) ?? skus[0];

  const launch = () => chosen && act.run(() => api(`/v1/platform/instances${q}`, send("POST", { name, sku_id: chosen.id, region: region || undefined })));

  return (
    <>
      <PageHeader title="GPU instances" subtitle="Containers and VMs with whole or fractional GPUs. Preemptible instances may be stopped to free capacity." />
      <ErrorBox error={list.error || cat.error || act.error} />
      {canCreate && <Card className="mb-6">
        <h2 className="mb-3 text-base font-semibold">Launch an instance</h2>
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Name" htmlFor="iname"><input id="iname" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="SKU" htmlFor="isku" hint={chosen && `${chosen.kind}, ${gpuLabel(chosen)}, ${chosen.list_price} ${cat.data?.currency}/${chosen.unit}${chosen.status === "preview" ? ", preview" : ""}`}>
            <select id="isku" className={inputCls} value={chosen?.id ?? ""} onChange={(e) => setSku(e.target.value)}>
              {PRICING.map(([p, label]) => <optgroup key={p} label={label}>
                {skus.filter((s) => s.pricing === p).map((s) => <option key={s.id} value={s.id}>{s.id} · {gpuLabel(s)}</option>)}</optgroup>)}
            </select></Field>
          <Field label="Region" htmlFor="iregion">
            <select id="iregion" className={inputCls} value={region} onChange={(e) => setRegion(e.target.value)}>
              <option value="">Default ({regions.data?.default_region ?? "…"})</option>
              {(chosen?.regions ?? []).map((r) => <option key={r}>{r}</option>)}</select></Field>
        </div>
        <div className="mt-3"><Button onClick={launch} disabled={act.busy || !chosen || name.length < 2}>Launch</Button></div>
      </Card>}
      <Section title="Instances">
        {list.loading ? <Loading /> : <Table rows={list.data?.items ?? []} caption="GPU instances" empty="No instances in this project." columns={[
          { label: "Instance", render: (i) => <><p className="font-medium">{i.name}</p><code className="text-xs text-muted">{i.sku_id}</code></> },
          { label: "Kind", render: (i) => i.kind },
          { label: "GPUs", render: (i) => `${i.gpus} × ${i.gpu_type}`, align: "right" },
          { label: "Pricing", render: (i) => <Badge value={i.pricing} /> },
          { label: "Region", render: (i) => i.region },
          { label: "Status", render: (i) => <Badge value={i.status} /> },
          { label: "Launched", render: (i) => i.launched_at ? when(i.launched_at) : "–" },
          { label: "", render: (i) => canCreate && i.status === "running" && <Button variant="danger" disabled={act.busy}
            onClick={() => act.run(() => api(`/v1/platform/instances/${i.id}${q}`, send("DELETE")))}>Release</Button> },
        ]} />}
      </Section>
    </>
  );
}
