"use client";
import { useEffect, useRef, useState } from "react";
import { api, Dataset, followEvents, Job, Model, Page, qs } from "@/lib/api";
import { num, when } from "@/lib/format";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, EmptyState, ErrorBox, Field, inputCls, Loading, PageHeader, Progress, SideSheet, Table, TextLink } from "@/components/ui";

const DEFAULTS = { epochs: 2, learning_rate: 0.0002, lora_rank: 16, batch_size: 4, max_seq_length: 512, max_steps: 0 };
type Hp = typeof DEFAULTS;

function NewJob({ onCreated, onClose }: { onCreated: (j: Job) => void; onClose: () => void }) {
  const { project } = useProject();
  const q = qs({ project_id: project.id });
  const bases = useLoad(() => api<Page<Model>>(`/v1/models${qs({ project_id: project.id, source: "catalogue", limit: 100 })}`), [project.id]);
  const datasets = useLoad(() => api<Page<Dataset>>(`/v1/datasets${qs({ project_id: project.id, limit: 100 })}`), [project.id]);
  const ready = (datasets.data?.items ?? []).filter((d) => d.status === "ready");
  const models = (bases.data?.items ?? []).filter((m) => m.latest_version);
  const [base, setBase] = useState("");
  const [dataset, setDataset] = useState("");
  const [output, setOutput] = useState("my-assistant");
  const [gpu, setGpu] = useState("H200");
  const [hp, setHp] = useState<Hp>(DEFAULTS);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const chosenBase = base || models.find((m) => m.name === "qwen2.5-0.5b-instruct")?.latest_version?.id || models[0]?.latest_version?.id || "";
  const chosenData = dataset || ready[0]?.id || "";
  const examples = ready.find((d) => d.id === chosenData)?.rows ?? 0;
  const steps = hp.max_steps || Math.ceil(examples / Math.min(hp.batch_size, 8)) * hp.epochs;
  const set = (k: keyof Hp) => (e: React.ChangeEvent<HTMLInputElement>) => setHp({ ...hp, [k]: Number(e.target.value) });

  const submit = async () => {
    setBusy(true);
    try {
      const j = await api<Job>(`/v1/training-jobs${q}`, { method: "POST", body: JSON.stringify({
        base_model_version_id: chosenBase, dataset_id: chosenData, output_model_name: output, gpu_type: gpu, gpu_count: 1, hyperparams: hp }) });
      setErr(null); onCreated(j);
    } catch (e) { setErr(e); }
    setBusy(false);
  };
  const num_ = (k: keyof Hp, label: string, hint: string, step = 1) => (
    <Field label={label} htmlFor={k} hint={hint}><input id={k} type="number" step={step} min={0} className={inputCls} value={hp[k]} onChange={set(k)} /></Field>);

  return (
    <SideSheet title="New fine-tuning job" subtitle="LoRA on a catalogue model. The job registers a candidate version when it succeeds." onClose={onClose} width="w-[min(640px,100vw)]"
      footer={<div className="flex items-center justify-between gap-3">
        <span className="text-xs text-muted tabular">{steps ? `About ${num(steps)} training steps.` : ""}</span>
        <div className="flex gap-2"><Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button onClick={submit} disabled={busy || !chosenBase || !chosenData || output.length < 2}>{busy ? "Starting…" : "Start fine-tuning"}</Button></div></div>}>
      <ErrorBox error={err || bases.error || datasets.error} />
      <h3 className="mb-3 text-[13px] font-semibold">Model and data</h3>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Base model" htmlFor="base" hint="Qwen 0.5B trains on a laptop CPU; 1.5B and up want a GPU.">
          <select id="base" className={inputCls} value={chosenBase} onChange={(e) => setBase(e.target.value)}>
            {models.map((m) => <option key={m.id} value={m.latest_version!.id}>{m.name} ({m.base_model})</option>)}
          </select>
        </Field>
        <Field label="Dataset" htmlFor="dataset" hint={ready.length ? `${num(examples)} examples` : <TextLink href={`/p/${project.id}/data`}>Upload one first</TextLink>}>
          <select id="dataset" className={inputCls} value={chosenData} onChange={(e) => setDataset(e.target.value)}>
            {ready.map((d) => <option key={d.id} value={d.id}>{d.name} ({num(d.rows ?? 0)})</option>)}
          </select>
        </Field>
        <Field label="Output model name" htmlFor="output" hint="Each job adds a version to this model.">
          <input id="output" className={inputCls} value={output} onChange={(e) => setOutput(e.target.value)} />
        </Field>
        <Field label="GPU" htmlFor="gpu" hint="Counted against the project's quota.">
          <select id="gpu" className={inputCls} value={gpu} onChange={(e) => setGpu(e.target.value)}>
            {["H200", "H100", "B200"].map((g) => <option key={g}>{g}</option>)}
          </select>
        </Field>
      </div>
      <h3 className="mb-3 mt-6 text-[13px] font-semibold">Hyperparameters</h3>
      <div className="grid gap-4 sm:grid-cols-3">
        {num_("epochs", "Epochs", "Passes over the data.")}
        {num_("learning_rate", "Learning rate", "2e-4 is a good start.", 0.00005)}
        {num_("lora_rank", "LoRA rank", "Adapter size: 8–64.")}
        {num_("batch_size", "Batch size", "Examples per step (max 8 locally).")}
        {num_("max_seq_length", "Max tokens per example", "Longer examples are cut.", 64)}
        {num_("max_steps", "Stop after steps", "0 runs every epoch. Try 20 for a quick first run.")}
      </div>
    </SideSheet>
  );
}

