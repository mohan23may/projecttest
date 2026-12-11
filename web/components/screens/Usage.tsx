"use client";
// Usage and billing (SPEC.md 9, 16.6, 17.4, 17.5). Usage comes from the MeteringAdapter (Rafay) and amounts from the
// BillingAdapter; the console counts nothing, it only adds up the lines it is given. Contract customers see usage
// without amounts.
import { useMemo, useState } from "react";
import { api, ApiError, download, qs, RateCard, Usage } from "@/lib/api";
import { compact, day, money, num, when } from "@/lib/format";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { BarList, SERIES, StackedColumns } from "@/components/ColumnChart";
import { Button, ErrorBox, Kpi, Loading, PageHeader, Panel, Segmented, Table } from "@/components/ui";

const PERIODS = { month: "This month", "7d": "7 days", "30d": "30 days" } as const;
const GROUPS = { sku: "SKU", service: "Service", resource: "Resource", project: "Project", meter: "Meter" } as const;
type Line = Usage["lines"][number];

function windowFor(period: keyof typeof PERIODS): { from?: string } {
  if (period === "month") return {};
  const days = period === "7d" ? 7 : 30;
  const d = new Date(Date.now() - days * 86400_000);
  d.setUTCHours(0, 0, 0, 0);
  return { from: d.toISOString() };
}

// The metering record names serverless lines by a cut-off id; show the model instead, and say what a reservation is.
function resourceLabel(l: Line) {
  if (l.resource_id?.startsWith("serverless:")) return l.resource_id.slice("serverless:".length);
  if (l.resource_kind === "reserved_throughput") return `reservation ${l.resource_name}`;
  return l.resource_name;
}

