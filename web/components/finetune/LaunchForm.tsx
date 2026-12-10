"use client";
// New fine-tune (docs/FINE-TUNING.md): objective, method and base; dataset with a validation set or split; preset plus
// advanced hyperparameters; reward graders for RFT; a teacher for distillation; an optional judge; then the estimate
// (priced by the API from the billing rate card) and launch.
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { api, Dataset, Model, Page, qs } from "@/lib/api";
import { money, num } from "@/lib/format";
import { send } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { FORMAT_KIND, Grader, Hyperparameters, KIND_LABEL, Methods, OBJECTIVE_DATA, OBJECTIVE_SHORT, Plan, strategyLabel } from "@/lib/finetune";
import type { IconName } from "@/components/icons";
import { Button, Card, ChoiceCard, Empty, ErrorBox, Field, InfoTip, inputCls, Loading, Note, Section, Segmented, Suggested, Table, Toggle } from "@/components/ui";
import { DraftBanner } from "@/components/Assistant";
import { useDraft } from "@/lib/assistant";

const ICON: Record<string, IconName> = { sft: "tune", dpo: "check", rft: "trend", distillation: "sparkles", pretrain: "data", vision_sft: "playground" };
const GRADER_LABEL: Record<string, string> = { exact_match: "Exact match", regex: "Regular expression", json_schema: "JSON schema", numeric: "Numeric",
  llm_judge: "LLM judge", container: "Container" };
type Validation = "none" | "split" | "dataset";
// A base name without "-instruct", with non-breaking hyphens so a list wraps between names only.
const shortBase = (n: string) => n.replace(/-instruct(-v[0-9.]+)?$/, (_, v) => v ?? "").replace(/-/g, "\u2011");

export function datasetKind(d: Dataset) { return d.kind ?? FORMAT_KIND[d.format] ?? "chat"; }

