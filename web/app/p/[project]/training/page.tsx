"use client";
// Training templates (A2.2: Kubeflow Trainer TrainJob, KubeRay RayJob) rendered and run through the project's
// Kueue queue (A2.4).
import Link from "next/link";
import { useState } from "react";
import { api, apiText, Page, qs } from "@/lib/api";
import { when } from "@/lib/format";
import { notReady, Queue, send, Template, WorkloadJob } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, Code, ErrorBox, Field, inputCls, Loading, Note, NumberInput, PageHeader, Section, Table } from "@/components/ui";

// What a run asks for when the fields are left as they are: one node with two GPUs, so a first run fits a small queue.
// The template's own size (its `defaults`) applies only when the API is called without these values.
const FORM_DEFAULTS = { nodes: 1, gpus_per_node: 2 };

export default function Training() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const templates = useLoad(() => api<{ items: Template[] }>(`/v1/workloads/templates${q}`), [q]);
  const jobs = useLoad(() => api<Page<WorkloadJob>>(`/v1/workloads/jobs${q}`), [q]);
  // The queue answers only once the project's cluster is ready: a cluster still provisioning holds the Run button.
  const queue = useLoad(() => api<Queue>(`/v1/workloads/queue${q}`), [q]);
  const act = useAction(() => { jobs.reload(); queue.reload(); });
  const wait = notReady(queue.error) ?? notReady(act.error);
  const canCreate = can("jobs", "create");
  const [key, setKey] = useState("");
  const t = templates.data?.items.find((x) => x.key === key) ?? templates.data?.items[0];
  const [name, setName] = useState("ddp-run");
  const [nodes, setNodes] = useState<number | "">(FORM_DEFAULTS.nodes);
  const [gpn, setGpn] = useState<number | "">(FORM_DEFAULTS.gpus_per_node);
  const [image, setImage] = useState("");
  const [priority, setPriority] = useState("normal");
  const [yaml, setYaml] = useState<string | null>(null);
  const body = () => ({ name, priority_class: priority, params: { nodes: nodes === "" ? FORM_DEFAULTS.nodes : nodes,
    gpus_per_node: gpn === "" ? FORM_DEFAULTS.gpus_per_node : gpn, ...(image ? { image } : {}) } });
  const asked = (nodes === "" ? FORM_DEFAULTS.nodes : nodes) * (gpn === "" ? FORM_DEFAULTS.gpus_per_node : gpn);

  const render = () => t && act.run(async () => setYaml((await api<{ yaml: string }>(`/v1/workloads/templates/${t.key}/render${q}`, send("POST", body()))).yaml));
  const submit = () => t && act.run(() => api(`/v1/workloads/jobs${q}`, send("POST", { ...body(), template: t.key })));
  const manifest = (j: WorkloadJob) => act.run(async () => setYaml(await apiText(`/v1/workloads/jobs/${j.id}/manifest${q}`)));

  return (
    <>
      <PageHeader title="Training templates" subtitle={<>Distributed training jobs from templates, admitted by the project's queue. See <Link className="font-medium text-accent hover:underline" href={`/p/${project.id}/queues`}>Queues</Link>.</>} />
      {wait && <div data-testid="cluster-not-ready"><Note>{wait}</Note></div>}
      <ErrorBox error={[templates.error, jobs.error, act.error].find((e) => e && !notReady(e)) ?? null} />
      {templates.loading ? <Loading /> : <div className="mb-6 grid gap-4 lg:grid-cols-3">
        {(templates.data?.items ?? []).map((x) => <button key={x.key} onClick={() => { setKey(x.key); setImage(""); }}
          className={`rounded-lg border bg-white p-4 text-left ${x.key === t?.key ? "border-teal ring-1 ring-teal" : "border-line hover:border-teal"}`}>
          <p className="font-medium">{x.name}</p><p className="text-xs text-muted">{x.kind} · {x.framework}</p>
          <p className="mt-2 text-sm">{x.description}</p></button>)}
      </div>}
      {t && <Card className="mb-6">
        <h2 className="mb-3 text-base font-semibold">{t.name}</h2>
        <div className="grid gap-4 sm:grid-cols-3 lg:grid-cols-5">
          <Field label="Job name" htmlFor="tname"><input id="tname" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Image" htmlFor="timg"><input id="timg" className={inputCls} value={image} placeholder={t.defaults.image} onChange={(e) => setImage(e.target.value)} /></Field>
          <Field label="Nodes" htmlFor="tnodes" hint={`Default ${FORM_DEFAULTS.nodes}`}><NumberInput id="tnodes" className={inputCls} value={nodes} onChange={setNodes} /></Field>
          <Field label="GPUs per node" htmlFor="tgpn" hint={`Default ${FORM_DEFAULTS.gpus_per_node}`}><NumberInput id="tgpn" className={inputCls} value={gpn} onChange={setGpn} /></Field>
          <Field label="Priority" htmlFor="tprio"><select id="tprio" className={inputCls} value={priority} onChange={(e) => setPriority(e.target.value)}>
            {["low", "normal", "high"].map((p) => <option key={p}>{p}</option>)}</select></Field>
        </div>
        <p className="mt-3 text-xs text-muted" data-testid="template-request">Asks the queue for {asked} {asked === 1 ? "GPU" : "GPUs"} · template full size {t.defaults.nodes} × {t.defaults.gpus_per_node}</p>
        <div className="mt-3 flex gap-2">
          <Button variant="secondary" onClick={render} disabled={act.busy}>Render manifest</Button>
          {canCreate && <Button onClick={submit} disabled={act.busy || name.length < 2 || !!wait}>Run</Button>}
        </div>
        {yaml && <div className="mt-4"><Code className="max-h-80">{yaml}</Code></div>}
      </Card>}
      <Section title="Jobs">
        {jobs.loading ? <Loading /> : <Table rows={jobs.data?.items ?? []} caption="Workload jobs" empty="No training jobs yet." columns={[
          { label: "Job", render: (j) => <><p className="font-medium">{j.name}</p><p className="text-xs text-muted">{j.template} · {j.kind}</p></> },
          { label: "GPUs", render: (j) => `${j.gpus} × ${j.gpu_type}` },
          { label: "Priority", render: (j) => j.priority_class },
          { label: "Status", render: (j) => <><Badge value={j.status} />{j.message && <p className="text-xs text-muted">{j.message}</p>}</> },
          { label: "Submitted", render: (j) => `${when(j.created_at)} by ${j.created_by}` },
          { label: "", render: (j) => <div className="flex gap-1.5">
            <Button variant="secondary" onClick={() => manifest(j)}>Manifest</Button>
            {canCreate && ["queued", "running"].includes(j.status) && <Button variant="danger" disabled={act.busy}
              onClick={() => act.run(() => api(`/v1/workloads/jobs/${j.id}/cancel${q}`, send("POST")))}>Cancel</Button>}</div> },
        ]} />}
      </Section>
    </>
  );
}
