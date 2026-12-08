"use client";
// Model onboarding pipeline (A1.22): licence gate, quantise, benchmark, quality gate, parser tests, canary release.
import { useState } from "react";
import { api, Endpoint, Page, qs } from "@/lib/api";
import { when } from "@/lib/format";
import { OnboardingRun, RegistryVersion, send } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, ErrorBox, Field, inputCls, Loading, PageHeader, Section } from "@/components/ui";

const STEPS = ["licence_gate", "quantise", "benchmark", "quality_gate", "parser_tests", "canary_release"];

export default function Onboarding() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const runs = useLoad(() => api<Page<OnboardingRun>>(`/v1/inference/onboarding${q}`), [q]);
  const endpoints = useLoad(() => api<Page<Endpoint>>(`/v1/endpoints${q}`), [q]);
  const versions = useLoad(() => can("models") ? api<Page<RegistryVersion>>(`/v1/workloads/registry/versions${qs({ project_id: project.id, limit: 100 })}`)
    : Promise.resolve(null), [project.id]);
  const act = useAction(runs.reload);
  const canCreate = can("inference", "create");
  const dedicated = (endpoints.data?.items ?? []).filter((e) => e.type === "dedicated");
  const [ver, setVer] = useState("");
  const [ep, setEp] = useState("");
  const [quant, setQuant] = useState("fp8");
  const [gpu, setGpu] = useState("H200");
  const [tol, setTol] = useState(0.01);
  const [canary, setCanary] = useState(10);
  const chosenVer = ver || versions.data?.items[0]?.id || "";
  const chosenEp = ep || dedicated[0]?.id || "";

  const start = () => act.run(() => api(`/v1/inference/onboarding${q}`, send("POST", { model_version_id: chosenVer, endpoint_id: chosenEp,
    quantisation: quant, gpu_type: gpu, quality_tolerance: tol, canary_percent: canary })));

  return (
    <>
      <PageHeader title="Model onboarding" subtitle="A version goes through each step in order; the first failure stops the pipeline. Quantise, benchmark and evaluate are mock tools here." />
      <ErrorBox error={runs.error || endpoints.error || versions.error || act.error} />
      {canCreate && <Card className="mb-6">
        <h2 className="mb-3 text-base font-semibold">Start a run</h2>
        <div className="grid gap-4 sm:grid-cols-3 lg:grid-cols-6">
          <Field label="Model version" htmlFor="over"><select id="over" className={inputCls} value={chosenVer} onChange={(e) => setVer(e.target.value)}>
            {(versions.data?.items ?? []).map((v) => <option key={v.id} value={v.id}>{v.model_name} v{v.version}</option>)}</select></Field>
          <Field label="Endpoint for the canary" htmlFor="oep"><select id="oep" className={inputCls} value={chosenEp} onChange={(e) => setEp(e.target.value)}>
            {dedicated.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select></Field>
          <Field label="Quantisation" htmlFor="oq"><select id="oq" className={inputCls} value={quant} onChange={(e) => setQuant(e.target.value)}>
            {["none", "fp8", "int8", "int4"].map((x) => <option key={x}>{x}</option>)}</select></Field>
          <Field label="Benchmark GPU" htmlFor="og"><select id="og" className={inputCls} value={gpu} onChange={(e) => setGpu(e.target.value)}>
            {["H200", "H100", "B200"].map((x) => <option key={x}>{x}</option>)}</select></Field>
          <Field label="Quality tolerance" htmlFor="ot" hint="Largest score drop allowed."><input id="ot" type="number" step="0.005" min={0} max={0.5} className={inputCls} value={tol} onChange={(e) => setTol(Number(e.target.value))} /></Field>
          <Field label="Canary %" htmlFor="oc"><input id="oc" type="number" min={1} max={50} className={inputCls} value={canary} onChange={(e) => setCanary(Number(e.target.value))} /></Field>
        </div>
        <div className="mt-3"><Button onClick={start} disabled={act.busy || !chosenVer || !chosenEp}>Run pipeline</Button></div>
      </Card>}
      <Section title="Runs">
        {runs.loading ? <Loading /> : !(runs.data?.items.length) ? <p className="rounded-md border border-dashed border-line bg-white px-4 py-8 text-center text-sm text-muted">No onboarding runs yet.</p>
          : runs.data.items.map((r) => <Card key={r.id} className="mb-3">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-sm">
              <span><Badge value={r.status} /> · {r.quantisation} · tolerance {r.quality_tolerance} · canary {r.canary_percent}%</span>
              <span className="text-muted">{when(r.created_at)} by {r.created_by}</span>
            </div>
            <ol className="grid gap-2 sm:grid-cols-3 lg:grid-cols-6">
              {STEPS.map((name, i) => { const s = r.steps.find((x) => x.step === name);
                const err = s?.error as { code: string; message: string } | undefined;
                // The step's own numbers (scores, throughput, scheme); ids and URIs are left out.
                const extra = Object.entries((s?.detail ?? {}) as Record<string, unknown>)
                  .filter(([k, v]) => typeof v !== "object" && !k.endsWith("_id") && !k.endsWith("_uri")).slice(0, 4);
                return <li key={name} className="rounded-md border border-line p-2">
                  <p className="text-xs text-muted">{i + 1}. {name.replaceAll("_", " ")}</p>
                  <Badge value={s?.status ?? "not_run"} />
                  {err && <p className="mt-1 text-[11px] text-red-800">{err.message}</p>}
                  <ul className="mt-1 text-[11px] text-muted">{extra.map(([k, v]) => <li key={k} className="truncate" title={`${k}: ${v}`}>{k.replaceAll("_", " ")}: {String(v)}</li>)}</ul>
                </li>; })}
            </ol>
          </Card>)}
      </Section>
    </>
  );
}
