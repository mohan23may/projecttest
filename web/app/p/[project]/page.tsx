"use client";
import Link from "next/link";
import { api, Endpoint, Job, Model, Page, qs, Usage } from "@/lib/api";
import { money, num } from "@/lib/format";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Card, PageHeader, StatTile } from "@/components/ui";

const STAGES = [["Upload a dataset", "datasets"], ["Fine-tune", "jobs"], ["Evaluate and approve", "models"],
  ["Deploy", "endpoints"], ["Chat", "playground"], ["Usage", "usage"]];

export default function Home() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id, limit: 100 });
  const models = useLoad(() => can("models") ? api<Page<Model>>(`/v1/models${q}`) : Promise.resolve(null), [q]);
  const jobs = useLoad(() => can("models") ? api<Page<Job>>(`/v1/training-jobs${q}`) : Promise.resolve(null), [q]);
  const endpoints = useLoad(() => can(["inference", "serverless"]) ? api<Page<Endpoint>>(`/v1/endpoints${q}`) : Promise.resolve(null), [q]);
  const usage = useLoad(() => api<Usage>(`/v1/usage${qs({ project_id: project.id })}`), [project.id]);
  const own = models.data?.items.filter((m) => m.source !== "catalogue") ?? [];
  return (
    <>
      <PageHeader title={project.name} subtitle={`${project.environment} · ${project.services.join(", ")} · ${project.clusters.map((c) => c.name).join(", ") || "serverless only"}`} />
      <ol className="mb-6 grid grid-cols-6 overflow-hidden rounded-lg border border-line bg-white text-sm" aria-label="Model lifecycle">
        {STAGES.map(([s, href], i) => (
          <li key={s} className="border-r border-line last:border-0">
            <Link href={`/p/${project.id}/${href}`} className="block h-full px-3 py-3 hover:bg-ground">
              <span className="text-xs text-muted">{i + 1}</span> <span className="font-medium text-teal underline-offset-2 hover:underline">{s}</span>
            </Link>
          </li>
        ))}
      </ol>
      <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-4">
        {can("models") && <StatTile label="Your models" value={own.length} note={`${(models.data?.items.length ?? 0) - own.length} in the catalogue`} />}
        {can(["inference", "serverless"]) && <StatTile label="Endpoints" value={endpoints.data?.items.length ?? "–"} />}
        {can("models") && <StatTile label="Fine-tuning jobs" value={jobs.data?.items.length ?? "–"} />}
        <StatTile label="This month" value={usage.data ? (usage.data.billing_mode === "contract" ? `${num(usage.data.totals.gpu_hours, 1)} GPU-h` : money(usage.data.totals.amount)) : "–"}
          note={<Link className="text-teal underline" href={`/p/${project.id}/usage`}>Usage and billing</Link>} />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <h2 className="mb-3 text-base font-semibold">Endpoints</h2>
          <ul className="space-y-2 text-sm">
            {(endpoints.data?.items ?? []).map((e) => (
              <li key={e.id} className="flex items-center justify-between gap-2">
                <Link className="text-teal underline" href={`/p/${project.id}/endpoints`}>{e.name}</Link>
                <span className="text-muted">{e.routes.map((r) => `${r.model_name} v${r.version} ${r.traffic_percent}%`).join(" · ") || "nothing deployed"}</span>
              </li>
            ))}
            {!endpoints.data?.items.length && <li className="text-muted">No endpoints.</li>}
          </ul>
        </Card>
        {can("models") && <Card>
          <h2 className="mb-3 text-base font-semibold">Recent fine-tuning jobs</h2>
          <ul className="space-y-2 text-sm">
            {(jobs.data?.items ?? []).slice(0, 5).map((j) => (
              <li key={j.id} className="flex items-center justify-between"><span>{j.base_model} · {j.gpu_count} × {j.gpu_type}</span><Badge value={j.status} /></li>
            ))}
            {!jobs.data?.items.length && <li className="text-muted">No jobs.</li>}
          </ul>
        </Card>}
      </div>
    </>
  );
}
