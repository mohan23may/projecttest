"use client";
// GPU utilisation (docs/FLEET.md, A1.23, F.6): how busy the GPUs this project holds are, what idle time costs, and what to
// do about it; and the token economics of its deployments. GPU time comes from metering, amounts from billing, busy from
// DCGM SM active. The console only shows what the API returns.
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useId, useState } from "react";
import { api, qs } from "@/lib/api";
import { compact, day, num } from "@/lib/format";
import { KIND_LABEL, pct, REC_LABEL, recommendationHref, Tokens, usd, UtilResource, Utilisation } from "@/lib/fleet";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { LineChart, SERIES } from "@/components/ColumnChart";
import { Badge, DisclosureButton, EmptyState, ErrorBox, Kpi, Loading, Note, Panel, Segmented, splitFirst } from "@/components/ui";

export const DAYS = [{ key: "7", label: "7 days" }, { key: "30", label: "30 days" }] as const;
export type Days = (typeof DAYS)[number]["key"];

const SEVERITY_TONE = { critical: "bad", warning: "warn", info: "info" } as const;

export function RecommendationBadge({ r, projectId }: { r: UtilResource["recommendation"]; projectId: string }) {
  if (!r) return <span className="text-xs text-muted">None</span>;
  const href = recommendationHref(projectId, r);
  return (
    <div className="min-w-[12rem] max-w-[18rem]">
      <Badge value={r.code} tone={SEVERITY_TONE[r.severity]} label={REC_LABEL[r.code] ?? r.code} />
      <RecMessage text={r.message} />
      {href && <Link href={href} className="text-xs font-medium text-accent hover:underline">Open {r.link?.kind.replaceAll("_", " ")}</Link>}
    </div>
  );
}

// The first sentence of a recommendation, with the rest behind Details (the text is the API's).
function RecMessage({ text }: { text: string }) {
  const [head, rest] = splitFirst(text);
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <div className="mt-1 whitespace-normal text-xs leading-5 text-muted">
      <p>{head}{rest && <> <DisclosureButton open={open} controls={id} onClick={() => setOpen(!open)}>Details</DisclosureButton></>}</p>
      {rest && <p id={id} hidden={!open}>{rest}</p>}
    </div>
  );
}

// A thin bar with the value beside it, for a percentage in a table cell.
export function PctBar({ value, warnBelow, warnAbove }: { value: number; warnBelow?: number; warnAbove?: number }) {
  const off = (warnBelow !== undefined && value < warnBelow) || (warnAbove !== undefined && value > warnAbove);
  return (
    <span className="inline-flex items-center gap-2">
      <span className="h-1.5 w-14 overflow-hidden rounded-full bg-grid" aria-hidden>
        <span className={`block h-full rounded-full ${off ? "bg-warn" : "bg-mark"}`} style={{ width: `${Math.max(0, Math.min(100, value))}%` }} />
      </span>
      <span className="tabular">{pct(value)}</span>
    </span>
  );
}

