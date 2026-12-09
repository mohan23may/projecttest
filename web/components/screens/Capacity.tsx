"use client";
// Tenant quotas and capacity reservations (Project C: C.3). Organisation admins only; the API refuses anyone else.
import { useState } from "react";
import { api } from "@/lib/api";
import { day } from "@/lib/format";
import { Capacity, Regions, Reservation, send } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, ErrorBox, Field, inputCls, Loading, PageHeader, Section, StatTile, Table } from "@/components/ui";
import { DraftBanner } from "@/components/Assistant";
import { useDraft } from "@/lib/assistant";
import { monthFrom, monthLabel } from "@/lib/capacity";

export default function CapacityPage() {
  const cap = useLoad(() => api<Capacity>("/v1/platform/capacity"), []);
  const res = useLoad(() => api<{ items: Reservation[] }>("/v1/platform/reservations"), []);
  const regions = useLoad(() => api<Regions>("/v1/platform/regions"), []);
  const act = useAction(() => { cap.reload(); res.reload(); });
  const [region, setRegion] = useState("");
  const [gpu, setGpu] = useState("H100");
  const [gpus, setGpus] = useState(8);
  const [months, setMonths] = useState(3);
  const [start, setStart] = useState("");
  // The assistant's draft (docs/ASSISTANT.md): fills the form; Reserve still commits.
  const d = useDraft("reservation", (f) => {
    if (typeof f.region === "string") setRegion(f.region);
    if (typeof f.gpu_type === "string") setGpu(f.gpu_type);
    if (typeof f.gpus === "number") setGpus(f.gpus);
    if (typeof f.months === "number") setMonths(f.months);
    if (typeof f.start_month === "string") setStart(f.start_month === monthFrom(0) ? "" : f.start_month);
  });
  const r = regions.data?.regions.find((x) => x.id === (region || regions.data?.default_region));

  const reserve = () => act.run(() => api("/v1/platform/reservations", send("POST", { region: region || undefined, gpu_type: gpu, gpus, months, start_month: start || undefined })));
  const quotas = Object.entries(cap.data?.quotas_by_gpu_type ?? {});

  return (
    <>
      <PageHeader title="Quotas and reservations" subtitle="Your organisation's GPU quota and what it holds in each region. Other tenants' holdings are never shown." />
      <ErrorBox error={cap.error || res.error || act.error} />
      {cap.loading ? <Loading /> : cap.data && <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-4">
        <StatTile label="GPU quota" value={cap.data.gpu_quota_total} note="Across all projects" />
        <StatTile label="GPUs held" value={cap.data.held_total} note="Reserved, in use and preemptible" />
        <StatTile label="Quota by GPU type" value={quotas.length ? quotas.map(([k, v]) => `${k} ${v}`).join(" · ") : "none set"} note="Set by the platform at order time" />
        <StatTile label="Reservations" value={(res.data?.items ?? []).filter((x) => x.status === "active").length} note="Active" />
      </div>}
      <Section title="Holdings by region">
        {cap.loading ? <Loading /> : <Table rows={cap.data?.pools ?? []} caption="Holdings by region" empty="Nothing held yet." columns={[
          { label: "Region", render: (p) => p.region },
          { label: "GPU type", render: (p) => p.gpu_type },
          { label: "Reserved", render: (p) => p.reserved, align: "right" },
          { label: "In use", render: (p) => p.in_use, align: "right" },
          { label: "Preemptible", render: (p) => p.preemptible, align: "right" },
          { label: "Held", render: (p) => p.held, align: "right" },
        ]} />}
      </Section>
      <Card className="mb-6">
        <h2 id="reservation-create" className="mb-3 text-base font-semibold">Reserve capacity</h2>
        <DraftBanner draft={d.draft} committed={d.committed} onDismiss={d.dismiss} commit="Reserve" />
        <div className="grid gap-4 sm:grid-cols-5">
          <Field label="Region" htmlFor="rregion" suggested={d.has("region")}>
            <select id="rregion" className={inputCls} value={region} onChange={(e) => setRegion(e.target.value)}>
              <option value="">Default ({regions.data?.default_region ?? "…"})</option>
              {(regions.data?.regions ?? []).map((x) => <option key={x.id} value={x.id}>{x.name} ({x.id})</option>)}</select></Field>
          <Field label="GPU type" htmlFor="rgpu" suggested={d.has("gpu_type")}>
            <select id="rgpu" className={inputCls} value={gpu} onChange={(e) => setGpu(e.target.value)}>
              {(r?.gpu_types ?? ["H100", "H200"]).map((g) => <option key={g}>{g}</option>)}</select></Field>
          <Field label="GPUs" htmlFor="rgpus" suggested={d.has("gpus")}><input id="rgpus" type="number" min={1} className={inputCls} value={gpus} onChange={(e) => setGpus(Number(e.target.value))} /></Field>
          <Field label="Months" htmlFor="rmonths" suggested={d.has("months")}><input id="rmonths" type="number" min={1} max={12} className={inputCls} value={months} onChange={(e) => setMonths(Number(e.target.value))} /></Field>
          <Field label="Starts" htmlFor="rstart" suggested={d.has("start_month")}>
            <select id="rstart" className={inputCls} value={start} onChange={(e) => setStart(e.target.value)}>
              <option value="">Now</option>
              {Array.from({ length: 12 }, (_, k) => monthFrom(k + 1)).map((m) => <option key={m} value={m}>1 {monthLabel(m)}</option>)}</select></Field>
        </div>
        <div className="mt-3"><Button onClick={reserve} disabled={act.busy || gpus < 1}>Reserve</Button></div>
      </Card>
      <Section title="Reservations">
        {res.loading ? <Loading /> : <Table rows={res.data?.items ?? []} caption="Reservations" empty="No reservations." columns={[
          { label: "Region", render: (x) => x.region },
          { label: "GPUs", render: (x) => `${x.gpus} × ${x.gpu_type}` },
          { label: "Term", render: (x) => `${x.months} months` },
          { label: "Period", render: (x) => `${day(x.starts_at.slice(0, 10))} – ${day(x.ends_at.slice(0, 10))}` },
          { label: "Status", render: (x) => <Badge value={x.status} /> },
          { label: "By", render: (x) => x.created_by },
        ]} />}
      </Section>
    </>
  );
}
