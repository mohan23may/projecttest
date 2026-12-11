"use client";
// Inference optimiser (docs/INFERENCE-OPTIMISER.md): a workload preset, the objectives and load, then a recommendation
// (engine, model, precision, engine flags with their basis, sizing, cost from the billing adapter, gateway lane,
// alternatives, quantisation recipe and quality gate, a TensorRT-LLM export), apply it as a deployment, and measure it.
// Recommend stores nothing; apply creates the deployment through the deploy path. Lives under Build, Model registry.
import { useState } from "react";
import { api, qs } from "@/lib/api";
import { compact, money, num } from "@/lib/format";
import { send } from "@/lib/platform";
import { ApplyOut, arxivUrl, Basis, BASIS_LABEL, Cost, RecommendOut, Workload, Workloads } from "@/lib/optimiser";
import { useAction } from "@/lib/useAction";
import { useLoad } from "@/lib/useLoad";
import { useProject } from "@/lib/project";
import { Badge, Button, ChoiceCard, CodeBlock, Disclosure, ErrorBox, Field, inputCls, Kpi, LinkButton, Loading, Note, PageHeader,
  Panel, StepDot, StepState, Table, Tag, TextLink } from "@/components/ui";

const GPUS = ["", "H100", "H200", "B200"];
const STEPS = [
  { key: "workload", title: "Workload" },
  { key: "objectives", title: "Objectives and load" },
  { key: "recommend", title: "Recommendation" },
  { key: "quantise", title: "Quantise and gate" },
  { key: "apply", title: "Apply" },
  { key: "measure", title: "Measure" },
];
type Overrides = { ttft: number | ""; itl: number | ""; rpm: number | ""; prompt: number | ""; output: number | ""; model: string; gpu: string; context: number | "" };
const NONE: Overrides = { ttft: "", itl: "", rpm: "", prompt: "", output: "", model: "", gpu: "", context: "" };

