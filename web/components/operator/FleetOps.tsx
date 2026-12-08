"use client";
// Operator: fleet utilisation and token economics (docs/FLEET.md, F.1-F.4). Allocation is GPUs held over GPUs in the
// fleet; utilisation is busy over held (DCGM SM active); effective is their product. The targets come from the API.
import { useState } from "react";
import { qs } from "@/lib/api";
import { compact, day, num } from "@/lib/format";
import { EconomicsRow, FleetUtilisation, pct, PRODUCT_LABEL, TokenEconomics, usd } from "@/lib/fleet";
import { useLoad } from "@/lib/useLoad";
import { LineChart, SERIES } from "@/components/ColumnChart";
import { DAYS, Days, PctBar } from "@/components/screens/Utilisation";
import { Badge, ErrorBox, inputCls, Kpi, Loading, Panel, Segmented, Table } from "@/components/ui";
import { OpApi } from "./opApi";

export const selectCls = inputCls.replace("mt-1.5 ", "").replace("w-full ", "");   // a filter beside others, sized by the caller
const DECISION = { serve_tokens: { label: "Serve tokens", tone: "ok" }, rent_gpus: { label: "Rent GPUs", tone: "info" } } as const;

export function Decision({ value }: { value: EconomicsRow["decision"] }) {
  if (!value) return <span className="text-xs text-muted">–</span>;
  return <Badge value={value} tone={DECISION[value].tone} label={DECISION[value].label} />;
}

function vsTarget(value: number, target: number) {
  const gap = value - target;
  return <span className={gap >= 0 ? "text-[var(--color-ok)]" : "text-[var(--color-warn)]"}>{gap >= 0 ? "At or above" : `${num(-gap, 1)} pts below`} the {num(target, 0)}% target</span>;
}

