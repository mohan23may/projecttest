"use client";
// Usage and billing (SPEC.md 9, 16.6, 17.4, 17.5). Usage comes from the MeteringAdapter (Rafay) and amounts from the
// BillingAdapter; the console counts nothing. Contract customers see usage without amounts.
import { useMemo, useState } from "react";
import { api, download, qs, RateCard, Usage } from "@/lib/api";
import { compact, day, money, num, when } from "@/lib/format";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { BarList, ColumnChart } from "@/components/ColumnChart";
import { Button, Card, ErrorBox, Loading, PageHeader, StatTile, Table } from "@/components/ui";

const PERIODS = { month: "This month", "7d": "Last 7 days", "30d": "Last 30 days" } as const;
const GROUPS = { sku: "SKU", service: "Service", resource: "Resource", project: "Project", meter: "Meter" } as const;

function windowFor(period: keyof typeof PERIODS): { from?: string } {
  if (period === "month") return {};
  const days = period === "7d" ? 7 : 30;
  const d = new Date(Date.now() - days * 86400_000);
  d.setUTCHours(0, 0, 0, 0);
  return { from: d.toISOString() };
}

export default function UsagePage() {
  const { project, access } = useProject();
  const [period, setPeriod] = useState<keyof typeof PERIODS>("7d");
  const [groupBy, setGroupBy] = useState<keyof typeof GROUPS>("sku");
  const [scope, setScope] = useState<"project" | "org">("project");
  const [err, setErr] = useState<unknown>(null);
  const params = { project_id: scope === "project" ? project.id : undefined, group_by: groupBy, ...windowFor(period) };
  const { data, error, loading } = useLoad(() => api<Usage>(`/v1/usage${qs(params)}`), [JSON.stringify(params)]);
  const contract = data?.billing_mode === "contract";
  const card = useLoad(() => api<RateCard>(`/v1/prices${qs({ project_id: project.id })}`), [project.id]);

  const daily = useMemo(() => {
    if (!data) return [];
    const sums = new Map<string, number>();
    const start = new Date(data.from), end = new Date(data.to);
    for (let d = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth(), start.getUTCDate())); d < end; d = new Date(d.getTime() + 86400_000))
      sums.set(d.toISOString().slice(0, 10), 0);
    for (const l of data.lines) {
      const v = contract ? (l.meter === "gpu_seconds" ? l.quantity / 3600 : 0) : (l.amount ?? 0);
      sums.set(l.day, (sums.get(l.day) ?? 0) + v);
    }
    return [...sums.entries()].map(([k, v]) => ({ key: k, label: day(k), value: v }));
  }, [data, contract]);

  const groupValue = (g: Usage["groups"][number]) => contract ? (g.quantity_by_unit["GPU-seconds"] ?? 0) / 3600 : g.amount ?? 0;
  const fmt = contract ? (v: number) => `${num(v, 1)} GPU-h` : (v: number) => money(v);
  const exportParams = qs({ project_id: params.project_id, ...windowFor(period) });

  return (
    <>
      <PageHeader title="Usage and billing"
        subtitle={data ? <>{data.data_as_of ? <>Data as of {when(data.data_as_of)}</> : "Not collected yet: usage is collected every few minutes"} · Usage from Rafay metering, amounts from the billing platform · {contract ? "Billed on contract: amounts are on your contract schedule" : "Billed on use"}</> : null}
        actions={<>
          <Button variant="secondary" onClick={() => download(`/v1/usage/export${exportParams}&format=csv`, "usage.csv").catch(setErr)}>Export CSV</Button>
          <Button variant="secondary" onClick={() => download(`/v1/usage/export${exportParams}&format=focus`, "usage-focus.csv").catch(setErr)}>Export FOCUS 1.4</Button>
        </>} />
      <div className="mb-5 flex flex-wrap items-center gap-4 text-sm" role="group" aria-label="Filters">
        <label className="flex items-center gap-2">Period
          <select className="rounded-md border border-line bg-white px-2 py-1" value={period} onChange={(e) => setPeriod(e.target.value as keyof typeof PERIODS)}>
            {Object.entries(PERIODS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        {access.is_org_admin && <label className="flex items-center gap-2">Scope
          <select className="rounded-md border border-line bg-white px-2 py-1" value={scope} onChange={(e) => setScope(e.target.value as "project" | "org")}>
            <option value="project">This project</option><option value="org">All projects</option>
          </select>
        </label>}
        <label className="flex items-center gap-2">Group by
          <select className="rounded-md border border-line bg-white px-2 py-1" value={groupBy} onChange={(e) => setGroupBy(e.target.value as keyof typeof GROUPS)}>
            {Object.entries(GROUPS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
      </div>
      <ErrorBox error={error || err} />
      {loading && !data ? <Loading /> : data && (
        <>
          <div className="mb-5 grid grid-cols-2 gap-4 lg:grid-cols-4">
            <StatTile label={contract ? "Amount" : `Total (${data.currency})`} value={contract ? "On contract" : money(data.totals.amount)}
              note={`${day(data.from.slice(0, 10))} – ${day(data.to.slice(0, 10))}`} />
            <StatTile label="Serving GPU-hours" value={num(data.totals.serving_gpu_hours, 1)} note="Dedicated endpoints" />
            <StatTile label="Training GPU-hours" value={num(data.totals.training_gpu_hours, 2)} note="Fine-tuning jobs" />
            {(data.totals.node_hours ?? 0) > 0 && <StatTile label="Bare-metal node-hours" value={num(data.totals.node_hours ?? 0, 1)} note="Whole nodes, 8 GPUs each" />}
            <StatTile label="Tokens" value={compact(data.totals.tokens)}
              note={`${compact(data.totals.by_meter.input_tokens ?? 0)} in · ${compact(data.totals.by_meter.cache_read_input_tokens ?? 0)} cached · ${compact(data.totals.by_meter.output_tokens ?? 0)} out`} />
          </div>
          <div className="mb-5 grid gap-4 xl:grid-cols-[3fr_2fr]">
            <Card><ColumnChart points={daily} format={fmt} title={contract ? "GPU-hours by day" : "Spend by day"} valueLabel={contract ? "GPU-hours" : "Amount"} /></Card>
            <Card>
              <h2 className="mb-3 text-sm font-semibold">{contract ? "GPU-hours" : "Spend"} by {GROUPS[groupBy].toLowerCase()}</h2>
              <BarList format={fmt} rows={data.groups.map((g) => ({ key: g.key, value: groupValue(g),
                note: Object.entries(g.quantity_by_unit).map(([u, q]) => `${num(q)} ${u}`).join(", ") }))} />
            </Card>
          </div>
          {(data.totals.pending_lines ?? 0) > 0 && <p className="mb-3 rounded-md border border-amber-300 bg-amber-50 px-4 py-2 text-sm text-amber-900">
            {data.totals.pending_lines} line(s) are waiting for prices from the billing platform; their amounts show as “pending” and the total leaves them out.</p>}
          <h2 className="mb-2 text-base font-semibold">Usage lines</h2>
          <Table rows={data.lines} caption="Usage lines" empty="No usage in this period." columns={[
            { label: "Day", render: (l) => day(l.day) },
            ...(scope === "org" ? [{ label: "Project", render: (l: Usage["lines"][number]) => l.project }] : []),
            { label: "Resource", render: (l) => <>{l.resource_name}<p className="text-xs text-muted">{l.resource_kind.replace("_", " ")} · {l.service_key}</p></> },
            { label: "SKU", render: (l) => <code className="text-xs">{l.sku}</code> },
            { label: "Quantity", render: (l) => `${num(l.quantity)} ${l.unit}`, align: "right" },
            { label: "Price", render: (l) => l.unit_price === null ? "–" : <>{money(l.unit_price)} / {l.pricing_unit}{l.contract_price && <p className="text-xs text-teal">contract price</p>}</>, align: "right" },
            { label: "Amount", render: (l) => l.rating === "pending" ? <span className="text-amber-800">pending</span> : money(l.amount), align: "right" },
          ]} />
          {!contract && card.data && card.data.prices.length > 0 && <>
            <h2 className="mb-2 mt-6 text-base font-semibold">Rate card</h2>
            <p className="mb-2 text-sm text-muted">From the billing platform{card.data.synced_at ? `, synced ${when(card.data.synced_at)}` : ""}. Your organisation’s own prices replace list prices.</p>
            <Table rows={card.data.prices} caption="Rate card" columns={[
              { label: "SKU", render: (p) => <code className="text-xs">{p.sku}</code> },
              { label: "Meter", render: (p) => p.meter.replace(/_/g, " ") },
              { label: "Price", render: (p) => <>{money(p.unit_price, p.currency)} / {p.pricing_unit}{p.contract_price && <p className="text-xs text-teal">your price</p>}</>, align: "right" },
            ]} />
          </>}
        </>
      )}
    </>
  );
}
