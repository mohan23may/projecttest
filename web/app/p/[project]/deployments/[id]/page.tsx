"use client";
// Deployment detail (docs/AI-GATEWAY.md, programme A1.16): status, tier, engine and GPUs, traffic metrics from the
// gateway's per-request counts, the autoscaling bounds (min 0 scales to zero when idle), plan notes and the rendered
// Kubernetes objects.
import { useParams, useRouter } from "next/navigation";
import { useEffect, useId, useState } from "react";
import { api, ApiError, Endpoint, qs } from "@/lib/api";
import { compact, day, money, num, when } from "@/lib/format";
import { costOf, Deployment, TIERS } from "@/lib/deploy";
import { DeploymentMetrics, ms, pct } from "@/lib/gateway";
import { send } from "@/lib/platform";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { loadJourneys } from "@/lib/journeys";
import { SERIES, StackedColumns } from "@/components/ColumnChart";
import { Badge, Button, CopyId, DisclosureButton, EmptyState, ErrorBox, Field, inputCls, Kpi, LinkButton, Loading, Panel, Segmented, splitFirst, TextLink } from "@/components/ui";
import { ServingManifests } from "@/components/ServingManifests";
import { Icon } from "@/components/icons";

const TIER_TONE: Record<string, "accent" | "info" | "ok" | "neutral"> = { serverless: "info", dedicated: "accent", shared: "ok", bare_metal: "neutral" };

