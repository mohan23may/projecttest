"use client";
// Contract and capacity (products/platform/contract.py): the tenant order, the capacity it commits, what is reserved,
// allocated to projects and in use, and the organisation admin's signed sign-off. No prices here: amounts stay in
// Usage and billing. Organisation admins only; the API refuses anyone else.
import { useState } from "react";
import { api } from "@/lib/api";
import { when } from "@/lib/format";
import { Contract, ContractVerify, send } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useLoad } from "@/lib/useLoad";
import { useProject } from "@/lib/project";
import { Badge, Button, Disclosure, EmptyState, ErrorBox, InfoTip, Loading, PageHeader, Section, StatTile, Table } from "@/components/ui";

const LABEL: Record<string, string> = { shared: "Shared", dedicated: "Dedicated", connected: "Connected", airgapped: "Air-gapped",
  usage: "Usage", contract: "Contract" };

export default function ContractPage() {
  const { access } = useProject();
  if (!access?.is_org_admin)
    return <EmptyState icon="lock" title="Contract and capacity" text="Only organisation admins can see the contract and sign it off." />;
  return <ContractView />;
}

function ContractView() {
  const c = useLoad(() => api<Contract>("/v1/platform/contract"), []);
  const [confirming, setConfirming] = useState(false);
  const [verified, setVerified] = useState<ContractVerify | null>(null);
  const act = useAction(() => c.reload());
  const accept = () => act.run(async () => { await api("/v1/platform/contract/accept", send("POST")); setConfirming(false); setVerified(null); });
  const verify = () => act.run(async () => setVerified(await api<ContractVerify>("/v1/platform/contract/verify", send("POST"))));
  const d = c.data;
  const order = d?.order;
  const signed = d?.sign_off;
  const byType = Object.entries(d?.committed.by_gpu_type ?? {});
  const pools = poolRows(d);

  return (
    <>
      <PageHeader title="Contract and capacity" subtitle="What your organisation ordered, and how its GPUs are committed, reserved and allocated." />
      <ErrorBox error={c.error || act.error} />
      {c.loading ? <Loading /> : !d ? null : !order ? (
        <EmptyState icon="billing" title="No contract yet" text="The tenant order appears here once it is placed." />
      ) : <>
        <div data-testid="contract-status" className="mb-6 flex flex-wrap items-center gap-3 rounded-lg border border-line bg-white px-4 py-3">
          <Badge value={signed ? "signed" : "pending"} tone={signed ? "ok" : "warn"} label={signed ? "Signed" : "Unsigned"} />
          <p className="min-w-0 flex-1 text-sm text-ink">
            {signed ? <>Signed by {signed.signed_by} on {when(signed.signed_at)}</> : <>Awaiting your sign-off</>}
            <span className="text-muted"> · Order {order.order_ref}</span>
          </p>
          {!signed && !confirming && <span data-testid="contract-accept"><Button onClick={() => setConfirming(true)}>Accept contract</Button></span>}
          {!signed && confirming && <span className="flex items-center gap-2">
            <span className="text-xs text-muted">Sign off order {order.order_ref}?</span>
            <span data-testid="contract-confirm"><Button onClick={accept} disabled={act.busy}>Confirm and sign</Button></span>
            <Button variant="secondary" onClick={() => setConfirming(false)}>Cancel</Button>
          </span>}
          {signed && <span data-testid="contract-verify"><Button variant="secondary" onClick={verify} disabled={act.busy}>Verify signature</Button></span>}
          {signed && verified && <span data-testid="contract-verified" className={`text-sm font-medium ${verified.valid ? "text-emerald-700" : "text-bad"}`}>
            {verified.valid ? "Signature valid" : verified.reason === "terms_changed" ? "Terms changed since signing" : "Signature not valid"}</span>}
        </div>

        <div className="mb-6 grid gap-4 [grid-template-columns:repeat(auto-fit,minmax(170px,1fr))]">
          <div data-testid="contract-tile-committed"><StatTile label="Committed GPUs" value={d.committed.gpus}
            note={byType.length ? byType.map(([k, v]) => `${k} ${v}`).join(" · ") : "All GPU types"} info="The GPU quota in your order. Quotas per GPU type cap each type." /></div>
          <div data-testid="contract-tile-reserved"><StatTile label="Reserved" value={d.reserved.gpus} note={d.reserved.pools.length ? `In ${d.reserved.pools.length} pool${d.reserved.pools.length === 1 ? "" : "s"}` : "No reservations"} /></div>
          <div data-testid="contract-tile-allocated"><StatTile label="Allocated to projects" value={d.allocated_to_projects.gpus}
            note={`${d.allocated_to_projects.projects.length} projects`} /></div>
          <div data-testid="contract-tile-unallocated"><StatTile label="Unallocated" value={d.unallocated} note="For new projects" tone={d.unallocated < 0 ? "bad" : undefined} /></div>
          <div data-testid="contract-tile-inuse"><StatTile label="In use" value={d.in_use.gpus} note="Running now" /></div>
        </div>

        <div className="grid gap-6 xl:grid-cols-2">
          <Section title="By GPU type and region">
            <div data-testid="contract-pools" className="[&_td]:whitespace-nowrap"><Table rows={pools} caption="By GPU type and region" empty="Nothing reserved or running yet." columns={[
              { label: "GPU type", render: (p) => p.gpu_type },
              { label: "Region", render: (p) => p.region },
              { label: "Quota", render: (p) => p.quota ?? "–", align: "right" },
              { label: "Reserved", render: (p) => p.reserved, align: "right" },
              { label: "In use", render: (p) => p.in_use, align: "right" },
            ]} /></div>
          </Section>
          <Section title="Projects">
            <div data-testid="contract-projects"><Table rows={d.allocated_to_projects.projects} caption="Projects" empty="No projects yet." columns={[
              { label: "Project", render: (p) => p.name },
              { label: "GPU quota", render: (p) => p.gpu_quota, align: "right" },
              { label: "Held now", render: (p) => p.held, align: "right" },
            ]} /></div>
          </Section>
        </div>

        <Disclosure testId="contract-terms" summary="Terms of the order">
          <dl className="grid gap-x-6 gap-y-3 sm:grid-cols-3">
            <Term label="Services">{order.services.join(", ") || "–"}</Term>
            <Term label="SKUs">{order.skus.join(", ") || "–"}</Term>
            <Term label="Tenancy">{LABEL[order.tenancy] ?? order.tenancy} · {LABEL[order.connectivity] ?? order.connectivity}</Term>
            <Term label="Sovereignty">{order.sovereign ? "Sovereign: data and control plane stay in Australia" : "Not sovereign"}</Term>
            <Term label="Billing mode">{LABEL[order.billing_mode] ?? order.billing_mode}</Term>
            <Term label="Ordered">{when(order.created_at)}</Term>
            {signed && <Term label={<span className="inline-flex items-center gap-1">Terms hash<InfoTip label="About the terms hash">
              SHA-256 over the terms above and the committed GPUs, signed with the platform key ({signed.key_id}).</InfoTip></span>}>
              <code className="break-all text-xs">{signed.terms_sha256}</code></Term>}
          </dl>
        </Disclosure>
      </>}
    </>
  );
}

function Term({ label, children }: { label: React.ReactNode; children: React.ReactNode }) {
  return <div className="min-w-0"><dt className="text-xs text-muted">{label}</dt><dd className="mt-1 text-sm text-ink">{children}</dd></div>;
}

type PoolRow = { key: string; gpu_type: string; region: string; quota: number | null; reserved: number; in_use: number };

function poolRows(d: Contract | null | undefined): PoolRow[] {
  if (!d) return [];
  const rows = new Map<string, PoolRow>();
  const row = (region: string, gpu_type: string) => {
    const k = `${gpu_type}|${region}`;
    if (!rows.has(k)) rows.set(k, { key: k, gpu_type, region, quota: d.committed.by_gpu_type[gpu_type] ?? null, reserved: 0, in_use: 0 });
    return rows.get(k)!;
  };
  for (const p of d.reserved.pools) row(p.region, p.gpu_type).reserved += p.gpus;
  for (const p of d.in_use.pools) row(p.region, p.gpu_type).in_use += p.in_use + p.preemptible;
  return [...rows.values()].sort((a, b) => a.key.localeCompare(b.key));
}
