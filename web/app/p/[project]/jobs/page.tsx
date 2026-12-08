"use client";
import { api, Job, Page, qs } from "@/lib/api";
import { num, when } from "@/lib/format";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, ErrorBox, Loading, PageHeader, Table } from "@/components/ui";

export default function Jobs() {
  const { project } = useProject();
  const { data, error, loading } = useLoad(() => api<Page<Job>>(`/v1/training-jobs${qs({ project_id: project.id })}`), [project.id]);
  return (
    <>
      <PageHeader title="Fine-tuning jobs" subtitle="LoRA jobs. A job that succeeds registers one candidate version with its dataset and job as lineage." />
      <ErrorBox error={error} />
      {loading ? <Loading /> : <Table rows={data?.items ?? []} caption="Fine-tuning jobs" columns={[
        { label: "Job", render: (j) => <code className="text-xs">{j.id.slice(0, 8)}</code> },
        { label: "Base model", render: (j) => j.base_model },
        { label: "GPUs", render: (j) => `${j.gpu_count} × ${j.gpu_type}` },
        { label: "Status", render: (j) => <><Badge value={j.status} />{j.message && <p className="mt-1 text-xs text-muted">{j.message}</p>}</> },
        { label: "GPU-seconds", render: (j) => num(j.gpu_seconds), align: "right" },
        { label: "Version", render: (j) => j.model_version_id ? "registered" : "–" },
        { label: "Created", render: (j) => when(j.created_at) },
      ]} />}
    </>
  );
}
