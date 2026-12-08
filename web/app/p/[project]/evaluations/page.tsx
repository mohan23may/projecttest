"use client";
import { api, Evaluation, Page, qs } from "@/lib/api";
import { when } from "@/lib/format";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, ErrorBox, Loading, PageHeader, Table } from "@/components/ui";

export default function Evaluations() {
  const { project } = useProject();
  const { data, error, loading } = useLoad(() => api<Page<Evaluation>>(`/v1/evaluations${qs({ project_id: project.id })}`), [project.id]);
  return (
    <>
      <PageHeader title="Evaluations" subtitle="Scores against the baseline. The gate passes when no task falls more than the allowed regression below it." />
      <ErrorBox error={error} />
      {loading ? <Loading /> : <Table rows={data?.items ?? []} caption="Evaluations" columns={[
        { label: "Suite", render: (e) => e.suite },
        { label: "Status", render: (e) => <Badge value={e.status} /> },
        { label: "Gate", render: (e) => e.gate_passed === null ? "–" : e.gate_passed ? "✓ passed" : "✗ failed" },
        { label: "Scores (candidate vs baseline)", render: (e) => e.results ? (
          <ul className="text-xs tabular">{Object.entries(e.results.tasks).map(([t, r]) => (
            <li key={t}>{t}: {r.candidate.toFixed(3)} vs {r.baseline.toFixed(3)} ({r.delta >= 0 ? "+" : ""}{r.delta.toFixed(3)}) {r.passed ? "✓" : "✗"}</li>))}</ul>) : "–" },
        { label: "Created", render: (e) => when(e.created_at) },
      ]} />}
    </>
  );
}
