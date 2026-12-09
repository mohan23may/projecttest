"use client";
// AI gateway overview: traffic KPIs, requests and tokens per day, top models and keys, errors, and what the gateway
// applies to this project. Counts and timings only; the gateway never records prompts or replies.
import Link from "next/link";
import { useState } from "react";
import { api, qs } from "@/lib/api";
import { compact, day, num } from "@/lib/format";
import { Analytics, GatewayOverview, ms, pct, TIER_INFO, tokensOf } from "@/lib/gateway";
import { notBuilt } from "@/lib/deploy";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { SERIES, Sparkline, StackedColumns } from "@/components/ColumnChart";
import { Badge, CopyId, EmptyState, ErrorBox, Kpi, LinkButton, Loading, Panel, Segmented } from "@/components/ui";
import { Icon, IconName } from "@/components/icons";
import { LatencyCharts, LatencyKpis, ModelMeasures, SloEditor } from "@/components/gateway/Latency";

const WINDOWS = [{ key: "1", label: "24 hours" }, { key: "7", label: "7 days" }, { key: "30", label: "30 days" }] as const;
type Win = (typeof WINDOWS)[number]["key"];

export function ArchitectureStrip() {
  const { project } = useProject();
  const t = (tab: string) => `/p/${project.id}/gateway?tab=${tab}`;
  const stage = (title: string, sub: string, icon: IconName, items: [string, string | null][], accent = false) => (
    <div className={`min-w-0 flex-1 rounded-xl border px-4 py-3 ${accent ? "border-accent/30 bg-accent-soft/60" : "border-line bg-white"}`}>
      <div className="flex items-center gap-2">
        <span className={`grid h-7 w-7 shrink-0 place-items-center rounded-lg ${accent ? "bg-accent text-white" : "bg-slate-100 text-slate-600"}`}><Icon name={icon} size={15} /></span>
        <div className="min-w-0"><p className="truncate text-[13px] font-semibold text-ink">{title}</p><p className="truncate text-[11px] text-muted">{sub}</p></div>
      </div>
      <div className="mt-2.5 flex flex-wrap gap-1.5">
        {items.map(([label, href]) => href
          ? <Link key={label} href={href} className="rounded-md bg-white px-2 py-0.5 text-[11px] font-medium text-accent-strong ring-1 ring-accent/20 hover:bg-accent hover:text-white">{label}</Link>
          : <span key={label} className="rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700">{label}</span>)}
      </div>
    </div>
  );
  const arrow = <Icon name="arrowRight" size={18} className="hidden shrink-0 self-center text-slate-400 lg:block" />;
  return (
    <div className="flex flex-col gap-2 lg:flex-row lg:items-stretch" aria-label="How a request flows">
      <div className="lg:w-[20%]">{stage("Your application", "OpenAI or Anthropic SDK", "external", [["OpenAI format", t("connect")], ["Anthropic format", t("connect")]])}</div>
      {arrow}
      <div className="lg:flex-[1.6]">{stage("AI gateway", "One base URL, every request checked, metered and routed", "gateway",
        [["Keys and policies", t("keys")], ["Guardrails", t("guardrails")], ["Service tiers", t("tiers")], ["Routing and fallback", t("routing")], ["Prompt cache", t("caching")]], true)}</div>
      {arrow}
      <div className="lg:flex-1">{stage("Deployments", "Where the model runs", "deploy",
        [["Serverless pool", `/p/${project.id}/deployments?tab=serverless`], ["Dedicated vLLM · NIM", `/p/${project.id}/deployments?tab=list`],
          ["llm-d fleet", `/p/${project.id}/deployments?tab=list`], ["Bare metal", `/p/${project.id}/bare-metal`]])}</div>
    </div>
  );
}

