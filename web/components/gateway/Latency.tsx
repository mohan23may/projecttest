"use client";
// Inference measures on the gateway Overview (docs/MEASUREMENTS.md): time to first token, inter-token latency, time
// per output token, output tokens per second per request, and goodput, the share of requests that met the
// service-level objective in force for them. The objective is set per project, per service tier or per key here.
import { useState } from "react";
import { api, ApiKey, Page, qs } from "@/lib/api";
import { day, money, num } from "@/lib/format";
import { Analytics, ms, pct, Slos, TIER_INFO } from "@/lib/gateway";
import { send } from "@/lib/platform";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { LineChart, SERIES } from "@/components/ColumnChart";
import { Button, ErrorBox, inputCls, Kpi, Panel, Suggested } from "@/components/ui";
import { DraftBanner } from "@/components/Assistant";
import { useDraft } from "@/lib/assistant";

const TIERS = ["priority", "standard", "background", "batch"];

export function LatencyKpis({ a }: { a: Analytics }) {
  const T = a.totals, slo = a.slo?.project ?? a.slo?.default;
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
      <Kpi label="Goodput" value={pct(T.goodput)} note={`${num(T.slo_met ?? 0)} of ${num(T.requests + T.errors)} met the objective`} />
      <Kpi label="Time to first token p95" value={ms(T.p95_ttft_ms)} note={slo ? `objective ${ms(slo.ttft_ms)}` : undefined} />
      <Kpi label="Inter-token latency p95" value={ms(T.p95_itl_ms)} note={`p50 ${ms(T.p50_itl_ms)}${slo ? ` · objective ${ms(slo.itl_ms)}` : ""}`} />
      <Kpi label="Time per output token" value={ms(T.p50_tpot_ms)} note={`p50 · p95 ${ms(T.p95_tpot_ms)}`} />
      <Kpi label="Output speed" value={T.p50_output_tps === null || T.p50_output_tps === undefined ? "–" : `${num(T.p50_output_tps, 1)} tok/s`} note="p50 per request, end to end" />
    </div>
  );
}

export function LatencyCharts({ a }: { a: Analytics }) {
  const days = a.by_day, slo = a.slo?.project ?? a.slo?.default;
  // The objective is drawn only when it is near the data; far above it would flatten the lines (it is in the tiles).
  const near = (target: number | undefined, vals: (number | null | undefined)[]) =>
    target !== undefined && target <= 2.5 * Math.max(0, ...vals.map((v) => v ?? 0)) ? target : undefined;
  const ttftT = near(slo?.ttft_ms, days.map((x) => x.p95_ttft_ms)), itlT = near(slo?.itl_ms, days.map((x) => x.p95_itl_ms));
  const pts = (f: (x: Analytics["by_day"][number]) => (number | null | undefined)[]) =>
    days.map((x) => ({ key: x.day, label: day(x.day), values: f(x).map((v) => v ?? null) }));
  return (
    <div className="grid gap-4 xl:grid-cols-3">
      <Panel title="Time to first token" description={ttftT !== undefined ? "Per day. The dashed line is the project's objective." : `Per day. The objective, ${ms(slo?.ttft_ms)}, is far above.`}>
        <LineChart bare title="Time to first token" points={pts((x) => [x.p50_ttft_ms, x.p95_ttft_ms])} format={ms} height={180}
          series={[{ key: "p50", label: "p50", color: SERIES[0] }, { key: "p95", label: "p95", color: SERIES[2] }]}
          target={ttftT !== undefined ? { value: ttftT, label: "Objective" } : undefined} />
      </Panel>
      <Panel title="Inter-token latency" description={itlT !== undefined ? "Gap between streamed tokens, per day; dashed, the objective." : "Gap between streamed tokens, per day."}>
        <LineChart bare title="Inter-token latency" points={pts((x) => [x.p50_itl_ms, x.p95_itl_ms])} format={ms} height={180}
          series={[{ key: "p50", label: "p50", color: SERIES[0] }, { key: "p95", label: "p95", color: SERIES[2] }]}
          target={itlT !== undefined ? { value: itlT, label: "Objective" } : undefined} />
      </Panel>
      <Panel title="Goodput" description="Share of requests within the TTFT and inter-token objectives; refusals count as misses.">
        <LineChart bare title="Goodput" points={pts((x) => [x.goodput])} format={(v) => pct(v, 0)} height={180} max={1}
          series={[{ key: "goodput", label: "Goodput", color: SERIES[1] }]} />
      </Panel>
    </div>
  );
}

