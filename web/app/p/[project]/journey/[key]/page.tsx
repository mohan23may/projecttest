"use client";
// One journey as a stepper: the steps on the left, the selected step on the right with its reason and the action that
// completes it. Simple steps (choose what the GPUs are for, create an API key) have their form inline.
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { api, ApiKey, qs } from "@/lib/api";
import { useProject } from "@/lib/project";
import { JOURNEY_META, JourneyStep, loadJourneys, progress, useJourneys } from "@/lib/journeys";
import { Badge, Button, Card, ChoiceCard, EmptyState, ErrorBox, Field, inputCls, LinkButton, Loading, StepDot, Stepper } from "@/components/ui";
import { Icon } from "@/components/icons";

const STATE_LABEL = { done: "Done", current: "Next up", todo: "To do", blocked: "Blocked" } as const;

export default function JourneyPage() {
  return <Suspense fallback={<Loading />}><JourneyInner /></Suspense>;
}

function JourneyInner() {
  const { key } = useParams<{ key: string }>();
  const params = useSearchParams();
  const { project, can } = useProject();
  const base = `/p/${project.id}`;
  const j = useJourneys(project.id, can);
  const journey = j.data?.journeys.find((x) => x.key === key);
  const [selected, setSelected] = useState<string | null>(params.get("step"));
  useEffect(() => {
    if (journey && !selected) setSelected((journey.steps.find((s) => s.state === "current") ?? journey.steps[0]).key);
  }, [journey, selected]);
  const meta = JOURNEY_META[key];
  if (!meta) return <EmptyState icon="guide" title="No such journey" action={<LinkButton href={base}>Back to home</LinkButton>} />;
  const step = journey?.steps.find((s) => s.key === selected);
  const index = journey && step ? journey.steps.indexOf(step) : -1;

  return (
    <>
      <Link href={base} className="mb-4 inline-flex items-center gap-1 text-[13px] text-muted hover:text-ink">
        <Icon name="chevronRight" size={14} className="rotate-180" />All journeys</Link>
      <header className="mb-6 flex items-start gap-4">
        <span className="grid h-12 w-12 shrink-0 place-items-center rounded-xl bg-accent-soft text-accent"><Icon name={meta.icon} size={24} /></span>
        <div className="min-w-0 flex-1">
          <h1 className="text-[22px] font-semibold leading-8">{journey?.title ?? meta.title}</h1>
          <p className="mt-0.5 max-w-2xl text-[13px] text-muted">{journey?.description ?? meta.description}</p>
          {journey && <div className="mt-3 flex flex-wrap items-center gap-x-6 gap-y-2 text-[13px]">
            <span><span className="text-muted">Outcome: </span><span className="font-medium text-ink">{meta.outcome}</span></span>
            <span className="flex items-center gap-2">
              <span className="flex h-1.5 w-32 overflow-hidden rounded-full bg-slate-200" aria-hidden>
                <span className="bg-accent" style={{ width: `${(progress(journey) / journey.steps.length) * 100}%` }} /></span>
              <span className="text-muted tabular">{progress(journey)} of {journey.steps.length} steps done</span>
            </span>
          </div>}
        </div>
      </header>
      <ErrorBox error={j.error} />
      {j.loading ? <Loading rows={5} /> : journey && (
        <div className="grid items-start gap-6 lg:grid-cols-[300px_1fr]">
          <Card className="lg:sticky lg:top-20">
            <Stepper steps={journey.steps} selected={selected ?? undefined} onSelect={setSelected} />
          </Card>
          {step && (
            <Card className="p-6">
              <div className="flex items-start gap-4">
                <StepDot state={step.state} n={index + 1} />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="text-xs font-medium text-muted">Step {index + 1} of {journey.steps.length}</p>
                    <Badge value={step.state} label={STATE_LABEL[step.state]} tone={step.state === "done" ? "ok" : step.state === "current" ? "accent" : step.state === "blocked" ? "bad" : "neutral"} />
                  </div>
                  <h2 className="mt-1 text-[18px] font-semibold">{step.title}</h2>
                  <p className="mt-2 text-[13px] leading-6 text-body">{step.reason}</p>
                </div>
              </div>
              <div className="mt-6 border-t border-line pt-6">
                <StepBody journeyKey={key} step={step} base={base} />
              </div>
              <div className="mt-8 flex justify-between border-t border-line pt-4">
                <Button variant="ghost" disabled={index <= 0} onClick={() => setSelected(journey.steps[index - 1].key)}>Previous step</Button>
                <Button variant="ghost" disabled={index >= journey.steps.length - 1} onClick={() => setSelected(journey.steps[index + 1].key)}>Next step</Button>
              </div>
            </Card>
          )}
        </div>
      )}
      {j.data?.source === "console" && <p className="mt-6 text-xs text-muted">Steps worked out in the console from this project&apos;s resources.</p>}
    </>
  );
}