const TOKEN_SERIES = [
  { key: "input_tokens", label: "Input", color: SERIES[0] },
  { key: "cache_read_input_tokens", label: "Cached input", color: SERIES[1] },
  { key: "output_tokens", label: "Output", color: SERIES[2] },
];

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

  const { days, spend, gpu, models } = useMemo(() => {
    const days: string[] = [];
    if (!data) return { days, spend: [], gpu: [], models: [] };
    const start = new Date(data.from), end = new Date(data.to);
    for (let d = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth(), start.getUTCDate())); d < end; d = new Date(d.getTime() + 86400_000))
      days.push(d.toISOString().slice(0, 10));
    const idx = new Map(days.map((d, i) => [d, i]));
    const spend = days.map((d) => ({ key: d, label: day(d), values: [0] }));
    const gpu = days.map((d) => ({ key: d, label: day(d), values: [0, 0] }));
    const byModel = new Map<string, number[]>();
    for (const l of data.lines) {
      const i = idx.get(l.day);
      if (i !== undefined) {
        spend[i].values[0] += l.amount ?? 0;
        if (l.meter === "gpu_seconds") gpu[i].values[l.resource_kind === "training_job" ? 1 : 0] += l.quantity / 3600;
      }
      const t = TOKEN_SERIES.findIndex((s) => s.key === l.meter);
      if (t >= 0) {
        const k = resourceLabel(l);
        const row = byModel.get(k) ?? [0, 0, 0];
        row[t] += l.quantity;
        byModel.set(k, row);
      }
    }
    const models = [...byModel.entries()].map(([key, values]) => ({ key, values, total: values.reduce((a, b) => a + b, 0) }))
      .sort((a, b) => b.total - a.total);
    return { days, spend, gpu, models };
  }, [data]);

  const groupValue = (g: Usage["groups"][number]) => contract ? (g.quantity_by_unit["GPU-seconds"] ?? 0) / 3600 : g.amount ?? 0;
  const fmt = contract ? (v: number) => `${num(v, 1)} GPU-h` : (v: number) => money(v);
  const exportParams = qs({ project_id: params.project_id, ...windowFor(period) });
  const m = data?.totals.by_meter ?? {};
  const dailyAvg = data && days.length ? (data.totals.amount ?? 0) / days.length : 0;

  return (
    <>
      <PageHeader title="Usage and billing" subtitleVisible
        subtitle={data ? <>{data.data_as_of ? <>Data as of {when(data.data_as_of)}</> : "Not collected yet: usage is collected every few minutes"} · Rafay metering, billing-platform amounts · {contract ? "billed on contract" : "billed on use"}</> : null}
        actions={<>
          <Button variant="secondary" onClick={() => download(`/v1/usage/export${exportParams}&format=csv`, "usage.csv").catch(setErr)}>CSV</Button>
          <Button variant="secondary" onClick={() => download(`/v1/usage/export${exportParams}&format=focus`, "usage-focus.csv").catch(setErr)}>FOCUS 1.4</Button>
        </>} />
      <div className="mb-5 flex flex-wrap items-center gap-3" role="group" aria-label="Filters">
        <Segmented label="Period" value={period} onChange={setPeriod} options={Object.entries(PERIODS).map(([key, label]) => ({ key: key as keyof typeof PERIODS, label }))} />
        {access.is_org_admin && <Segmented label="Scope" value={scope} onChange={setScope}
          options={[{ key: "project", label: "This project" }, { key: "org", label: "All projects" }]} />}
        {data && <span className="ml-auto text-xs text-muted tabular">{day(data.from.slice(0, 10))} – {day(data.to.slice(0, 10))}</span>}
      </div>
      <ErrorBox error={error || err} />
      {loading && !data ? <Loading /> : data && (
        <>
          <div className="mb-5 grid grid-cols-2 gap-4 lg:grid-cols-4">
            <Kpi label={contract ? "Spend" : `Spend (${data.currency ?? "USD"})`} value={contract ? "On contract" : money(data.totals.amount)}
              note={contract ? "Amounts follow your contract schedule" : `About ${money(dailyAvg)} a day`} />
            <Kpi label="GPU-hours" value={num(data.totals.gpu_hours, 1)}
              note={`${num(data.totals.serving_gpu_hours, 1)} serving · ${num(data.totals.training_gpu_hours, 2)} training`} />
            <Kpi label="Tokens" value={compact(data.totals.tokens)}
              note={`${compact(m.input_tokens ?? 0)} in · ${compact(m.cache_read_input_tokens ?? 0)} cached · ${compact(m.output_tokens ?? 0)} out`} />
            {(data.totals.node_hours ?? 0) > 0
              ? <Kpi label="Bare-metal node-hours" value={num(data.totals.node_hours ?? 0, 1)} note="Whole nodes, 8 GPUs each" />
              : <Kpi label="Reserved throughput" value={`${compact((m.reserved_ktpm_seconds ?? 0) / 3600)} kTPM-h`} note="Held capacity, billed while active" />}
          </div>
          {(data.totals.pending_lines ?? 0) > 0 && <p className="mb-4 rounded-lg border border-amber-300 bg-amber-50 px-4 py-2 text-sm text-amber-900">
            {data.totals.pending_lines} line(s) are waiting for prices from the billing platform; their amounts show as “pending” and the total leaves them out.</p>}
          <div className="mb-5 grid gap-4 xl:grid-cols-2">
            {!contract && <Panel title="Spend by day" description="Rated amounts from the billing platform.">
              <StackedColumns bare title="Spend by day" points={spend} series={[{ key: "amount", label: "Spend", color: SERIES[0] }]} format={(v) => money(v)}
                compactAxis={(v) => `$${compact(v)}`} height={200} />
            </Panel>}
            <Panel title="GPU-hours by day" description="Dedicated serving and fine-tuning, from GPU-seconds metered by Rafay.">
              <StackedColumns bare title="GPU-hours by day" points={gpu} format={(v) => `${num(v, 1)} GPU-h`} compactAxis={(v) => compact(v)} height={200}
                series={[{ key: "serving", label: "Serving", color: SERIES[0] }, { key: "training", label: "Training", color: SERIES[1] }]} />
            </Panel>
            <Panel title="Tokens by model" description="Serverless models, endpoints and reservations. Cached input is billed at the cached-token price.">
              <TokenBars rows={models} />
            </Panel>
            <Panel title={`${contract ? "GPU-hours" : "Spend"} by ${groupBy === "sku" ? "SKU" : GROUPS[groupBy].toLowerCase()}`}
              actions={<Segmented label="Group by" value={groupBy} onChange={setGroupBy} options={Object.entries(GROUPS).map(([key, label]) => ({ key: key as keyof typeof GROUPS, label }))} />}>
              <BarList format={fmt} rows={topGroups(data.groups.map((g) => ({ key: g.key, value: groupValue(g),
                note: Object.entries(g.quantity_by_unit).map(([u, q]) => `${compact(q)} ${u}`).join(" · ") })))} />
            </Panel>
          </div>
          <Panel title="Usage lines" description="One line per resource, meter and day, as the metering adapter reports them." padded={false} className="mb-5">
            <Table rows={data.lines} caption="Usage lines" empty="No usage in this period." columns={[
              { label: "Day", render: (l) => <span className="whitespace-nowrap">{day(l.day)}</span> },
              ...(scope === "org" ? [{ label: "Project", render: (l: Line) => l.project }] : []),
              { label: "Resource", render: (l) => <><p className="font-medium text-ink">{resourceLabel(l)}</p><p className="text-xs text-muted">{l.resource_kind.replace(/_/g, " ")} · {l.service_key}</p></> },
              { label: "SKU", render: (l) => <code className="text-xs">{l.sku}</code> },
              { label: "Quantity", render: (l) => <span className="whitespace-nowrap">{num(l.quantity)} {l.unit}</span>, align: "right" },
              { label: "Price", render: (l) => l.unit_price === null ? "–" : <><span className="whitespace-nowrap">{money(l.unit_price)} / {l.pricing_unit}</span>{l.contract_price && <p className="text-xs text-accent">contract price</p>}</>, align: "right" },
              { label: "Amount", render: (l) => l.rating === "pending" ? <span className="text-amber-800">pending</span> : money(l.amount), align: "right" },
            ]} />
          </Panel>
          {/* The rate card follows the role and the billing mode (routers/usage.py): inference users and viewers get 403,
              contract customers an empty card. */}
          {card.error instanceof ApiError && card.error.status === 403 &&
            <p data-testid="rate-card-hidden" className="mb-5 rounded-lg border border-line bg-white px-4 py-2 text-sm text-muted">
              The rate card is shown to organisation admins and to members who can create resources.</p>}
          {card.data && (contract || card.data.prices.length === 0) &&
            <p data-testid="rate-card-empty" className="mb-5 rounded-lg border border-line bg-white px-4 py-2 text-sm text-muted">
              {contract || card.data.billing_mode === "contract" ? "Your organisation is on a contract: prices are in the contract schedule, so there is no rate card."
                : "The billing platform has no prices for your organisation yet."}</p>}
          {!contract && card.data && card.data.prices.length > 0 &&
            <Panel title="Rate card" description={`From the billing platform${card.data.synced_at ? `, synced ${when(card.data.synced_at)}` : ""}. Your organisation’s own prices replace list prices.`} padded={false}>
              <Table rows={card.data.prices} caption="Rate card" columns={[
                { label: "SKU", render: (p) => <code className="text-xs">{p.sku}</code> },
                { label: "Meter", render: (p) => p.meter.replace(/_/g, " ") },
                { label: "Price", render: (p) => <><span className="whitespace-nowrap">{money(p.unit_price, p.currency)} / {p.pricing_unit}</span>{p.contract_price && <p className="text-xs text-accent">your price</p>}</>, align: "right" },
              ]} />
            </Panel>}
        </>
      )}
    </>
  );
}

