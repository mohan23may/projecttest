"use client";
// Training measures for one fine-tune, and the project's runs side by side (docs/MEASUREMENTS.md). Every number comes
// from the API: tokens from the trainer's logged points, utilisation from DCGM, cost from the billing rate card. The
// console only formats them.
import Link from "next/link";
import { useId, useState } from "react";
import { api, qs } from "@/lib/api";
import { compact, money, num, when } from "@/lib/format";
import { CompareRow, Insight, METHOD_SHORT, OBJECTIVE_SHORT, TrainingMeasures, duration } from "@/lib/finetune";
import { useLoad } from "@/lib/useLoad";
import { BarList, SERIES } from "@/components/ColumnChart";
import { Badge, Card, Disclosure, DisclosureButton, Empty, ErrorBox, Kpi, Loading, Note, Panel, splitFirst, Table } from "@/components/ui";

const pct = (v: number | null | undefined, d = 0) => v === null || v === undefined ? "–" : `${(v * 100).toFixed(d)}%`;
const n1 = (v: number | null | undefined) => v === null || v === undefined ? "–" : compact(v);

// Why the FLOPs per token are what they are: the method sets 4N (adapters) or 6N (full), and DPO adds the reference model's 2N forward pass.
function flopsBasis(k: number, method?: string, objective?: string): string {
  const adapters = method === "lora" || method === "qlora";
  const parts = [adapters ? "LoRA/QLoRA: forward and activation gradients only, 4N" : "full fine-tuning: forward and backward, 6N"];
  if (objective === "dpo") parts.push("plus the reference model's forward pass, 2N");
  return method ? parts.join(", ") : `${k}N`;
}

export function MeasuresView({ m, method, objective }: { m: TrainingMeasures | null; method?: string; objective?: string }) {
  if (!m) return <Loading rows={2} />;
  const t = m.throughput, g = m.goodput, c = m.cost, cur = c.currency ?? "USD";
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Kpi label="Training throughput" value={t.tokens_per_second === null ? "–" : `${n1(t.tokens_per_second)} tok/s`}
          note={`${n1(t.tokens_per_second_per_gpu)} per GPU · ${t.step_time_s === null ? "–" : `${num(t.step_time_s, 2)} s`} step`} />
        <Kpi label="Model FLOPs utilisation" value={pct(m.mfu.value, 1)}
          note={m.gpu.peak_bf16_dense_tflops ? <>{m.mfu.achieved_tflops_per_gpu ?? "–"} of {num(m.gpu.peak_bf16_dense_tflops)} TFLOPS per {m.gpu.type}
            {!m.gpu.peak_verified && <span title={m.gpu.peak_source ?? undefined}> (peak unverified)</span>}</> : `No peak on file for ${m.gpu.type}`} />
        <Kpi label="Goodput" value={pct(g.value)} note={`${duration(g.productive_s)} of ${duration(g.wall_s)} productive`} />
        <Kpi label="Time to finish" value={m.state === "running" ? duration(m.eta.seconds) : m.state === "queued" ? "Queued" : "Done"}
          note={`${num(t.steps)} of ${num(t.total_steps)} steps · ${compact(t.trained_tokens)} tokens`} />
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <Panel title="Where the time went" description="Wall time from submission. Goodput is the productive share.">
          <TimeBar g={g} />
        </Panel>
        <Panel title="GPUs (DCGM)" description={m.telemetry.available ? `Means over the job's pods, ${m.gpu.count} × ${m.gpu.type}` : undefined}>
          {m.telemetry.available ? (
            <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
              <dt className="text-muted">SM active</dt><dd className="tabular text-right">{pct(m.telemetry.sm_active)}</dd>
              <dt className="text-muted">GPU utilisation</dt><dd className="tabular text-right">{pct(m.telemetry.gpu_util)}</dd>
              <dt className="text-muted">Tensor pipe active</dt><dd className="tabular text-right">{pct(m.telemetry.tensor_active)}</dd>
              <dt className="text-muted">Memory used</dt><dd className="tabular text-right">{m.telemetry.memory_used_gb ?? "–"} of {m.telemetry.memory_total_gb} GB ({pct(m.telemetry.memory_used)})</dd>
            </dl>
          ) : <p className="text-sm text-muted">{m.telemetry.reason}</p>}
        </Panel>
        <Panel title="Cost" description="Amounts come from the billing rate card.">
          <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
            <dt className="text-muted">So far</dt><dd className="tabular text-right">{money(c.so_far, cur)}</dd>
            <dt className="text-muted">GPU-hours</dt><dd className="tabular text-right">{c.gpu_hours === null ? "–" : num(c.gpu_hours, 2)}</dd>
            <dt className="text-muted">Per 1M training tokens</dt><dd className="tabular text-right">{money(c.per_million_training_tokens, cur)}</dd>
            <dt className="text-muted">Estimate at launch</dt><dd className="tabular text-right">{money(c.estimate_total, cur)}</dd>
          </dl>
        </Panel>
      </div>
      <Insights items={m.insights} />
      <Disclosure variant="inline" summary="Formula">
        <p className="text-muted">MFU = {m.mfu.formula}, with N = {m.mfu.params_b}B parameters and {m.mfu.flops_per_token} FLOPs per token
          ({flopsBasis(m.mfu.k, method, objective)}).
          Attention FLOPs and recomputation are left out. See docs/MEASUREMENTS.md.</p>
      </Disclosure>
    </div>
  );
}