export function UtilisationOverview() {
  const { project } = useProject();
  const router = useRouter();
  const [days, setDays] = useState<Days>("7");
  const { data, error, loading } = useLoad(() => api<Utilisation>(`/v1/utilisation${qs({ project_id: project.id, days })}`), [project.id, days]);
  const t = data?.totals;
  const open = (r: UtilResource) => router.push(`/p/${project.id}/utilisation/${r.kind}/${r.id}?days=${days}`);
  const recs = (data?.resources ?? []).filter((r) => r.recommendation);
  return (
    <>
      <div className="mb-5 flex flex-wrap items-center gap-3">
        <Segmented label="Window" value={days} onChange={setDays} options={[...DAYS]} />
        {data && <span className="text-xs text-muted">Busy means DCGM SM active: the share of cycles the GPU&apos;s multiprocessors had work. Idle cost is cost × (1 − utilisation).</span>}
      </div>
      <ErrorBox error={error} />
      {loading && !data ? <Loading rows={4} /> : data && t && (!data.resources.length ? (
        <EmptyState icon="gpu" title="No GPUs held in this window" text="Bare metal, clusters, GPU instances, deployments, jobs and workspaces show here once they hold GPUs." />
      ) : <>
        <div className="mb-5 grid grid-cols-2 gap-4 lg:grid-cols-5">
          <Kpi label="GPUs allocated now" value={num(t.gpus_allocated, 1)} note={`${data.resources.filter((r) => r.live).length} live resources`} />
          <Kpi label="Utilisation" value={pct(t.utilisation_pct)} note={`GPU util ${pct(t.gpu_util_pct)} (reported)`} />
          <Kpi label="Busy / held GPU-hours" value={<>{num(t.gpu_hours_busy, 0)}<span className="text-base font-normal text-muted"> / {num(t.gpu_hours_allocated, 0)}</span></>}
            note={`${num(t.power_kwh, 0)} kWh drawn`} />
          <Kpi label={`Cost (${data.currency})`} value={usd(t.cost, true)} note={`Last ${data.days} days, rated`} />
          <Kpi label={`Idle cost (${data.currency})`} value={usd(t.idle_cost, true)} note={Number(t.cost) ? `${pct((100 * Number(t.idle_cost)) / Number(t.cost), 0)} of cost` : "–"} />
        </div>
        {recs.length > 0 && <Note tone={recs.some((r) => r.recommendation!.severity !== "info") ? "warn" : "info"}>
          {recs.length} recommendation{recs.length === 1 ? "" : "s"}: {recs.map((r) => `${r.name} (${(REC_LABEL[r.recommendation!.code] ?? r.recommendation!.code).toLowerCase()})`).join(", ")}.
        </Note>}
        <Panel title="Utilisation by day" description={`Busy GPU-hours over allocated GPU-hours, all resources counted in the totals. Scale-out above ${data.thresholds.high_utilisation_pct}%, idle below ${data.thresholds.low_utilisation_pct}%.`} className="mb-5">
          <LineChart bare title="Utilisation by day" max={100} format={(v) => `${Math.round(v)}%`}
            points={data.by_day.map((d) => ({ key: d.date, label: day(d.date), values: [d.gpu_hours_allocated ? d.utilisation_pct : null] }))}
            series={[{ key: "util", label: "Utilisation", color: SERIES[0] }]} />
        </Panel>
        <Panel title="Resources" description="Select a resource for its GPUs now and its hourly readings." padded={false}>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <caption className="sr-only">Resources holding GPUs</caption>
              <thead className="border-b border-line bg-subtle text-xs font-medium text-muted">
                <tr>{["Resource", "GPUs", "Utilisation", "Memory", "Cost (USD)", "Idle cost", "Recommendation"].map((h, i) =>
                  <th key={h} scope="col" className={`whitespace-nowrap px-4 py-2.5 font-medium ${i > 0 && i < 6 ? "text-right" : ""}`}>{h}</th>)}</tr>
              </thead>
              <tbody>
                {data.resources.map((r) => (
                  <tr key={`${r.kind}/${r.id}`} onClick={(e) => { if (!(e.target as HTMLElement).closest("a")) open(r); }}
                    className="cursor-pointer border-b border-line align-top last:border-0 hover:bg-slate-50">
                    <td className="min-w-[11rem] px-4 py-3">
                      <button type="button" className="whitespace-nowrap font-medium text-accent hover:underline" onClick={() => open(r)}>{r.name}</button>
                      <p className="text-xs text-muted">{KIND_LABEL[r.kind] ?? r.kind} · {r.gpu_type} · {r.region}{!r.in_totals ? " · inside a cluster" : ""}</p>
                    </td>
                    <td className="px-4 py-3 text-right tabular">{num(r.gpus, 2)}{!r.live && <p className="text-xs text-muted">released</p>}</td>
                    <td className="whitespace-nowrap px-4 py-3 text-right"><PctBar value={r.utilisation_pct} warnBelow={data.thresholds.low_utilisation_pct} /><p className="text-xs text-muted">SM active</p></td>
                    <td className="px-4 py-3 text-right tabular">{pct(r.memory_used_pct)}</td>
                    <td className="px-4 py-3 text-right tabular">{usd(r.cost)}{r.cost_basis === "rate_card_estimate" && <p className="text-xs text-muted">estimate</p>}</td>
                    <td className="px-4 py-3 text-right tabular">{usd(r.idle_cost)}</td>
                    <td className="px-4 py-3"><RecommendationBadge r={r.recommendation} projectId={project.id} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      </>)}
    </>
  );
}

export function TokenEconomics() {
  const { project } = useProject();
  const [days, setDays] = useState<Days>("7");
  const { data, error, loading } = useLoad(() => api<Tokens>(`/v1/utilisation/tokens${qs({ project_id: project.id, days })}`), [project.id, days]);
  return (
    <>
      <div className="mb-5 flex flex-wrap items-center gap-3">
        <Segmented label="Window" value={days} onChange={setDays} options={[...DAYS]} />
        <span className="text-xs text-muted">Cost per million is per million output tokens: GPU cost ÷ output tokens × 1,000,000.</span>
      </div>
      <ErrorBox error={error} />
      {loading && !data ? <Loading rows={3} /> : data && (!data.items.length ? (
        <EmptyState icon="trend" title="No token traffic in this window" text="Dedicated and shared deployments and the serverless models this project calls show here once they serve tokens." />
      ) : (
        <Panel title="Tokens per GPU-hour" description="Per deployment and per serverless model. A serverless row is your share of the shared pool." padded={false}>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <caption className="sr-only">Token economics</caption>
              <thead className="border-b border-line bg-subtle text-xs font-medium text-muted">
                <tr>{["Name", "GPU-hours", "Output tokens", "Tokens / GPU-h", "Cost / M tokens (USD)", "Serverless, same tokens", "Cheaper"].map((h, i) =>
                  <th key={h} scope="col" className={`px-4 py-2.5 font-medium ${i > 0 ? "text-right" : ""}`}>{h}</th>)}</tr>
              </thead>
              <tbody>
                {data.items.map((r) => (
                  <tr key={r.id} className="border-b border-line last:border-0">
                    <td className="px-4 py-3">
                      {r.href_kind === "deployment" ? <Link className="whitespace-nowrap font-medium text-accent hover:underline" href={`/p/${project.id}/deployments/${r.id}`}>{r.name}</Link>
                        : <span className="font-medium text-ink">{r.name}</span>}
                      <p className="text-xs text-muted">{r.kind}{r.gpu_type ? ` · ${r.gpu_type}` : ""}{r.gpus ? ` × ${num(r.gpus, 2)}` : ""} · {num(r.requests)} requests</p>
                    </td>
                    <td className="px-4 py-3 text-right tabular">{r.gpu_hours === null ? "–" : num(r.gpu_hours, 1)}</td>
                    <td className="px-4 py-3 text-right tabular">{compact(r.output_tokens)}
                      <p className="whitespace-nowrap text-xs text-muted">in {compact(r.input_tokens)} · cached {compact(r.cached_tokens)}</p></td>
                    <td className="px-4 py-3 text-right tabular">{r.tokens_per_gpu_hour === null ? "–" : compact(r.tokens_per_gpu_hour)}</td>
                    <td className="px-4 py-3 text-right tabular" data-testid="token-cost-per-million">{r.comparable === false
                      ? <span title={`${usd(r.cost_per_million_tokens)} per million output tokens from ${compact(r.output_tokens)} tokens. A comparison needs at least ${compact(r.min_output_tokens ?? 0)} output tokens in the window.`}
                        className="text-xs text-muted">Too little traffic to compare<span className="block">{compact(r.output_tokens)} output tokens</span></span>
                      : usd(r.cost_per_million_tokens)}<p className="whitespace-nowrap text-xs text-muted">{usd(r.cost)} in all</p></td>
                    <td className="px-4 py-3 text-right tabular">{r.serverless_cost_same_tokens === null ? "–" : <>{usd(r.serverless_cost_same_tokens)}
                      {r.serverless_model && <p className="text-xs text-muted">{r.serverless_model}</p>}</>}</td>
                    <td className="px-4 py-3 text-right">{r.cheaper ? <Badge value={r.cheaper} tone={r.cheaper === "serverless" ? "warn" : "ok"} /> : <span className="text-xs text-muted">–</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      ))}
    </>
  );
}