const PURPOSE_KEY = "console.gpus.purpose";
const PURPOSES = [
  { key: "training", title: "Training", description: "Long jobs across many GPUs with fast interconnect.", shape: ["Bare-metal servers or a Slurm cluster", "/bare-metal"] },
  { key: "inference", title: "Inference", description: "Steady serving with autoscaling behind the gateway.", shape: ["A Kubernetes cluster or dedicated deployment", "/clusters"] },
  { key: "both", title: "Both", description: "Train and serve from one pool, shared by queue priority.", shape: ["A Kubernetes cluster with Kueue queues", "/clusters"] },
];

function StepBody({ journeyKey, step, base }: { journeyKey: string; step: JourneyStep; base: string }) {
  if (step.state === "blocked") return (
    <div className="flex flex-wrap items-center gap-3">
      <p className="flex-1 text-[13px] text-muted">A project admin can enable the service this step needs.</p>
      <LinkButton href={`${base}/settings`} variant="secondary" icon="settings">Open settings</LinkButton>
    </div>
  );
  if (journeyKey === "gpus" && step.key === "purpose") return <PurposeForm base={base} />;
  if ((step.key === "key" || (journeyKey === "ready-made" && step.key === "protect")) && step.state !== "done") return <KeyForm action={step.action_label} />;
  return (
    <div className="flex flex-wrap items-center gap-3">
      <LinkButton href={base + step.href} variant={step.state === "done" ? "secondary" : "primary"} size="md" iconRight="arrowRight">
        {step.state === "done" ? "Review" : step.action_label}</LinkButton>
      {step.state === "done" && <span className="inline-flex items-center gap-1.5 text-[13px] text-ok"><Icon name="check" size={16} />Completed</span>}
    </div>
  );
}

function PurposeForm({ base }: { base: string }) {
  const [purpose, setPurpose] = useState<string | null>(null);
  useEffect(() => { setPurpose(window.localStorage.getItem(PURPOSE_KEY)); }, []);
  const choose = (k: string) => { setPurpose(k); window.localStorage.setItem(PURPOSE_KEY, k); };
  const p = PURPOSES.find((x) => x.key === purpose);
  return (
    <div>
      <div role="radiogroup" aria-label="What the GPUs are for" className="grid gap-3 sm:grid-cols-3">
        {PURPOSES.map((x) => <ChoiceCard key={x.key} title={x.title} description={x.description} selected={purpose === x.key} onSelect={() => choose(x.key)} />)}
      </div>
      {p && <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl bg-slate-50 px-4 py-3">
        <p className="text-[13px]"><span className="text-muted">Suggested shape: </span><span className="font-medium text-ink">{p.shape[0]}</span></p>
        <LinkButton href={base + p.shape[1]} iconRight="arrowRight">Continue</LinkButton>
      </div>}
    </div>
  );
}

function KeyForm({ action }: { action: string }) {
  const { project, can } = useProject();
  const [name, setName] = useState("");
  const [secret, setSecret] = useState<string | null>(null);
  const [err, setErr] = useState<unknown>(null);
  if (!can(["inference", "serverless"], "create")) return <p className="text-[13px] text-muted">Your role cannot create keys. Ask a project admin.</p>;
  const create = async () => {
    try {
      const k = await api<ApiKey & { secret: string }>(`/v1/api-keys${qs({ project_id: project.id })}`, { method: "POST", body: JSON.stringify({ name }) });
      setSecret(k.secret); setErr(null); loadJourneys(project.id, can, true);
    } catch (e) { setErr(e); }
  };
  return (
    <form className="max-w-lg" onSubmit={(e) => { e.preventDefault(); if (name) create(); }}>
      <ErrorBox error={err} />
      <div className="flex items-end gap-2">
        <div className="flex-1"><Field label="Key name" htmlFor="jk"><input id="jk" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} placeholder="web-app" /></Field></div>
        <Button type="submit" size="md" disabled={!name}>{action}</Button>
      </div>
      {secret && <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50 p-3 text-[13px] text-amber-900">
        Copy it now; it is not shown again.<code className="mt-1 block break-all font-semibold">{secret}</code></div>}
    </form>
  );
}
