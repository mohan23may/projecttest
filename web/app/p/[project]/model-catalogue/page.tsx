"use client";
// Model catalogue with licence and provenance (A1.6): only models with an approved licence are deployed or served.
import { api, qs } from "@/lib/api";
import { InferenceCatalogue } from "@/lib/platform";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, ErrorBox, Loading, PageHeader, Section, Table } from "@/components/ui";

export default function ModelCatalogue() {
  const { project } = useProject();
  const q = qs({ project_id: project.id });
  const cat = useLoad(() => api<InferenceCatalogue>(`/v1/inference/catalogue${q}`), [q]);
  return (
    <>
      <PageHeader title="Model catalogue" subtitle="Licence and provenance of every model. A model without an approved licence is neither deployed nor served." />
      <ErrorBox error={cat.error} />
      <Section title="Catalogue models">
        {cat.loading ? <Loading /> : <Table rows={cat.data?.items ?? []} caption="Catalogue models" empty="The catalogue is empty." columns={[
          { label: "Model", render: (m) => <><code className="text-xs font-semibold">{m.name}</code><p className="text-xs text-muted">{m.source_repo}</p></> },
          { label: "Licence", render: (m) => m.licence_id },
          { label: "Approved", render: (m) => <Badge value={m.licence_approved ? "approved" : "rejected"} /> },
          { label: "Card", render: (m) => <span className="text-xs">{Object.entries(m.model_card ?? {}).map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : String(v)}`).join(" · ")}</span> },
          { label: "Serverless", render: (m) => m.serverless ? "yes" : "–" },
        ]} />}
      </Section>
      <Section title="This project's models">
        {cat.loading ? <Loading /> : <Table rows={cat.data?.project_models ?? []} caption="Project models" empty="No models of your own in this project." columns={[
          { label: "Model", render: (m) => <><p className="font-medium">{m.name}</p><p className="text-xs text-muted">{m.base_model ? `from ${m.base_model}` : m.source}</p></> },
          { label: "Licence", render: (m) => m.licence_id ?? "–" },
          { label: "Basis", render: (m) => <code className="text-xs">{m.basis}</code> },
          { label: "Gate", render: (m) => <Badge value={m.approved ? "approved" : "rejected"} /> },
        ]} />}
      </Section>
    </>
  );
}