export default function Optimiser() {
  const { project, can } = useProject();
  const presets = useLoad(() => api<Workloads>("/v1/optimiser/workloads"), []);
  const canRun = can("inference", "create");   // project_admin and developer; the API refuses viewer and inference_user
  const [workload, setWorkload] = useState("chat");
  const [o, setO] = useState<Overrides>(NONE);
  const [rec, setRec] = useState<RecommendOut | null>(null);
  const [applied, setApplied] = useState<ApplyOut | null>(null);
  const [name, setName] = useState("");
  const [tier, setTier] = useState<"dedicated" | "shared">("dedicated");
  const act = useAction();
  const preset = presets.data?.items.find((w) => w.workload === workload);
  const base = `/p/${project.id}`;

  const body = () => {
    const slo = { ...(o.ttft !== "" ? { ttft_p95_ms: o.ttft } : {}), ...(o.itl !== "" ? { itl_p95_ms: o.itl } : {}) };
    return { workload, ...(Object.keys(slo).length ? { slo } : {}), ...(o.rpm !== "" ? { rpm: o.rpm } : {}),
      ...(o.prompt !== "" ? { prompt_tokens: o.prompt } : {}), ...(o.output !== "" ? { output_tokens: o.output } : {}),
      ...(o.model ? { model: o.model.trim() } : {}), ...(o.gpu ? { gpu: o.gpu } : {}), ...(o.context !== "" ? { context: o.context } : {}) };
  };
  const recommend = () => act.run(async () => {
    setApplied(null);
    setRec(await api<RecommendOut>(`/v1/optimiser/recommend${qs({ project_id: project.id })}`, send("POST", body())));
  });
  const apply = () => act.run(async () => {
    setApplied(await api<ApplyOut>(`/v1/optimiser/apply${qs({ project_id: project.id })}`, send("POST", { ...body(), name: name.trim(), tier })));
  });
  const choose = (w: string) => { setWorkload(w); setO(NONE); setRec(null); setApplied(null); };

  const state = (k: string): StepState => {
    const done: Record<string, boolean> = { workload: true, objectives: !!rec, recommend: !!rec, quantise: !!rec, apply: !!applied, measure: false };
    if (done[k]) return "done";
    if (!canRun && ["recommend", "quantise", "apply"].includes(k)) return "blocked";
    const first = STEPS.find((s) => !done[s.key]);
    return first?.key === k ? "current" : "todo";
  };

  return (
    <div data-testid="optimiser">
      <PageHeader title="Inference optimiser" subtitle="Pick a workload, set its objectives and load, and get an engine configuration, sizing and price you can deploy. Every value shows where it comes from." />
      <ol data-testid="opt-steps" className="mb-5 flex flex-wrap gap-x-5 gap-y-2" aria-label="Optimiser steps">
        {STEPS.map((s, i) => <li key={s.key} className="flex items-center gap-2 text-sm"><StepDot state={state(s.key)} n={i + 1} />
          <span className={state(s.key) === "todo" ? "text-muted" : "text-ink"}>{s.title}</span></li>)}
      </ol>
      <ErrorBox error={presets.error || act.error} />
      {!canRun && <Note>Recommending and applying need the developer or project admin role on inference. You can read the workload presets.</Note>}

      <div className="space-y-5">
        <Panel title="1 · Workload" description="Seven presets; each value says whether it is an engine default, read in the engine's source, from a paper or benchmark, or a platform choice to be replaced by measurement.">
          {presets.loading ? <Loading rows={2} /> : <div data-testid="opt-workloads" role="radiogroup" aria-label="Workload" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {(presets.data?.items ?? []).map((w) => <div key={w.workload} data-testid={`opt-workload-${w.workload}`}>
              <ChoiceCard title={w.title} description={w.description} selected={workload === w.workload} onSelect={() => choose(w.workload)}
                bullets={[["Load", `${num(w.load.requests_per_minute)}/min · ${compact(w.load.prompt_tokens)} in · ${compact(w.load.output_tokens)} out`],
                  ["Objective", w.slo.ttft_p95_ms ? `TTFT ${w.slo.ttft_p95_ms} ms · ITL ${w.slo.itl_p95_ms} ms` : "Throughput"],
                  ["Model", w.default_model.value]]} /></div>)}
          </div>}
          {preset && <PresetBasis p={preset} />}
        </Panel>

        <Panel title="2 · Objectives and load" description="Leave a field empty to keep the preset's value. Objectives are p95.">
          <div data-testid="opt-overrides" className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <NumberField id="opt-ttft" label="TTFT p95 (ms)" value={o.ttft} placeholder={preset?.slo.ttft_p95_ms} onChange={(v) => setO({ ...o, ttft: v })} />
            <NumberField id="opt-itl" label="Time per output token p95 (ms)" value={o.itl} placeholder={preset?.slo.itl_p95_ms} onChange={(v) => setO({ ...o, itl: v })} />
            <NumberField id="opt-rpm" label="Requests per minute" value={o.rpm} placeholder={preset?.load.requests_per_minute} onChange={(v) => setO({ ...o, rpm: v })} />
            <NumberField id="opt-prompt" label="Prompt tokens" value={o.prompt} placeholder={preset?.load.prompt_tokens} onChange={(v) => setO({ ...o, prompt: v })} />
            <NumberField id="opt-output" label="Output tokens" value={o.output} placeholder={preset?.load.output_tokens} onChange={(v) => setO({ ...o, output: v })} />
            <NumberField id="opt-context" label="Context length" value={o.context} placeholder="Model maximum or 32768" onChange={(v) => setO({ ...o, context: v })} />
            <Field label="Model" htmlFor="opt-model" hint="Library name or Hugging Face id"><input id="opt-model" data-testid="opt-model" className={`${inputCls} font-mono text-xs`}
              value={o.model} placeholder={preset?.default_model.value} onChange={(e) => setO({ ...o, model: e.target.value })} /></Field>
            <Field label="GPU" htmlFor="opt-gpu"><select id="opt-gpu" data-testid="opt-gpu" className={inputCls} value={o.gpu} onChange={(e) => setO({ ...o, gpu: e.target.value })}>
              {GPUS.map((g) => <option key={g} value={g}>{g || "Cheapest that fits"}</option>)}</select></Field>
          </div>
          {canRun && <div className="mt-4"><span data-testid="opt-recommend"><Button onClick={recommend} disabled={act.busy || !preset} icon="sparkles">Recommend</Button></span></div>}
        </Panel>

        {rec && <Recommendation r={rec} />}
        {rec && <QuantiseAndGate r={rec} />}

        {rec && <Panel title="5 · Apply" description="Creates the deployment with these settings through the deploy path; the recommendation is recomputed on the server, never taken from the page.">
          {!canRun ? <p className="text-sm text-muted">Only developers and project admins can apply a recommendation.</p> : applied ? (
            <div data-testid="opt-applied" className="flex flex-wrap items-center gap-3 text-sm">
              <Badge value={applied.deployment.status} /> <span><code>{applied.deployment.name}</code> created on the {applied.deployment.tier} tier.</span>
              <span data-testid="opt-apply-link"><LinkButton href={`${base}/deployments/${applied.deployment.id}`} icon="deploy">Open the deployment</LinkButton></span>
            </div>
          ) : (
            <form data-testid="opt-apply-form" className="grid items-end gap-4 sm:grid-cols-[1fr_1fr_auto]" onSubmit={(e) => { e.preventDefault(); apply(); }}>
              <Field label="Deployment name" htmlFor="opt-name" hint="Lower case, digits and dashes."><input id="opt-name" data-testid="opt-apply-name" className={inputCls}
                value={name} onChange={(e) => setName(e.target.value)} placeholder={`${rec.workload.replace("_", "-")}-optimised`} pattern="[a-z0-9][a-z0-9\-]*" /></Field>
              <Field label="Tier" htmlFor="opt-tier"><select id="opt-tier" data-testid="opt-apply-tier" className={inputCls} value={tier} onChange={(e) => setTier(e.target.value as "dedicated" | "shared")}>
                <option value="dedicated">Dedicated</option><option value="shared">Shared (llm-d)</option></select></Field>
              <span data-testid="opt-apply"><Button type="submit" disabled={act.busy || name.trim().length < 2}>Apply</Button></span>
            </form>
          )}
          {rec.recommended.model.source !== "library" && <p className="mt-3 text-xs text-muted">{rec.recommended.model.id} is not in the model library, so apply will refuse it.</p>}
        </Panel>}

        {rec && <Panel title="6 · Measure" description="Check the recommendation against the deployment's own numbers, then tune.">
          <div data-testid="opt-measure" className="space-y-2 text-sm text-body">
            <p>Compare TTFT, time per output token, cache hit rate and, with speculative decoding, the acceptance rate against the objectives above
              (TTFT {rec.slo.ttft_p95_ms ?? "–"} ms, ITL {rec.slo.itl_p95_ms ?? "–"} ms). Run GuideLLM on the hardware before you rely on the throughput and replica estimates.</p>
            {applied ? <span data-testid="opt-measure-link"><TextLink href={`${base}/deployments/${applied.deployment.id}`}>Open {applied.deployment.name} metrics</TextLink></span>
              : <p className="text-muted">Apply the recommendation, or <TextLink href={`${base}/deployments?tab=list`}>open an existing deployment</TextLink>.</p>}
          </div>
        </Panel>}
      </div>
    </div>
  );
}

