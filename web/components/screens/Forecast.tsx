"use client";
// Capacity › Forecast (docs/FORECAST.md): GPU demand per month (P50, P90, committed) against supply per GPU type, the
// first shortfall with the projects and items behind it, and the recommendations. Read-only: "Use this" opens the
// reservation form or the pipeline item with the values filled in as a draft; nothing changes until the person commits.
import Link from "next/link";
import { useId, useState } from "react";
import { api } from "@/lib/api";
import { costText, encodeDraft, withDraft } from "@/lib/assistant";
import { Forecast, MonthRow, n1, Recommendation, Series, Shortfall, STAGE_TONE } from "@/lib/capacity";
import { useLoad } from "@/lib/useLoad";
import { useProject } from "@/lib/project";
import { Badge, Disclosure, DisclosureButton, ErrorBox, InfoTip, LinkButton, Loading, Note, Panel, Segmented, splitFirst, Tag } from "@/components/ui";
import { Icon } from "@/components/icons";

type Scenario = Forecast["scenario"];
const SCENARIOS: { key: Scenario; label: string }[] = [{ key: "committed", label: "Committed" }, { key: "likely", label: "Likely" }, { key: "all", label: "All ideas" }];
const HORIZONS = [3, 6, 12, 18];

export default function ForecastPage() {
  const { project, access } = useProject();
  const admin = !!access.is_org_admin;
  const [scenario, setScenario] = useState<Scenario>("likely");
  const [horizon, setHorizon] = useState(6);
  const [gpu, setGpu] = useState<string | null>(null);
  const f = useLoad(() => api<Forecast>(`/v1/capacity/forecast?horizon=${horizon}&scenario=${scenario}${admin ? "" : `&project_id=${project.id}`}`),
    [horizon, scenario, admin, project.id]);
  const data = f.data;
  const series = data?.series.filter((s) => s.months.some((m) => m.demand.p50 > 0 || (m.supply?.total ?? 0) > 0)) ?? [];
  const short = new Map((data?.shortfalls ?? []).map((s) => [s.gpu_type, s]));
  const current = series.find((s) => s.gpu_type === gpu) ?? series.find((s) => short.has(s.gpu_type)) ?? series[0];
  const base = `/p/${project.id}`;

  return (
    <>
      <div className="mb-4 flex flex-wrap items-center gap-3" data-testid="forecast-controls">
        <Segmented label="Scenario" options={SCENARIOS} value={scenario} onChange={setScenario} />
        <label className="flex items-center gap-2 text-xs text-muted">Horizon
          <select id="forecast-horizon" className="h-8 rounded-md border border-line bg-white px-2 text-sm text-ink" value={horizon}
            onChange={(e) => setHorizon(Number(e.target.value))}>
            {HORIZONS.map((h) => <option key={h} value={h}>{h} months</option>)}</select></label>
        {series.length > 1 && <Segmented label="GPU type" options={series.map((s) => ({ key: s.gpu_type, label: s.gpu_type }))}
          value={current?.gpu_type ?? ""} onChange={setGpu} />}
        <span className="ml-auto text-xs text-muted">{data?.data_as_of ? `Usage as of ${new Date(data.data_as_of).toLocaleString("en-AU")}` : ""}</span>
      </div>
      <ErrorBox error={f.error} />
      {f.loading && !data ? <Loading rows={6} /> : data && <>
        {data.scope === "project" && <div className="mb-4 flex items-center gap-2 text-xs text-muted"><span>This project&apos;s share of the forecast.</span>
          <InfoTip label="About this forecast">You see this project&apos;s share of the forecast: its run rate and its pipeline. Supply, quotas,
            reservations and the organisation&apos;s totals are for organisation admins.</InfoTip></div>}
        {current && short.get(current.gpu_type) ? <ShortfallNote s={short.get(current.gpu_type)!} />
          : admin && current && <div role="status" data-testid="forecast-no-shortfall"><Note>No shortfall for {current.gpu_type} in this horizon.</Note></div>}
        {(data.provisioning ?? []).length > 0 && <p className="mb-4 text-xs text-muted" data-testid="forecast-provisioning"
          title={`${data.provisioning.map((p) => `${p.name}: ${p.gpus} × ${p.gpu_type}, ${p.project}`).join("; ")}. Ordered capacity counts as committed spend.`}>
          Includes {n1(data.provisioning.reduce((n, p) => n + p.gpus, 0))} GPUs still provisioning ({data.provisioning.map((p) => p.name).join(", ")}).</p>}
        {current && <Panel className="mb-6" title={`${current.gpu_type} demand against supply`} descriptionVisible
          description={admin ? `Quota ${current.quota}${current.quota_scope === "all" ? " (shared by every GPU type)" : ""} · pools in ${current.regions.join(", ")}: ${current.pool} GPUs`
            : "This project's demand"}>
          <ForecastChart s={current} admin={admin} />
        </Panel>}
        {current && short.get(current.gpu_type) && <Contributors s={short.get(current.gpu_type)!} />}
        {admin && <Recommendations recs={data.recommendations} base={base} />}
        <Panel className="mb-6" title="Pipeline in this forecast" description="Each item weighted by its likelihood (GPUs per month). Items outside the scenario count as 0."
          actions={<Link href={`${base}/capacity?tab=pipeline`} className="text-xs font-medium text-accent hover:underline">Edit the pipeline</Link>} padded={false}>
          <div className="overflow-x-auto"><table className="w-full text-sm" data-testid="forecast-items">
            <thead><tr className="border-b border-line text-left text-xs text-muted">
              <th className="px-4 py-2 font-medium">Item</th><th className="px-2 py-2 font-medium">Project</th><th className="px-2 py-2 font-medium">Stage</th>
              {data.months.map((m) => <th key={m.month} className="px-2 py-2 text-right font-medium">{m.label.split(" ")[0]}</th>)}</tr></thead>
            <tbody>{data.items.map((i) => (
              <tr key={i.id} className={`border-b border-line last:border-0 ${i.included ? "" : "text-muted"}`}>
                <td className="px-4 py-2"><span className="font-medium text-ink">{i.name}</span> <span className="text-muted">{i.gpu_count} × {i.gpu_type}</span></td>
                <td className="px-2 py-2">{i.project}</td>
                <td className="px-2 py-2"><Badge value={i.stage} tone={STAGE_TONE[i.stage]} label={`${i.stage} ${Math.round(i.likelihood * 100)}%`} /></td>
                {i.by_month.map((v, j) => <td key={j} className="tabular px-2 py-2 text-right">{v ? n1(v) : "–"}</td>)}
              </tr>))}
              {!data.items.length && <tr><td className="px-4 py-3 text-muted" colSpan={3 + data.months.length}>No pipeline items yet.</td></tr>}</tbody>
          </table></div>
        </Panel>
        <Disclosure className="mb-6" testId="forecast-method" summary="Method, assumptions and data gaps">
          <dl className="space-y-2">{(["summary", "baseline", "pipeline", "p50", "p90", "committed", "supply", "gap", "reservation_rule"] as const).map((k) => (
            <div key={k}><dt className="text-xs font-medium text-muted">{(k.charAt(0).toUpperCase() + k.slice(1)).replace("_", " ")}</dt><dd className="text-body">{String(data.method[k])}</dd></div>))}</dl>
          <ul className="mt-3 list-disc space-y-1 pl-5 text-muted">{data.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
          {data.data_gaps.length > 0 && <ul className="mt-3 space-y-1">{data.data_gaps.map((g) => (
            <li key={g.source} className="flex gap-2"><Icon name="info" size={14} className="mt-1 shrink-0 text-amber-600" /><span>{g.reason}</span></li>))}</ul>}
          <p className="mt-3 text-xs text-muted">Sources: {data.citations.map((c, i) => <span key={c.id}>{i ? " · " : ""}<Link className="text-accent hover:underline" href={base + c.page} title={c.resource}>{c.label}</Link></span>)}</p>
        </Disclosure>
      </>}
    </>
  );
}

function ShortfallNote({ s }: { s: Shortfall }) {
  return (
    <div role="status" data-testid="forecast-shortfall" className="mb-4 flex gap-3 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-950">
      <Icon name="warning" size={16} className="mt-0.5 shrink-0 text-red-600" />
      <div className="min-w-0">
        <p className="font-semibold">{s.gpu_type} runs short from {s.first_label}{s.region ? ` in ${s.region}` : ""}</p>
        <p className="mt-1">P50 demand {n1(s.demand_p50)} GPUs (P90 {n1(s.demand_p90)}) against a supply of {n1(s.supply)}, set by the {s.binding === "quota" ? "GPU quota" : "region pool"}.</p>
        <p className="mt-1 text-xs text-red-900/80 tabular">{s.gpus_needed} more {s.gpus_needed === 1 ? "GPU" : "GPUs"} needed at the peak in {s.peak_label} · short in {s.months_short} of the months shown</p>
      </div>
    </div>
  );
}

function Contributors({ s }: { s: Shortfall }) {
  const total = s.contributors.reduce((n, c) => n + c.gpus, 0) || 1;
  return (
    <Panel className="mb-6" title={`What makes up ${s.gpu_type} demand in ${s.first_label}`} description="By project: today's run rate (metered) and the pipeline items, weighted by likelihood." padded={false}>
      <table className="w-full text-sm" data-testid="forecast-contributors">
        <thead><tr className="border-b border-line text-left text-xs text-muted"><th className="px-4 py-2 font-medium">Project</th><th className="px-2 py-2 font-medium">Source</th>
          <th className="px-2 py-2 font-medium">Stage</th><th className="px-2 py-2 text-right font-medium">GPUs (P50)</th><th className="w-1/4 px-4 py-2 font-medium"><span className="sr-only">Share</span></th></tr></thead>
        <tbody>{s.contributors.map((c) => (
          <tr key={`${c.project_id}-${c.item_id ?? "base"}`} className="border-b border-line last:border-0">
            <td className="px-4 py-2 font-medium text-ink">{c.project}</td>
            <td className="px-2 py-2">{c.name}{c.kind !== "baseline" && <span className="text-muted"> · {c.kind.replace("_", "-")}</span>}</td>
            <td className="px-2 py-2">{c.stage ? <Badge value={c.stage} tone={STAGE_TONE[c.stage]} /> : <Tag>metered</Tag>}</td>
            <td className="tabular px-2 py-2 text-right">{n1(c.gpus)}</td>
            <td className="px-4 py-2"><div className="h-1.5 rounded-full bg-slate-100"><div className="h-1.5 rounded-full bg-[var(--color-mark)]" style={{ width: `${(c.gpus / total) * 100}%` }} /></div></td>
          </tr>))}</tbody>
      </table>
    </Panel>
  );
}

function Recommendations({ recs, base }: { recs: Recommendation[]; base: string }) {
  if (!recs.length) return null;
  const href = (r: Recommendation) => {
    if (!r.draft || !r.page) return r.page ? base + r.page : null;
    const step = r.draft.form === "reservation" ? "forecast-action" : "pipeline-confirm";
    return base + withDraft(r.page, encodeDraft("capacity-forecast", step, r.draft.form, r.draft.fields));
  };
  return (
    <section className="mb-6" aria-labelledby="forecast-recs">
      <h2 id="forecast-recs" className="mb-3 text-base font-semibold text-ink">Recommendations</h2>
      <div className="grid gap-4 lg:grid-cols-2">{recs.map((r) => {
        const to = href(r);
        const cost = costText(r.cost);
        return <RecCard key={r.id} r={r} to={to} cost={cost} />;
      })}</div>
    </section>
  );
}

// A compact recommendation: title and badge, the first sentence of why, the amount, and the rest of why, the cost basis
// and the assumptions behind Why. The text is the API's (products/capacity), unchanged.
function RecCard({ r, to, cost }: { r: Recommendation; to: string | null; cost: string | null }) {
  const [head, rest] = splitFirst(r.why);
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <article data-testid={`forecast-rec-${r.id}`} className={`flex flex-col rounded-lg border bg-white p-4 ${r.recommended ? "border-accent/50" : "border-line"}`}>
      <header className="flex items-start justify-between gap-3">
        <h3 className="text-base font-semibold text-ink">{r.title}</h3>
        {r.recommended ? <Badge value="recommended" tone="accent" label="Recommended" /> : <Badge value="alternative" tone="neutral" label="Alternative" />}
      </header>
      <p className="mt-1 text-sm leading-5 text-body">{head}</p>
      <p className="mt-2 text-sm">{cost ? <span className="font-semibold tabular text-ink">{cost}</span> : <span className="text-xs text-muted">{r.cost.basis}</span>}</p>
      <div className="mt-auto flex items-center justify-between gap-3 pt-3">
        <span className="flex items-center gap-3">
          <DisclosureButton open={open} controls={id} onClick={() => setOpen(!open)}>Why</DisclosureButton>
          {r.citations.length > 0 && <span className="inline-flex items-center gap-1 text-xs text-muted">Sources <InfoTip label="Sources">{r.citations.join(", ")}</InfoTip></span>}
        </span>
        {to && (r.draft && (r.recommended || r.kind === "move")
          ? <span data-testid="forecast-use-this"><LinkButton href={to} variant={r.recommended ? "primary" : "secondary"} icon="sparkles">Use this</LinkButton></span>
          : <Link href={to} className="text-xs font-medium text-accent hover:underline">Open {r.kind === "release" ? "GPU utilisation" : "quotas"}</Link>)}
      </div>
      <div id={id} hidden={!open} className="mt-3 space-y-2 border-t border-line pt-3 text-xs leading-5 text-body">
        {rest && <p>{rest}</p>}
        {cost && <p className="text-muted">{r.cost.basis}</p>}
        {r.assumptions.length > 0 && <ul className="list-disc space-y-1 pl-4 text-muted">{r.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>}
      </div>
    </article>
  );
}

// ---- the chart: P50 line, P90 band, committed (dashed) and supply (step), shortfall months shaded, a table view

function niceMax(v: number) {
  if (v <= 0) return 4;
  const p = 10 ** Math.floor(Math.log10(v));
  const n = v / p;
  return ([1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find((x) => n <= x) ?? 10) * p;
}

const C = { p50: "var(--color-mark)", band: "#c7d2fe", committed: "#64748b", supply: "#0f172a" };

export function ForecastChart({ s, admin }: { s: Series; admin: boolean }) {
  const [hover, setHover] = useState<number | null>(null);
  const [asTable, setAsTable] = useState(false);
  const rows = s.months;
  const W = 760, H = 270, left = 44, right = 118, top = 14, bottom = 30;
  const max = niceMax(Math.max(...rows.map((m) => Math.max(m.demand.p90, m.supply?.total ?? 0, m.demand.committed))) * 1.05);
  const band = (W - left - right) / rows.length;
  const x = (j: number) => left + band * j + band / 2;
  const y = (v: number) => top + (H - top - bottom) * (1 - v / max);
  const line = (vals: number[]) => vals.map((v, j) => `${j ? "L" : "M"}${x(j)},${y(v)}`).join(" ");
  const bandPath = `${line(rows.map((m) => m.demand.p90))} ${rows.map((m, j) => `L${x(rows.length - 1 - j)},${y(rows[rows.length - 1 - j].demand.p50)}`).join(" ")} Z`;
  const supply = admin && rows[0].supply ? rows.map((m, j) => `${j ? "L" : "M"}${left + band * j},${y(m.supply!.total)} L${left + band * (j + 1)},${y(m.supply!.total)}`).join(" ") : null;
  const ticks = Number.isInteger(max / 4) ? [0, max / 4, max / 2, (3 * max) / 4, max] : [0, max / 2, max];
  // End labels, pushed apart so they never overlap.
  const lastJ = rows.length - 1;
  const ends = [
    { k: "P90", v: rows[lastJ].demand.p90, c: "#a5b4fc" }, { k: "P50", v: rows[lastJ].demand.p50, c: C.p50 },
    { k: "Committed", v: rows[lastJ].demand.committed, c: C.committed },
    ...(supply ? [{ k: "Supply", v: rows[lastJ].supply!.total, c: C.supply }] : []),
  ].map((e) => ({ ...e, y: y(e.v) })).sort((a, b) => a.y - b.y);
  for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 13) ends[i].y = ends[i - 1].y + 13;
  const peak = rows.reduce((b, m, j) => (m.demand.p50 > rows[b].demand.p50 ? j : b), 0);
  const label = `${s.gpu_type} forecast. Peak P50 ${n1(rows[peak].demand.p50)} GPUs in ${rows[peak].label}` +
    (admin ? `; supply ${n1(rows[peak].supply?.total ?? 0)}` : "");

  return (
    <figure data-testid="forecast-chart">
      <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted">
        <Legend swatch={<span className="h-0.5 w-4 rounded" style={{ background: C.p50 }} />} text="P50 demand" />
        <Legend swatch={<span className="h-2.5 w-4 rounded-sm" style={{ background: C.band }} />} text="P50 to P90" />
        <Legend swatch={<span className="w-4 border-t-2 border-dashed" style={{ borderColor: C.committed }} />} text="Committed only" />
        {supply && <Legend swatch={<span className="h-0.5 w-4" style={{ background: C.supply }} />} text="Supply (reserved + on-demand headroom)" />}
        {admin && <Legend swatch={<span className="h-2.5 w-4 rounded-sm bg-red-50 ring-1 ring-red-200" />} text="Short at P50 (month in red)" />}
        <button className="ml-auto rounded-md border border-line px-2 py-1 text-xs font-medium text-muted hover:bg-subtle hover:text-ink" onClick={() => setAsTable(!asTable)}
          data-testid="forecast-table-toggle">{asTable ? "Show chart" : "Show table"}</button>
      </div>
      {asTable ? <MonthTable rows={rows} admin={admin} /> : (
        <div className="relative">
          <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label={label}>
            {rows.map((m, j) => m.status === "short" || m.status === "at_risk" ? (
              <rect key={`s${j}`} x={left + band * j + 1} y={top} width={band - 2} height={H - top - bottom} rx={4}
                fill={m.status === "short" ? "#fef2f2" : "#fffbeb"} />) : null)}
            {ticks.map((t) => (
              <g key={t}>
                <line x1={left} x2={W - right} y1={y(t)} y2={y(t)} stroke="var(--color-grid)" strokeWidth={1} />
                <text x={left - 8} y={y(t) + 4} textAnchor="end" fontSize={11} fill="var(--color-muted)">{n1(t)}</text>
              </g>))}
            <path d={bandPath} fill={C.band} opacity={0.7} />
            <path d={line(rows.map((m) => m.demand.committed))} fill="none" stroke={C.committed} strokeWidth={2} strokeDasharray="5 4" />
            {supply && <path d={supply} fill="none" stroke={C.supply} strokeWidth={2} />}
            <path d={line(rows.map((m) => m.demand.p50))} fill="none" stroke={C.p50} strokeWidth={2} />
            {rows.map((m, j) => <circle key={j} cx={x(j)} cy={y(m.demand.p50)} r={4} fill={C.p50} stroke="white" strokeWidth={2} />)}
            {ends.map((e) => <text key={e.k} x={W - right + 8} y={e.y + 4} fontSize={10} fill="var(--color-body)">
              <tspan fill={e.c}>■</tspan> {e.k} {n1(e.v)}</text>)}
            {rows.map((m, j) => <text key={m.month} x={x(j)} y={H - 10} textAnchor="middle" fontSize={11} fill={m.status === "short" ? "#b91c1c" : "var(--color-muted)"}
              fontWeight={m.status === "short" ? 600 : 400}>{m.label.replace(" 20", " ’")}</text>)}
            <line x1={left} x2={W - right} y1={H - bottom} y2={H - bottom} stroke="var(--color-line)" strokeWidth={1} />
            {hover !== null && <line x1={x(hover)} x2={x(hover)} y1={top} y2={H - bottom} stroke="var(--color-muted)" strokeWidth={1} strokeDasharray="2 3" />}
            {rows.map((m, j) => <rect key={`h${j}`} x={left + band * j} y={top} width={band} height={H - top - bottom} fill="transparent"
              onMouseEnter={() => setHover(j)} onMouseLeave={() => setHover(null)} />)}
          </svg>
          {hover !== null && <Tip m={rows[hover]} admin={admin} left={`${(x(hover) / W) * 100}%`} />}
        </div>
      )}
    </figure>
  );
}

function Legend({ swatch, text }: { swatch: React.ReactNode; text: string }) {
  return <span className="inline-flex items-center gap-2">{swatch}{text}</span>;
}

function Tip({ m, admin, left }: { m: MonthRow; admin: boolean; left: string }) {
  return (
    <div className="pointer-events-none absolute top-0 z-10 w-52 -translate-x-1/2 rounded-md border border-line bg-white px-3 py-2 text-xs shadow-sm" style={{ left }}>
      <div className="mb-1 flex items-center justify-between font-medium text-ink">{m.label}{m.status && m.status !== "ok" && <Badge value={m.status === "short" ? "short" : "at risk"} tone={m.status === "short" ? "bad" : "warn"} />}</div>
      <Row k="Run rate today" v={m.demand.baseline} /><Row k="Pipeline (weighted)" v={m.demand.pipeline} />
      <Row k="P50" v={m.demand.p50} strong /><Row k="P90" v={m.demand.p90} /><Row k="Committed only" v={m.demand.committed} />
      {admin && m.supply && <><Row k="Reserved" v={m.supply.reserved} /><Row k="On-demand headroom" v={m.supply.on_demand} /><Row k="Supply" v={m.supply.total} strong />
        <Row k="Gap at P50" v={m.gap ?? 0} /></>}
    </div>
  );
}
const Row = ({ k, v, strong }: { k: string; v: number; strong?: boolean }) =>
  <div className={`flex justify-between tabular ${strong ? "font-medium text-ink" : "text-body"}`}><span>{k}</span><span>{n1(v)}</span></div>;

function MonthTable({ rows, admin }: { rows: MonthRow[]; admin: boolean }) {
  return (
    <div className="overflow-x-auto"><table className="w-full text-sm" data-testid="forecast-month-table">
      <thead><tr className="border-b border-line text-left text-xs text-muted">
        {["Month", "Run rate", "Pipeline", "P50", "P90", "Committed", ...(admin ? ["Reserved", "On demand", "Supply", "Gap (P50)", "Status"] : [])].map((h, i) =>
          <th key={h} className={`px-2 py-2 font-medium ${i ? "text-right" : ""}`}>{h}</th>)}</tr></thead>
      <tbody>{rows.map((m) => (
        <tr key={m.month} className="border-b border-line last:border-0">
          <td className="px-2 py-1.5 font-medium text-ink">{m.label}</td>
          {[m.demand.baseline, m.demand.pipeline, m.demand.p50, m.demand.p90, m.demand.committed].map((v, i) => <td key={i} className="tabular px-2 py-1.5 text-right">{n1(v)}</td>)}
          {admin && m.supply && <>{[m.supply.reserved, m.supply.on_demand, m.supply.total, m.gap ?? 0].map((v, i) => <td key={i} className="tabular px-2 py-1.5 text-right">{n1(v)}</td>)}
            <td className="px-2 py-1.5 text-right"><Badge value={m.status === "at_risk" ? "at risk" : m.status ?? ""} tone={m.status === "short" ? "bad" : m.status === "at_risk" ? "warn" : "ok"} /></td></>}
        </tr>))}</tbody>
    </table></div>
  );
}
