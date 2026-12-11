"use client";
// Bare metal self-service (Project B: B.4 images, B.5 acceptance, B.6 sanitisation, B.7 self-service, B.9 break-fix).
import { useState } from "react";
import { api, Page, qs } from "@/lib/api";
import { when } from "@/lib/format";
import { BmAcceptance, BmAllocation, BmAllocationDetail, BmImage, BmSanitisation, BmTicket, send, Verify } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, Code, EmptyState, ErrorBox, Field, inputCls, Loading, PageHeader, Section, SideSheet, Table } from "@/components/ui";

const GPU_TYPES = ["H200", "H100", "B200"];

export default function BareMetal() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const list = useLoad(() => api<Page<BmAllocation>>(`/v1/bare-metal${q}`), [q]);
  const images = useLoad(() => api<{ items: BmImage[] }>(`/v1/bare-metal/images${q}`), [q]);
  const tickets = useLoad(() => api<Page<BmTicket>>(`/v1/bare-metal/tickets${q}`), [q]);
  const network = useLoad(() => api<{ network: { vni: number; vlan: number; ib_partition_key: string } | null }>(`/v1/bare-metal/network${q}`), [q]);
  const [selected, setSelected] = useState<string | null>(null);
  const [ordering, setOrdering] = useState(false);
  const reloadAll = () => { list.reload(); tickets.reload(); network.reload(); };
  const act = useAction(reloadAll);
  const canCreate = can("bare_metal", "create");

  const [name, setName] = useState("train-pool");
  const [gpu, setGpu] = useState("H100");
  const [nodes, setNodes] = useState(1);
  const [image, setImage] = useState("");
  const [term, setTerm] = useState("on_demand");
  const [months, setMonths] = useState(12);
  const usable = (images.data?.items ?? []).filter((i) => i.scan_status === "passed" && i.supported_server_types.some((t) => t.includes(gpu)));

  const order = () => act.run(async () => {
    const a = await api<BmAllocation>(`/v1/bare-metal${q}`, send("POST", { name, gpu_type: gpu, nodes, image_id: image || undefined, term,
      term_months: term === "on_demand" ? 0 : months }));
    setSelected(a.id); setOrdering(false);
  });

  return (
    <>
      <PageHeader title="Bare metal" subtitle="Whole GPU servers on your own network overlay. Billed per node-hour from acceptance; you control the operating system."
        actions={canCreate && <Button icon="plus" onClick={() => setOrdering(true)}>Order servers</Button>} />
      <ErrorBox error={list.error || images.error || (ordering ? null : act.error)} />
      <Section title="Allocations">
        {list.loading ? <Loading /> : <Table rows={list.data?.items ?? []} caption="Bare-metal allocations" onRowClick={(a) => setSelected(a.id)}
          empty={<EmptyState icon="server" title="No servers yet" text="Order whole GPU nodes with a hardened or your own image. They join your private network overlay."
            action={canCreate ? <Button icon="plus" onClick={() => setOrdering(true)}>Order servers</Button> : undefined} />} columns={[
          { label: "Name", render: (a) => <><p className="font-medium text-ink">{a.name}</p><p className="text-xs text-muted">{when(a.created_at)} · {a.created_by}</p></> },
          { label: "SKU", render: (a) => <><code className="text-xs">{a.sku}</code><p className="text-xs text-muted">{a.nodes} node{a.nodes > 1 ? "s" : ""} · {a.gpus} GPUs</p></> },
          { label: "Term", render: (a) => a.term === "on_demand" ? "on demand" : `${a.term}, ${a.term_months} months` },
          { label: "Status", render: (a) => <Badge value={a.status} /> },
          { label: "Acceptance", render: (a) => <Badge value={a.acceptance} /> },
        ]} />}
      </Section>

      {ordering && <SideSheet title="Order bare-metal servers" subtitle="Whole 8-GPU nodes, accepted against a signed report before billing starts." onClose={() => setOrdering(false)}
        footer={<div className="flex justify-end gap-2"><Button variant="secondary" onClick={() => setOrdering(false)}>Cancel</Button>
          <Button onClick={order} disabled={act.busy || name.length < 2 || nodes < 1}>{act.busy ? "Ordering…" : "Order"}</Button></div>}>
        <ErrorBox error={act.error} />
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name" htmlFor="bmname"><input id="bmname" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="SKU" htmlFor="bmgpu" hint={`node.${gpu}.bare_metal`}>
            <select id="bmgpu" className={inputCls} value={gpu} onChange={(e) => { setGpu(e.target.value); setImage(""); }}>
              {GPU_TYPES.map((g) => <option key={g} value={g}>{g} × 8 node</option>)}</select></Field>
          <Field label="Nodes" htmlFor="bmnodes" hint="8 GPUs each, counted against the project quota.">
            <input id="bmnodes" type="number" min={1} max={64} className={inputCls} value={nodes} onChange={(e) => setNodes(Number(e.target.value))} /></Field>
          <Field label="Image" htmlFor="bmimage" hint="Scanned images only.">
            <select id="bmimage" className={inputCls} value={image} onChange={(e) => setImage(e.target.value)}>
              <option value="">Platform default (hardened Ubuntu)</option>
              {usable.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}</select></Field>
          <Field label="Term" htmlFor="bmterm">
            <select id="bmterm" className={inputCls} value={term} onChange={(e) => setTerm(e.target.value)}>
              <option value="on_demand">On demand</option><option value="reserved">Reserved</option><option value="committed">Committed</option></select></Field>
          {term !== "on_demand" && <Field label="Months" htmlFor="bmmonths">
            <input id="bmmonths" type="number" min={1} max={60} className={inputCls} value={months} onChange={(e) => setMonths(Number(e.target.value))} /></Field>}
        </div>
      </SideSheet>}
      {selected && <AllocationDetail id={selected} images={images.data?.items ?? []} onChange={reloadAll} onClose={() => setSelected(null)} />}

      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Network overlay">
          <Card>{network.loading ? <Loading /> : network.data?.network ? (
            <dl className="grid grid-cols-3 gap-2 text-sm">
              <div><dt className="text-xs text-muted">VXLAN VNI</dt><dd className="tabular">{network.data.network.vni}</dd></div>
              <div><dt className="text-xs text-muted">VLAN</dt><dd className="tabular">{network.data.network.vlan}</dd></div>
              <div><dt className="text-xs text-muted">InfiniBand partition</dt><dd><code>{network.data.network.ib_partition_key}</code></dd></div>
            </dl>) : <p className="text-sm text-muted">Made at your first order.</p>}</Card>
        </Section>
        <Section title="Break-fix tickets">
          {tickets.loading ? <Loading /> : <Table rows={tickets.data?.items ?? []} caption="Break-fix tickets" empty="No tickets: no host has failed." columns={[
            { label: "Reason", render: (t) => t.reason },
            { label: "Status", render: (t) => <Badge value={t.status} /> },
            { label: "Replacement", render: (t) => t.replacement_host_id ? "host replaced" : "waiting for a host" },
            { label: "Opened", render: (t) => when(t.created_at) },
          ]} />}
        </Section>
      </div>

      <Section title="Images">
        {images.loading ? <Loading /> : <Table rows={images.data?.items ?? []} caption="Images" columns={[
          { label: "Image", render: (i) => <><p className="font-medium">{i.name}</p><p className="text-xs text-muted">{i.os}</p></> },
          { label: "Kind", render: (i) => `${i.kind}${i.hardened ? ", hardened" : ""}` },
          { label: "Scan", render: (i) => <Badge value={i.scan_status} /> },
          { label: "Server types", render: (i) => <span className="text-xs">{i.supported_server_types.join(", ")}</span> },
        ]} />}
      </Section>
    </>
  );
}