export function ModelMeasures({ a }: { a: Analytics }) {
  const rows = a.by_model.filter((m) => m.requests > 0).sort((x, y) => (y.requests + y.errors) - (x.requests + x.errors)).slice(0, 8);
  const basis: Record<string, string> = { token_prices: "token prices", gpu_time: "GPU time", mixed: "tokens and GPU time" };
  if (!rows.length) return <p className="px-5 py-8 text-center text-[13px] text-muted">No traffic in this window.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[720px] text-left text-[13px]">
        <thead className="text-[11px] uppercase tracking-wider text-muted"><tr className="border-b border-line">
          <th className="px-5 py-2 font-medium">Model</th>
          <th className="px-3 py-2 text-right font-medium">TTFT p95</th>
          <th className="px-3 py-2 text-right font-medium">ITL p95</th>
          <th className="px-3 py-2 text-right font-medium">Output tok/s</th>
          <th className="px-3 py-2 text-right font-medium">Goodput</th>
          <th className="px-3 py-2 text-right font-medium">Cost</th>
          <th className="px-5 py-2 text-right font-medium">Per 1M tokens</th>
        </tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.model} className="border-b border-line last:border-0">
              <td className="max-w-[280px] truncate px-5 py-2.5 font-mono text-xs text-ink" title={r.model}>{r.model}</td>
              <td className="px-3 py-2.5 text-right tabular">{ms(r.p95_ttft_ms)}</td>
              <td className="px-3 py-2.5 text-right tabular">{ms(r.p95_itl_ms)}</td>
              <td className="px-3 py-2.5 text-right tabular">{r.p50_output_tps == null ? "–" : num(r.p50_output_tps, 1)}</td>
              <td className="px-3 py-2.5 text-right tabular">{pct(r.goodput)}</td>
              <td className="px-3 py-2.5 text-right tabular">{r.cost == null ? "–" : money(Number(r.cost), r.currency ?? "USD")}</td>
              <td className="px-5 py-2.5 text-right tabular" title={r.cost_basis ? `From ${basis[r.cost_basis] ?? r.cost_basis}` : undefined}>
                {r.cost_per_million_tokens == null ? "–" : money(Number(r.cost_per_million_tokens), r.currency ?? "USD")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// Objectives: the default, the project's, and overrides per tier or key. Precedence key > tier > project > default.
export function SloEditor({ slo, onSaved }: { slo: Slos | undefined; onSaved: () => void }) {
  const { project, can } = useProject();
  const canEdit = can(["inference", "serverless"], "create");
  const q = qs({ project_id: project.id });
  const keys = useLoad(() => canEdit ? api<Page<ApiKey>>(`/v1/api-keys${q}`) : Promise.resolve(null), [q, canEdit]);
  const [scope, setScope] = useState<"project" | "tier" | "key">("project");
  const [ref, setRef] = useState("");
  const [ttft, setTtft] = useState("");
  const [itl, setItl] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  // The assistant's draft (docs/ASSISTANT.md): a project objective from observed latency or a reference; Save commits.
  const d = useDraft("slo", (f) => {
    setScope("project"); setRef("");
    if (typeof f.ttft_ms === "number") setTtft(String(f.ttft_ms));
    if (typeof f.itl_ms === "number") setItl(String(f.itl_ms));
  });
  const hint = (k: "ttft_ms" | "itl_ms", v: string) => d.has(k) && String(d.draft?.d[k]) === v ? <Suggested text="Suggested" /> : null;
  if (!slo) return null;
  const run = async (f: () => Promise<unknown>) => { setBusy(true); setErr(null); try { await f(); onSaved(); } catch (e) { setErr(e); } finally { setBusy(false); } };
  const save = () => run(() => api(`/v1/gateway/slo${q}`, send("PUT", { scope, ref: scope === "project" ? "" : ref, ttft_ms: Number(ttft), itl_ms: Number(itl) })));
  const remove = (s: string, r: string) => run(() => api(`/v1/gateway/slo${qs({ project_id: project.id, scope: s, ref: r })}`, { method: "DELETE" }));
  const rows: { scope: string; ref: string; name: string; ttft_ms: number; itl_ms: number; by?: string }[] = [
    { scope: "default", ref: "", name: "Default", ttft_ms: slo.default.ttft_ms, itl_ms: slo.default.itl_ms, by: "platform" },
    ...(slo.project ? [{ scope: "project", ref: "", name: "This project", ...slo.project, by: slo.project.updated_by }] : []),
    ...slo.tiers.map((t) => ({ scope: "tier", ref: t.tier, name: `Tier: ${TIER_INFO[t.tier]?.title ?? t.tier}`, ...t, by: t.updated_by })),
    ...slo.keys.map((k) => ({ scope: "key", ref: k.key_id, name: `Key: ${k.key}`, ...k, by: k.updated_by })),
  ];
  const valid = Number(ttft) >= 10 && Number(itl) >= 1 && (scope === "project" || ref);
  return (
    <Panel title="Service-level objectives" description="Goodput counts a request as good when its time to first token and its mean inter-token time (TPOT) are both within the objective that applies: the key's, else the tier's, else the project's, else the default.">
      <ErrorBox error={err} />
      <table className="w-full text-left text-[13px]">
        <thead className="text-[11px] uppercase tracking-wider text-muted"><tr className="border-b border-line">
          <th className="py-2 font-medium">Applies to</th><th className="w-24 py-2 text-right font-medium">TTFT</th><th className="w-24 py-2 text-right font-medium">ITL</th><th className="w-20" />
        </tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={`${r.scope}:${r.ref}`} className="border-b border-line last:border-0">
              <td className="py-2"><p className="text-ink">{r.name}</p>{r.by && <p className="text-[11px] text-muted">{r.scope === "default" ? slo.default.source : `set by ${r.by}`}</p>}</td>
              <td className="whitespace-nowrap py-2 pl-3 text-right tabular">{ms(r.ttft_ms)}</td>
              <td className="whitespace-nowrap py-2 pl-3 text-right tabular">{ms(r.itl_ms)}</td>
              <td className="py-2 text-right">{canEdit && r.scope !== "default" && <button type="button" disabled={busy} onClick={() => remove(r.scope, r.ref)}
                className="text-xs text-muted hover:text-red-700" aria-label={`Remove objective for ${r.name}`}>Remove</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {canEdit && <div className="mt-4" id="slo-edit"><DraftBanner draft={d.draft} committed={d.committed} onDismiss={d.dismiss} commit="Save" /></div>}
      {canEdit && (
        <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-[12rem_16rem_8rem_8rem_auto_1fr] sm:items-end">
          <label className="text-xs text-muted">Scope
            <select className={inputCls} value={scope} onChange={(e) => { setScope(e.target.value as typeof scope); setRef(""); }}>
              <option value="project">Project</option><option value="tier">Service tier</option><option value="key">API key</option>
            </select></label>
          <label className="text-xs text-muted">Which
            <select className={inputCls} value={ref} disabled={scope === "project"} onChange={(e) => setRef(e.target.value)}>
              <option value="">{scope === "project" ? "This project" : "Choose…"}</option>
              {scope === "tier" && TIERS.map((t) => <option key={t} value={t}>{TIER_INFO[t]?.title ?? t}</option>)}
              {scope === "key" && (keys.data?.items ?? []).map((k) => <option key={k.id} value={k.id}>{k.name}</option>)}
            </select></label>
          <label className="text-xs text-muted">TTFT ms {hint("ttft_ms", ttft)}<input className={inputCls} inputMode="numeric" value={ttft} onChange={(e) => setTtft(e.target.value.replace(/\D/g, ""))} placeholder="2000" /></label>
          <label className="text-xs text-muted">ITL ms {hint("itl_ms", itl)}<input className={inputCls} inputMode="numeric" value={itl} onChange={(e) => setItl(e.target.value.replace(/\D/g, ""))} placeholder="100" /></label>
          <Button disabled={busy || !valid} onClick={save}>Save</Button>
        </div>
      )}
    </Panel>
  );
}