function NumberField({ id, label, value, placeholder, onChange }: { id: string; label: string; value: number | ""; placeholder?: number | string | null;
  onChange: (v: number | "") => void }) {
  return <Field label={label} htmlFor={id}><input id={id} data-testid={id} type="number" min={0} className={inputCls} value={value}
    placeholder={placeholder === null || placeholder === undefined ? "–" : String(placeholder)}
    onChange={(e) => onChange(e.target.value === "" ? "" : Number(e.target.value))} /></Field>;
}

function BasisCell({ b }: { b: Basis }) {
  const url = arxivUrl(b.ref);
  return (
    <span className="block min-w-0">
      <Tag>{BASIS_LABEL[b.kind] ?? b.kind}</Tag>
      <span className="mt-1 block break-words font-mono text-2xs text-muted">{url ? <a href={url} target="_blank" rel="noreferrer" className="text-accent hover:underline">arXiv {b.ref}</a> : b.ref}</span>
      {b.note && <span className="mt-1 block text-xs leading-5 text-body">{b.note}</span>}
    </span>
  );
}

function PresetBasis({ p }: { p: Workload }) {
  return (
    <Disclosure testId="opt-preset-basis" summary={`Where the ${p.title.toLowerCase()} values come from`}>
      <dl className="grid gap-3 text-sm sm:grid-cols-2">
        <div><dt className="text-xs text-muted">Objective</dt><dd><BasisCell b={p.slo.basis} /></dd></div>
        <div><dt className="text-xs text-muted">Engine</dt><dd><BasisCell b={p.engine.basis} /></dd></div>
        <div><dt className="text-xs text-muted">Precision rule: {p.precision_rule.rule}</dt><dd><BasisCell b={p.precision_rule.basis} /></dd></div>
        <div><dt className="text-xs text-muted">Speculative decoding: {p.speculative.method ?? "off"}</dt><dd><BasisCell b={p.speculative.basis} /></dd></div>
      </dl>
    </Disclosure>
  );
}

