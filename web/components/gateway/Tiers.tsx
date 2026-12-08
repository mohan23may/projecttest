"use client";
// Service tiers (A1.17) and reserved throughput (A1.18). Every request names a class in `service_tier`; when a pool is
// full the gateway sheds batch first, then background, standard and priority last. A reservation guarantees tokens
// per minute for one model on a dedicated slice of the pool.
import { useState } from "react";
import { api, Page, qs } from "@/lib/api";
import { compact, money, num, when } from "@/lib/format";
import { Analytics, GatewayOverview, TIER_INFO } from "@/lib/gateway";
import { send, ServerlessModel, ThroughputReservation } from "@/lib/platform";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, CodeBlock, EmptyState, ErrorBox, Field, inputCls, Loading, Panel, Segmented, SideSheet, Table } from "@/components/ui";
import { Icon } from "@/components/icons";

const perM = (v: number) => `USD ${v < 0.1 ? v.toFixed(3).replace(/0$/, "") : v.toFixed(2)}`;
const FALLBACK = [{ tier: "batch", price_multiplier: "0.5", shed_rank: 1 }, { tier: "background", price_multiplier: "0.25", shed_rank: 2 },
  { tier: "standard", price_multiplier: "1", shed_rank: 3 }, { tier: "priority", price_multiplier: "1.5", shed_rank: 4 }];