export default function GatewayOverviewTab() {
  const { project } = useProject();
  const [win, setWin] = useState<Win>("7");
  const a = useLoad(() => api<Analytics>(`/v1/gateway/analytics${qs({ project_id: project.id, days: win })}`), [project.id, win]);
  const o = useLoad(() => api<GatewayOverview>(`/v1/gateway/overview${qs({ project_id: project.id })}`), [project.id]);
  if (notBuilt(a.error) && notBuilt(o.error)) return <EmptyState icon="gateway" title="Gateway analytics are not available yet"
    text="Once the gateway reports traffic, requests, tokens, latency and cache hits show here." />;
  const d = a.data;
  const days = d?.by_day ?? [];
  const reqSpark = days.map((x) => x.requests);
  const tokSpark = days.map((x) => tokensOf(x));
  const T = d?.totals;

  return (
    <div className="space-y-5">
      <ArchitectureStrip />
      <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
        <h2 className="text-[15px] font-semibold">Traffic</h2>
        <div className="flex items-center gap-2">
          <Segmented label="Time window" value={win} onChange={setWin} options={WINDOWS.map((w) => ({ key: w.key, label: w.label }))} />
          <button type="button" onClick={a.reload} aria-label="Refresh" className="grid h-8 w-8 place-items-center rounded-lg border border-line bg-white text-muted shadow-sm hover:text-ink">
            <Icon name="trend" size={15} /></button>
        </div>
      </div>
      <ErrorBox error={a.error || o.error} />
      {a.loading && !d ? <Loading rows={3} /> : T && (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
            <Kpi label="Requests" value={compact(T.requests + T.errors)} note={`${num(T.requests)} served`}><Sparkline values={reqSpark} /></Kpi>
            <Kpi label="Input tokens" value={compact(T.input_tokens + T.cached_tokens)} note={`${compact(T.cached_tokens)} from cache`}><Sparkline values={days.map((x) => x.input_tokens + x.cached_tokens)} /></Kpi>
            <Kpi label="Output tokens" value={compact(T.output_tokens)} note={`${compact(tokensOf(T))} tokens in all`}><Sparkline values={days.map((x) => x.output_tokens)} color={SERIES[2]} /></Kpi>
            <Kpi label="Latency p50" value={ms(T.p50_latency_ms)} note={`p95 ${ms(T.p95_latency_ms)}`} />
            <Kpi label="Time to first token" value={ms(T.p50_ttft_ms)} note="p50, streamed and not" />
            <Kpi label="Cache hit rate" value={pct(T.cache_hit_rate)} note="of prompt tokens" />
            <Kpi label="Error rate" value={pct(T.error_rate)} note={`${num(T.errors)} refused`} />
          </div>

          <div className="grid gap-4 xl:grid-cols-2">
            <Panel title="Requests per day" description="Requests the gateway served; refusals are counted under errors.">
              <StackedColumns bare title="Requests per day" points={days.map((x) => ({ key: x.day, label: day(x.day), values: [x.requests, x.errors] }))}
                series={[{ key: "ok", label: "Served", color: SERIES[0] }, { key: "err", label: "Refused", color: "#94a3b8" }]} format={(v) => num(v)} compactAxis={compact} />
            </Panel>
            <Panel title="Tokens per day" description="Input tokens split into new and cached; cached input is billed at a lower price.">
              <StackedColumns bare title="Tokens per day" points={days.map((x) => ({ key: x.day, label: day(x.day), values: [x.input_tokens, x.cached_tokens, x.output_tokens] }))}
                series={[{ key: "in", label: "Input", color: SERIES[0] }, { key: "cached", label: "Cached input", color: SERIES[1] }, { key: "out", label: "Output", color: SERIES[2] }]}
                format={(v) => num(v)} compactAxis={compact} />
            </Panel>
          </div>

          <div className="flex items-baseline justify-between gap-3 pt-2">
            <h2 className="text-[15px] font-semibold">Latency and goodput</h2>
            <p className="text-xs text-muted">Measured at the gateway per request; vLLM reports the same as vllm:time_to_first_token_seconds and vllm:inter_token_latency_seconds.</p>
          </div>
          <LatencyKpis a={d!} />
          <LatencyCharts a={d!} />
          <Panel title="Models: latency, goodput and cost" padded={false} description="Cost from the billing rate card: token prices on serverless, GPU time on dedicated deployments.">
            <ModelMeasures a={d!} />
          </Panel>
          <SloEditor slo={d!.slo} onSaved={a.reload} />

          <div className="grid gap-4 xl:grid-cols-3">
            <Panel title="Top models" padded={false} className="xl:col-span-2" description="By requests in the window. Routes show under the model they resolved to.">
              <BreakdownTable rows={d!.by_model.map((m) => ({ ...m, name: m.model }))} nameLabel="Model" mono />
            </Panel>
            <AtAGlance o={o.data} />
          </div>

          <div className="grid gap-4 xl:grid-cols-3">
            <Panel title="Top keys" padded={false} description="Which applications send the traffic.">
              <BreakdownTable rows={d!.by_key.map((k) => ({ ...k, name: k.key || k.key_id }))} nameLabel="Key" compactCols />
            </Panel>
            <Panel title="By service tier" padded={false} description="Priority is served first; background and batch are shed first.">
              <BreakdownTable rows={["priority", "standard", "background", "batch"].map((t) => d!.by_tier.find((x) => x.tier === t)).filter(Boolean)
                .map((t) => ({ ...t!, name: TIER_INFO[t!.tier]?.title ?? t!.tier }))} nameLabel="Tier" compactCols />
            </Panel>
            <Panel title="Errors by code" description="Refusals return OpenAI- or Anthropic-shaped errors with these codes.">
              <ErrorCodes rows={d!.errors_by_code} />
            </Panel>
          </div>
        </>
      )}
    </div>
  );
}