export default function LaunchForm() {
  const { project, can } = useProject();
  const router = useRouter();
  const q = qs({ project_id: project.id });
  const methods = useLoad(() => api<Methods>(`/v1/workloads/fine-tuning/methods${q}`), [q]);
  const bases = useLoad(() => api<Page<Model>>(`/v1/models${qs({ project_id: project.id, source: "catalogue", limit: 100 })}`), [project.id]);
  const datasets = useLoad(() => api<Page<Dataset>>(`/v1/datasets${qs({ project_id: project.id, limit: 100 })}`), [project.id]);
  const act = useAction();

  const [objective, setObjective] = useState("sft");
  const [method, setMethod] = useState("lora");
  const [base, setBase] = useState("");
  const [ds, setDs] = useState("");
  const [validation, setValidation] = useState<Validation>("split");
  const [split, setSplit] = useState("0.1");
  const [valDs, setValDs] = useState("");
  const [preset, setPreset] = useState<"recommended" | "quick">("recommended");
  const [advanced, setAdvanced] = useState(false);
  const [overrides, setOverrides] = useState<Record<string, string>>({});
  const [graders, setGraders] = useState<Grader[]>([{ type: "exact_match", weight: 1 }]);
  const [teacher, setTeacher] = useState("");
  const [judgeOn, setJudgeOn] = useState(true);
  const [judge, setJudge] = useState("");
  const [minWin, setMinWin] = useState("");
  const [gpu, setGpu] = useState("H200");
  const [suite, setSuite] = useState("general");
  const [out, setOut] = useState("support-ft");
  // The assistant's draft (docs/ASSISTANT.md): fills the choices; Launch fine-tune commits.
  const d = useDraft("finetune", (f) => {
    if (typeof f.objective === "string") setObjective(f.objective);
    if (typeof f.method === "string") setMethod(f.method);
    if (typeof f.base === "string") setBase(f.base);
    if (typeof f.dataset_id === "string" && f.dataset_id) setDs(f.dataset_id);
    if (typeof f.gpu_type === "string") setGpu(f.gpu_type);
    if (typeof f.output_model_name === "string") setOut(f.output_model_name);
  });

  const m = methods.data;
  const obj = m?.objectives.find((o) => o.key === objective);
  const versionOf = useMemo(() => Object.fromEntries((bases.data?.items ?? []).filter((x) => x.latest_version).map((x) => [x.name, x.latest_version!.id])), [bases.data]);
  const baseChoices = (obj?.base_models ?? []).filter((b) => versionOf[b]);
  const baseName = baseChoices.includes(base) ? base : baseChoices[0] ?? "";
  const baseSpec = m?.base_models.find((b) => b.name === baseName);
  const support = baseSpec?.support[objective] ?? {};
  const methodOk = support[method]?.supported ? method : (Object.keys(support).find((k) => support[k].supported) ?? method);
  const kind = obj?.dataset_format ?? "chat";
  const ready = (datasets.data?.items ?? []).filter((d) => d.status === "ready" && datasetKind(d) === kind);
  const dsId = ready.some((d) => d.id === ds) ? ds : ready[0]?.id ?? "";
  const valChoices = ready.filter((d) => d.id !== dsId);
  const valId = valChoices.some((d) => d.id === valDs) ? valDs : valChoices[0]?.id ?? "";
  const teacherModel = teacher || m?.teacher_models.find((t) => t.includes("70b")) || m?.teacher_models[0] || "";
  const judgeModel = judge || m?.default_judge || "";

  const hp = useLoad(() => baseName && versionOf[baseName]
    ? api<Hyperparameters>(`/v1/workloads/fine-tuning/hyperparameters${qs({ project_id: project.id, base_model_version_id: versionOf[baseName], objective, method: methodOk })}`)
    : Promise.resolve(null), [project.id, baseName, objective, methodOk, versionOf[baseName]]);
  const fields = hp.data?.fields ?? [];
  const presetValues = hp.data?.presets[preset] ?? {};

  const hyperparams = useMemo(() => {
    const o: Record<string, unknown> = {};
    for (const f of fields) {
      const raw = overrides[f.key]?.trim();
      if (!raw) continue;
      o[f.key] = f.type === "int" || f.type === "float" ? Number(raw) : f.type === "modules" ? raw.split(",").map((s) => s.trim()).filter(Boolean) : raw;
    }
    return o;
  }, [fields, overrides]);

  const body = useMemo(() => !baseName || !dsId ? null : ({
    base_model_version_id: versionOf[baseName], dataset_id: dsId, output_model_name: out, objective, method: methodOk, preset, hyperparams, gpu_type: gpu,
    validation_dataset_id: validation === "dataset" ? valId || null : null, validation_split: validation === "split" ? Number(split) || 0 : 0,
    reward: objective === "rft" ? { graders } : null, teacher_model: objective === "distillation" ? teacherModel : null,
    judge_model: judgeOn ? judgeModel : null, min_win_rate: judgeOn && minWin ? Number(minWin) : null, eval_suite: suite,
  }), [baseName, dsId, versionOf, out, objective, methodOk, preset, hyperparams, gpu, validation, valId, split, graders, teacherModel, judgeOn, judgeModel, minWin, suite]);

  // The estimate follows the form, a moment after the last change.
  const [plan, setPlan] = useState<Plan | null>(null);
  const [planError, setPlanError] = useState<unknown>(null);
  const key = JSON.stringify(body);
  useEffect(() => {
    if (!body) { setPlan(null); return; }
    let live = true;
    const t = setTimeout(() => {
      const { output_model_name: _, ...est } = body;
      api<Plan>(`/v1/workloads/fine-tunes/estimate${q}`, send("POST", est))
        .then((p) => { if (live) { setPlan(p); setPlanError(null); } })
        .catch((e) => { if (live) { setPlan(null); setPlanError(e); } });
    }, 350);
    return () => { live = false; clearTimeout(t); };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, q]);

  const launch = () => act.run(async () => {
    const ft = await api<{ id: string }>(`/v1/workloads/fine-tunes${q}`, send("POST", body));
    router.push(`/p/${project.id}/fine-tune/${ft.id}`);
  });

  if (methods.loading && !m) return <Loading />;
  if (!m) return <ErrorBox error={methods.error} />;
  const canCreate = can("models", "create");

  return (
    <div className="space-y-8">
      <ErrorBox error={bases.error || datasets.error} />
      <DraftBanner draft={d.draft} committed={d.committed} onDismiss={d.dismiss} commit="Launch fine-tune" />
      <Section title="1. What should the model learn?" description="Each objective has its own data format and the base models it is supported on.">
        <div role="radiogroup" aria-label="Objective" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {m.objectives.map((o) => <ChoiceCard key={o.key} title={o.name} icon={ICON[o.key]} selected={objective === o.key} onSelect={() => setObjective(o.key)}
            description={o.for} bullets={[["Data", OBJECTIVE_DATA[o.key] ?? KIND_LABEL[o.dataset_format]], ["Bases", o.base_models.map(shortBase).join(", ")]]} />)}
        </div>
      </Section>

      <Section title="2. Base model and method">
        <Card>
          <div className="grid gap-4 lg:grid-cols-[minmax(0,18rem)_1fr]">
            <Field label="Base model" htmlFor="ft-base" suggested={d.has("base")} hint={baseSpec ? `${baseSpec.params_b} B parameters · ${baseSpec.architecture} · up to ${num(baseSpec.max_seq)} tokens` : "No supported base is in the catalogue."}>
              <select id="ft-base" className={inputCls} value={baseName} onChange={(e) => setBase(e.target.value)}>
                {baseChoices.map((b) => <option key={b}>{b}</option>)}</select>
            </Field>
            <div role="radiogroup" aria-label="Method" className="grid gap-3 sm:grid-cols-3">
              {d.has("method") && <span className="sm:col-span-3"><Suggested text={`Suggested by assistant: ${String(d.draft?.d.method).toUpperCase()}`} /></span>}
              {m.methods.map((x) => {
                const s = support[x.key];
                return <ChoiceCard key={x.key} title={x.name} selected={methodOk === x.key} onSelect={() => setMethod(x.key)} disabled={!s?.supported}
                  description={s?.supported ? x.for : s?.reason ?? "Not supported"} badge={x.result_kind === "lora" ? "Adapter" : "Full weights"} />;
              })}
            </div>
          </div>
        </Card>
      </Section>

      <Section title="3. Data" description={`${OBJECTIVE_SHORT[objective]} trains on ${KIND_LABEL[kind]}. Contents stay in project storage; only counts and reasons are stored.`}>
        <Card>
          {!ready.length ? <Empty>No ready dataset of {KIND_LABEL[kind]}. Create one with format <code>{kind === "chat" ? "jsonl" : kind}</code> on the Data page.</Empty> :
          <div className="grid gap-4 md:grid-cols-3">
            <Field label="Training dataset" htmlFor="ft-ds" suggested={d.has("dataset_id") && d.draft?.d.dataset_id === dsId} hint={`${num(ready.find((d) => d.id === dsId)?.rows ?? 0)} rows`}>
              <select id="ft-ds" className={inputCls} value={dsId} onChange={(e) => setDs(e.target.value)}>{ready.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select>
            </Field>
            <div className="min-w-0">
              <p className="text-sm font-medium text-ink">Validation</p>
              <div className="mt-2"><Segmented label="Validation" value={validation} onChange={setValidation}
                options={[{ key: "split", label: "Split" }, { key: "dataset", label: "Dataset" }, { key: "none", label: "None" }]} /></div>
            </div>
            {validation === "split" && <Field label="Held-out share" htmlFor="ft-split" hint="Up to 0.3 of the rows, kept out of training.">
              <input id="ft-split" className={inputCls} inputMode="decimal" value={split} onChange={(e) => setSplit(e.target.value)} /></Field>}
            {validation === "dataset" && <Field label="Validation dataset" htmlFor="ft-val" hint={!valChoices.length ? "Needs a second dataset of the same kind." : undefined}>
              <select id="ft-val" className={inputCls} value={valId} onChange={(e) => setValDs(e.target.value)}>{valChoices.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field>}
          </div>}
        </Card>
      </Section>

      {objective === "rft" && <Section title="4. Reward" description="Graders score each sampled completion; the reward is their weighted mean. Container graders must be pinned by digest.">
        <Rewards graders={graders} onChange={setGraders} judges={m.judge_models} />
      </Section>}
      {objective === "distillation" && <Section title="4. Teacher" description="The teacher writes the answers to your prompts; its tokens are billed at its serverless price.">
        <Card><Field label="Teacher model" htmlFor="ft-teacher"><select id="ft-teacher" className={`${inputCls} max-w-sm`} value={teacherModel} onChange={(e) => setTeacher(e.target.value)}>
          {m.teacher_models.map((t) => <option key={t}>{t}</option>)}</select></Field></Card>
      </Section>}

      <Section title={`${["rft", "distillation"].includes(objective) ? 5 : 4}. Hyperparameters`} description="Presets are sized for the base model and method; change any value under Advanced.">
        <Card>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <Segmented label="Preset" value={preset} onChange={setPreset} options={[{ key: "recommended", label: "Recommended" }, { key: "quick", label: "Quick test" }]} />
            <Button variant="secondary" onClick={() => setAdvanced(!advanced)}>{advanced ? "Hide advanced" : "Advanced"}</Button>
          </div>
          {hp.data && !hp.data.supported && <p className="mt-3 text-sm text-red-700">{hp.data.reason}</p>}
          <dl className="mt-4 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2 lg:grid-cols-4">
            {fields.filter((f) => !advanced).slice(0, 8).map((f) => <div key={f.key} className="flex justify-between gap-2 border-b border-line py-1">
              <dt className="text-muted">{f.label}</dt><dd className="tabular text-ink">{fmt(hyperparams[f.key] ?? presetValues[f.key])}</dd></div>)}
          </dl>
          {advanced && <div className="mt-2 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {fields.map((f) => <Field key={f.key} label={f.label} htmlFor={`hp-${f.key}`}
              hint={f.choices ? f.choices.join(", ") : f.min !== undefined ? `${fmt(f.min)} to ${fmt(f.max)}` : undefined}>
              {f.type === "choice" ? <select id={`hp-${f.key}`} className={inputCls} value={overrides[f.key] ?? String(presetValues[f.key] ?? "")}
                onChange={(e) => setOverrides({ ...overrides, [f.key]: e.target.value })}>{f.choices!.map((c) => <option key={c}>{c}</option>)}</select>
              : <input id={`hp-${f.key}`} className={inputCls} placeholder={fmt(presetValues[f.key])} value={overrides[f.key] ?? ""}
                onChange={(e) => setOverrides({ ...overrides, [f.key]: e.target.value })} />}
            </Field>)}
          </div>}
        </Card>
      </Section>

      <Section title="Evaluation and output">
        <Card>
          <div className="grid gap-4 md:grid-cols-4">
            <Field label="Output model" htmlFor="ft-out" suggested={d.has("output_model_name")}><input id="ft-out" className={inputCls} value={out} onChange={(e) => setOut(e.target.value)} /></Field>
            <Field label="Benchmark gate (lm-eval)" htmlFor="ft-suite" hint="Promotion needs this gate to pass against the base.">
              <select id="ft-suite" className={inputCls} value={suite} onChange={(e) => setSuite(e.target.value)}>
                {["general", "reasoning", "truthfulness"].map((s) => <option key={s}>{s}</option>)}</select></Field>
            <Field label="GPU" htmlFor="ft-gpu" suggested={d.has("gpu_type")} hint="Nodes have 8 GPUs; the count is sized for you.">
              <select id="ft-gpu" className={inputCls} value={gpu} onChange={(e) => setGpu(e.target.value)}>{m.gpu_types.map((g) => <option key={g}>{g}</option>)}</select></Field>
          </div>
          <div className="mt-2 border-t border-line">
            <Toggle id="ft-judge" checked={judgeOn} onChange={setJudgeOn} label="Judge against the base model"
              description="An LLM judge compares the tuned model's answers with the base model's on held-out prompts, both orders, and reports a win rate." />
            {judgeOn && <div className="grid gap-4 pb-2 md:grid-cols-4">
              <Field label="Judge model" htmlFor="ft-jm"><select id="ft-jm" className={inputCls} value={judgeModel} onChange={(e) => setJudge(e.target.value)}>
                {m.judge_models.map((j) => <option key={j}>{j}</option>)}</select></Field>
              <Field label="Minimum win rate" htmlFor="ft-mw" hint="Optional. Set it to make the judge part of the promotion gate.">
                <input id="ft-mw" className={inputCls} inputMode="decimal" placeholder="e.g. 0.55" value={minWin} onChange={(e) => setMinWin(e.target.value)} /></Field>
            </div>}
          </div>
        </Card>
      </Section>

      <Section title="Estimate and launch">
        <EstimateCard plan={plan} error={planError} />
        <ErrorBox error={act.error} />
        <div className="mt-4 flex items-center gap-3">
          <Button size="md" onClick={launch} disabled={!canCreate || act.busy || !body || !plan || out.length < 2}>Launch fine-tune</Button>
          {!canCreate && <span className="text-sm text-muted">Your role cannot start fine-tunes in this project.</span>}
        </div>
      </Section>
    </div>
  );
}