export default function Tiers() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const o = useLoad(() => api<GatewayOverview>(`/v1/gateway/overview${q}`).catch(() => null), [q]);
  const a = useLoad(() => api<Analytics>(`/v1/gateway/analytics${qs({ project_id: project.id, days: 7 })}`).catch(() => null), [q]);
  const models = useLoad(() => api<{ items: ServerlessModel[] }>("/v1/inference/serverless/models"), []);
  const res = useLoad(() => api<Page<ThroughputReservation>>(`/v1/inference/reservations${q}`), [q]);
  const [model, setModel] = useState("");
  const [fmt, setFmt] = useState<"openai" | "anthropic">("openai");
  const [reserving, setReserving] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const chat = (models.data?.items ?? []).filter((m) => m.type === "chat");
  const m = chat.find((x) => x.model === model) ?? chat[0];
  const tiers = [...(o.data?.service_tiers ?? FALLBACK)].sort((x, y) => x.shed_rank - y.shed_rank);
  const traffic = (t: string) => a.data?.by_tier.find((x) => x.tier === t)?.requests ?? 0;
  const total = Math.max(1, tiers.reduce((s, t) => s + traffic(t.tier), 0));
  const canCreate = can(["inference", "serverless"], "create");
  const cancel = async (r: ThroughputReservation) => {
    try { await api(`/v1/inference/reservations/${r.id}${q}`, send("DELETE")); res.reload(); } catch (e) { setErr(e); }
  };

  return (
    <div className="space-y-6">
      <Panel title="Four service classes, one shedding order" description="When a shared pool is full the gateway sheds the lowest class first, so priority traffic keeps its latency."
        actions={m && <label className="flex items-center gap-2 text-xs text-muted">Prices for
          <select aria-label="Model for prices" className="h-8 rounded-lg border border-line bg-white px-2 text-xs text-ink" value={m.model} onChange={(e) => setModel(e.target.value)}>
            {chat.map((x) => <option key={x.model}>{x.model}</option>)}</select></label>}>
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
          {tiers.map((t, i) => {
            const info = TIER_INFO[t.tier] ?? { title: t.tier, what: "", when: "" };
            const mult = Number(t.price_multiplier);
            const share = traffic(t.tier) / total;
            return (
              <div key={t.tier} className={`relative flex flex-col rounded-xl border p-4 ${t.tier === "priority" ? "border-accent/40 bg-accent-soft/40" : "border-line bg-white"}`}>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[14px] font-semibold text-ink">{info.title}</span>
                  <span className="rounded-full bg-white px-2 py-0.5 text-xs font-semibold text-ink ring-1 ring-line tabular">× {t.price_multiplier}</span>
                </div>
                <code className="mt-1 text-[11px] text-muted">service_tier: &quot;{t.tier}&quot;</code>
                <p className="mt-2 text-[13px] leading-5 text-body">{info.what}</p>
                <p className="mt-1 text-xs leading-5 text-muted">{info.when}</p>
                <div className="mt-auto pt-3">
                  {m && <p className="text-xs text-muted tabular">{perM(m.prices_per_million_tokens.input * mult)} in · {perM(m.prices_per_million_tokens.output * mult)} out <span className="text-slate-400">per 1M</span></p>}
                  <div className="mt-2 flex items-center gap-2 text-xs">
                    <span className={`grid h-5 w-5 place-items-center rounded-full text-[10px] font-bold ${i === 0 ? "bg-red-100 text-red-700" : i === tiers.length - 1 ? "bg-emerald-100 text-emerald-700" : "bg-slate-100 text-slate-600"}`}>{t.shed_rank}</span>
                    <span className="text-muted">{i === 0 ? "Shed first" : i === tiers.length - 1 ? "Shed last" : `Shed ${["", "second", "third"][i]}`}</span>
                    <span className="ml-auto tabular text-muted">{t.tier === "batch" ? "Batch API" : `${Math.round(share * 100)}% of 7-day traffic`}</span>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
        <div className="mt-4 flex items-center gap-2 rounded-lg bg-slate-50 px-3 py-2 text-xs text-muted">
          <Icon name="info" size={14} className="text-accent" />Under load:
          {tiers.map((t, i) => <span key={t.tier} className="flex items-center gap-2"><span className="font-medium text-ink">{TIER_INFO[t.tier]?.title ?? t.tier}</span>{i < tiers.length - 1 && <Icon name="arrowRight" size={12} />}</span>)}
          <span>· refused requests get 429 <code>capacity_exceeded</code> with Retry-After.</span>
        </div>
      </Panel>

      <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_minmax(0,420px)]">
        <div className="min-w-0">
          <div className="mb-3 flex flex-wrap items-end justify-between gap-3">
            <div className="min-w-0 flex-1"><h2 className="text-[15px] font-semibold">Reserved throughput</h2>
              <p className="text-[13px] text-muted">Guaranteed tokens per minute for one model, never shed.{m ? ` ${money(m.reserved_throughput_per_1k_tpm_hour)} per 1,000 tokens/min per hour.` : ""}</p></div>
            {canCreate && <Button icon="plus" onClick={() => setReserving(true)}>Reserve throughput</Button>}
          </div>
          <ErrorBox error={res.error || err} />
          {res.loading ? <Loading rows={2} /> : <Table rows={res.data?.items ?? []} caption="Reserved throughput"
            empty={<EmptyState icon="capacity" title="No reserved throughput" text="Reserve tokens per minute on a model when a launch or a peak must not be shed."
              action={canCreate ? <Button icon="plus" onClick={() => setReserving(true)}>Reserve throughput</Button> : undefined} />}
            columns={[
              { label: "Model", render: (r) => <code className="text-xs font-semibold text-ink">{r.model}</code> },
              { label: "Tokens per minute", render: (r) => num(r.tokens_per_minute), align: "right" },
              { label: "Since", render: (r) => <span className="text-xs">{when(r.created_at)}</span> },
              { label: "Status", render: (r) => <Badge value={r.status} tone={r.status === "active" ? "ok" : "neutral"} /> },
              { label: "", render: (r) => canCreate && r.status === "active" && <Button variant="ghost" onClick={() => cancel(r)}>Cancel</Button> },
            ]} />}
        </div>
        <Panel title="Ask for a tier" actions={<Segmented label="API format" value={fmt} onChange={setFmt} options={[{ key: "openai", label: "OpenAI" }, { key: "anthropic", label: "Anthropic" }]} />}>
          <p className="mb-3 text-[13px] text-muted">Add <code className="text-ink">service_tier</code> to the request body. Without it a request is standard.</p>
          <CodeBlock code={fmt === "openai" ? `{
  "model": "${m?.model ?? "llama-3.1-8b-instruct"}",
  "service_tier": "priority",
  "messages": [{"role": "user", "content": "…"}]
}` : `{
  "model": "${m?.model ?? "llama-3.1-8b-instruct"}",
  "max_tokens": 256,
  "service_tier": "background",
  "messages": [{"role": "user", "content": "…"}]
}`} />
          <p className="mt-3 text-xs text-muted">The response echoes the class that served it, so you can check what was billed.</p>
        </Panel>
      </div>
      {reserving && <ReserveSheet models={chat} onClose={() => setReserving(false)} onDone={() => { setReserving(false); res.reload(); }} />}
    </div>
  );
}

function ReserveSheet({ models, onClose, onDone }: { models: ServerlessModel[]; onClose: () => void; onDone: () => void }) {
  const { project } = useProject();
  const [model, setModel] = useState(models[0]?.model ?? "");
  const [tpm, setTpm] = useState(10000);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const m = models.find((x) => x.model === model);
  const save = async () => {
    setBusy(true);
    try { await api(`/v1/inference/reservations${qs({ project_id: project.id })}`, send("POST", { model, tokens_per_minute: tpm })); onDone(); }
    catch (e) { setErr(e); }
    setBusy(false);
  };
  return (
    <SideSheet title="Reserve throughput" subtitle="Tokens per minute held for this project on the model's pool." onClose={onClose}
      footer={<div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancel</Button><Button onClick={save} disabled={busy || !model}>{busy ? "Reserving…" : "Reserve"}</Button></div>}>
      <ErrorBox error={err} />
      <div className="space-y-4">
        <Field label="Model" htmlFor="rv-model"><select id="rv-model" className={inputCls} value={model} onChange={(e) => setModel(e.target.value)}>
          {models.map((x) => <option key={x.model}>{x.model}</option>)}</select></Field>
        <Field label="Tokens per minute" htmlFor="rv-tpm" hint="In multiples of 1,000. At most half of a model's pool can be reserved.">
          <input id="rv-tpm" type="number" step={1000} min={1000} className={`${inputCls} tabular`} value={tpm} onChange={(e) => setTpm(Number(e.target.value))} /></Field>
        {m && <div className="rounded-lg bg-slate-50 p-3 text-[13px]">
          <p className="text-muted">Published price</p>
          <p className="mt-0.5 font-medium text-ink">{money(m.reserved_throughput_per_1k_tpm_hour)} per 1,000 tokens/min per hour</p>
          <p className="mt-2 text-muted">Shared limit on this model: {compact(m.rate_limits.tokens_per_minute)} tokens/min per project.</p>
        </div>}
      </div>
    </SideSheet>
  );
}