function JobDetail({ id, onChange, onClose }: { id: string; onChange: () => void; onClose: () => void }) {
  const { project } = useProject();
  const q = qs({ project_id: project.id });
  const [job, setJob] = useState<Job | null>(null);
  const [lines, setLines] = useState<string[]>([]);
  const [err, setErr] = useState<unknown>(null);
  const logRef = useRef<HTMLPreElement>(null);
  const done = job && ["succeeded", "failed", "cancelled"].includes(job.status);

  useEffect(() => {
    let stop = false;
    const tick = async () => {
      try {
        const j = await api<Job>(`/v1/training-jobs/${id}${q}`);
        if (stop) return;
        setJob(j);
        if (["succeeded", "failed", "cancelled"].includes(j.status)) { onChange(); return; }
      } catch (e) { setErr(e); }
      if (!stop) setTimeout(tick, 2000);
    };
    tick();
    return () => { stop = true; };
  }, [id, q, onChange]);

  useEffect(() => {
    const ctl = new AbortController();
    setLines([]);
    const run = async () => {
      // The stream stops after a while on long jobs; follow it again until the job ends.
      for (let i = 0; i < 1000 && !ctl.signal.aborted; i++) {
        const seen: string[] = [];
        const end = await followEvents(`/v1/training-jobs/${id}/logs${q}`, (l) => { seen.push(l); setLines([...seen]); }, ctl.signal).catch(() => null);
        if (end && ["succeeded", "failed", "cancelled"].includes(end)) return;
        await new Promise((r) => setTimeout(r, 1500));
      }
    };
    run();
    return () => ctl.abort();
  }, [id, q]);

  useEffect(() => { logRef.current?.scrollTo(0, logRef.current.scrollHeight); }, [lines]);

  const cancel = async () => {
    try { await api(`/v1/training-jobs/${id}/cancel${q}`, { method: "POST" }); } catch (e) { setErr(e); }
  };
  const p = job?.progress ?? {};
  const pct = job?.status === "succeeded" ? 100 : p.total_steps ? (100 * (p.step ?? 0)) / p.total_steps : 0;
  return (
    <SideSheet title={<span className="flex items-center gap-2">Job <code className="text-sm">{id.slice(0, 8)}</code> {job && <Badge value={job.status} />}</span>}
      subtitle={job ? `${job.base_model} · ${job.gpu_count} × ${job.gpu_type}` : undefined} onClose={onClose} width="w-[min(760px,100vw)]"
      footer={job && !done ? <div className="flex justify-end"><Button variant="danger" onClick={cancel}>Cancel job</Button></div> : undefined}>
      <ErrorBox error={err} />
      {job && <>
        <div className="flex flex-wrap gap-1.5">{Object.entries(job.hyperparams).map(([k, v]) => <span key={k} className="rounded-md bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-700">{k.replace(/_/g, " ")} <b className="font-semibold">{v}</b></span>)}</div>
        <div className="mt-4">
          <Progress value={pct} label={job.status === "queued" ? "Waiting to start (the first run downloads the model)…" :
            job.status === "succeeded" ? `Done: ${[p.steps != null && `${p.steps} steps`, p.final_loss != null && `final loss ${p.final_loss}`, p.device && `on ${p.device}`].filter(Boolean).join(", ") || "finished"}` :
            p.total_steps ? `Step ${p.step} of ${p.total_steps} · epoch ${p.epoch} · loss ${p.loss?.toFixed(3)}` : "Loading the model…"} />
        </div>
        {job.message && <p className="mt-2 text-sm text-red-800">{job.message}</p>}
        {job.status === "succeeded" && <p className="mt-3 text-[13px]">
          A new candidate version was registered. Next: <TextLink href={`/p/${project.id}/registry`}>evaluate and approve it</TextLink>,
          then <TextLink href={`/p/${project.id}/deployments?tab=new&source=model_version`}>deploy it</TextLink> and chat with it in the <TextLink href={`/p/${project.id}/playground`}>playground</TextLink>.</p>}
      </>}
      <h3 className="mb-2 mt-6 text-[13px] font-semibold">Trainer log</h3>
      <pre ref={logRef} className="h-80 overflow-y-auto whitespace-pre-wrap rounded-lg bg-[#0d1424] px-4 py-3 text-xs leading-relaxed text-slate-100" aria-live="off">
        {lines.length ? lines.join("\n") : "Waiting for output…"}</pre>
    </SideSheet>
  );
}