const fmt = (v: unknown) => v === undefined || v === null ? "–" : Array.isArray(v) ? v.join(", ")
  : typeof v === "number" ? (v !== 0 && Math.abs(v) < 0.001 ? v.toExponential(0) : String(v)) : String(v);

export function EstimateCard({ plan, error }: { plan: Plan | null; error: unknown }) {
  if (error) return <ErrorBox error={error} />;
  if (!plan) return <Card><p className="text-sm text-muted">The estimate appears once the form is complete.</p></Card>;
  const e = plan.estimate, s = plan.sizing;
  return (
    <Card>
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)]">
        <div>
          <p className="text-xs font-medium text-muted">Estimated cost</p>
          <p className="mt-1 text-kpi font-semibold tabular text-ink">{money(e.total, e.currency)}</p>
          <p className="mt-1 text-sm text-muted">{money(e.per_million_training_tokens, e.currency)} per million training tokens · {num(e.training_tokens / 1e6, 1)} M tokens · about {num(e.hours, 1)} h</p>
          <dl className="mt-4 space-y-1 text-sm">
            {([["GPUs", `${s.gpu_count} × ${s.gpu_type} on ${s.num_nodes} node${s.num_nodes > 1 ? "s" : ""}`], ["Strategy", `${strategyLabel(s.strategy)} · ${s.precision}`],
              ["Memory", `${num(s.memory_gb.total)} GB needed (${s.gpu_memory_gb} GB per GPU)`], ["Steps", `${num(plan.total_steps)} over ${num(plan.train_rows)} training rows`]] as const)
              .map(([k, v]) => <div key={k} className="grid grid-cols-[6rem_1fr] gap-2"><dt className="text-muted">{k}</dt><dd className="text-ink">{v}</dd></div>)}
          </dl>
        </div>
        <div className="min-w-0">
          <Table rows={e.lines} caption="Cost lines" maxColumns={4} columns={[
            { label: "Item", render: (l) => <><p className="font-medium">{l.sku}</p>{l.contract && <p className="text-xs text-muted">contract price</p>}</> },
            { label: "Quantity", render: (l) => `${num(l.quantity, 2)} ${l.pricing_unit.replace("_", " ")}` },
            { label: "Price", render: (l) => money(l.unit_price, e.currency) },
            { label: "Amount", render: (l) => <span className="tabular">{money(l.amount, e.currency)}</span> },
          ]} />
          <div className="mt-2 flex items-center gap-2 text-xs text-muted"><span>Rate card prices</span>
            <InfoTip label="About estimated cost">Prices come from the billing rate card. You are billed for the GPU-seconds actually used.</InfoTip></div>
        </div>
      </div>
    </Card>
  );
}