// An insight: its title, the first sentence of the finding, and the rest behind Details. The text is the API's.
function InsightText({ title, detail }: { title: string; detail: string }) {
  const [head, rest] = splitFirst(detail);
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <div className="min-w-0 flex-1">
      <p className="text-sm font-medium text-ink">{title}</p>
      <p className="text-sm text-muted">{head}{rest && <> <DisclosureButton open={open} controls={id} onClick={() => setOpen(!open)}>Details</DisclosureButton></>}</p>
      {rest && <p id={id} hidden={!open} className="mt-1 text-sm text-muted">{rest}</p>}
    </div>
  );
}

// Wall time as one 100% bar, categories in fixed order with their values in text beside each swatch.
function TimeBar({ g }: { g: TrainingMeasures["goodput"] }) {
  const parts = [
    { k: "Training", v: g.productive_s ?? 0, c: SERIES[1] },
    { k: "Queued", v: g.queued_s ?? 0, c: "#94a3b8" },
    { k: "Start-up", v: g.startup_s ?? 0, c: SERIES[0] },
    { k: `Checkpoints (${g.saves})`, v: g.checkpoint_s ?? 0, c: SERIES[2] },
    { k: `Restarts (${g.restarts})`, v: g.restart_s ?? 0, c: "#e11d48" },
    { k: "Other", v: g.other_s ?? 0, c: "#cbd5e1" },
  ];
  const n = parts.reduce((a, p) => a + p.v, 0);
  if (!n) return <p className="text-sm text-muted">Nothing measured yet.</p>;
  return (
    <figure>
      <div className="flex h-3 w-full gap-[2px] overflow-hidden rounded" role="img"
        aria-label={parts.map((p) => `${p.k} ${duration(p.v)}`).join(", ")}>
        {parts.filter((p) => p.v > 0).map((p) => <span key={p.k} title={`${p.k}: ${duration(p.v)}`} style={{ width: `${(p.v / n) * 100}%`, background: p.c }} />)}
      </div>
      <figcaption className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1 text-xs text-muted">
        {parts.map((p) => <span key={p.k} className="flex items-center gap-2"><span aria-hidden className="h-2 w-2 shrink-0 rounded-sm" style={{ background: p.c }} />
          <span className="truncate">{p.k}</span><span className="tabular ml-auto text-ink">{duration(p.v)}</span></span>)}
      </figcaption>
    </figure>
  );
}

function fmtValue(v: number, unit: string) {
  if (unit === "ratio") return pct(v, 1);
  if (unit === "s") return duration(v);
  return `${num(v, v < 10 ? 2 : 0)} ${unit}`;
}

export function Insights({ items }: { items: Insight[] }) {
  if (!items.length) return <Note>No findings: the measured values are inside every rule&apos;s band.</Note>;
  return (
    <Card padded={false}>
      <h3 className="border-b border-line px-4 py-3 text-base font-semibold text-ink">Insights</h3>
      <ul className="divide-y divide-line" aria-label="Insights">
        {items.map((i) => (
          <li key={i.code} className="flex flex-col gap-1 px-4 py-3 sm:flex-row sm:items-start sm:gap-4">
            <div className="w-20 shrink-0"><Badge value={i.severity} tone={i.severity === "warn" ? "warn" : "info"} label={i.severity === "warn" ? "Act on" : "Note"} /></div>
            <InsightText title={i.title} detail={i.detail} />
            <p className="shrink-0 text-xs text-muted sm:text-right">{i.measure.label}<br />
              <span className="tabular text-sm text-ink">{fmtValue(i.measure.value, i.measure.unit)}</span> {i.threshold.op} {fmtValue(i.threshold.value, i.measure.unit)}</p>
          </li>
        ))}
      </ul>
    </Card>
  );
}