type Row = { name: string; requests: number; errors: number; input_tokens: number; cached_tokens: number; output_tokens: number;
  p50_latency_ms: number | null; error_rate: number };

function BreakdownTable({ rows, nameLabel, mono, compactCols }: { rows: Row[]; nameLabel: string; mono?: boolean; compactCols?: boolean }) {
  if (!rows.length) return <p className="px-5 py-8 text-center text-[13px] text-muted">No traffic in this window.</p>;
  const sorted = [...rows].sort((a, b) => (b.requests + b.errors) - (a.requests + a.errors)).slice(0, 8);
  const max = Math.max(1, ...sorted.map((r) => r.requests + r.errors));
  return (
    <table className="w-full table-fixed text-left text-[13px]">
      <thead className="text-[11px] uppercase tracking-wider text-muted"><tr className="border-b border-line">
        <th className="px-5 py-2 font-medium">{nameLabel}</th>
        <th className="w-24 px-3 py-2 text-right font-medium">Requests</th>
        <th className="w-24 px-3 py-2 text-right font-medium">Tokens</th>
        {!compactCols && <th className="w-24 px-3 py-2 text-right font-medium">p50</th>}
        {!compactCols && <th className="w-28 px-5 py-2 text-right font-medium">Errors</th>}
      </tr></thead>
      <tbody>
        {sorted.map((r) => (
          <tr key={r.name} className="border-b border-line last:border-0">
            <td className="px-5 py-2.5">
              <p className={`truncate text-ink ${mono ? "font-mono text-xs" : "font-medium"}`} title={r.name}>{r.name}</p>
              <span className="mt-1.5 block h-1 rounded-full bg-grid"><span className="block h-1 rounded-full bg-mark" style={{ width: `${((r.requests + r.errors) / max) * 100}%` }} /></span>
            </td>
            <td className="px-3 py-2.5 text-right tabular">{num(r.requests + r.errors)}</td>
            <td className="px-3 py-2.5 text-right tabular">{compact(tokensOf(r))}</td>
            {!compactCols && <td className="px-3 py-2.5 text-right tabular">{ms(r.p50_latency_ms)}</td>}
            {!compactCols && <td className={`whitespace-nowrap px-5 py-2.5 text-right tabular ${r.errors ? "text-red-700" : "text-muted"}`}>{r.errors ? `${num(r.errors)} · ${pct(r.error_rate, 0)}` : "0"}</td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const CODE_TEXT: Record<string, string> = {
  model_not_approved: "Model not on the approved list", model_not_found: "Unknown model", rate_limit_exceeded: "Rate limit reached",
  token_budget_exceeded: "Monthly token budget used up", capacity_exceeded: "Shed under load", reservation_exceeded: "Above reserved throughput",
  routes_exhausted: "Every target in the route failed", guardrail_blocked: "Blocked by a guardrail", invalid_api_key: "Invalid or revoked key",
};

function ErrorCodes({ rows }: { rows: { code: string; count: number }[] }) {
  if (!rows.length) return <div className="flex items-center gap-2 text-[13px] text-muted"><Icon name="check" size={16} className="text-ok" />No refusals in this window.</div>;
  const max = Math.max(...rows.map((r) => r.count));
  return (
    <ul className="space-y-3">
      {rows.map((r) => (
        <li key={r.code}>
          <div className="flex items-baseline justify-between gap-3 text-[13px]">
            <code className="truncate text-xs font-semibold text-ink">{r.code}</code><span className="tabular text-body">{num(r.count)}</span>
          </div>
          <p className="text-xs text-muted">{CODE_TEXT[r.code] ?? r.code.replaceAll("_", " ")}</p>
          <span className="mt-1 block h-1 rounded-full bg-grid"><span className="block h-1 rounded-full bg-slate-400" style={{ width: `${(r.count / max) * 100}%` }} /></span>
        </li>
      ))}
    </ul>
  );
}

function AtAGlance({ o }: { o: GatewayOverview | null }) {
  const { project } = useProject();
  const t = (tab: string) => `/p/${project.id}/gateway?tab=${tab}`;
  if (!o) return <Panel title="Gateway at a glance"><Loading rows={4} /></Panel>;
  const pol = o.project_policy;
  const row = (icon: IconName, label: string, value: React.ReactNode, href: string) => (
    <Link href={href} className="flex items-center gap-3 rounded-lg px-2 py-2 hover:bg-slate-50">
      <Icon name={icon} size={15} className="shrink-0 text-slate-400" />
      <span className="flex-1 text-[13px] text-body">{label}</span>
      <span className="text-right text-[13px] font-medium text-ink tabular">{value}</span>
      <Icon name="chevronRight" size={14} className="text-slate-300" />
    </Link>
  );
  return (
    <Panel title="Gateway at a glance" actions={<LinkButton href={t("connect")} variant="secondary" size="sm">Connect</LinkButton>}>
      <p className="text-xs font-medium text-muted">Base URL</p>
      <div className="mt-1"><CopyId value={o.base_url} chars={48} /></div>
      <div className="mt-2 flex flex-wrap gap-1.5">{o.formats.slice(0, 3).map((f) => <Badge key={f.path} value={f.name} tone="neutral" />)}</div>
      <div className="-mx-2 mt-3 divide-y divide-line border-t border-line pt-1">
        {row("key", "Active API keys", `${o.keys}${o.key_policies ? ` · ${o.key_policies} with policy` : ""}`, t("keys"))}
        {row("capacity", "Project limits", pol ? [pol.requests_per_minute && `${compact(pol.requests_per_minute)} rpm`, pol.token_budget && `${compact(pol.token_budget)} budget`].filter(Boolean).join(" · ") || "custom" : "published", t("keys"))}
        {row("check", "Approved models", pol?.approved_models?.length ? `${pol.approved_models.length} models` : "all", t("keys"))}
        {row("trend", "Service tiers", `${o.service_tiers.length} classes · ${o.reservations} reserved`, t("tiers"))}
        {row("gateway", "Routes", o.routes ? `${o.routes} route${o.routes === 1 ? "" : "s"}` : "none", t("routing"))}
        {row("sparkles", "Cached input price", `${pct(Number(o.cached_input_price_fraction), 0)} of input`, t("caching"))}
        {row("lock", "Guardrails", o.guardrails_on ? `${o.guardrails_on} of 6 on` : "off", t("guardrails"))}
      </div>
    </Panel>
  );
}