export default function Jobs() {
  const { project, can } = useProject();
  const { data, error, loading, reload } = useLoad(() => api<Page<Job>>(`/v1/training-jobs${qs({ project_id: project.id })}`), [project.id]);
  const [open, setOpen] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const canCreate = can("models", "create");
  return (
    <>
      <PageHeader title="Fine-tuning jobs" subtitle="LoRA jobs. A job that succeeds registers one candidate version with its dataset and job as lineage."
        actions={canCreate && <Button icon="plus" onClick={() => setCreating(true)}>New fine-tuning job</Button>} />
      <ErrorBox error={error} />
      {loading ? <Loading /> : <Table rows={data?.items ?? []} caption="Fine-tuning jobs" onRowClick={(j) => setOpen(j.id)}
        empty={<EmptyState icon="tune" title="No fine-tuning jobs yet" text="Pick a base model and a validated dataset; the job trains a LoRA adapter and registers a candidate version."
          action={canCreate ? <Button icon="plus" onClick={() => setCreating(true)}>New fine-tuning job</Button> : undefined} />}
        columns={[
          { label: "Job", render: (j) => <><p className="font-medium text-ink">{j.base_model}</p><p className="text-xs text-muted"><code>{j.id.slice(0, 8)}</code> · {when(j.created_at)}</p></> },
          { label: "GPUs", render: (j) => <><p>{j.gpu_count} × {j.gpu_type}</p><p className="text-xs text-muted tabular">{num(j.gpu_seconds)} GPU-seconds</p></> },
          { label: "Status", render: (j) => <><Badge value={j.status} />{j.message && <p className="mt-1 max-w-64 truncate text-xs text-muted" title={j.message}>{j.message}</p>}</> },
          { label: "Final loss", render: (j) => j.progress?.final_loss ?? j.progress?.loss?.toFixed(3) ?? "–", align: "right" },
          { label: "Version", render: (j) => j.model_version_id ? <Badge value="registered" tone="ok" /> : <span className="text-muted">–</span> },
        ]} />}
      {creating && <NewJob onClose={() => setCreating(false)} onCreated={(j) => { reload(); setCreating(false); setOpen(j.id); }} />}
      {open && <JobDetail key={open} id={open} onChange={reload} onClose={() => setOpen(null)} />}
    </>
  );
}
