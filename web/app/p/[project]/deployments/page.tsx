"use client";
// Deployments (docs/REDESIGN.md section 3): one wizard over four tiers, then the endpoints, serverless models and
// batches that already exist, as tabs. The old routes still work.
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { api, Model, Page, qs } from "@/lib/api";
import { money, num } from "@/lib/format";
import { Analytics } from "@/lib/gateway";
import { InferenceCatalogue, send } from "@/lib/platform";
import { costOf, Deployment, NimCatalogue, notBuilt, Plan, PlanRequest, SourceKind, SPECULATIVE_METHODS, SpeculativeMethod, Tier, TIERS } from "@/lib/deploy";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { loadJourneys } from "@/lib/journeys";
import { Hub } from "@/components/Hub";
import { Badge, Button, Card, ChoiceCard, CopyId, EmptyState, ErrorBox, Field, inputCls, KeyValue, LinkButton, Loading, Note, SideSheet, StatTile, Suggested, Table } from "@/components/ui";
import { DraftBanner } from "@/components/Assistant";
import { useDraft } from "@/lib/assistant";
import { ServingManifests } from "@/components/ServingManifests";
import { Icon } from "@/components/icons";
import Endpoints from "../endpoints/page";
import Serverless from "../serverless/page";
import Batch from "../batch/page";

export default function DeploymentsHub() {
  const { project } = useProject();
  return <Hub href="/deployments" screens={{ new: Wizard, list: DeploymentList, endpoints: Endpoints, serverless: Serverless, batch: Batch }}
    action={(tab) => tab !== "new" ? <LinkButton href={`/p/${project.id}/deployments?tab=new`} icon="plus">New deployment</LinkButton> : undefined} />;
}

const STEPS = ["Source", "Tier", "Load and sizing", "Review"] as const;
const KINDS: { key: SourceKind; title: string; description: string; icon: "catalogue" | "registry" | "external" }[] = [
  { key: "nim", title: "NVIDIA NIM", description: "An optimised NVIDIA microservice with tested GPU profiles.", icon: "catalogue" },
  { key: "hf", title: "Open model", description: "An approved open model from the catalogue or a Hugging Face repo.", icon: "external" },
  { key: "model_version", title: "Your model", description: "A version from your model registry, fine-tuned or uploaded.", icon: "registry" },
];

function parseSource(s: string | null): { kind: SourceKind; id: string } {
  if (!s) return { kind: "nim", id: "" };
  const i = s.indexOf(":");
  const kind = (i < 0 ? s : s.slice(0, i)) as SourceKind;
  return { kind: KINDS.some((k) => k.key === kind) ? kind : "nim", id: i < 0 ? "" : s.slice(i + 1) };
}