export function FleetOps({ op }: { op: OpApi }) {
  const [days, setDays] = useState<Days>("7");
  const [region, setRegion] = useState("");
  const [gpu, setGpu] = useState("");
  const all = useLoad(() => op<FleetUtilisation>(`/v1/internal/fleet/utilisation${qs({ days })}`), [days]);
  const filtered = region || gpu;
  const sel = useLoad(() => filtered ? op<FleetUtilisation>(`/v1/internal/fleet/utilisation${qs({ days, region: region || null, gpu_type: gpu || null })}`)
    : Promise.resolve(null), [days, region, gpu]);
  const eco = useLoad(() => op<TokenEconomics>(`/v1/internal/fleet/token-economics${qs({ days })}`), [days]);
  const f = filtered ? sel.data : all.data;
  const pools = all.data?.by_pool ?? [];
  const regions = [...new Set(pools.map((p) => p.region))].sort();
  const gpus = [...new Set(pools.map((p) => p.gpu_type))].sort();
  return (
    <>
      <div className="mb-5 flex flex-wrap items-end gap-3">
        <Segmented label="Window" value={days} onChange={setDays} options={[...DAYS]} />
        <label className="text-[13px]"><span className="sr-only">Region</span>
          <select aria-label="Region" className={`${selectCls} w-44`} value={region} onChange={(e) => setRegion(e.target.value)}>
            <option value="">All regions</option>{regions.map((r) => <option key={r} value={r}>{r}</option>)}</select></label>
        <label className="text-[13px]"><span className="sr-only">GPU type</span>
          <select aria-label="GPU type" className={`${selectCls} w-36`} value={gpu} onChange={(e) => setGpu(e.target.value)}>
            <option value="">All GPU types</option>{gpus.map((g) => <option key={g} value={g}>{g}</option>)}</select></label>
      </div>
      <ErrorBox error={all.error || sel.error || eco.error} />
      {!f ? <Loading rows={4} /> : <>
        <div className="mb-5 grid grid-cols-2 gap-4 lg:grid-cols-4">
          <Kpi label="Allocation" value={pct(f.allocation_pct)} note={vsTarget(f.allocation_pct, f.targets.allocation_pct)} />
          <Kpi label="Utilisation" value={pct(f.utilisation_pct)} note={vsTarget(f.utilisation_pct, f.targets.utilisation_pct)} />
          <Kpi label="Effective" value={pct(f.effective_pct)} note={`Allocation × utilisation · ${num(f.gpus_busy_equiv, 1)} GPUs busy`} />
          <Kpi label="GPUs held / in fleet" value={<>{num(f.gpus_allocated, 1)}<span className="text-base font-normal text-muted"> / {num(f.gpus_total)}</span></>}
            note={`${num(f.gpu_hours_busy, 0)} of ${num(f.gpu_hours_allocated, 0)} GPU-hours busy`} />
        </div>
        <Panel title="Allocation and utilisation by day" className="mb-5"
          description={`Allocation is GPU-hours held over GPU-hours in the fleet; utilisation is busy over held. The dashed line is the ${num(f.targets.utilisation_pct, 0)}% utilisation target.`}>
          <LineChart bare title="Fleet allocation and utilisation by day" max={100} format={(v) => `${Math.round(v)}%`}
            target={{ value: f.targets.utilisation_pct, label: "Utilisation target" }}
            points={f.by_day.map((d) => ({ key: d.date, label: day(d.date), values: [d.allocation_pct, d.gpu_hours_allocated ? d.utilisation_pct : null] }))}
            series={[{ key: "alloc", label: "Allocation", color: SERIES[0] }, { key: "util", label: "Utilisation", color: SERIES[1] }]} />
        </Panel>
        <Panel title="By pool" description="A pool is a region and GPU type." padded={false} className="mb-5">
          <Table caption="Fleet by pool" rows={f.by_pool} maxColumns={8} empty="No GPUs in this selection." columns={[
            { label: "Pool", render: (p) => <><span className="font-medium text-ink">{p.gpu_type}</span><p className="text-xs text-muted">{p.region}</p></> },
            { label: "GPUs", align: "right", render: (p) => num(p.gpus_total) },
            { label: "Held", align: "right", render: (p) => num(p.gpus_allocated, 1) },
            { label: "Busy equiv.", align: "right", render: (p) => num(p.gpus_busy_equiv, 1) },
            { label: "Allocation", align: "right", render: (p) => <PctBar value={p.allocation_pct} warnBelow={f.targets.allocation_pct} /> },
            { label: "Utilisation", align: "right", render: (p) => <PctBar value={p.utilisation_pct} warnBelow={f.targets.utilisation_pct} /> },
            { label: "Effective", align: "right", render: (p) => pct(p.effective_pct) },
          ]} />
        </Panel>
        <div className="mb-5 grid gap-5 2xl:grid-cols-2">
          <Panel title="By product" padded={false}>
            <Table caption="Fleet by product" rows={f.by_product} maxColumns={6} columns={[
              { label: "Product", render: (p) => <span className="whitespace-nowrap font-medium text-ink">{PRODUCT_LABEL[p.product] ?? p.product}</span> },
              { label: "GPUs", align: "right", render: (p) => num(p.gpus, 1) },
              { label: "Share of fleet", align: "right", render: (p) => pct(p.share_of_fleet_pct) },
              { label: "GPU-hours", align: "right", render: (p) => num(p.gpu_hours_allocated, 0) },
              { label: "Utilisation", align: "right", render: (p) => p.product === "unallocated" ? "–" : <PctBar value={p.utilisation_pct} warnBelow={f.targets.utilisation_pct} /> },
            ]} />
          </Panel>
          <Panel title="By tenant" description="Serverless pools are shared, so they have no tenant." padded={false}>
            <Table caption="Fleet by tenant" rows={f.by_tenant} maxColumns={5} columns={[
              { label: "Tenant", render: (t) => <span className="whitespace-nowrap font-medium text-ink">{t.organisation}</span> },
              { label: "GPUs", align: "right", render: (t) => num(t.gpus, 1) },
              { label: "GPU-hours", align: "right", render: (t) => num(t.gpu_hours_allocated, 0) },
              { label: "Busy", align: "right", render: (t) => num(t.gpu_hours_busy, 0) },
              { label: "Utilisation", align: "right", render: (t) => <PctBar value={t.utilisation_pct} warnBelow={f.targets.utilisation_pct} /> },
            ]} />
          </Panel>
        </div>
      </>}
      {eco.data && <Economics e={eco.data} />}
    </>
  );
}

