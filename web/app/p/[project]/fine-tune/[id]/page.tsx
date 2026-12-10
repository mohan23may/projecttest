"use client";
// One fine-tune (docs/FINE-TUNING.md): status and progress, training curves (one measure per chart), checkpoints you
// can register, deploy or resume from, the evaluation (held-out loss, the benchmark gate, the judge's win rate), logs
// and the rendered TrainJob.
import { useParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import { api, Endpoint, Page, qs } from "@/lib/api";
import { compact, money, num, when } from "@/lib/format";
import { Checkpoint, FineTuneDetail, METHOD_SHORT, METRIC_LABEL, Methods, Metrics, OBJECTIVE_SHORT, TIMING_KEYS, TrainingMeasures, bytes, sci, strategyLabel } from "@/lib/finetune";
import { MeasuresView } from "@/components/finetune/Measures";
import { send } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { LinePoint, LineChart, SERIES } from "@/components/ColumnChart";
import { FT_DONE } from "@/components/finetune/FineTuneList";
import { Badge, Button, Card, CodeBlock, Empty, ErrorBox, Field, InfoTip, inputCls, Kpi, LinkButton, Loading, Note, PageHeader, Panel, Progress, Section,
  Table, Tabs } from "@/components/ui";

export default function FineTunePage() {
  return <Suspense fallback={<Loading />}><FineTuneView /></Suspense>;
}

const ACTIVE_JOB = ["queued", "running"];
// Charts: one measure (and one unit) each. Held-out loss shares the loss chart; everything else stands alone.
const GROUPS: string[][] = [["reward_mean"], ["loss", "eval_loss"], ["reward_margin"], ["reward_accuracy"], ["kl"], ["learning_rate"], ["grad_norm"],
  ["tokens_per_second"], ["step_time_s"], ["reward_std"]];
const FORMAT: Record<string, (v: number) => string> = { learning_rate: sci, tokens_per_second: compact, reward_accuracy: (v) => `${Math.round(v * 100)}%`,
  kl: sci };
const pct = (v: number) => `${Math.round(v * 100)}%`;

function FineTuneView() {
  const { project, can } = useProject();
  const { id } = useParams<{ id: string }>();
  const q = qs({ project_id: project.id });
  const B = `/v1/workloads/fine-tunes/${id}`;
  const ft = useLoad(() => api<FineTuneDetail>(`${B}${q}`), [B, q]);
  const metrics = useLoad(() => api<Metrics>(`${B}/metrics${q}`), [B, q]);
  const cps = useLoad(() => api<{ items: Checkpoint[] }>(`${B}/checkpoints${q}`), [B, q]);
  const measures = useLoad(() => api<TrainingMeasures>(`${B}/measures${q}`), [B, q]);
  const f = ft.data;
  const active = !!f && (ACTIVE_JOB.includes(f.training_job.status) || !FT_DONE.includes(f.status) || ["queued", "running"].includes(f.evaluation.judge?.status ?? ""));
  const reloadAll = () => { ft.reload(); metrics.reload(); cps.reload(); measures.reload(); };
  const act = useAction(reloadAll);
  useEffect(() => {
    if (!active) return;
    const t = setInterval(reloadAll, 5000);
    return () => clearInterval(t);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active]);

  if (ft.loading && !f) return <Loading />;
  if (!f) return <ErrorBox error={ft.error} />;
  const canCreate = can("models", "create");
  const job = f.training_job, spec = f.spec;
  const title = `${f.output_model_name ?? "Fine-tune"} · ${OBJECTIVE_SHORT[f.objective] ?? f.objective} ${METHOD_SHORT[f.method] ?? f.method}`;
  return (
    <>
      <PageHeader title={title} subtitle={<span title={`Started by ${f.created_by}`}>From {f.base_model} · {when(f.created_at)}</span>}
        actions={<div className="flex gap-2">
          <LinkButton href={`/p/${project.id}/fine-tune?tab=fine-tunes`} variant="secondary">All fine-tunes</LinkButton>
          {canCreate && ACTIVE_JOB.includes(job.status) && <Button variant="danger" disabled={act.busy} onClick={() => act.run(() => api(`${B}/cancel${q}`, send("POST")))}>Cancel</Button>}
          {canCreate && f.status === "ready_to_promote" && can("inference", "create") && <Button disabled={act.busy}
            onClick={() => act.run(() => api(`${B}/promote${q}`, send("POST", { new_endpoint: { name: `ft-${f.id.slice(0, 6)}`, gpu_type: job.gpu_type } })))}>Promote</Button>}
        </div>} />
      <ErrorBox error={act.error || metrics.error || cps.error || measures.error} />
      {job.message && ["failed", "cancelled"].includes(job.status) && <Note tone="warn">{job.message}</Note>}

      <div className="mb-6 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Kpi label="Status" value={<span title={`Training job ${job.status}`}><Badge value={f.status} /></span>} />
        <Kpi label="Progress" value={f.progress.percent === null ? "–" : `${num(f.progress.percent, 0)}%`} note={`${num(f.progress.step)} of ${num(f.progress.total_steps)} steps`}>
          {f.progress.percent !== null && <div className="mt-2"><Progress value={f.progress.percent} label="Training progress" hideLabel /></div>}
        </Kpi>
        <Kpi label="GPU cost so far" value={money(f.cost.amount, f.cost.currency)}
          note={`${num(f.cost.gpu_hours, 2)} GPU-hours`}>{spec && <p className="mt-1 text-xs text-muted">Estimate {money(spec.estimate.total, spec.estimate.currency)}</p>}</Kpi>
        <Kpi label="Compute" value={`${job.gpu_count} × ${job.gpu_type}`} note={spec ? `${spec.sizing.num_nodes} node${spec.sizing.num_nodes > 1 ? "s" : ""} · ${strategyLabel(spec.sizing.strategy)}` : undefined} />
      </div>

      <Section title="Measures" description="Throughput, model FLOPs utilisation, goodput, GPU readings and cost for this run. Formulas: docs/MEASUREMENTS.md.">
        <MeasuresView m={measures.data} method={f.method} objective={f.objective} />
      </Section>

      <Section title="Training curves" description="Recorded as numbers only; prompts and outputs are never stored. Hover for values, or switch a chart to its table.">
        <Curves m={metrics.data} />
      </Section>

      <Section title="Checkpoints" description={spec ? `Saved every ${spec.hyperparams.checkpoint_every_steps ?? "–"} steps. A LoRA checkpoint hot-loads onto a running deployment of its base; full weights get a dedicated deployment.` : undefined}>
        <Checkpoints f={f} items={cps.data?.items ?? null} canCreate={canCreate} onDone={reloadAll} />
      </Section>

      <Section title="Evaluation" description="Promotion needs the benchmark gate to pass, and the judge's win rate to reach its minimum when one is set.">
        <Evaluation f={f} B={B} q={q} canCreate={canCreate} onDone={reloadAll} />
      </Section>

      <Section title="Run details">
        <Details f={f} B={B} q={q} />
      </Section>
    </>
  );
}

function Curves({ m }: { m: Metrics | null }) {
  const charts = useMemo(() => {
    if (!m) return [];
    const keys = new Set(m.keys.filter((k) => k !== "epoch" && !TIMING_KEYS.includes(k)));
    const groups = [...GROUPS.map((g) => g.filter((k) => keys.has(k))).filter((g) => g.length > 0),
      ...[...keys].filter((k) => !GROUPS.flat().includes(k)).map((k) => [k])];
    return groups.map((g) => {
      const steps = [...new Set(g.flatMap((k) => m.series[k].map(([s]) => s)))].sort((a, b) => a - b);
      const at = g.map((k) => new Map(m.series[k]));
      const points: LinePoint[] = steps.map((s) => ({ key: String(s), label: `step ${s}`, values: at.map((mp) => mp.get(s) ?? null) }));
      return { key: g.join("+"), title: g.length > 1 ? "Loss" : METRIC_LABEL[g[0]] ?? g[0], points,
        series: g.map((k, i) => ({ key: k, label: k === "loss" ? "Training" : k === "eval_loss" ? "Held-out" : METRIC_LABEL[k] ?? k, color: SERIES[i] })) ,
        format: FORMAT[g[0]] ?? ((v: number) => num(v, Math.abs(v) < 10 ? 3 : 1)) };
    });
  }, [m]);
  if (!m) return <Loading rows={2} />;
  if (!charts.length) return <Empty>No metrics yet. The first points arrive once the trainer has logged a few steps.</Empty>;
  return (
    <div className="grid gap-4 lg:grid-cols-2 xl:grid-cols-3">
      {charts.map((c) => <Card key={c.key}><LineChart title={c.title} points={c.points} series={c.series} format={c.format} auto connect xTitle="Step" height={160} /></Card>)}
    </div>
  );
}

function Checkpoints({ f, items, canCreate, onDone }: { f: FineTuneDetail; items: Checkpoint[] | null; canCreate: boolean; onDone: () => void }) {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const B = `/v1/workloads/fine-tunes/${f.id}`;
  const act = useAction(onDone);
  const endpoints = useLoad(() => can("inference") ? api<Page<Endpoint>>(`/v1/endpoints${q}`) : Promise.resolve(null), [q]);
  const [deploying, setDeploying] = useState<Checkpoint | null>(null);
  const [target, setTarget] = useState("");
  const [name, setName] = useState("");
  const [done, setDone] = useState<string | null>(null);
  const lora = (f.spec?.method ?? f.method) === "lora";
  const resumable = ["failed", "cancelled"].includes(f.training_job.status);
  const candidates = (endpoints.data?.items ?? []).filter((e) => e.status !== "deleted" && e.type === "dedicated");
  // An endpoint serves the base when its stable route's model has the same base (what the API checks before a hot load).
  const forBase = candidates.filter((e) => (e.routes ?? []).some((r) => r.kind !== "lora" && (r.base_model === f.base_model || r.model_name === f.base_model)));
  const choices = lora ? (forBase.length ? forBase : candidates) : candidates;
  if (!items) return <Loading rows={2} />;
  if (!items.length) return <Empty>No checkpoints yet.</Empty>;
  const best = items.reduce<Checkpoint | null>((b, c) => c.eval_loss !== null && (!b || b.eval_loss === null || c.eval_loss < b.eval_loss) ? c : b, null);

  const deploy = (c: Checkpoint) => act.run(async () => {
    const body = lora ? { endpoint_id: target || choices[0]?.id }
      : target && target !== "new" ? { endpoint_id: target } : { new_endpoint: { name: name || `ft-${f.id.slice(0, 6)}-s${c.step}`, gpu_type: f.training_job.gpu_type } };
    const r = await api<{ mode: string; adapter?: { name: string }; endpoint?: { name: string } }>(`${B}/checkpoints/${c.id}/deploy${q}`, send("POST", body));
    setDone(r.mode === "lora_hot_load" ? `Adapter ${r.adapter?.name} loaded.` : `Deploying to ${r.endpoint?.name}.`);
    setDeploying(null);
  });

  return (
    <>
      <ErrorBox error={act.error} />
      {done && <Note>{done}</Note>}
      <Table rows={items} caption="Checkpoints" maxColumns={6} columns={[
        { label: "Step", render: (c) => <span className="font-medium tabular text-ink">{num(c.step)}{best?.id === c.id && <span className="ml-2"><Badge value="best" tone="accent" label="lowest held-out loss" /></span>}</span> },
        { label: "Held-out loss", render: (c) => <span className="tabular">{c.eval_loss === null ? "–" : num(c.eval_loss, 4)}</span> },
        { label: "Size", render: (c) => <span className="tabular">{bytes(c.size_bytes)}</span> },
        { label: "Registered", render: (c) => c.model_version_id ? <Badge value="registered" tone="ok" /> : <span className="text-muted">–</span> },
        { label: "Saved", render: (c) => when(c.created_at) },
        { label: "", render: (c) => canCreate && <div className="flex justify-end gap-2">
          {!c.model_version_id && <Button variant="secondary" disabled={act.busy} onClick={() => act.run(() => api(`${B}/checkpoints/${c.id}/register${q}`, send("POST")))}>Register</Button>}
          {can("inference", "create") && <Button variant="secondary" disabled={act.busy} onClick={() => { setDeploying(c); setTarget(""); setDone(null); }}>Deploy</Button>}
          {resumable && <Button variant="secondary" disabled={act.busy} onClick={() => act.run(() => api(`${B}/resume${q}`, send("POST", { checkpoint_id: c.id })))}>Resume</Button>}
        </div> },
      ]} />
      {deploying && <Card className="mt-3">
        <h3 className="text-base font-semibold text-ink">Deploy step {num(deploying.step)}</h3>
        <div className="mt-1 flex items-center gap-2 text-sm text-muted"><p>{lora ? "Loads onto a running deployment of the base, without a restart." : "Full weights need their own deployment."}</p>
          <InfoTip label="About deploying a checkpoint">{lora
            ? "The adapter is loaded at runtime onto a running deployment of the base model, without a restart. A deployment holds a limited number of adapters at once (max_loras)."
            : "Full weights (and merged QLoRA) need their own deployment."} Deploying registers the checkpoint first; if the project requires an evaluation gate, it must pass.</InfoTip></div>
        <div className="mt-3 grid gap-4 md:grid-cols-3">
          <Field label={lora ? "Deployment of the base" : "Deployment"} htmlFor="cp-target" hint={lora && !forBase.length ? `No deployment runs ${f.base_model}; start one first.` : undefined}>
            <select id="cp-target" className={inputCls} value={target || (lora ? choices[0]?.id ?? "" : "new")} onChange={(e) => setTarget(e.target.value)}>
              {!lora && <option value="new">New dedicated deployment</option>}
              {choices.map((e) => <option key={e.id} value={e.id}>{e.name} ({e.model})</option>)}</select></Field>
          {!lora && (target === "" || target === "new") && <Field label="Name" htmlFor="cp-name"><input id="cp-name" className={inputCls} value={name}
            placeholder={`ft-${f.id.slice(0, 6)}-s${deploying.step}`} onChange={(e) => setName(e.target.value)} /></Field>}
        </div>
        <div className="mt-3 flex gap-2"><Button disabled={act.busy || (lora && !choices.length)} onClick={() => deploy(deploying)}>Deploy</Button>
          <Button variant="ghost" onClick={() => setDeploying(null)}>Cancel</Button></div>
      </Card>}
    </>
  );
}

function Evaluation({ f, B, q, canCreate, onDone }: { f: FineTuneDetail; B: string; q: string; canCreate: boolean; onDone: () => void }) {
  const ev = f.model_version?.evaluation ?? null;
  const judge = f.evaluation.judge;
  const r = judge?.results ?? null;
  const min = f.evaluation.min_win_rate;
  const tasks = Object.entries(ev?.results?.tasks ?? {});
  const methods = useLoad(() => canCreate ? api<Methods>(`/v1/workloads/fine-tuning/methods${q}`) : Promise.resolve(null), [q, canCreate]);
  const [jm, setJm] = useState("");
  const act = useAction(onDone);
  const judgeModel = jm || judge?.judge_model || methods.data?.default_judge || "";
  return (
    <>
      <div className="grid gap-3 md:grid-cols-3">
        <Kpi label="Held-out loss" value={f.evaluation.held_out_loss === null ? "–" : num(f.evaluation.held_out_loss, 4)}
          note={f.spec?.validation_dataset_id ? "On the validation dataset" : f.spec?.validation_split ? `On a ${pct(f.spec.validation_split)} split kept out of training` : "No validation set"} />
        <Kpi label={`Benchmark gate (lm-eval, ${f.eval_suite})`} value={!ev ? "–" : ev.gate_passed === null ? <Badge value={ev.status} /> : <Badge value={ev.gate_passed ? "passed" : "failed"} />}
          note={ev ? `Against ${f.base_model}` : "Runs once the model is registered"} />
        <Kpi label="Judge win rate" value={r ? pct(r.win_rate) : judge ? <Badge value={judge.status} /> : "–"}
          note={r ? `Over ${r.n} prompts${min !== null ? `, minimum ${pct(min)}` : ""}` : judge?.message ?? "Not judged"} />
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Panel title="Judge against the base" description={judge ? `${judge.judge_model}${r?.position_swapped ? ", each pair judged in both orders" : ""}` : "An LLM judge compares the tuned and base models' answers."}>
          {r ? <WinBar wins={r.wins} ties={r.ties} losses={r.losses} min={min} /> : <p className="text-sm text-muted">{judge ? `The judge is ${judge.status}.` : "No judge run yet."}</p>}
          {canCreate && methods.data && f.model_version && <div className="mt-4 flex flex-wrap items-end gap-2 border-t border-line pt-3">
            <Field label="Judge model" htmlFor="ev-jm"><select id="ev-jm" className={inputCls} value={judgeModel} onChange={(e) => setJm(e.target.value)}>
              {methods.data.judge_models.map((j) => <option key={j}>{j}</option>)}</select></Field>
            <Button variant="secondary" disabled={act.busy || ["queued", "running"].includes(judge?.status ?? "")}
              onClick={() => act.run(() => api(`${B}/judge${q}`, send("POST", { judge_model: judgeModel })))}>Run the judge again</Button>
          </div>}
          <ErrorBox error={act.error} />
        </Panel>
        <Panel title="Benchmark tasks" description={ev ? `Suite ${ev.suite}; a task fails when it regresses past the allowed margin.` : undefined} padded={!tasks.length}>
          {!tasks.length ? <p className="text-sm text-muted">{ev ? `The evaluation is ${ev.status}.` : "Not evaluated yet."}</p> :
            <Table rows={tasks} caption="Benchmark tasks" maxColumns={5} columns={[
              { label: "Task", render: ([k]) => <span className="font-medium text-ink">{k}</span> },
              { label: "Tuned", render: ([, t]) => <span className="tabular">{num(t.candidate, 3)}</span> },
              { label: "Base", render: ([, t]) => <span className="tabular">{num(t.baseline, 3)}</span> },
              { label: "Change", render: ([, t]) => <span className="flex items-center gap-2"><span className="tabular">{t.delta >= 0 ? "+" : ""}{num(t.delta, 3)}</span>{!t.passed && <Badge value="failed" />}</span> },
            ]} />}
        </Panel>
      </div>
    </>
  );
}

// Wins, ties and losses as one 100% bar: three categories in fixed order, each labelled in text beside its swatch.
function WinBar({ wins, ties, losses, min }: { wins: number; ties: number; losses: number; min: number | null }) {
  const n = wins + ties + losses || 1;
  const parts = [{ k: "Tuned wins", v: wins, c: SERIES[0] }, { k: "Ties", v: ties, c: "#cbd5e1" }, { k: "Base wins", v: losses, c: SERIES[2] }];
  return (
    <figure>
      <div className="relative flex h-3 w-full gap-[2px] overflow-hidden rounded" role="img" aria-label={`Tuned wins ${wins}, ties ${ties}, base wins ${losses}`}>
        {parts.filter((p) => p.v).map((p) => <span key={p.k} title={`${p.k}: ${p.v}`} style={{ width: `${(p.v / n) * 100}%`, background: p.c }} />)}
        {min !== null && <span aria-hidden className="absolute inset-y-[-2px] w-px bg-ink" style={{ left: `${min * 100}%` }} />}
      </div>
      <figcaption className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
        {parts.map((p) => <span key={p.k} className="flex items-center gap-2"><span aria-hidden className="h-2 w-2 rounded-sm" style={{ background: p.c }} />{p.k} <span className="tabular text-ink">{p.v}</span></span>)}
        {min !== null && <span className="flex items-center gap-2"><span aria-hidden className="h-3 w-px bg-ink" />Minimum win rate {pct(min)}</span>}
      </figcaption>
    </figure>
  );
}

function Details({ f, B, q }: { f: FineTuneDetail; B: string; q: string }) {
  const [tab, setTab] = useState<"config" | "logs" | "manifest">("config");
  const logs = useLoad(() => tab === "logs" ? api<{ lines: string[] }>(`${B}/logs${q}&tail=300`) : Promise.resolve(null), [tab, B, q]);
  const manifest = useLoad(() => tab === "manifest" ? api<{ framework: string; manifests_yaml: string }>(`${B}/manifest${q}`) : Promise.resolve(null), [tab, B, q]);
  const s = f.spec;
  return (
    <Card>
      <Tabs label="Run details" value={tab} onChange={setTab} tabs={[{ key: "config", label: "Configuration" }, { key: "logs", label: "Logs" }, { key: "manifest", label: "TrainJob manifest" }]} />
      {tab === "config" && (!s ? <p className="text-sm text-muted">This fine-tune predates recorded configuration.</p> :
        <div className="grid gap-6 md:grid-cols-2">
          <dl className="space-y-1 text-sm">
            {([["Objective", OBJECTIVE_SHORT[s.objective]], ["Method", METHOD_SHORT[s.method]], ["Preset", s.preset],
              ["Validation", s.validation_dataset_id ? "separate dataset" : s.validation_split ? `${pct(s.validation_split)} split` : "none"],
              ["Teacher", s.teacher_model ?? "–"], ["Judge", s.judge_model ?? "–"], ["Precision", s.sizing.precision], ["Memory needed", `${num(s.sizing.memory_gb.total)} GB`],
              ["Resumed from", s.resumed_from_checkpoint_id ? s.resumed_from_checkpoint_id.slice(0, 8) : "–"]] as const)
              .map(([k, v]) => <div key={k} className="grid grid-cols-[8rem_1fr] gap-2"><dt className="text-muted">{k}</dt><dd className="text-ink">{v}</dd></div>)}
            {s.reward && <div className="grid grid-cols-[8rem_1fr] gap-2"><dt className="text-muted">Reward</dt><dd className="text-ink">
              {s.reward.graders.map((g) => `${g.name ?? g.type} × ${g.weight}`).join(", ")}</dd></div>}
          </dl>
          <dl className="space-y-1 text-sm">
            {Object.entries(s.hyperparams).map(([k, v]) => <div key={k} className="grid grid-cols-[11rem_1fr] gap-2"><dt className="text-muted">{k}</dt>
              <dd className="tabular text-ink">{Array.isArray(v) ? v.join(", ") : typeof v === "number" ? sci(v) : String(v)}</dd></div>)}
          </dl>
        </div>)}
      {tab === "logs" && (logs.loading ? <Loading rows={2} /> : <CodeBlock code={(logs.data?.lines ?? []).join("\n") || "No log lines yet."} />)}
      {tab === "manifest" && (manifest.loading ? <Loading rows={2} /> : manifest.data && <CodeBlock code={manifest.data.manifests_yaml} />)}
    </Card>
  );
}
