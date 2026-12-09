"use client";
// Regions (C.12) and sovereign settings with assurance evidence (C.9).
import Link from "next/link";
import { useState } from "react";
import { api } from "@/lib/api";
import { when } from "@/lib/format";
import { Evidence, Regions, send, SovereigntyPolicy } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, ErrorBox, Field, inputCls, Loading, PageHeader, Section, Suggested, Table } from "@/components/ui";
import { DraftBanner } from "@/components/Assistant";
import { useDraft } from "@/lib/assistant";

export default function RegionsPage() {
  const { project, access } = useProject();
  const admin = access.is_org_admin;
  const regions = useLoad(() => api<Regions>("/v1/platform/regions"), []);
  const policies = useLoad(() => api<{ items: SovereigntyPolicy[] }>("/v1/platform/sovereignty"), []);
  const evidence = useLoad(() => admin ? api<{ items: Evidence[] }>("/v1/platform/sovereignty/evidence") : Promise.resolve(null), [admin]);
  const act = useAction(() => { policies.reload(); evidence.reload(); });
  const [cp, setCp] = useState("");
  // The assistant's draft (docs/ASSISTANT.md): the control plane region and which button it suggests; the buttons commit.
  const d = useDraft("sovereignty", (f) => { if (typeof f.control_plane_region === "string") setCp(f.control_plane_region); });
  const suggest = d.draft ? (d.draft.d.sovereign ? "Make project sovereign" : "Not sovereign") : null;
  const eligible = (regions.data?.regions ?? []).filter((r) => r.sovereign_eligible && r.status === "active");
  const mine = policies.data?.items.find((p) => p.project_id === project.id);
  const org = policies.data?.items.find((p) => p.scope === "organisation");

  const setSovereign = (sovereign: boolean) => act.run(() => api(`/v1/platform/projects/${project.id}/sovereignty`,
    send("PUT", { sovereign, control_plane_region: cp || undefined })));
  const record = () => act.run(() => api("/v1/platform/sovereignty/evidence", send("POST")));

  return (
    <>
      <PageHeader title="Regions and sovereignty" subtitle={<>Where resources run. Clusters fail over between regions from the <Link className="font-medium text-accent hover:underline" href={`/p/${project.id}/clusters`}>Clusters</Link> page.</>} />
      <ErrorBox error={regions.error || policies.error || evidence.error || act.error} />
      <Section title="Regions">
        {regions.loading ? <Loading /> : <Table rows={regions.data?.regions ?? []} caption="Regions" columns={[
          { label: "Region", render: (r) => <><p className="font-medium">{r.name}</p><code className="text-xs text-muted">{r.id}{r.id === regions.data?.default_region ? " (default)" : ""}</code></> },
          { label: "Country", render: (r) => r.country },
          { label: "Status", render: (r) => <Badge value={r.status} /> },
          { label: "Sovereign eligible", render: (r) => r.sovereign_eligible ? "yes" : "no" },
          { label: "GPU types", render: (r) => r.gpu_types.join(", ") },
        ]} />}
      </Section>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card className="mb-6">
          <h2 className="mb-3 text-base font-semibold">Sovereign settings</h2>
          {policies.loading ? <Loading /> : <dl className="mb-3 grid grid-cols-2 gap-3 text-sm">
            <div><dt className="text-xs text-muted">Organisation</dt><dd>{org ? (org.sovereign ? `sovereign, control plane ${org.control_plane_region}` : "not sovereign") : "not set"}</dd></div>
            <div><dt className="text-xs text-muted">This project</dt><dd>{mine ? (mine.sovereign ? `sovereign, control plane ${mine.control_plane_region}` : "not sovereign") : "inherits the organisation"}</dd></div>
          </dl>}
          {admin ? <>
            <DraftBanner draft={d.draft} committed={d.committed} onDismiss={d.dismiss} commit={suggest ?? "Make project sovereign"} />
            <Field label="Control plane region" htmlFor="cpr" hint="Sovereign data and control planes stay in Australian regions." suggested={d.has("control_plane_region")}>
              <select id="cpr" className={inputCls} value={cp} onChange={(e) => setCp(e.target.value)}>
                <option value="">First eligible region</option>{eligible.map((r) => <option key={r.id} value={r.id}>{r.name} ({r.id})</option>)}</select></Field>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <Button onClick={() => setSovereign(true)} disabled={act.busy}>Make project sovereign</Button>
              <Button variant="secondary" onClick={() => setSovereign(false)} disabled={act.busy}>Not sovereign</Button>
              {suggest && <Suggested text={`Suggested: ${suggest.toLowerCase()}`} />}
            </div>
          </> : <p className="text-sm text-muted">Organisation admins change these settings.</p>}
        </Card>
        {admin && <Card className="mb-6">
          <h2 className="mb-3 text-base font-semibold">Assurance evidence</h2>
          <p className="mb-3 text-sm text-muted">Records where every running resource's data and control plane are, checked against the policy.</p>
          <Button onClick={record} disabled={act.busy}>Record evidence now</Button>
        </Card>}
      </div>
      {admin && <Section title="Evidence records">
        {evidence.loading ? <Loading /> : <Table rows={[...(evidence.data?.items ?? [])].reverse()} caption="Evidence" empty="No evidence recorded yet." columns={[
          { label: "Recorded", render: (e) => `${when(e.created_at)} by ${e.created_by}` },
          { label: "Status", render: (e) => <Badge value={e.status} /> },
          { label: "Resources", render: (e) => <ul className="text-xs">{e.detail.resources.map((r) => <li key={r.id}>{r.kind} in {r.region} ({r.countries.join(", ")}) {r.compliant ? "" : "· not compliant"}</li>)}
            {!e.detail.resources.length && <li className="text-muted">No running resources.</li>}</ul> },
        ]} />}
      </Section>}
    </>
  );
}