function economicsColumns(first: { label: string; render: (r: EconomicsRow) => React.ReactNode }) {
  return [
    first,
    { label: "GPU-hours serving", align: "right" as const, render: (r: EconomicsRow) => <>{num(r.gpu_hours_serving, 0)}<p className="whitespace-nowrap text-xs text-muted">of {num(r.gpu_hours_available, 0)} · {pct(r.utilisation_pct)}</p></> },
    { label: "Tokens / GPU-h", align: "right" as const, render: (r: EconomicsRow) => <>{r.tokens_per_gpu_hour === null ? "–" : compact(r.tokens_per_gpu_hour)}
      <p className="whitespace-nowrap text-xs text-muted">{compact(r.tokens)} tokens</p></> },
    { label: "Revenue / GPU-h", align: "right" as const, render: (r: EconomicsRow) => <>{usd(r.revenue_per_gpu_hour)}<p className="whitespace-nowrap text-xs text-muted">{r.revenue_basis.replaceAll("_", " ")}</p></> },
    { label: "Decision", render: (r: EconomicsRow) => <><Decision value={r.decision} />
      <p className="whitespace-nowrap text-xs text-muted">vs {usd(r.rental_price_per_gpu_hour)} rental</p></> },
  ];
}

function Economics({ e }: { e: TokenEconomics }) {
  const s = e.scenarios;
  return (
    <>
      <Panel title="Token economics by pool" padded={false} className="mb-5"
        description={`Week ${e.week}. Serve tokens when revenue a GPU-hour from tokens beats the rental price of the GPU; otherwise rent GPUs. Amounts in ${e.currency}.`}>
        <Table caption="Token economics by pool" rows={e.pools} maxColumns={8} empty="No inference pools in this window." columns={economicsColumns(
          { label: "Pool", render: (r) => <><span className="whitespace-nowrap font-medium text-ink">{r.gpu_type} · {PRODUCT_LABEL[r.product] ?? r.product}</span><p className="whitespace-nowrap text-xs text-muted">{r.region} · {r.resources} resource{r.resources === 1 ? "" : "s"}</p></> })} />
      </Panel>
      <Panel title="Token economics by model" padded={false} className="mb-5">
        <Table caption="Token economics by model" rows={e.models} maxColumns={8} empty="No models served in this window." columns={economicsColumns(
          { label: "Model", render: (r) => <><span className="whitespace-nowrap font-medium text-ink">{r.model}</span><p className="whitespace-nowrap text-xs text-muted">{r.gpu_type} · {PRODUCT_LABEL[r.product] ?? r.product}</p></> })} />
      </Panel>
      <Panel title="Scenarios" padded={false}
        description={`At ${compact(s.tokens_per_second)} tokens a second a GPU and ${usd(s.price_per_million_tokens)} a million tokens. GPU cost a GPU-hour: ${Object.entries(e.assumptions.gpu_cost_per_hour).map(([k, v]) => `${k} ${usd(v)}`).join(", ")}.`}>
        <Table caption="Token economics scenarios" rows={s.cases} maxColumns={5} columns={[
          { label: "Case", render: (c) => <span className="font-medium text-ink">{c.case}</span> },
          { label: "Utilisation", align: "right", render: (c) => pct(c.utilisation * 100, 0) },
          { label: "Throughput", align: "right", render: (c) => `${num(c.throughput, 1)}×` },
          { label: "Tokens / GPU-h", align: "right", render: (c) => compact(c.tokens_per_gpu_hour) },
          { label: "Revenue / GPU-h", align: "right", render: (c) => usd(c.revenue_per_gpu_hour) },
        ]} />
      </Panel>
    </>
  );
}