function Wizard() {
  const { project, can } = useProject();
  const params = useSearchParams();
  const initial = parseSource(params.get("source"));
  const [step, setStep] = useState(() => {
    const s = Number(params.get("step"));
    return s >= 1 && s <= 4 ? s - 1 : initial.id ? 1 : 0;
  });
  const [kind, setKind] = useState<SourceKind>(initial.kind);
  const [id, setId] = useState(initial.id);
  const [tier, setTier] = useState<Tier>(TIERS.some((t) => t.key === params.get("tier")) ? params.get("tier") as Tier : "dedicated");
  const [load, setLoad] = useState({ requests_per_minute: 60, prompt_tokens: 800, output_tokens: 300 });
  const [gpu, setGpu] = useState("");
  const [precision, setPrecision] = useState("");
  const [specMethod, setSpecMethod] = useState<SpeculativeMethod | "">("");
  const [specTokens, setSpecTokens] = useState(3);
  const [draftModel, setDraftModel] = useState("");
  const [plan, setPlan] = useState<Plan | null>(null);
  const [planErr, setPlanErr] = useState<unknown>(null);
  const [planning, setPlanning] = useState(false);
  const [name, setName] = useState("");
  const [named, setNamed] = useState(false);
  const [created, setCreated] = useState<Deployment | { name: string } | null>(null);
  const [createErr, setCreateErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  // The assistant's draft (docs/ASSISTANT.md): source, tier, GPU and name, opened at the tier step; Create deployment commits.
  const d = useDraft("deployment", (f) => {
    if (typeof f.kind === "string" && KINDS.some((k) => k.key === f.kind)) setKind(f.kind as SourceKind);
    if (typeof f.id === "string") setId(f.id);
    if (typeof f.tier === "string" && TIERS.some((t) => t.key === f.tier)) setTier(f.tier as Tier);
    if (typeof f.gpu_type === "string") setGpu(f.gpu_type);
    if (typeof f.name === "string" && f.name) { setName(f.name); setNamed(true); }
    setStep(1);
  });

  const nims = useLoad(() => api<NimCatalogue>("/v1/inference/nim-catalogue"), []);
  const cat = useLoad(() => api<InferenceCatalogue>(`/v1/inference/catalogue${qs({ project_id: project.id })}`), [project.id]);
  const models = useLoad(() => can("models") ? api<Page<Model>>(`/v1/models${qs({ project_id: project.id, limit: 100 })}`) : Promise.resolve(null), [project.id]);
  const versions = (models.data?.items ?? []).filter((m) => m.source !== "catalogue" && m.latest_version)
    .map((m) => ({ id: m.latest_version!.id, label: `${m.name} v${m.latest_version!.version} (${m.latest_version!.stage})`, stage: m.latest_version!.stage }));
  const options = kind === "nim" ? (nims.data?.items ?? []).map((n) => ({ id: n.id, label: `${n.name} · ${n.publisher}` }))
    : kind === "hf" ? (cat.data?.items ?? []).filter((c) => c.licence_approved).map((c) => ({ id: c.source_repo, label: `${c.name} (${c.source_repo})` }))
    : versions.map((v) => ({ id: v.id, label: v.label }));
  const nim = kind === "nim" ? nims.data?.items.find((n) => n.id === id) : undefined;
  // A catalogue model's version (the assistant suggests one) is not in the registry list: name it from the models.
  const anyVersion = (models.data?.items ?? []).find((m) => m.latest_version?.id === id);
  const sourceLabel = options.find((o) => o.id === id)?.label ?? (anyVersion ? `${anyVersion.name} v${anyVersion.latest_version!.version}` : id);
  const tierInfo = TIERS.find((t) => t.key === tier)!;
  // Speculative decoding is a dedicated-tier vLLM option (NIM containers bring their own engine settings).
  const specAllowed = tier === "dedicated" && kind !== "nim";
  const specDraft = SPECULATIVE_METHODS.find((m) => m.key === specMethod)?.draft ?? "none";
  const speculative = specAllowed && specMethod ? { method: specMethod, num_speculative_tokens: specTokens,
    ...(specDraft !== "none" && draftModel.trim() ? { draft_model: draftModel.trim() } : {}) } : null;
  const body: PlanRequest = { source: { kind, id }, tier, load, ...(gpu ? { gpu_type: gpu } : {}), ...(precision ? { precision } : {}),
    ...(speculative ? { speculative } : {}) };

  useEffect(() => { setPlan(null); setPlanErr(null); }, [kind, id, tier, load.requests_per_minute, load.prompt_tokens, load.output_tokens, gpu, precision, specMethod, specTokens, draftModel]);
  useEffect(() => {
    if (!named && id) setName(`${(sourceLabel.split(/[ ·(/]/).filter(Boolean).pop() ?? "model").toLowerCase().replace(/[^a-z0-9-]/g, "-").slice(0, 24)}-${tier.replace("_", "-")}`);
  }, [id, tier, sourceLabel, named]);

  const getPlan = async () => {
    setPlanning(true);
    try { setPlan(await api<Plan>(`/v1/deployments/plan${qs({ project_id: project.id })}`, send("POST", body))); setPlanErr(null); }
    catch (e) { setPlanErr(e); setPlan(null); }
    finally { setPlanning(false); }
  };
  const create = async () => {
    setBusy(true);
    try {
      const r = await api<Deployment>(`/v1/deployments${qs({ project_id: project.id })}`, send("POST", { ...body, name }));
      setCreated(r ?? { name }); setCreateErr(null); loadJourneys(project.id, can, true);
    } catch (e) { setCreateErr(e); }
    finally { setBusy(false); }
  };
  // An open model outside the library has no registry version yet: say so at the first step, before the wizard.
  const unregistered = kind === "hf" && !!id && !cat.loading && !(cat.data?.items ?? []).some((c) => c.source_repo.toLowerCase() === id.toLowerCase());
  const canNext = [!!id && !unregistered, !!tier, !!plan || notBuilt(planErr), !!name][step];
  // A link that names an unregistered model starts at the source step, where the check and its way out are shown.
  useEffect(() => { if (unregistered && step > 0) setStep(0); }, [unregistered, step]);
  const createAllowed = can(["inference", "serverless"], "create");

  if (created) return (
    <EmptyState icon="check" title={`${created.name ?? name} is being created`}
      text={`${tierInfo.title} deployment of ${sourceLabel}. Follow it under Deployments; protect it at the gateway before you share it.`}
      action={<LinkButton href={`/p/${project.id}/deployments?tab=list`}>See deployments</LinkButton>}
      secondary={<LinkButton variant="secondary" href={`/p/${project.id}/gateway?tab=guardrails`}>Set up guardrails</LinkButton>} />
  );

  return (
    <div className="grid items-start gap-6 2xl:grid-cols-[minmax(0,1fr)_280px]">
      <Card padded={false}>
        <ol className="flex border-b border-line" aria-label="Deployment steps">
          {STEPS.map((s, i) => (
            <li key={s} className="flex-1">
              <button type="button" onClick={() => i <= step && setStep(i)} disabled={i > step} aria-current={i === step ? "step" : undefined}
                className={`flex w-full items-center gap-2.5 px-5 py-4 text-left text-[13px] ${i === step ? "font-semibold text-ink" : i < step ? "text-ink hover:bg-slate-50" : "text-slate-400"}`}>
                <span className={`grid h-6 w-6 shrink-0 place-items-center rounded-full text-[11px] font-semibold ${i < step ? "bg-accent text-white" : i === step ? "border-2 border-accent text-accent" : "border border-line"}`}>
                  {i < step ? <Icon name="check" size={13} /> : i + 1}</span>
                <span className="truncate">{s}</span>
              </button>
            </li>
          ))}
        </ol>

        <div className="p-6" id="deployment-create">
          <DraftBanner draft={d.draft} committed={false} onDismiss={d.dismiss} commit="Create deployment" />
          {step === 0 && (
            <>
              <h2 className="text-[15px] font-semibold">What do you want to serve?</h2>
              <p className="mt-1 text-[13px] text-muted">Start from the catalogue or from your own registry.</p>
              <div role="radiogroup" aria-label="Source" className="mt-4 grid gap-3 md:grid-cols-3">
                {KINDS.map((k) => <ChoiceCard key={k.key} icon={k.icon} title={k.title} description={k.description} selected={kind === k.key}
                  onSelect={() => { setKind(k.key); setId(""); setName(""); }} />)}
              </div>
              <div className="mt-6 max-w-xl">
                {kind === "nim" && notBuilt(nims.error) ? <Note>The NVIDIA NIM catalogue is not connected yet. Choose an open model or your own.</Note> : (
                  <Field label={kind === "nim" ? "Microservice" : kind === "hf" ? "Model" : "Model version"} htmlFor="src"
                    hint={kind === "hf" ? "Only models with an approved licence are listed." : kind === "model_version" ? "Approve a version in the model registry before you deploy it." : undefined}>
                    <select id="src" className={inputCls} value={id} onChange={(e) => { setId(e.target.value); setName(""); }}>
                      <option value="">Choose…</option>
                      {options.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
                      {id && !options.some((o) => o.id === id) && <option value={id}>{id}</option>}
                    </select>
                  </Field>
                )}
                {unregistered && <div className="mt-3" data-testid="deploy-register-first"><Note tone="warn">Not in the model library: register it before you deploy.
                  <span className="ml-2"><LinkButton variant="secondary" href={`/p/${project.id}/registry?tab=onboarding`}>Register this model</LinkButton></span></Note></div>}
                {kind === "hf" && id && !unregistered && <p className="mt-2 text-xs text-muted" data-testid="deploy-library-version">Deploys the library&apos;s approved registry version.</p>}
                {kind === "model_version" && !versions.length && !models.loading && <p className="mt-2 text-[13px] text-muted">No versions yet. <Link className="font-medium text-accent hover:underline" href={`/p/${project.id}/journey/fine-tune`}>Fine-tune a model</Link> first.</p>}
              </div>
            </>
          )}

          {step === 1 && (
            <>
              <h2 className="text-[15px] font-semibold">Where should it run?</h2>
              <p className="mt-1 text-[13px] text-muted">Four tiers, from fully managed to your own servers. You can move up a tier later.</p>
              {d.has("tier") && <p className="mt-2"><Suggested text={`Suggested by assistant: ${TIERS.find((t) => t.key === d.draft?.d.tier)?.title ?? String(d.draft?.d.tier)}`} /></p>}
              <div role="radiogroup" aria-label="Tier" className="mt-4 grid gap-3 md:grid-cols-2 2xl:grid-cols-4">
                {TIERS.map((t) => {
                  const unsupported = !!nim && nim.tiers.length > 0 && !nim.tiers.includes(t.key);
                  return <ChoiceCard key={t.key} icon={t.icon} title={t.title} description={t.description} selected={tier === t.key} disabled={unsupported}
                    onSelect={() => setTier(t.key)} badge={unsupported ? "Not offered for this model" : undefined}
                    bullets={[["Runs on", t.runs_on], ["Engine", t.engine], ["Isolation", t.isolation]]} price={<span className="text-accent-strong">{t.billing}</span>} />;
                })}
              </div>
            </>
          )}

          {step === 2 && (
            <>
              <h2 className="text-[15px] font-semibold">Expected load</h2>
              <p className="mt-1 text-[13px] text-muted">The plan recommends GPUs, tensor parallelism and replicas, and prices them from the rate card.</p>
              <form className="mt-4 grid gap-4 sm:grid-cols-3 sm:items-end" onSubmit={(e) => { e.preventDefault(); getPlan(); }}>
                {([["requests_per_minute", "Requests per minute"], ["prompt_tokens", "Prompt tokens"], ["output_tokens", "Output tokens"]] as const).map(([k, l]) => (
                  <Field key={k} label={l} htmlFor={k}>
                    <input id={k} type="number" min={1} className={`${inputCls} tabular`} value={load[k]} onChange={(e) => setLoad({ ...load, [k]: Number(e.target.value) })} />
                  </Field>
                ))}
                <Field label="GPU" htmlFor="pg" suggested={d.has("gpu_type") && !!d.draft?.d.gpu_type}><select id="pg" className={inputCls} value={gpu} onChange={(e) => setGpu(e.target.value)} disabled={tier === "serverless"}>
                  <option value="">Recommend for me</option>{["H100", "H200", "B200"].map((g) => <option key={g}>{g}</option>)}</select></Field>
                <Field label="Precision" htmlFor="pp"><select id="pp" className={inputCls} value={precision} onChange={(e) => setPrecision(e.target.value)} disabled={tier === "serverless"}>
                  <option value="">Recommend for me</option>{["bf16", "fp8", "nvfp4"].map((g) => <option key={g}>{g}</option>)}</select></Field>
                {specAllowed && <>
                  <Field label="Speculative decoding" htmlFor="sd" hint="Lowers time per output token when drafts are accepted; same GPUs and price.">
                    <select id="sd" className={inputCls} value={specMethod} onChange={(e) => setSpecMethod(e.target.value as SpeculativeMethod | "")}>
                      <option value="">Off</option>{SPECULATIVE_METHODS.map((m) => <option key={m.key} value={m.key}>{m.label}</option>)}</select></Field>
                  {specMethod && <Field label="Tokens per step" htmlFor="st">
                    <input id="st" type="number" min={1} max={8} className={`${inputCls} tabular`} value={specTokens} onChange={(e) => setSpecTokens(Number(e.target.value))} /></Field>}
                  {specDraft !== "none" && <Field label={specDraft === "required" ? "Draft model" : "Draft model (optional)"} htmlFor="dm"
                    hint="A model-store URI or a Hugging Face id of the draft head.">
                    <input id="dm" className={inputCls} value={draftModel} onChange={(e) => setDraftModel(e.target.value)} placeholder="s3://models/drafts/…" /></Field>}
                </>}
                <Button type="submit" size="md" disabled={planning} icon="sparkles">{planning ? "Planning…" : plan ? "Plan again" : "Get a plan"}</Button>
              </form>
              <div className="mt-6">
                {notBuilt(planErr) ? <Note>The planning service is not available yet. You can still review and create the deployment; sizing then uses the tier&apos;s defaults.</Note>
                  : <ErrorBox error={planErr} />}
                {plan && <PlanView plan={plan} />}
              </div>
            </>
          )}

          {step === 3 && (
            <>
              <h2 className="text-[15px] font-semibold">Review and create</h2>
              <div className="mt-4 grid gap-6 lg:grid-cols-[1fr_1.3fr]">
                <div>
                  <Field label="Deployment name" htmlFor="dn" suggested={d.has("name")} hint="Lower case, digits and hyphens. Clients call it through the gateway.">
                    <input id="dn" className={inputCls} value={name} onChange={(e) => { setNamed(true); setName(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, "-")); }} />
                  </Field>
                  <div className="mt-4"><KeyValue items={[
                    ["Source", sourceLabel], ["Tier", tierInfo.title], ["Engine", plan?.engine ?? tierInfo.engine],
                    ["GPUs", plan ? (plan.gpu_type ? `${plan.gpu_count} × ${plan.gpu_type}` : "Shared pool") : "Tier default"],
                    ["Replicas", plan ? String(plan.replicas) : "Tier default"],
                    ["Estimated cost", plan ? (costOf(plan) === null ? "Per token" : `${money(costOf(plan), plan.currency)} / month`) : "–"],
                  ]} /></div>
                </div>
                <Manifests plan={plan} />
              </div>
              <div className="mt-4"><ErrorBox error={notBuilt(createErr) ? { code: "not_available", message: "Creating deployments from the wizard is not available yet. Use Endpoints for a dedicated or serverless endpoint." } : createErr} /></div>
            </>
          )}
        </div>

        <footer className="flex items-center justify-between gap-3 border-t border-line bg-slate-50/60 px-6 py-3">
          <Button variant="secondary" disabled={step === 0} onClick={() => setStep(step - 1)}>Back</Button>
          {step < 3 ? <Button onClick={() => setStep(step + 1)} disabled={!canNext}>Continue</Button>
            : <Button onClick={create} disabled={busy || !name || !createAllowed} title={createAllowed ? undefined : "Your role cannot create deployments"}>{busy ? "Creating…" : "Create deployment"}</Button>}
        </footer>
      </Card>

      <aside className="hidden space-y-4 2xl:block">
        <Card>
          <h3 className="text-[13px] font-semibold">Summary</h3>
          <dl className="mt-3 space-y-3 text-[13px]">
            <div><dt className="text-xs text-muted">Source</dt><dd className="mt-0.5 break-words font-medium text-ink">{id ? sourceLabel : "Not chosen"}</dd></div>
            <div><dt className="text-xs text-muted">Tier</dt><dd className="mt-0.5 font-medium text-ink">{step >= 1 ? tierInfo.title : "–"}</dd></div>
            <div><dt className="text-xs text-muted">Billing</dt><dd className="mt-0.5 text-ink">{step >= 1 ? tierInfo.billing : "–"}</dd></div>
            <div><dt className="text-xs text-muted">Estimate</dt><dd className="mt-0.5 text-ink">{plan ? (costOf(plan) === null ? "Per token" : `${money(costOf(plan), plan.currency)} / month`) : "After the plan"}</dd></div>
          </dl>
        </Card>
        <p className="px-1 text-xs leading-5 text-muted">Prices come from the billing platform&apos;s rate card. The console does not invent prices.</p>
      </aside>
    </div>
  );
}

function PlanView({ plan }: { plan: Plan }) {
  return (
    <div>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatTile label="GPUs" value={plan.gpu_type ? `${plan.gpu_count} × ${plan.gpu_type}` : "Shared"} icon="gpu" />
        {(plan.nodes_per_replica ?? 1) > 1
          ? <StatTile label="Multi-node" value={`${plan.nodes_per_replica} nodes × ${plan.tensor_parallel} GPUs`}
              note={`tensor parallel ${plan.tensor_parallel} × pipeline parallel ${plan.pipeline_parallel}${plan.precision ? ` · ${plan.precision}` : ""}`} />
          : <StatTile label="Tensor parallel" value={plan.tensor_parallel} note={plan.precision ? `${plan.precision} weights` : undefined} />}
        <StatTile label="Replicas" value={plan.replicas} note={plan.throughput_tokens_per_second ? `about ${plan.throughput_tokens_per_second.toLocaleString("en-AU")} tokens/s each` : undefined} />
        <StatTile label="Monthly estimate" value={costOf(plan) === null ? "Per token" : money(costOf(plan), plan.currency)} note={plan.price_basis} />
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-2 text-[13px]"><span className="text-muted">Engine</span><Badge value={plan.engine} tone="accent" /></div>
      {plan.notes.length > 0 && <ul className="mt-3 space-y-1.5 text-[13px] text-body">
        {plan.notes.map((n) => <li key={n} className="flex gap-2"><Icon name="info" size={15} className="mt-0.5 text-accent" />{n}</li>)}</ul>}
    </div>
  );
}

function Manifests({ plan }: { plan: Plan | null }) {
  if (!plan?.manifests.length) return (
    <div className="rounded-xl border border-dashed border-slate-300 p-6 text-center text-[13px] text-muted">
      The Kubernetes objects for this tier appear here once the plan has run.</div>
  );
  return <ServingManifests manifests={plan.manifests} serving={plan.serving} />;
}

const TIER_TONE: Record<string, "accent" | "info" | "ok" | "neutral"> = { serverless: "info", dedicated: "accent", shared: "ok", bare_metal: "neutral" };
const tierTitle = (t: string) => TIERS.find((x) => x.key === t)?.title ?? t;

function DeploymentList() {
  const { project } = useProject();
  const router = useRouter();
  const q = qs({ project_id: project.id });
  const list = useLoad(() => api<{ items: Deployment[] }>(`/v1/deployments${q}`), [q]);
  const usage = useLoad(() => api<Analytics>(`/v1/gateway/analytics${qs({ project_id: project.id, days: 7 })}`).catch(() => null), [q]);
  if (notBuilt(list.error)) return <EmptyState icon="deploy" title="Deployments are not available yet" text="Endpoints you created before still show under Endpoints." />;
  const items = (list.data?.items ?? []).filter((d) => d.status !== "deleted");
  const gpus = (d: Deployment) => d.plan?.gpu_type ? `${d.plan.gpu_count} × ${d.plan.gpu_type}` : d.tier === "serverless" ? "Shared pool" : "–";
  const cost = (d: Deployment) => costOf(d.plan) === null ? (d.tier === "serverless" ? "Per token" : "–") : `${money(costOf(d.plan), d.plan?.currency ?? "USD")}/mo`;
  const reqs = (d: Deployment) => usage.data?.by_model.find((b) => b.model === d.model)?.requests;
  const counts = TIERS.map((t) => [t, items.filter((d) => d.tier === t.key).length] as const);
  return (
    <>
      <ErrorBox error={list.error} />
      {items.length > 0 && <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
        {counts.map(([t, n]) => (
          <div key={t.key} className="flex items-center gap-3 rounded-xl border border-line bg-white px-4 py-3 shadow-[var(--shadow-card)]">
            <span className="grid h-9 w-9 place-items-center rounded-lg bg-accent-soft text-accent"><Icon name={t.icon} size={17} /></span>
            <div><p className="text-xs text-muted">{t.title}</p><p className="text-lg font-semibold text-ink tabular">{n}</p></div>
          </div>))}
      </div>}
      {list.loading ? <Loading /> : <Table rows={items} caption="Deployments" onRowClick={(d) => router.push(`/p/${project.id}/deployments/${d.id}`)}
        empty={<EmptyState icon="deploy" title="No deployments yet" text="Pick a model and a tier; the plan sizes the GPUs and renders the Kubernetes objects."
          action={<LinkButton href={`/p/${project.id}/deployments?tab=new`} icon="plus">New deployment</LinkButton>} />}
        columns={[
          { label: "Deployment", render: (d) => <div className="flex items-center gap-3"><span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-slate-100 text-slate-600"><Icon name={TIERS.find((t) => t.key === d.tier)?.icon ?? "deploy"} size={15} /></span>
            <div className="min-w-0"><p className="font-medium text-ink">{d.name}</p><p className="truncate font-mono text-[11px] text-muted">{d.model ?? d.source.name ?? d.source.id}</p></div></div> },
          { label: "Tier", render: (d) => <Badge value={d.tier} label={tierTitle(d.tier)} tone={TIER_TONE[d.tier] ?? "neutral"} /> },
          { label: "GPUs", render: (d) => <span className="whitespace-nowrap">{gpus(d)}</span> },
          { label: "Requests (7d)", render: (d) => reqs(d) !== undefined ? num(reqs(d)!) : <span className="text-muted">–</span>, align: "right" },
          { label: "Status", render: (d) => <div className="flex items-center justify-between gap-3"><Badge value={d.status} /><span className="text-xs text-muted">{cost(d)}</span></div> },
        ]} />}
    </>
  );
}