const MEASURE: { key: keyof CompareRow; label: string; fmt: (r: CompareRow) => string; value: (r: CompareRow) => number | null }[] = [
  { key: "tokens_per_second_per_gpu", label: "Tokens/s per GPU", fmt: (r) => n1(r.tokens_per_second_per_gpu), value: (r) => r.tokens_per_second_per_gpu },
  { key: "mfu", label: "MFU", fmt: (r) => pct(r.mfu, 1), value: (r) => r.mfu },
  { key: "goodput", label: "Goodput", fmt: (r) => pct(r.goodput), value: (r) => r.goodput },
  { key: "cost_per_million_training_tokens", label: "Cost per 1M training tokens", fmt: (r) => money(r.cost_per_million_training_tokens, r.currency ?? "USD"),
    value: (r) => r.cost_per_million_training_tokens },
  { key: "judge_win_rate", label: "Judge win rate", fmt: (r) => pct(r.judge_win_rate), value: (r) => r.judge_win_rate },
];

// The project's runs on the same measures: pick one measure for the chart, all of them in the table.
export function CompareRuns({ projectId }: { projectId: string }) {
  const runs = useLoad(() => api<{ items: CompareRow[] }>(`/v1/workloads/fine-tuning/compare${qs({ project_id: projectId, limit: 20 })}`), [projectId]);
  const [k, setK] = useState(0);
  if (runs.loading && !runs.data) return <Loading />;
  if (!runs.data) return <ErrorBox error={runs.error} />;
  const items = runs.data.items;
  if (!items.length) return <Empty>No fine-tunes in this project yet.</Empty>;
  const name = (r: CompareRow) => r.output_model_name ?? r.id.slice(0, 8);
  const M = MEASURE[k];
  const fmt = M.key === "mfu" || M.key === "goodput" || M.key === "judge_win_rate" ? (v: number) => pct(v, M.key === "mfu" ? 1 : 0)
    : M.key === "cost_per_million_training_tokens" ? (v: number) => money(v, items[0].currency ?? "USD") : compact;
  const dup = (r: CompareRow) => items.filter((x) => name(x) === name(r)).length > 1;
  const points = items.filter((r) => M.value(r) !== null)
    .map((r) => ({ key: r.id, label: dup(r) ? `${name(r)} · ${r.id.slice(0, 6)}` : name(r), value: M.value(r) as number }));
  return (
    <div className="space-y-4">
      <Card>
        <div className="mb-3 flex flex-wrap gap-2" role="tablist" aria-label="Measure">
          {MEASURE.map((m, i) => <button key={m.key} role="tab" aria-selected={i === k} onClick={() => setK(i)}
            className={`rounded-full px-3 py-1 text-xs font-medium ${i === k ? "bg-accent text-white" : "bg-slate-100 text-muted hover:text-ink"}`}>{m.label}</button>)}
        </div>
        <h3 className="mb-3 text-sm font-semibold text-ink">{M.label} by run</h3>
        {points.length ? <BarList rows={points.map((p) => ({ key: p.label, value: p.value, note: `${p.label}: ${fmt(p.value)}` }))} format={fmt} />
          : <Empty>No run has this measure yet.</Empty>}
      </Card>
      <Table rows={items} maxColumns={6} caption="Fine-tunes compared" sheetTitle={(r) => name(r)}
        columns={[
          { label: "Run", render: (r) => <Link className="font-medium text-accent hover:underline" href={`/p/${projectId}/fine-tune/${r.id}`}>{name(r)}</Link> },
          { label: "Recipe", render: (r) => `${OBJECTIVE_SHORT[r.objective] ?? r.objective} ${METHOD_SHORT[r.method] ?? r.method} · ${r.gpu_count} × ${r.gpu_type}` },
          { label: "Tok/s/GPU", align: "right", render: (r) => n1(r.tokens_per_second_per_gpu) },
          { label: "MFU", align: "right", render: (r) => pct(r.mfu, 1) },
          { label: "Goodput", align: "right", render: (r) => pct(r.goodput) },
          { label: "Cost / 1M tokens", align: "right", render: (r) => money(r.cost_per_million_training_tokens, r.currency ?? "USD") },
          { label: "Status", render: (r) => <Badge value={r.status} /> },
          { label: "Base model", render: (r) => r.base_model },
          { label: "Step time", render: (r) => r.step_time_s === null ? "–" : `${num(r.step_time_s, 2)} s` },
          { label: "SM active", render: (r) => pct(r.sm_active) },
          { label: "Memory used", render: (r) => pct(r.memory_used) },
          { label: "Cost so far", render: (r) => money(r.cost_so_far, r.currency ?? "USD") },
          { label: "Held-out loss", render: (r) => r.held_out_loss === null ? "–" : num(r.held_out_loss, 3) },
          { label: "Judge win rate", render: (r) => pct(r.judge_win_rate) },
          { label: "Findings", render: (r) => r.insights.length ? r.insights.join(", ").replaceAll("_", " ") : "none" },
          { label: "Started", render: (r) => when(r.created_at) },
        ]} />
    </div>
  );
}
