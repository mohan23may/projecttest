"use client";
// Managed fine-tuning in one flow (A2.6, A2.7): train, register, evaluate against the base, then promote to an
// endpoint once the evaluation gate passes.
import { useState } from "react";
import { api, Dataset, Endpoint, Model, Page, qs } from "@/lib/api";
import { when } from "@/lib/format";
import { FineTune, send } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, ErrorBox, Field, inputCls, Loading, PageHeader, Section, Table } from "@/components/ui";

const DONE = ["promoted", "rejected", "training_failed", "training_cancelled", "evaluation_failed", "ready_to_promote"];
const STAGES = ["training", "registering", "evaluating", "ready_to_promote", "promoted"];

// The list does not move fine-tunes forward; reading one does. Unfinished ones are read so the list is current.
async function load(projectId: string): Promise<FineTune[]> {
  const q = qs({ project_id: projectId });
  const items = (await api<Page<FineTune>>(`/v1/workloads/fine-tunes${q}`)).items;
  return Promise.all(items.map((f) => DONE.includes(f.status) ? f : api<FineTune>(`/v1/workloads/fine-tunes/${f.id}${q}`)));
}

export default function FineTunes() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const list = useLoad(() => load(project.id), [project.id]);
  const bases = useLoad(() => api<Page<Model>>(`/v1/models${qs({ project_id: project.id, source: "catalogue", limit: 100 })}`), [project.id]);
  const datasets = useLoad(() => api<Page<Dataset>>(`/v1/datasets${qs({ project_id: project.id, limit: 100 })}`), [project.id]);
  const endpoints = useLoad(() => can("inference") ? api<Page<Endpoint>>(`/v1/endpoints${q}`) : Promise.resolve(null), [q]);
  const act = useAction(list.reload);
  const canCreate = can("models", "create");
  const canPromote = canCreate && can("inference", "create");
  const baseOptions = (bases.data?.items ?? []).filter((m) => m.latest_version);
  const ready = (datasets.data?.items ?? []).filter((d) => d.status === "ready");
  const [base, setBase] = useState("");
  const [ds, setDs] = useState("");
  const [out, setOut] = useState("support-ft");
  const [method, setMethod] = useState("lora");
  const [gpu, setGpu] = useState("H200");
  const [suite, setSuite] = useState("general");
  const chosenBase = base || baseOptions[0]?.latest_version?.id || "";
  const chosenDs = ds || ready[0]?.id || "";

  const create = () => act.run(() => api(`/v1/workloads/fine-tunes${q}`, send("POST", { base_model_version_id: chosenBase, dataset_id: chosenDs,
    output_model_name: out, method, gpu_type: gpu, gpu_count: 1, eval_suite: suite, hyperparams: { epochs: 1, max_steps: 20 } })));

  return (
    <>
      <PageHeader title="Fine-tune and promote" subtitle="Train, evaluate against the base model, then promote to an endpoint. Promotion needs a passed evaluation gate."
        actions={<Button variant="secondary" onClick={list.reload}>Refresh</Button>} />
      <ErrorBox error={list.error || bases.error || datasets.error || act.error} />
      {canCreate && <Card className="mb-6">
        <h2 className="mb-3 text-base font-semibold">Start a fine-tune</h2>
        <div className="grid gap-4 sm:grid-cols-3 lg:grid-cols-6">
          <Field label="Base model" htmlFor="fbase"><select id="fbase" className={inputCls} value={chosenBase} onChange={(e) => setBase(e.target.value)}>
            {baseOptions.map((m) => <option key={m.id} value={m.latest_version!.id}>{m.name}</option>)}</select></Field>
          <Field label="Dataset" htmlFor="fds" hint={!ready.length ? "Upload one on the Datasets page." : undefined}>
            <select id="fds" className={inputCls} value={chosenDs} onChange={(e) => setDs(e.target.value)}>
              {ready.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field>
          <Field label="Output model" htmlFor="fout"><input id="fout" className={inputCls} value={out} onChange={(e) => setOut(e.target.value)} /></Field>
          <Field label="Method" htmlFor="fmethod"><select id="fmethod" className={inputCls} value={method} onChange={(e) => setMethod(e.target.value)}>
            <option value="lora">LoRA</option><option value="full">Full</option></select></Field>
          <Field label="GPU" htmlFor="fgpu"><select id="fgpu" className={inputCls} value={gpu} onChange={(e) => setGpu(e.target.value)}>
            {["H200", "H100", "B200"].map((g) => <option key={g}>{g}</option>)}</select></Field>
          <Field label="Evaluation suite" htmlFor="fsuite"><select id="fsuite" className={inputCls} value={suite} onChange={(e) => setSuite(e.target.value)}>
            {["general", "reasoning", "truthfulness"].map((s) => <option key={s}>{s}</option>)}</select></Field>
        </div>
        <div className="mt-3"><Button onClick={create} disabled={act.busy || !chosenBase || !chosenDs || out.length < 2}>Start</Button></div>
      </Card>}
      <Section title="Fine-tunes">
        {list.loading && !list.data ? <Loading /> : <Table rows={list.data ?? []} caption="Fine-tunes" empty="No fine-tunes yet." columns={[
          { label: "Model", render: (f) => <><p className="font-medium">{f.model_version ? `${f.model_version.model_name} v${f.model_version.version}` : "registering…"}</p>
            <p className="text-xs text-muted">{f.method} · {f.training_job.gpu_count} × {f.training_job.gpu_type}{f.model_version?.base ? ` · from ${f.model_version.base.model_name}` : ""}</p></> },
          { label: "Progress", render: (f) => <ol className="flex gap-1 text-[11px]">{STAGES.map((s) => {
            const at = STAGES.indexOf(f.status), i = STAGES.indexOf(s);
            return <li key={s} className={`rounded px-1.5 py-0.5 ${at >= i && at >= 0 ? "bg-emerald-100 text-emerald-900" : "bg-grid text-muted"}`}>{s.replaceAll("_", " ")}</li>; })}</ol> },
          { label: "Status", render: (f) => <Badge value={f.status} /> },
          { label: "Evaluation", render: (f) => f.model_version?.evaluation ? `${f.model_version.evaluation.suite}: ${f.model_version.evaluation.gate_passed === null ? f.model_version.evaluation.status : f.model_version.evaluation.gate_passed ? "gate passed" : "gate failed"}` : "–" },
          { label: "Started", render: (f) => when(f.created_at) },
          { label: "", render: (f) => canPromote && f.status === "ready_to_promote" && <Promote f={f} endpoints={(endpoints.data?.items ?? []).filter((e) => e.type === "dedicated")}
            busy={act.busy} onPromote={(body) => act.run(() => api(`/v1/workloads/fine-tunes/${f.id}/promote${q}`, send("POST", body)))} /> },
        ]} />}
      </Section>
    </>
  );
}

function Promote({ f, endpoints, busy, onPromote }: { f: FineTune; endpoints: Endpoint[]; busy: boolean; onPromote: (body: unknown) => void }) {
  const [target, setTarget] = useState("new");
  return (
    <div className="flex gap-1.5">
      <label className="sr-only" htmlFor={`p-${f.id}`}>Promote to</label>
      <select id={`p-${f.id}`} className="rounded-md border border-line px-2 py-1 text-sm" value={target} onChange={(e) => setTarget(e.target.value)}>
        <option value="new">New endpoint</option>{endpoints.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select>
      <Button disabled={busy} onClick={() => onPromote(target === "new"
        ? { new_endpoint: { name: `ft-${f.id.slice(0, 6)}`, gpu_type: f.training_job.gpu_type } } : { endpoint_id: target })}>Promote</Button>
    </div>
  );
}