const costLine = (c: Cost) => c.cost_per_mtok !== null && c.currency ? `${money(Number(c.cost_per_mtok), c.currency)} per 1M output tokens`
  : c.monthly !== null && c.currency ? `${money(Number(c.monthly), c.currency)} a month` : c.reason ?? "No price";

function Recommendation({ r }: { r: RecommendOut }) {
  const x = r.recommended;
  const s = x.sizing;
  const lane = x.gateway;
  return (
    <Panel title="3 · Recommendation" description="Computed from the pinned engine facts; nothing is stored.">
      <div data-testid="opt-recommendation" className="space-y-5">
        <div data-testid="opt-engine" className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-line bg-line md:grid-cols-4">
          {[["Engine", `${x.engine.engine} ${x.engine.version}`], ["Model", x.model.id], ["GPU", `${s.gpu_count} × ${x.gpu.value} · TP ${s.tp}`],
            ["Precision", x.precision.value.toUpperCase()]].map(([k, v]) => <div key={k} className="min-w-0 bg-white px-4 py-3"><p className="text-xs text-muted">{k}</p>
              <p className="mt-1 truncate font-semibold text-ink" title={v}>{v}</p></div>)}
        </div>
        <div className="grid gap-3 text-xs md:grid-cols-3">
          <div><p className="mb-1 font-medium text-ink">Model</p><BasisCell b={x.model.basis} /></div>
          <div><p className="mb-1 font-medium text-ink">GPU</p><BasisCell b={x.gpu.basis} /></div>
          <div><p className="mb-1 font-medium text-ink">Precision</p><BasisCell b={x.precision.basis} /></div>
        </div>

        <section data-testid="opt-flags"><h3 className="mb-2 text-sm font-semibold">Engine flags</h3>
          <Table rows={x.flags} caption="Engine flags" maxColumns={4} columns={[
            { label: "Flag", render: (f) => <code className="text-xs">{f.flag}</code> },
            { label: "Value", render: (f) => <span className="tabular">{f.value === null ? "engine picks" : String(f.value)}</span> },
            { label: "Rendered", render: (f) => f.rendered ? <Badge value="passed" tone="ok" label="Passed" /> : <Badge value="default" tone="neutral" label="Engine default" /> },
            { label: "Basis and citation", render: (f) => <BasisCell b={f.basis} /> },
          ]} />
          <p className="mt-2 text-xs text-muted">Speculative decoding: {x.speculative.method ? `${x.speculative.method}, ${x.speculative.num_speculative_tokens} tokens per step` : "off"}. {x.speculative.basis.note}</p>
        </section>

        <section data-testid="opt-sizing"><h3 className="mb-2 text-sm font-semibold">Sizing</h3>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Kpi label="Replicas" value={num(s.replicas)} note={`${s.replicas_by_throughput} for throughput · ${s.replicas_by_concurrency} for concurrency`} />
            <Kpi label="KV cache budget" value={`${num(s.kv_budget_gb, 1)} GB`} note={`per replica at ${s.gpu_memory_utilization} of HBM`} />
            <Kpi label="Sequences at once" value={s.max_concurrent === null ? "–" : num(s.max_concurrent)} note={`of ${num(s.avg_context)} tokens · ${s.expected_concurrency} expected`} />
            <Kpi label="Throughput" value={s.throughput_tokens_per_second === null ? "–" : `${compact(s.throughput_tokens_per_second)} tok/s`} note="estimate until a GuideLLM run" />
          </div>
          <div className="mt-2 text-xs"><BasisCell b={s.basis} /></div>
        </section>

        <section data-testid="opt-cost"><h3 className="mb-2 text-sm font-semibold">Cost</h3>
          <p className="text-sm text-ink">{costLine(x.cost)}{x.cost.monthly !== null && x.cost.currency && x.cost.cost_per_mtok !== null && <span className="text-muted"> · {money(Number(x.cost.monthly), x.cost.currency)} a month for {s.gpu_count} GPUs</span>}</p>
          <p className="mt-1 text-xs text-muted">{x.cost.gpu_hour_rate !== null && x.cost.currency ? `${money(Number(x.cost.gpu_hour_rate), x.cost.currency)} per GPU-hour from the billing platform. ` : ""}
            {x.cost.reason && x.cost.cost_per_mtok !== null ? "" : x.cost.basis ?? ""}</p>
        </section>

        <section data-testid="opt-lane"><h3 className="mb-2 text-sm font-semibold">Gateway lane and scorers</h3>
          <p className="text-sm text-ink"><Badge value={lane.tier} label={lane.tier} /> InferenceObjective priority {lane.objective_priority} · {lane.sheddable ? "shed first under saturation" : "never shed"}</p>
          {lane.note && <p className="mt-1 text-xs text-muted">{lane.note}</p>}
          {lane.scorers ? <ul className="mt-2 grid gap-2 sm:grid-cols-2">{lane.scorers.map((sc) => <li key={sc.plugin} className="rounded-md border border-line p-2 text-xs">
            <p className="font-mono text-ink">{sc.plugin} · weight {sc.weight}</p><BasisCell b={sc.basis} /></li>)}</ul>
            : <p className="mt-1 text-xs text-muted">No llm-d scorers: served by a dedicated endpoint.</p>}
          <div className="mt-2 text-xs"><BasisCell b={lane.basis} /></div>
        </section>

        <section data-testid="opt-alternatives"><h3 className="mb-2 text-sm font-semibold">Alternatives</h3>
          <div className="grid gap-3 md:grid-cols-2">
            {(["latency_optimised", "cost_optimised"] as const).map((k) => { const a = r.alternatives[k]; return (
              <div key={k} data-testid={`opt-alt-${k}`} className="rounded-lg border border-line p-3 text-sm">
                <p className="font-medium text-ink">{k === "latency_optimised" ? "Lower latency" : "Lower cost"}</p>
                {a ? <><p className="mt-1 text-xs text-ink">{a.gpu_count} × {a.gpu} · TP {a.tp} · {a.precision.toUpperCase()} · {costLine(a.cost)}</p>
                  <p className="mt-1 text-xs text-muted">{a.why}</p></> : <p className="mt-1 text-xs text-muted">None for this workload.</p>}
              </div>); })}
          </div>
        </section>

        <section data-testid="opt-candidates"><h3 className="mb-2 text-sm font-semibold">Model candidates</h3>
          <Table rows={r.candidates} caption="Model candidates" pageSize={8} columns={[
            { label: "Model", render: (c) => <span><code className="text-xs">{c.id}</code>{!c.deployable_by_apply && <span className="ml-1 text-2xs text-muted">({c.source})</span>}</span> },
            { label: "Attention", render: (c) => c.attention ?? "–" },
            { label: "KV bytes / token", render: (c) => c.kv_bytes_per_token === null ? "–" : num(c.kv_bytes_per_token), align: "right" },
            { label: "Fits", render: (c) => <Badge value={c.fits ? "ok" : "no"} tone={c.fits ? "ok" : "neutral"} label={c.fits ? "Fits" : "No"} /> },
            { label: "Why", render: (c) => <span className="text-xs">{c.reason}</span> },
          ]} />
        </section>

        {r.warnings.length > 0 && <Disclosure testId="opt-warnings" summary={`Notes (${r.warnings.length})`}>
          <ul className="list-disc space-y-1 pl-5 text-sm text-body">{r.warnings.map((w) => <li key={w}>{w}</li>)}</ul></Disclosure>}
        <p className="text-2xs text-muted">Verified against {r.verified_against.map((v) => `${v.repo} ${v.tag}`).join(", ")}.</p>
      </div>
    </Panel>
  );
}

