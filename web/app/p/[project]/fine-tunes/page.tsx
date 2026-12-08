"use client";
// Managed fine-tuning's train-evaluate-promote pipeline (A2.6, A2.7): each fine-tune's stage, its gate, and promotion to
// an endpoint once the gate passes. New fine-tunes start on Fine-tune → New fine-tune (docs/FINE-TUNING.md).
import Link from "next/link";
import { useState } from "react";
import { api, Endpoint, Page, qs } from "@/lib/api";
import { when } from "@/lib/format";
import { FineTuneDetail, METHOD_SHORT, OBJECTIVE_SHORT } from "@/lib/finetune";
import { send } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { loadFineTunes } from "@/components/finetune/FineTuneList";
import { Badge, Button, ErrorBox, LinkButton, Loading, PageHeader, Section, Table } from "@/components/ui";

const STAGES = ["training", "registering", "evaluating", "ready_to_promote", "promoted"];
const pct = (v: number) => `${Math.round(v * 100)}%`;

export default function FineTunes() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const list = useLoad(() => loadFineTunes(project.id), [project.id]);
  const endpoints = useLoad(() => can("inference") ? api<Page<Endpoint>>(`/v1/endpoints${q}`) : Promise.resolve(null), [q]);
  const act = useAction(list.reload);
  const canPromote = can("models", "create") && can("inference", "create");

  return (
    <>
      <PageHeader title="Fine-tune and promote" subtitle="Train, evaluate against the base model, then promote to an endpoint. Promotion needs a passed evaluation gate."
        actions={<div className="flex gap-2"><Button variant="secondary" onClick={list.reload}>Refresh</Button>
          {can("models", "create") && <LinkButton href={`/p/${project.id}/fine-tune?tab=new`} icon="plus">New fine-tune</LinkButton>}</div>} />
      <ErrorBox error={list.error || act.error} />
      <Section title="Fine-tunes">
        {list.loading && !list.data ? <Loading /> : <Table rows={list.data ?? []} caption="Fine-tunes" empty="No fine-tunes yet." maxColumns={6} columns={[
          { label: "Model", render: (f) => <><Link href={`/p/${project.id}/fine-tune/${f.id}`} className="font-medium text-accent hover:underline">
              {f.model_version ? `${f.model_version.model_name} v${f.model_version.version}` : f.output_model_name ?? "registering…"}</Link>
            <p className="text-xs text-muted">{OBJECTIVE_SHORT[f.objective] ?? f.objective} · {METHOD_SHORT[f.method] ?? f.method} · {f.training_job.gpu_count} × {f.training_job.gpu_type} · from {f.base_model}</p></> },
          { label: "Progress", render: (f) => <ol className="flex gap-1 text-[11px]">{STAGES.map((s) => {
            const at = STAGES.indexOf(f.status), i = STAGES.indexOf(s);
            return <li key={s} className={`rounded px-1.5 py-0.5 ${at >= i && at >= 0 ? "bg-emerald-100 text-emerald-900" : "bg-grid text-muted"}`}>{s.replaceAll("_", " ")}</li>; })}</ol> },
          { label: "Status", render: (f) => <Badge value={f.status} /> },
          { label: "Evaluation", render: (f) => <Gate f={f} /> },
          { label: "Started", render: (f) => when(f.created_at) },
          { label: "", render: (f) => canPromote && f.status === "ready_to_promote" && <Promote f={f} endpoints={(endpoints.data?.items ?? []).filter((e) => e.type === "dedicated")}
            busy={act.busy} onPromote={(body) => act.run(() => api(`/v1/workloads/fine-tunes/${f.id}/promote${q}`, send("POST", body)))} /> },
        ]} />}
      </Section>
    </>
  );
}

function Gate({ f }: { f: FineTuneDetail }) {
  const ev = f.model_version?.evaluation;
  const judge = f.evaluation.judge?.results;
  return <>
    <p>{ev ? `${ev.suite}: ${ev.gate_passed === null ? ev.status : ev.gate_passed ? "gate passed" : "gate failed"}` : "–"}</p>
    {judge && <p className="text-xs text-muted">judge win rate {pct(judge.win_rate)}{f.evaluation.min_win_rate !== null ? ` (minimum ${pct(f.evaluation.min_win_rate)})` : ""}</p>}
  </>;
}

function Promote({ f, endpoints, busy, onPromote }: { f: FineTuneDetail; endpoints: Endpoint[]; busy: boolean; onPromote: (body: unknown) => void }) {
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
