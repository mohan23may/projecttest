"use client";
// Project home: "What do you want to do?" with the five journeys, the next step, project health and recent activity.
import Link from "next/link";
import { api, Dataset, Endpoint, Evaluation, Job, Model, Page, qs, Usage } from "@/lib/api";
import { money, num, when } from "@/lib/format";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { JOURNEY_META, nextBestStep, progress, useJourneys } from "@/lib/journeys";
import { Badge, Card, ErrorBox, LinkButton, StatTile } from "@/components/ui";
import { Icon } from "@/components/icons";

type Activity = { at: string; text: string; status: string; href: string };

export default function Home() {
  const { project, can } = useProject();
  const base = `/p/${project.id}`;
  const q = qs({ project_id: project.id, limit: 100 });
  const j = useJourneys(project.id, can);
  const models = can("models"), inference = can(["inference", "serverless"]);
  const endpoints = useLoad(() => inference ? api<Page<Endpoint>>(`/v1/endpoints${q}`) : Promise.resolve(null), [q]);
  const jobs = useLoad(() => models ? api<Page<Job>>(`/v1/training-jobs${q}`) : Promise.resolve(null), [q]);
  const datasets = useLoad(() => models ? api<Page<Dataset>>(`/v1/datasets${q}`) : Promise.resolve(null), [q]);
  const evals = useLoad(() => models ? api<Page<Evaluation>>(`/v1/evaluations${q}`) : Promise.resolve(null), [q]);
  const own = useLoad(() => models ? api<Page<Model>>(`/v1/models${q}`) : Promise.resolve(null), [q]);
  const usage = useLoad(() => api<Usage>(`/v1/usage${qs({ project_id: project.id })}`), [project.id]);
  const found = j.data ? nextBestStep(j.data.journeys) : null;
  const next = found && found.step ? { journey: found.journey, step: found.step } : null;
  const serving = endpoints.data?.items.filter((e) => e.routes.length > 0).length ?? 0;
  const running = jobs.data?.items.filter((x) => ["queued", "running"].includes(x.status)).length ?? 0;

  const activity: Activity[] = [
    ...(jobs.data?.items ?? []).map((x) => ({ at: x.created_at, text: `Fine-tuning job on ${x.base_model}`, status: x.status, href: "/fine-tune?tab=jobs" })),
    // A dataset's created_at is when it was registered; its badge shows where it is now (awaiting upload, ready, invalid).
    ...(datasets.data?.items ?? []).map((x) => ({ at: x.created_at, text: `Dataset ${x.name} registered`, status: x.status, href: "/data?tab=datasets" })),
    ...(evals.data?.items ?? []).map((x) => ({ at: x.created_at, text: `Evaluation on ${x.suite}`, status: x.gate_passed === null ? x.status : x.gate_passed ? "passed" : "failed", href: "/evaluate" })),
    ...(own.data?.items ?? []).filter((m) => m.source !== "catalogue" && m.latest_version)
      .map((m) => ({ at: m.latest_version!.created_at, text: `${m.name} v${m.latest_version!.version} registered`, status: m.latest_version!.stage, href: "/registry" })),
  ].sort((a, b) => b.at.localeCompare(a.at)).slice(0, 6);

  return (
    <>
      <header className="mb-6">
        <p className="text-xs font-medium text-muted">{project.name}</p>
        <h1 className="mt-1 text-xl font-semibold">What do you want to do?</h1>
        <p className="mt-1 text-sm text-muted">Pick a journey to continue.</p>
      </header>
      <ErrorBox error={j.error} />

      {next && (
        <div className="mb-6 flex flex-wrap items-center gap-4 rounded-lg border border-line border-l-accent bg-white px-4 py-3 [border-left-width:3px]">
          <div className="min-w-0 flex-1">
            <p className="text-xs font-medium text-muted">Continue · {next.journey.title}</p>
            <p className="truncate text-base font-semibold text-ink" title={next.step.reason}>{next.step.title}</p>
          </div>
          <LinkButton href={base + next.step.href} iconRight="arrowRight">{next.step.action_label}</LinkButton>
        </div>
      )}

      <section aria-label="Journeys" className="mb-8 grid gap-4 [grid-template-columns:repeat(auto-fit,minmax(208px,1fr))]">
        {Object.entries(JOURNEY_META).map(([key, m]) => {
          const journey = j.data?.journeys.find((x) => x.key === key);
          const done = journey ? progress(journey) : 0;
          const total = journey?.steps.length ?? 0;
          const blocked = journey?.steps.every((s) => s.state === "blocked" || s.state === "done") && done < total;
          const status = !journey ? null : done === total ? ["Complete", "ok"] : blocked ? ["Not available", "neutral"] : done > 0 ? ["In progress", "warn"] : ["Not started", "neutral"];
          return (
            <Link key={key} href={`${base}/journey/${key}`}
              className="group flex flex-col rounded-lg border border-line bg-white p-4 transition-colors hover:border-accent/40">
              <div className="flex items-start justify-between gap-2">
                <span className="grid h-8 w-8 place-items-center rounded-md bg-accent-soft text-accent"><Icon name={m.icon} size={16} /></span>
                {status && <Badge value={status[0]} tone={status[1] as "ok" | "warn" | "neutral"} />}
              </div>
              <h2 className="mt-3 text-base font-semibold">{m.title}</h2>
              <p className="mt-1 flex-1 text-xs leading-5 text-muted">{m.description}</p>
              <div className="mt-4">
                <div className="flex h-1 gap-1" aria-hidden>
                  {(journey?.steps ?? Array.from({ length: 5 }, () => ({ state: "todo" }))).map((s, i) => (
                    <span key={i} className={`flex-1 rounded-full ${s.state === "done" ? "bg-accent" : s.state === "current" ? "bg-accent/35" : "bg-slate-200"}`} />
                  ))}
                </div>
                <p className="mt-2 flex items-center justify-between text-xs text-muted">
                  <span className="tabular">{journey ? `${done} of ${total} steps` : "Loading…"}</span>
                  <Icon name="arrowRight" size={13} className="text-accent opacity-0 transition-opacity group-hover:opacity-100" />
                </p>
              </div>
            </Link>
          );
        })}
      </section>

      <div className="space-y-6">
        <section aria-labelledby="health">
          <div className="mb-3 flex items-baseline justify-between">
            <h2 id="health" className="text-lg font-semibold">Project health</h2>
            <Link href={`${base}/usage`} className="text-sm font-medium text-accent hover:underline">Usage and billing</Link>
          </div>
          <div className="grid gap-4 [grid-template-columns:repeat(auto-fit,minmax(180px,1fr))]">
            <StatTile icon="deploy" label="Endpoints serving" value={inference ? `${serving} / ${endpoints.data?.items.length ?? "–"}` : "–"}
              note={inference ? <Link className="hover:underline" href={`${base}/deployments?tab=endpoints`}>See deployments</Link> : "Not available here"} />
            <StatTile icon="tune" label="Jobs running" value={models ? running : "–"} note={models ? `${jobs.data?.items.length ?? 0} jobs in total` : "Not available here"} />
            <StatTile icon="billing" label="Spend this month" value={usage.data ? (usage.data.billing_mode === "contract" ? `${num(usage.data.totals.gpu_hours, 1)} GPU-h` : money(usage.data.totals.amount, usage.data.currency ?? "USD")) : "–"}
              note={usage.data?.billing_mode === "contract" ? "On contract" : "Billed on use"} />
            <StatTile icon="gpu" label="GPU quota" value={`${project.gpu_quota}`} note={project.clusters.map((c) => c.name).join(", ") || "Serverless only"} />
          </div>
        </section>
        <section aria-labelledby="activity">
          <h2 id="activity" className="mb-3 text-lg font-semibold">Recent activity</h2>
          <Card padded={false}>
            {activity.length ? (
              <ul className="divide-y divide-line">
                {activity.map((a, i) => (
                  <li key={i}>
                    <Link href={base + a.href} className="flex items-center gap-3 px-4 py-2 hover:bg-subtle">
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm font-medium text-ink">{a.text}</p>
                        <p className="text-xs text-muted">{when(a.at)}</p>
                      </div>
                      <Badge value={a.status} />
                    </Link>
                  </li>
                ))}
              </ul>
            ) : <p className="px-4 py-8 text-center text-sm text-muted">No activity yet. Start a journey above.</p>}
          </Card>
        </section>
      </div>
    </>
  );
}