function Rewards({ graders, onChange, judges }: { graders: Grader[]; onChange: (g: Grader[]) => void; judges: string[] }) {
  const set = (i: number, patch: Partial<Grader>) => onChange(graders.map((g, j) => (j === i ? { ...g, ...patch } as Grader : g)));
  const [schemaText, setSchemaText] = useState<Record<number, string>>({});
  return (
    <Card>
      <ul className="space-y-4">
        {graders.map((g, i) => <li key={i} className="grid gap-3 border-b border-line pb-4 md:grid-cols-[12rem_6rem_1fr_auto]">
          <Field label={`Grader ${i + 1}`} htmlFor={`gr-t-${i}`}><select id={`gr-t-${i}`} className={inputCls} value={g.type}
            onChange={(e) => set(i, { type: e.target.value, ...(e.target.value === "llm_judge" ? { model: judges[0], rubric: "" } : {}) })}>
            {Object.entries(GRADER_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
          <Field label="Weight" htmlFor={`gr-w-${i}`}><input id={`gr-w-${i}`} className={inputCls} inputMode="decimal" value={String(g.weight)}
            onChange={(e) => set(i, { weight: Number(e.target.value) || 0 })} /></Field>
          <div className="grid min-w-0 gap-3 sm:grid-cols-2">
            {g.type === "exact_match" && <p className="self-end pb-2 text-sm text-muted">1 when the completion equals the reference, after trimming; otherwise 0.</p>}
            {g.type === "regex" && <Field label="Pattern" htmlFor={`gr-p-${i}`}><input id={`gr-p-${i}`} className={`${inputCls} font-mono`} value={String(g.pattern ?? "")}
              onChange={(e) => set(i, { pattern: e.target.value })} /></Field>}
            {g.type === "numeric" && <Field label="Tolerance" htmlFor={`gr-n-${i}`}><input id={`gr-n-${i}`} className={inputCls} inputMode="decimal" value={String(g.tolerance ?? 0)}
              onChange={(e) => set(i, { tolerance: Number(e.target.value) || 0 })} /></Field>}
            {g.type === "json_schema" && <Field label="JSON schema" htmlFor={`gr-s-${i}`} hint={schemaText[i] !== undefined && !g.schema ? "Not valid JSON yet." : undefined}>
              <textarea id={`gr-s-${i}`} rows={3} className={`${inputCls} font-mono`} value={schemaText[i] ?? JSON.stringify(g.schema ?? { type: "object" })}
                onChange={(e) => { setSchemaText({ ...schemaText, [i]: e.target.value }); try { set(i, { schema: JSON.parse(e.target.value) }); } catch { set(i, { schema: undefined }); } }} /></Field>}
            {g.type === "llm_judge" && <>
              <Field label="Judge model" htmlFor={`gr-m-${i}`}><select id={`gr-m-${i}`} className={inputCls} value={String(g.model ?? judges[0])}
                onChange={(e) => set(i, { model: e.target.value })}>{judges.map((j) => <option key={j}>{j}</option>)}</select></Field>
              <Field label="Rubric" htmlFor={`gr-r-${i}`}><input id={`gr-r-${i}`} className={inputCls} value={String(g.rubric ?? "")} placeholder="Score 1 if the answer is correct and cites the policy"
                onChange={(e) => set(i, { rubric: e.target.value })} /></Field></>}
            {g.type === "container" && <>
              <Field label="Image (pinned by digest)" htmlFor={`gr-i-${i}`}><input id={`gr-i-${i}`} className={`${inputCls} font-mono`} value={String(g.image ?? "")}
                placeholder="registry/grader@sha256:…" onChange={(e) => set(i, { image: e.target.value })} /></Field>
              <Field label="Timeout (s)" htmlFor={`gr-to-${i}`}><input id={`gr-to-${i}`} className={inputCls} inputMode="numeric" value={String(g.timeout_seconds ?? 30)}
                onChange={(e) => set(i, { timeout_seconds: Number(e.target.value) || 30 })} /></Field></>}
          </div>
          <div className="self-end"><Button variant="secondary" disabled={graders.length < 2} onClick={() => onChange(graders.filter((_, j) => j !== i))}>Remove</Button></div>
        </li>)}
      </ul>
      <div className="mt-3"><Button variant="secondary" icon="plus" disabled={graders.length >= 8} onClick={() => onChange([...graders, { type: "regex", weight: 1, pattern: "" }])}>Add grader</Button></div>
      <Note>An invalid reward (a pattern that does not compile, an unpinned image) is refused when you launch, with the grader and the reason.</Note>
    </Card>
  );
}

