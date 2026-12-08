"use client";
// The project's fine-tunes. Reading a fine-tune moves it forward, so unfinished ones are read one by one.
import { useRouter } from "next/navigation";
import { api, Page, qs } from "@/lib/api";
import { money, when } from "@/lib/format";
import { FineTuneDetail, METHOD_SHORT, OBJECTIVE_SHORT } from "@/lib/finetune";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, EmptyState, ErrorBox, LinkButton, Loading, Table } from "@/components/ui";

export const FT_DONE = ["promoted", "rejected", "training_failed", "training_cancelled", "evaluation_failed", "ready_to_promote"];

export async function loadFineTunes(projectId: string): Promise<FineTuneDetail[]> {
  const q = qs({ project_id: projectId });
  const items = (await api<Page<FineTuneDetail>>(`/v1/workloads/fine-tunes${q}`)).items;
  return Promise.all(items.map((f) => FT_DONE.includes(f.status) ? f : api<FineTuneDetail>(`/v1/workloads/fine-tunes/${f.id}${q}`)));
}

export default function FineTuneList() {
  const { project } = useProject();
  const router = useRouter();
  const list = useLoad(() => loadFineTunes(project.id), [project.id]);
  const newHref = `/p/${project.id}/fine-tune?tab=new`;
  if (list.loading && !list.data) return <Loading />;
  return (
    <>
      <ErrorBox error={list.error} />
      <div className="mb-3 flex justify-end gap-2">
        <Button variant="secondary" onClick={list.reload}>Refresh</Button>
        <LinkButton href={newHref} icon="plus">New fine-tune</LinkButton>
      </div>
      {!list.data?.length ? <EmptyState icon="tune" title="No fine-tunes yet" text="Pick an objective, a base model and a dataset; the estimate is shown before you launch."
        action={<LinkButton href={newHref}>New fine-tune</LinkButton>} /> :
      <Table rows={list.data} caption="Fine-tunes" maxColumns={6} onRowClick={(f) => router.push(`/p/${project.id}/fine-tune/${f.id}`)} columns={[
        { label: "Model", render: (f) => <><p className="font-medium text-ink">{f.output_model_name ?? "–"}</p>
          <p className="text-xs text-muted">{OBJECTIVE_SHORT[f.objective] ?? f.objective} · {METHOD_SHORT[f.method] ?? f.method} · from {f.base_model}</p></> },
        { label: "Status", render: (f) => <Badge value={f.status} /> },
        { label: "Progress", render: (f) => f.progress.percent === null ? "–"
          : <span className="tabular">{f.progress.step} / {f.progress.total_steps} steps</span> },
        { label: "GPUs", render: (f) => `${f.training_job.gpu_count} × ${f.training_job.gpu_type}` },
        { label: "Cost so far", render: (f) => <span className="tabular">{money(f.cost.amount, f.cost.currency)}</span> },
        { label: "Started", render: (f) => when(f.created_at) },
      ]} />}
    </>
  );
}
