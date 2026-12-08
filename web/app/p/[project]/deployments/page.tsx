"use client";
// Deployments (docs/REDESIGN.md section 3): one wizard over four tiers, then the endpoints, serverless models and
// batches that already exist, as tabs. The old routes still work.
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { api, Model, Page, qs } from "@/lib/api";
import { money } from "@/lib/format";
import { InferenceCatalogue, send } from "@/lib/platform";
import { costOf, Deployment, NimCatalogue, notBuilt, Plan, PlanRequest, SourceKind, Tier, TIERS } from "@/lib/deploy";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { loadJourneys } from "@/lib/journeys";
import { Hub } from "@/components/Hub";
import { Badge, Button, Card, ChoiceCard, Code, CopyId, EmptyState, ErrorBox, Field, inputCls, KeyValue, LinkButton, Loading, Note, SideSheet, StatTile, Table, Tabs } from "@/components/ui";
import { when } from "@/lib/format";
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
  const [plan, setPlan] = useState<Plan | null>(null);
  const [planErr, setPlanErr] = useState<unknown>(null);
  const [planning, setPlanning] = useState(false);
  const [name, setName] = useState("");
  const [named, setNamed] = useState(false);
  const [created, setCreated] = useState<Deployment | { name: string } | null>(null);
  const [createErr, setCreateErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const nims = useLoad(() => api<NimCatalogue>("/v1/inference/nim-catalogue"), []);
  const cat = useLoad(() => api<InferenceCatalogue>(`/v1/inference/catalogue${qs({ project_id: project.id })}`), [project.id]);
  const models = useLoad(() => can("models") ? api<Page<Model>>(`/v1/models${qs({ project_id: project.id, limit: 100 })}`) : Promise.resolve(null), [project.id]);
  const versions = (models.data?.items ?? []).filter((m) => m.source !== "catalogue" && m.latest_version)
    .map((m) => ({ id: m.latest_version!.id, label: `${m.name} v${m.latest_version!.version} (${m.latest_version!.stage})`, stage: m.latest_version!.stage }));
  const options = kind === "nim" ? (nims.data?.items ?? []).map((n) => ({ id: n.id, label: `${n.name} · ${n.publisher}` }))
    : kind === "hf" ? (cat.data?.items ?? []).filter((c) => c.licence_approved).map((c) => ({ id: c.source_repo, label: `${c.name} (${c.source_repo})` }))
    : versions.map((v) => ({ id: v.id, label: v.label }));
  const nim = kind === "nim" ? nims.data?.items.find((n) => n.id === id) : undefined;
  const sourceLabel = options.find((o) => o.id === id)?.label ?? id;
  const tierInfo = TIERS.find((t) => t.key === tier)!;
  const body: PlanRequest = { source: { kind, id }, tier, load, ...(gpu ? { gpu_type: gpu } : {}), ...(precision ? { precision } : {}) };

  useEffect(() => { setPlan(null); setPlanErr(null); }, [kind, id, tier, load.requests_per_minute, load.prompt_tokens, load.output_tokens, gpu, precision]);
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
  const canNext = [!!id, !!tier, !!plan || notBuilt(planErr), !!name][step];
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

        <div className="p-6">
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
                {kind === "model_version" && !versions.length && !models.loading && <p className="mt-2 text-[13px] text-muted">No versions yet. <Link className="font-medium text-accent hover:underline" href={`/p/${project.id}/journey/fine-tune`}>Fine-tune a model</Link> first.</p>}
              </div>
            </>
          )}

          {step === 1 && (
            <>
              <h2 className="text-[15px] font-semibold">Where should it run?</h2>
              <p className="mt-1 text-[13px] text-muted">Four tiers, from fully managed to your own servers. You can move up a tier later.</p>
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
                <Field label="GPU" htmlFor="pg"><select id="pg" className={inputCls} value={gpu} onChange={(e) => setGpu(e.target.value)} disabled={tier === "serverless"}>
                  <option value="">Recommend for me</option>{["H100", "H200", "B200"].map((g) => <option key={g}>{g}</option>)}</select></Field>
                <Field label="Precision" htmlFor="pp"><select id="pp" className={inputCls} value={precision} onChange={(e) => setPrecision(e.target.value)} disabled={tier === "serverless"}>
                  <option value="">Recommend for me</option>{["bf16", "fp8", "nvfp4"].map((g) => <option key={g}>{g}</option>)}</select></Field>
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
                  <Field label="Deployment name" htmlFor="dn" hint="Lower case, digits and hyphens. Clients call it through the gateway.">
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
        <StatTile label="Tensor parallel" value={plan.tensor_parallel} note={plan.precision ? `${plan.precision} weights` : undefined} />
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
  const [tab, setTab] = useState("0");
  if (!plan?.manifests.length) return (
    <div className="rounded-xl border border-dashed border-slate-300 p-6 text-center text-[13px] text-muted">
      The Kubernetes objects for this tier appear here once the plan has run.</div>
  );
  const m = plan.manifests[Number(tab)] ?? plan.manifests[0];
  return (
    <div className="min-w-0">
      <Tabs label="Manifests" value={tab} onChange={setTab} tabs={plan.manifests.map((x, i) => ({ key: String(i), label: x.kind }))} />
      <p className="-mt-3 mb-2 text-xs text-muted">{m.kind} <code>{m.name}</code></p>
      <Code>{m.yaml}</Code>
    </div>
  );
}

const TIER_TONE: Record<string, "accent" | "info" | "ok" | "neutral"> = { serverless: "info", dedicated: "accent", shared: "ok", bare_metal: "neutral" };
const tierTitle = (t: string) => TIERS.find((x) => x.key === t)?.title ?? t;

function DeploymentList() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const list = useLoad(() => api<{ items: Deployment[] }>(`/v1/deployments${q}`), [q]);
  const [open, setOpen] = useState<Deployment | null>(null);
  const [mtab, setMtab] = useState("0");
  const [err, setErr] = useState<unknown>(null);
  const remove = async (d: Deployment) => {
    try { await api(`/v1/deployments/${d.id}${q}`, { method: "DELETE" }); setOpen(null); list.reload(); loadJourneys(project.id, can, true); } catch (e) { setErr(e); }
  };
  if (notBuilt(list.error)) return <EmptyState icon="deploy" title="Deployments are not available yet" text="Endpoints you created before still show under Endpoints." />;
  const items = (list.data?.items ?? []).filter((d) => d.status !== "deleted");
  const gpus = (d: Deployment) => d.plan?.gpu_type ? `${d.plan.gpu_count * Math.max(1, d.plan.replicas)} × ${d.plan.gpu_type}` : d.tier === "serverless" ? "Shared pool" : "–";
  const cost = (d: Deployment) => costOf(d.plan) === null ? (d.tier === "serverless" ? "Per token" : "–") : `${money(costOf(d.plan), d.plan?.currency ?? "USD")}/mo`;
  return (
    <>
      <ErrorBox error={list.error || err} />
      {list.loading ? <Loading /> : <Table rows={items} caption="Deployments" onRowClick={(d) => { setMtab("0"); setOpen(d); }}
        empty={<EmptyState icon="deploy" title="No deployments yet" text="Pick a model and a tier; the plan sizes the GPUs and renders the Kubernetes objects."
          action={<LinkButton href={`/p/${project.id}/deployments?tab=new`} icon="plus">New deployment</LinkButton>} />}
        columns={[
          { label: "Deployment", render: (d) => <><p className="font-medium text-ink">{d.name}</p><p className="truncate text-xs text-muted">{d.model ?? d.source.name ?? d.source.id}</p></> },
          { label: "Tier", render: (d) => <Badge value={d.tier} label={tierTitle(d.tier)} tone={TIER_TONE[d.tier] ?? "neutral"} /> },
          { label: "GPUs", render: (d) => gpus(d) },
          { label: "Monthly", render: (d) => cost(d), align: "right" },
          { label: "Status", render: (d) => <Badge value={d.status} /> },
        ]} />}
      {open && (
        <SideSheet title={open.name} subtitle={`${tierTitle(open.tier)} · ${open.model ?? open.source.name ?? open.source.id}`} onClose={() => setOpen(null)} width="w-[min(680px,100vw)]"
          footer={<div className="flex justify-between gap-2">
            {open.endpoint_id ? <LinkButton variant="secondary" href={`/p/${project.id}/playground`} icon="playground">Try in the playground</LinkButton> : <span />}
            {can(["inference", "serverless"], "create") && <Button variant="danger" onClick={() => remove(open)}>Delete</Button>}
          </div>}>
          <KeyValue items={[
            ["Status", <Badge key="s" value={open.status} />],
            ["Source", `${open.source.kind} · ${open.source.name ?? open.source.id}`],
            ["Engine", open.plan?.engine ?? "–"],
            ["GPUs", open.plan?.gpu_type ? `${open.plan.gpu_count} × ${open.plan.gpu_type} per replica, ${open.plan.replicas} replica${open.plan.replicas === 1 ? "" : "s"}, TP ${open.plan.tensor_parallel}` : gpus(open)],
            ["Monthly estimate", cost(open)],
            ["Endpoint", open.endpoint_id ? <CopyId key="e" value={open.endpoint_id} /> : "–"],
            ["Created", open.created_at ? `${when(open.created_at)} by ${open.created_by}` : open.created_by],
          ]} />
          {!!open.plan?.notes?.length && <>
            <h3 className="mb-2 mt-6 text-[13px] font-semibold">Plan notes</h3>
            <ul className="space-y-1.5 text-[13px] text-body">{open.plan.notes.map((n) => <li key={n} className="flex gap-2"><Icon name="info" size={15} className="mt-0.5 shrink-0 text-accent" />{n}</li>)}</ul>
          </>}
          {open.manifests.length > 0 && <div className="mt-6">
            <Tabs label="Manifests" value={mtab} onChange={setMtab} tabs={open.manifests.map((m, i) => ({ key: String(i), label: m.kind }))} />
            <Code>{(open.manifests[Number(mtab)] ?? open.manifests[0]).yaml}</Code>
          </div>}
        </SideSheet>
      )}
    </>
  );
}
