"use client";
import { api, Dataset, Page, qs } from "@/lib/api";
import { num, when } from "@/lib/format";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, ErrorBox, Loading, PageHeader, Table } from "@/components/ui";

export default function Datasets() {
  const { project } = useProject();
  const { data, error, loading } = useLoad(() => api<Page<Dataset>>(`/v1/datasets${qs({ project_id: project.id })}`), [project.id]);
  return (
    <>
      <PageHeader title="Datasets" subtitle="JSONL with `messages`, or `prompt` and `completion`. Validation keeps counts and line numbers, never content." />
      <ErrorBox error={error} />
      {loading ? <Loading /> : <Table rows={data?.items ?? []} caption="Datasets" columns={[
        { label: "Dataset", render: (d) => d.name },
        { label: "Status", render: (d) => <Badge value={d.status} /> },
        { label: "Rows", render: (d) => d.rows === null ? "–" : num(d.rows), align: "right" },
        { label: "Size", render: (d) => d.size_bytes === null ? "–" : `${num(d.size_bytes / 1024, 1)} KB`, align: "right" },
        { label: "Created", render: (d) => when(d.created_at) },
      ]} />}
    </>
  );
}