export default function DeploymentDetail() {
  const { id } = useParams<{ id: string }>();
  const { project, can } = useProject();
  const router = useRouter();
  const q = qs({ project_id: project.id });
  const d = useLoad(() => api<Deployment>(`/v1/deployments/${id}${q}`), [id, q]);
  const [win, setWin] = useState<"1" | "7" | "30">("7");
  const m = useLoad(() => api<DeploymentMetrics>(`/v1/deployments/${id}/metrics${qs({ project_id: project.id, days: win })}`), [id, q, win]);
  const ep = useLoad(() => d.data?.endpoint_id ? api<Endpoint & { gpus_per_replica?: number; engine?: string }>(`/v1/endpoints/${d.data.endpoint_id}${q}`).catch(() => null) : Promise.resolve(null), [d.data?.endpoint_id, q]);
  const [confirm, setConfirm] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const base = `/p/${project.id}`;

  if (d.loading && !d.data) return <Loading rows={6} />;
  if (d.error || !d.data) return <EmptyState icon="deploy" title="Deployment not found" text={(d.error as ApiError)?.message}
    action={<LinkButton href={`${base}/deployments?tab=list`}>All deployments</LinkButton>} />;
  const x = d.data;
  const plan = x.plan;
  const tier = TIERS.find((t) => t.key === x.tier);
  const cost = costOf(plan);
  const T = m.data?.totals;
  const E = m.data?.engine_latency;
  const days = m.data?.by_day ?? [];
  const remove = async () => {
    try { await api(`/v1/deployments/${x.id}${q}`, { method: "DELETE" }); loadJourneys(project.id, can, true); router.push(`${base}/deployments?tab=list`); }
    catch (e) { setErr(e); }
  };

  return (
    <>
      <TextLink href={`${base}/deployments?tab=list`}><span className="inline-flex items-center gap-1 text-sm"><Icon name="chevronRight" size={14} className="rotate-180" />Deployments</span></TextLink>
      <header className="mb-6 mt-3 flex flex-wrap items-start justify-between gap-4">
        <div className="flex min-w-0 items-center gap-3">
          <span className="grid h-11 w-11 shrink-0 place-items-center rounded-lg bg-accent-soft text-accent"><Icon name={tier?.icon ?? "deploy"} size={22} /></span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2"><h1 className="text-xl font-semibold leading-8">{x.name}</h1><Badge value={x.status} />
              <Badge value={x.tier} label={tier?.title ?? x.tier} tone={TIER_TONE[x.tier] ?? "neutral"} /></div>
            <p className="mt-1 text-sm text-muted">{x.source.name ?? x.source.id} · created {x.created_at ? when(x.created_at) : ""} by {x.created_by}</p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {x.model && <LinkButton href={`${base}/playground?model=${encodeURIComponent(x.model)}`} icon="playground" variant="secondary">Try in playground</LinkButton>}
          {can(["inference", "serverless"], "create") && (confirm
            ? <span className="flex items-center gap-2 rounded-lg border border-red-200 bg-red-50 px-2 py-1 text-sm text-red-900">Delete {x.name}?
                <Button variant="danger" onClick={remove}>Delete</Button><Button variant="ghost" onClick={() => setConfirm(false)}>Keep</Button></span>
            : <Button variant="danger" onClick={() => setConfirm(true)}>Delete</Button>)}
        </div>
      </header>
      <ErrorBox error={err} />

      <div className="mb-6 grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-line bg-line md:grid-cols-3 xl:grid-cols-6">
        {[["Model name", x.model ? <CopyId key="m" value={x.model} chars={30} /> : "–"], ["Engine", plan?.engine ?? tier?.engine ?? "–"],
          ["GPUs per replica", plan?.gpu_type ? `${Math.max(1, Math.round(plan.gpu_count / Math.max(1, plan.replicas)))} × ${plan.gpu_type}${plan.precision ? ` · ${plan.precision}` : ""}` : "Shared pool"],
          ["Replicas", ep.data ? `${ep.data.min_replicas} – ${ep.data.max_replicas}` : x.tier === "serverless" ? "Managed" : plan ? String(plan.replicas) : "–"],
          (plan?.nodes_per_replica ?? 1) > 1 ? ["Multi-node", `${plan!.nodes_per_replica} nodes · TP ${plan!.tensor_parallel} × PP ${plan!.pipeline_parallel}`]
            : ["Tensor parallel", plan?.tensor_parallel ? String(plan.tensor_parallel) : "–"],
          ["Monthly estimate", cost === null ? (x.tier === "serverless" ? "Per token" : "–") : money(cost, plan?.currency ?? "USD")]].map(([k, v]) => (
          <div key={k as string} className="min-w-0 bg-white px-4 py-3"><p className="text-xs text-muted">{k}</p><div className="mt-1 truncate text-base font-semibold text-ink">{v}</div></div>))}
      </div>

      <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_340px]">
        <div className="min-w-0 space-y-5">
          <div className="flex items-center justify-between"><h2 className="text-lg font-semibold">Metrics</h2>
            <Segmented label="Time window" value={win} onChange={setWin} options={[{ key: "1", label: "24 hours" }, { key: "7", label: "7 days" }, { key: "30", label: "30 days" }]} /></div>
          <ErrorBox error={m.error} />
          {m.loading && !m.data ? <Loading rows={2} /> : T && <>
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-3">
              <Kpi label="Requests" value={num(T.requests)} note={`${pct(T.error_rate)} errors`} />
              <Kpi label="Output tokens" value={compact(T.output_tokens)} note={`${compact(T.input_tokens + T.cached_tokens)} input`} />
              <Kpi label="Latency p50" value={ms(T.p50_latency_ms)} note={`p95 ${ms(T.p95_latency_ms)}`} />
              <Kpi label="Time to first token" value={ms(T.p50_ttft_ms)} note="p50" />
              <Kpi label="Time per output token" value={E ? ms(E.itl_p50_ms) : "–"}
                note={E ? `p50 · p95 ${ms(E.itl_p95_ms)}` : "Not reported for this tier"} />
              <Kpi label="Cache hit rate" value={pct(T.cache_hit_rate)} note="of prompt tokens" />
              {m.data?.speculative && <div data-testid="deployment-spec-acceptance"><Kpi label="Speculative acceptance" value={pct(m.data.speculative.acceptance_rate)}
                note={`${m.data.speculative.method ?? "speculative"} · ${m.data.speculative.mean_acceptance_length.toFixed(2)} tokens per step`}
                info="Share of draft tokens the model accepted, and mean tokens per decoding step, from vLLM's spec_decode counters. Low acceptance means speculative decoding is not paying off for this traffic." /></div>}
              <Kpi label="Output tokens / GPU-hour" value={m.data!.efficiency.output_tokens_per_gpu_hour === null ? "–" : compact(m.data!.efficiency.output_tokens_per_gpu_hour)}
                note={m.data!.efficiency.gpu_hours_in_window ? `${num(m.data!.efficiency.gpu_hours_in_window)} GPU-hours` : "Billed per token"} />
            </div>
            <div className="grid gap-4 lg:grid-cols-2">
              <Panel title="Requests per day"><StackedColumns bare title="Requests per day" height={180} points={days.map((b) => ({ key: b.day, label: day(b.day), values: [b.requests] }))}
                series={[{ key: "r", label: "Requests", color: SERIES[0] }]} format={(v) => num(v)} compactAxis={compact} /></Panel>
              <Panel title="Tokens per day"><StackedColumns bare title="Tokens per day" height={180} points={days.map((b) => ({ key: b.day, label: day(b.day), values: [b.input_tokens + b.cached_tokens, b.output_tokens] }))}
                series={[{ key: "in", label: "Input", color: SERIES[0] }, { key: "out", label: "Output", color: SERIES[2] }]} format={(v) => num(v)} compactAxis={compact} /></Panel>
            </div>
          </>}
          {x.manifests.length > 0 && <Panel title="Kubernetes objects" description={x.serving
            ? "Production applies the Argo CD Application, which installs the pinned vllm-endpoint chart with these values. The chart's objects are a preview. Read only."
            : "What the platform applies for this tier. Read only."}>
            <ServingManifests manifests={x.manifests} serving={x.serving} />
          </Panel>}
        </div>
        <aside className="space-y-4">
          <Autoscaling d={x} ep={ep.data} onSaved={() => { d.reload(); ep.reload(); }} />
          {!!plan?.notes?.length && <Panel title="Plan notes">
            <ul className="space-y-2 text-sm text-body">{plan.notes.map((n) => <li key={n} className="flex gap-2"><Icon name="info" size={15} className="mt-0.5 shrink-0 text-slate-400" /><PlanNote text={n} /></li>)}</ul>
          </Panel>}
          <Panel title="Serve it safely">
            <ul className="space-y-2 text-sm">
              {[["Limit who can call it", "keys"], ["Put it behind a route with fallback", "routing"], ["Turn on guardrails", "guardrails"]].map(([l, t]) => (
                <li key={t}><TextLink href={`${base}/gateway?tab=${t}`}>{l}</TextLink></li>))}
            </ul>
          </Panel>
        </aside>
      </div>
    </>
  );
}