function QuantiseAndGate({ r }: { r: RecommendOut }) {
  const q = r.recommended.quantization;
  const t = r.recommended.trtllm_export;
  const evalScript = q.eval_plan ? q.eval_plan.tasks.map((x) => x.command).join("\n") : "";
  return (
    <Panel title="4 · Quantise and gate" description="The llm-compressor recipe for the recommended precision and the lm-eval gate it must pass before it serves traffic.">
      <div className="space-y-4">
        <div data-testid="opt-recipe">
          <h3 className="mb-2 text-sm font-semibold">Quantisation recipe</h3>
          {q.recipe?.recipe ? <><p className="mb-2 text-xs text-muted">{q.recipe.label} · {q.recipe.tool}{q.onboarding ? ` · ${q.onboarding}` : ""}</p>
            <CodeBlock code={q.recipe.recipe} />
            {q.recipe.notes && <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-muted">{q.recipe.notes.map((n) => <li key={n}>{n}</li>)}</ul>}</>
            : <p className="text-sm text-muted">No quantisation: served at {q.precision.toUpperCase()} as shipped.</p>}
          {q.serving_note && <p className="mt-2 text-xs text-muted">{q.serving_note}</p>}
        </div>
        <div data-testid="opt-eval-plan">
          <h3 className="mb-2 text-sm font-semibold">Quality gate</h3>
          {q.eval_plan ? <><p className="mb-2 text-xs text-muted">{q.eval_plan.tool} · {q.eval_plan.tasks.length} tasks · baseline first, then the candidate. {q.eval_plan.run}</p>
            <CodeBlock code={evalScript} /></> : <p className="text-sm text-muted">No gate needed: nothing is quantised.</p>}
        </div>
        {t && <div data-testid="opt-trtllm">
          <h3 className="mb-2 flex items-center gap-2 text-sm font-semibold">TensorRT-LLM {t.engine.version} <Tag>Export only</Tag></h3>
          <p className="mb-2 text-xs text-muted">{t.status}. The same settings for trtllm-serve, to compare engines on your own hardware.</p>
          <CodeBlock code={`# extra_llm_api_options.yaml\n${t.yaml}\n# then\n${t.command}`} />
        </div>}
      </div>
    </Panel>
  );
}
