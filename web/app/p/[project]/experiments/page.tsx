"use client";
// Experiment tracking (A2.5, MLflow behind the TrackingAdapter) and the registry with lineage and evaluation.
import { useState } from "react";
import { api, Page, qs } from "@/lib/api";
import { when } from "@/lib/format";
import { Experiment, RegistryVersion, send } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, ErrorBox, Field, inputCls, Loading, PageHeader, Section, Table } from "@/components/ui";

// A run as the TrackingAdapter returns it (MLflow's runs/search, flattened).
type Run = { run_id: string; run_name: string; status: string; start_time: number | null;
  params: Record<string, string | number>; metrics: Record<string, number> };

export default function Experiments() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const exps = useLoad(() => api<{ items: Experiment[] }>(`/v1/workloads/experiments${q}`), [q]);
  const versions = useLoad(() => api<Page<RegistryVersion>>(`/v1/workloads/registry/versions${q}`), [q]);
  const [sel, setSel] = useState("");
  const chosen = sel || exps.data?.items[0]?.id || "";
  const runs = useLoad(() => chosen ? api<{ items: Run[] }>(`/v1/workloads/experiments/${chosen}/runs${q}`) : Promise.resolve(null), [chosen, q]);
  const act = useAction(() => { exps.reload(); runs.reload(); });
  const canCreate = can("models", "create");
  const [name, setName] = useState("lr-sweep");
  const [runName, setRunName] = useState("run-1");
  const [params, setParams] = useState("learning_rate=0.0002, epochs=3");
  const [metrics, setMetrics] = useState("eval_loss=0.41, accuracy=0.87");
  const kv = (s: string, asNum: boolean) => Object.fromEntries(s.split(",").map((x) => x.split("=").map((y) => y.trim()))
    .filter(([k, v]) => k && v !== undefined).map(([k, v]) => [k, asNum || !isNaN(Number(v)) ? Number(v) : v]));

  return (
    <>
      <PageHeader title="Experiments" subtitle="Runs logged to MLflow, one experiment namespace per project, and the registered versions with their lineage." />
      <ErrorBox error={exps.error || versions.error || runs.error || act.error} />
      <div className="grid gap-4 lg:grid-cols-[1fr_2fr]">
        <Section title="Experiments">
          {canCreate && <form className="mb-3 flex gap-2" onSubmit={(e) => { e.preventDefault(); act.run(() => api(`/v1/workloads/experiments${q}`, send("POST", { name }))); }}>
            <label className="sr-only" htmlFor="ename">Experiment name</label>
            <input id="ename" className="flex-1 rounded-md border border-line px-2 py-1.5 text-sm" value={name} onChange={(e) => setName(e.target.value)} />
            <Button type="submit" disabled={act.busy || name.length < 2}>Create</Button></form>}
          {exps.loading ? <Loading /> : <ul className="rounded-lg border border-line bg-white text-sm">
            {(exps.data?.items ?? []).map((e) => <li key={e.id} className="border-b border-line last:border-0">
              <button className={`block w-full px-4 py-2.5 text-left ${e.id === chosen ? "bg-ground font-medium" : "hover:bg-ground/60"}`} onClick={() => setSel(e.id)}>
                {e.name}<span className="block text-xs text-muted">MLflow {e.mlflow_experiment_id} · {when(e.created_at)}</span></button></li>)}
          </ul>}
        </Section>
        <Section title="Runs">
          {canCreate && chosen && <Card className="mb-3">
            <div className="grid gap-3 sm:grid-cols-3">
              <Field label="Run name" htmlFor="rn"><input id="rn" className={inputCls} value={runName} onChange={(e) => setRunName(e.target.value)} /></Field>
              <Field label="Parameters" htmlFor="rp" hint="key=value, comma-separated"><input id="rp" className={inputCls} value={params} onChange={(e) => setParams(e.target.value)} /></Field>
              <Field label="Metrics" htmlFor="rm" hint="numbers only"><input id="rm" className={inputCls} value={metrics} onChange={(e) => setMetrics(e.target.value)} /></Field>
            </div>
            <div className="mt-3"><Button disabled={act.busy || !runName} onClick={() => act.run(() => api(`/v1/workloads/experiments/${chosen}/runs${q}`,
              send("POST", { run_name: runName, params: kv(params, false), metrics: kv(metrics, true) })))}>Log run</Button></div>
          </Card>}
          {runs.loading ? <Loading /> : <Table rows={runs.data?.items ?? []} caption="Runs" empty="No runs in this experiment." columns={[
            { label: "Run", render: (r) => <><p className="font-medium">{r.run_name}</p><code className="text-xs text-muted">{r.run_id.slice(0, 12)}</code></> },
            { label: "Status", render: (r) => <Badge value={r.status.toLowerCase() === "finished" ? "completed" : r.status} /> },
            { label: "Parameters", render: (r) => <span className="text-xs">{Object.entries(r.params ?? {}).map(([k, v]) => `${k}=${v}`).join(", ")}</span> },
            { label: "Metrics", render: (r) => <span className="text-xs">{Object.entries(r.metrics ?? {}).map(([k, v]) => `${k}=${v}`).join(", ")}</span> },
            { label: "Started", render: (r) => r.start_time ? when(new Date(r.start_time).toISOString()) : "–" },
          ]} />}
        </Section>
      </div>
      <Section title="Registered versions">
        {versions.loading ? <Loading /> : <Table rows={versions.data?.items ?? []} caption="Registered versions" empty="No registered versions in this project." columns={[
          { label: "Version", render: (v) => <><p className="font-medium">{v.model_name} v{v.version}</p><code className="text-xs text-muted">{v.registry.name} #{v.registry.version}</code></> },
          { label: "Kind", render: (v) => v.kind },
          { label: "Stage", render: (v) => <Badge value={v.stage} /> },
          { label: "From", render: (v) => v.base ? `${v.base.model_name} v${v.base.version}` : "–" },
          { label: "Evaluation", render: (v) => v.evaluation ? <>{v.evaluation.suite} <Badge value={v.evaluation.gate_passed === null ? v.evaluation.status : v.evaluation.gate_passed ? "passed" : "failed"} /></> : "–" },
          { label: "Created", render: (v) => when(v.created_at) },
        ]} />}
      </Section>
    </>
  );
}
