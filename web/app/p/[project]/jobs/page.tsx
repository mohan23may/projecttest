"use client";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { api, Dataset, followEvents, Job, Model, Page, qs } from "@/lib/api";
import { num, when } from "@/lib/format";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, ErrorBox, Field, inputCls, Loading, PageHeader, Progress, Table } from "@/components/ui";

const DEFAULTS = { epochs: 2, learning_rate: 0.0002, lora_rank: 16, batch_size: 4, max_seq_length: 512, max_steps: 0 };
type Hp = typeof DEFAULTS;

function NewJob({ onCreated }: { onCreated: (j: Job) => void }) {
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
    <Card className="mb-6">
      <h2 className="mb-3 text-base font-semibold">New fine-tuning job</h2>
      <ErrorBox error={err || bases.error || datasets.error} />
      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
        <Field label="Base model" htmlFor="base" hint="Qwen 0.5B trains on a laptop CPU; 1.5B and up want a GPU.">
          <select id="base" className={inputCls} value={chosenBase} onChange={(e) => setBase(e.target.value)}>
            {models.map((m) => <option key={m.id} value={m.latest_version!.id}>{m.name} ({m.base_model})</option>)}
          </select>
        </Field>
        <Field label="Dataset" htmlFor="dataset" hint={ready.length ? `${num(examples)} examples` : <Link className="text-teal underline" href={`/p/${project.id}/datasets`}>Upload one first</Link>}>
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
        {num_("epochs", "Epochs", "Passes over the data.")}
        {num_("learning_rate", "Learning rate", "2e-4 is a good start.", 0.00005)}
        {num_("lora_rank", "LoRA rank", "Adapter size: 8–64.")}
        {num_("batch_size", "Batch size", "Examples per step (max 8 locally).")}
        {num_("max_seq_length", "Max tokens per example", "Longer examples are cut.", 64)}
        {num_("max_steps", "Stop after steps", "0 runs every epoch. Try 20 for a quick first run.")}
      </div>
      <div className="mt-4 flex items-center gap-3">
        <Button onClick={submit} disabled={busy || !chosenBase || !chosenData || output.length < 2}>{busy ? "Starting…" : "Start fine-tuning"}</Button>
        <span className="text-sm text-muted tabular">{steps ? `About ${num(steps)} training steps.` : ""}</span>
      </div>
    </Card>
  );
}

function JobDetail({ id, onChange }: { id: string; onChange: () => void }) {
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
    <Card className="mt-6">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base font-semibold">Job <code className="text-sm">{id.slice(0, 8)}</code> {job && <Badge value={job.status} />}</h2>
        {job && !done && <Button variant="danger" onClick={cancel}>Cancel</Button>}
      </div>
      <ErrorBox error={err} />
      {job && <>
        <p className="text-sm text-muted">{job.base_model} · {Object.entries(job.hyperparams).map(([k, v]) => `${k.replace(/_/g, " ")} ${v}`).join(" · ")}</p>
        <div className="mt-3 max-w-xl">
          <Progress value={pct} label={job.status === "queued" ? "Waiting to start (the first run downloads the model)…" :
            job.status === "succeeded" ? `Done: ${p.steps ?? "–"} steps, final loss ${p.final_loss ?? "–"} on ${p.device ?? "?"}` :
            p.total_steps ? `Step ${p.step} of ${p.total_steps} · epoch ${p.epoch} · loss ${p.loss?.toFixed(3)}` : "Loading the model…"} />
        </div>
        {job.message && <p className="mt-2 text-sm text-red-800">{job.message}</p>}
        {job.status === "succeeded" && <p className="mt-3 text-sm">
          A new candidate version was registered. Next: <Link className="text-teal underline" href={`/p/${project.id}/models`}>evaluate and approve it</Link>,
          then <Link className="text-teal underline" href={`/p/${project.id}/endpoints`}>deploy it</Link> and chat with it in the <Link className="text-teal underline" href={`/p/${project.id}/playground`}>playground</Link>.</p>}
      </>}
      <h3 className="mt-4 text-sm font-semibold">Trainer log</h3>
      <pre ref={logRef} className="mt-1 h-72 overflow-y-auto whitespace-pre-wrap rounded-md bg-ink p-3 text-xs text-white" aria-live="off">
        {lines.length ? lines.join("\n") : "Waiting for output…"}</pre>
    </Card>
  );
}

export default function Jobs() {
  const { project, can } = useProject();
  const { data, error, loading, reload } = useLoad(() => api<Page<Job>>(`/v1/training-jobs${qs({ project_id: project.id })}`), [project.id]);
  const [open, setOpen] = useState<string | null>(null);
  return (
    <>
      <PageHeader title="Fine-tuning jobs" subtitle="LoRA jobs. A job that succeeds registers one candidate version with its dataset and job as lineage." />
      <ErrorBox error={error} />
      {can("models", "create") && <NewJob onCreated={(j) => { reload(); setOpen(j.id); }} />}
      {loading ? <Loading /> : <Table rows={data?.items ?? []} caption="Fine-tuning jobs" columns={[
        { label: "Job", render: (j) => <button className="text-teal underline" onClick={() => setOpen(j.id)}><code className="text-xs">{j.id.slice(0, 8)}</code></button> },
        { label: "Base model", render: (j) => j.base_model },
        { label: "GPUs", render: (j) => `${j.gpu_count} × ${j.gpu_type}` },
        { label: "Status", render: (j) => <><Badge value={j.status} />{j.message && <p className="mt-1 text-xs text-muted">{j.message}</p>}</> },
        { label: "Loss", render: (j) => j.progress?.final_loss ?? j.progress?.loss?.toFixed(3) ?? "–", align: "right" },
        { label: "GPU-seconds", render: (j) => num(j.gpu_seconds), align: "right" },
        { label: "Version", render: (j) => j.model_version_id ? "registered" : "–" },
        { label: "Created", render: (j) => when(j.created_at) },
      ]} />}
      {open && <JobDetail key={open} id={open} onChange={reload} />}
    </>
  );
}