// The eight largest groups; the rest fold into one "Other" row so the list stays readable.
function topGroups(rows: { key: string; value: number; note?: string }[]) {
  const sorted = [...rows].sort((a, b) => b.value - a.value);
  if (sorted.length <= 8) return sorted;
  const rest = sorted.slice(7);
  return [...sorted.slice(0, 7), { key: `Other (${rest.length})`, value: rest.reduce((a, r) => a + r.value, 0), note: "See the usage lines below" }];
}

// Horizontal stacked bars, one per model: input, cached input and output on one scale, with a legend and exact values
// on hover and in the row's text.
function TokenBars({ rows }: { rows: { key: string; values: number[]; total: number }[] }) {
  if (!rows.length) return <p className="text-sm text-muted">No token usage in this period.</p>;
  const max = Math.max(...rows.map((r) => r.total)) || 1;
  return (
    <div>
      <ul className="mb-3 flex items-center gap-3 text-xs text-muted" aria-label="Legend">
        {TOKEN_SERIES.map((s) => <li key={s.key} className="flex items-center gap-2"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: s.color }} />{s.label}</li>)}
      </ul>
      <ul className="space-y-3">
        {rows.slice(0, 8).map((r) => (
          <li key={r.key}>
            <div className="mb-1 flex items-baseline justify-between gap-3 text-sm">
              <span className="truncate font-medium text-ink" title={r.key}>{r.key}</span>
              <span className="shrink-0 text-xs text-muted tabular">{compact(r.total)} tokens</span>
            </div>
            <div className="flex h-2.5 overflow-hidden rounded-full bg-slate-100" style={{ width: `${Math.max(2, (r.total / max) * 100)}%` }}
              title={TOKEN_SERIES.map((s, i) => `${s.label} ${num(r.values[i])}`).join(" · ")}>
              {r.values.map((v, i) => v > 0 && <span key={i} className="h-full border-r-2 border-white last:border-0" style={{ width: `${(v / r.total) * 100}%`, background: TOKEN_SERIES[i].color }} />)}
            </div>
          </li>
        ))}
      </ul>
      {rows.length > 8 && <p className="mt-3 text-xs text-muted">{rows.length - 8} more in the usage lines below.</p>}
    </div>
  );
}