function Autoscaling({ d, ep, onSaved }: { d: Deployment; ep: (Endpoint & { gpus_per_replica?: number }) | null; onSaved: () => void }) {
  const { project, can } = useProject();
  const [min, setMin] = useState(0);
  const [max, setMax] = useState(1);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  useEffect(() => { if (ep) { setMin(ep.min_replicas); setMax(ep.max_replicas); } }, [ep]);
  if (!d.endpoint_id) return (
    <Panel title="Autoscaling"><p className="text-sm text-muted">{d.tier === "serverless" ? "Serverless runs on the platform's shared pool, which scales for you. You pay per token." : "This tier has no replicas managed by the platform."}</p></Panel>
  );
  const gpus = ep?.gpus_per_replica ?? 1;
  const save = async () => {
    setBusy(true); setSaved(false);
    try { await api(`/v1/deployments/${d.id}${qs({ project_id: project.id })}`, send("PATCH", { min_replicas: min, max_replicas: max })); setErr(null); setSaved(true); onSaved(); }
    catch (e) { setErr(e); }
    setBusy(false);
  };
  const dirty = ep && (ep.min_replicas !== min || ep.max_replicas !== max);
  const allowed = can("inference", "create");
  return (
    <Panel title="Autoscaling" description="Replicas follow the load between these bounds. The GPU quota counts the maximum.">
      <ErrorBox error={(err as ApiError)?.code === "quota_exceeded" ? { code: "quota_exceeded", message: "The new maximum needs more GPUs than the project has left. Lower it, or ask an admin to raise the quota." } : err} />
      <div className="space-y-4">
        <label className="flex items-start justify-between gap-3">
          <span><span className="block text-sm font-medium text-ink">Scale to zero when idle</span><span className="text-xs text-muted">First request after idle has a cold start.</span></span>
          <input type="checkbox" checked={min === 0} disabled={!allowed} onChange={(e) => setMin(e.target.checked ? 0 : 1)} className="mt-1 h-4 w-4 accent-[var(--color-accent)]" />
        </label>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Min replicas" htmlFor="as-min"><input id="as-min" type="number" min={0} max={max} disabled={!allowed} className={`${inputCls} tabular`} value={min} onChange={(e) => setMin(Math.max(0, Number(e.target.value)))} /></Field>
          <Field label="Max replicas" htmlFor="as-max"><input id="as-max" type="number" min={1} max={64} disabled={!allowed} className={`${inputCls} tabular`} value={max} onChange={(e) => setMax(Math.max(1, Number(e.target.value)))} /></Field>
        </div>
        <div className="rounded-lg bg-subtle px-3 py-2 text-xs text-muted">
          <div className="flex h-2 overflow-hidden rounded-full bg-grid" aria-hidden>
            <span className="bg-mark" style={{ width: `${(min / Math.max(max, 1)) * 100}%` }} /><span className="bg-indigo-200" style={{ width: `${100 - (min / Math.max(max, 1)) * 100}%` }} />
          </div>
          <p className="mt-2">Holds {min * gpus} GPU{min * gpus === 1 ? "" : "s"} when idle, up to {max * gpus} under load ({gpus} per replica{ep?.gpu_type ? ` · ${ep.gpu_type}` : ""}).</p>
        </div>
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs text-muted">{saved && !dirty ? "Saved." : min > max ? "Min is above max." : ""}</span>
          <Button onClick={save} disabled={!allowed || busy || !dirty || min > max}>{busy ? "Saving…" : "Save scaling"}</Button>
        </div>
      </div>
    </Panel>
  );
}

// A plan note: its first sentence, the rest behind Details (the text is the sizing planner's).
function PlanNote({ text }: { text: string }) {
  const [head, rest] = splitFirst(text);
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <div className="min-w-0">
      <span>{head}</span>{rest && <> <DisclosureButton open={open} controls={id} onClick={() => setOpen(!open)}>Details</DisclosureButton></>}
      {rest && <p id={id} hidden={!open} className="mt-1 text-xs leading-5 text-muted">{rest}</p>}
    </div>
  );
}