function AllocationDetail({ id, images, onChange, onClose }: { id: string; images: BmImage[]; onChange: () => void; onClose: () => void }) {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const d = useLoad(() => api<BmAllocationDetail>(`/v1/bare-metal/${id}${q}`), [id, q]);
  const act = useAction(() => { d.reload(); onChange(); });
  const [reimageTo, setReimageTo] = useState("");
  const [report, setReport] = useState<{ kind: "acceptance" | "sanitisation"; body: BmAcceptance | BmSanitisation; verify?: Verify } | null>(null);
  const a = d.data;
  const live = a?.status === "allocated" && a.provisioning !== "manual";
  const canCreate = can("bare_metal", "create");
  const canManage = can("bare_metal", "manage");

  const open = (kind: "acceptance" | "sanitisation", rid: string) => act.run(async () => {
    const body = await api<BmAcceptance | BmSanitisation>(`/v1/bare-metal/${kind}-reports/${rid}${q}`);
    setReport({ kind, body });
  });
  const verify = () => report && act.run(async () => {
    const v = await api<Verify>(`/v1/bare-metal/${report.kind}-reports/${report.body.id}/verify${q}`);
    setReport({ ...report, verify: v });
  });

  return (
    <SideSheet title={a ? a.name : "Allocation"} subtitle={a ? `${a.sku} · ${a.nodes} node${a.nodes > 1 ? "s" : ""} · ${a.gpus} GPUs` : undefined} onClose={onClose} width="w-[min(820px,100vw)]">
      <ErrorBox error={d.error || act.error} />
      {d.loading && !a ? <Loading /> : a && <>
        {a.provisioning === "manual" && <p className="mb-3 text-sm text-muted">Provisioned manually; actions open after its migration window.</p>}
        {live && canCreate && <div className="mb-4 flex flex-wrap items-end gap-2">
          <Button variant="secondary" disabled={act.busy} onClick={() => act.run(() => api(`/v1/bare-metal/${id}/reboot${q}`, send("POST", {})))}>Reboot all</Button>
          <label className="sr-only" htmlFor="reimg">Reimage with</label>
          <select id="reimg" className="h-8 rounded-lg border border-line bg-white px-2 text-sm" value={reimageTo} onChange={(e) => setReimageTo(e.target.value)}>
            <option value="">Reimage with…</option>
            {images.filter((i) => i.scan_status === "passed").map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}</select>
          <Button variant="secondary" disabled={act.busy || !reimageTo}
            onClick={() => act.run(() => api(`/v1/bare-metal/${id}/reimage${q}`, send("POST", { image_id: reimageTo })))}>Reimage</Button>
          {a.acceptance === "pending" && canManage && <Button disabled={act.busy} onClick={() => act.run(() => api(`/v1/bare-metal/${id}/accept${q}`, send("POST")))}>Accept</Button>}
          <Button variant="danger" disabled={act.busy} onClick={() => act.run(() => api(`/v1/bare-metal/${id}${q}`, send("DELETE")))}>Release</Button>
        </div>}
        <Table rows={a.hosts} caption="Hosts" empty="No hosts (released allocations keep no hosts)." columns={[
          { label: "Host", render: (h) => <><p className="font-medium">{h.name}</p><p className="text-xs text-muted">{h.serial}</p></> },
          { label: "Server", render: (h) => `${h.server_type} · ${h.gpu_count} × ${h.gpu_type}` },
          { label: "Power", render: (h) => h.power_state },
          { label: "Image", render: (h) => images.find((i) => i.id === h.image_id)?.name ?? "–" },
          { label: "", render: (h) => live && canCreate && <Button variant="secondary" disabled={act.busy}
            onClick={() => act.run(() => api(`/v1/bare-metal/${id}/reboot${q}`, send("POST", { host_id: h.id })))}>Reboot</Button> },
        ]} />
        <div className="mt-4 flex flex-wrap gap-2 text-sm">
          {a.acceptance_report_id && <Button variant="secondary" onClick={() => open("acceptance", a.acceptance_report_id!)}>Acceptance report</Button>}
          {a.sanitisation_report_ids.map((r, i) => <Button key={r} variant="secondary" onClick={() => open("sanitisation", r)}>Sanitisation report {i + 1}</Button>)}
          {!a.acceptance_report_id && !a.sanitisation_report_ids.length && <span className="text-muted">No reports yet.</span>}
        </div>
        {report && <div className="mt-4 rounded-md border border-line p-4">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold">{report.kind === "acceptance" ? "Acceptance report" : "Sanitisation report"}</h3>
            <div className="flex items-center gap-2">
              {report.verify && <span className={`text-sm font-medium ${report.verify.valid ? "text-emerald-800" : "text-red-800"}`}>
                {report.verify.valid ? `Signature valid (${report.verify.key_id})` : `Not valid${report.verify.reason ? `: ${report.verify.reason}` : ""}`}
                {(() => { const k = report.verify?.key_history?.find((x) => x.key_id === report.verify?.key_id);
                  return k ? <span data-testid="bm-key-status" className="ml-1 font-normal text-muted">· key {k.status}</span> : null; })()}</span>}
              <Button onClick={verify} disabled={act.busy}>Verify signature</Button>
            </div>
          </div>
          {report.kind === "acceptance" ? (() => { const r = report.body as BmAcceptance; return <>
            <p className="mb-2 text-sm">Status <Badge value={r.status} /> · generated {when(r.generated_at)}{r.accepted_at && ` · accepted ${when(r.accepted_at)} by ${r.accepted_by}`}</p>
            <ul className="text-sm">{Object.values(r.validation ?? {}).map((v) => <li key={v.serial}>{v.serial} ({v.gpu_type}): {v.passed ? "passed" : "failed"} · <span className="text-xs text-muted">{v.checks.join(", ")}</span></li>)}</ul>
          </>; })() : (() => { const r = report.body as BmSanitisation; return <>
            <p className="mb-2 text-sm">{r.passed ? "Passed" : "Failed"} · {when(r.created_at)}</p>
            <Code>{JSON.stringify({ steps: r.steps, measured_boot: r.measured_boot }, null, 2)}</Code>
          </>; })()}
          <p className="mt-2 break-all text-xs text-muted">Ed25519 signature: {report.body.signature ?? "not signed yet"}</p>
        </div>}
      </>}
    </SideSheet>
  );
}
