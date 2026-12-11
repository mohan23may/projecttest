"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { api, Evaluation, Model, Page, qs, Version } from "@/lib/api";
import { when } from "@/lib/format";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { useUser } from "@/lib/useUser";
import { Badge, Button, ErrorBox, Loading, PageHeader, Table } from "@/components/ui";

export default function Models() {
  const { project, can } = useProject();
  const me = useUser();
  // Approve and reject are decisions: `manage` (project and organisation admins), and never by the version's author
  // (separation of duties, routers/models.py). Archive and evaluate need `create`.
  const decide = can("models", "manage");
  const [open, setOpen] = useState<string | null>(null);
  const [opened, setOpened] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const q = { project_id: project.id };
  const { data, error, loading, reload } = useLoad(() => api<Page<Model>>(`/v1/models${qs({ ...q, limit: 100 })}`), [project.id]);
  // Open the newest fine-tuned model, so a finished job's version is in view.
  const first = data?.items.find((m) => m.source !== "catalogue")?.id;
  useEffect(() => { if (first && !opened) { setOpened(true); setOpen(first); } }, [first, opened]);
  const versions = useLoad(() => open ? api<Page<Version>>(`/v1/models/${open}/versions${qs(q)}`) : Promise.resolve(null), [open]);
  const evals = useLoad(() => api<Page<Evaluation>>(`/v1/evaluations${qs({ ...q, limit: 100 })}`), [project.id]);
  const lastEval = (vid: string) => evals.data?.items.find((e) => e.model_version_id === vid);
  const evaluate = async (id: string) => {
    try {
      await api(`/v1/evaluations${qs(q)}`, { method: "POST", body: JSON.stringify({ model_version_id: id }) });
      setErr(null); evals.reload();
      const poll = async (n: number) => {           // the evaluation takes a few seconds; refresh until it ends
        const page = await api<Page<Evaluation>>(`/v1/evaluations${qs({ ...q, limit: 100 })}`);
        const e = page.items.find((x) => x.model_version_id === id);
        if (e && ["succeeded", "failed"].includes(e.status)) { evals.reload(); return; }
        if (n > 0) setTimeout(() => poll(n - 1), 1500);
      };
      poll(40);
    } catch (e) { setErr(e); }
  };
  const stage = async (id: string, action: string) => {
    try { await api(`/v1/model-versions/${id}/${action}${qs(q)}`, { method: "POST" }); setErr(null); versions.reload(); reload(); }
    catch (e) { setErr(e); }
  };
  return (
    <>
      <PageHeader title="Models" subtitle="Catalogue models are shared; your models belong to this project. A tuned version is evaluated, then approved." />
      <ErrorBox error={error || err} />
      {loading ? <Loading /> : (
        <Table rows={data?.items ?? []} caption="Models" columns={[
          { label: "Model", render: (m) => <button className="font-medium text-accent hover:underline" onClick={() => setOpen(open === m.id ? null : m.id)}>{m.name}</button> },
          { label: "Source", render: (m) => m.source.replace("_", "-") },
          { label: "Base", render: (m) => <span className="text-muted">{m.base_model ?? "–"}</span> },
          { label: "Latest version", render: (m) => m.latest_version ? <>v{m.latest_version.version} <Badge value={m.latest_version.stage} /></> : "–" },
          { label: "Licence", render: (m) => m.license ?? "–" },
        ]} />
      )}
      {open && versions.data && (
        <section className="mt-6">
          <h2 className="mb-2 text-base font-semibold">Versions of {data?.items.find((m) => m.id === open)?.name}</h2>
          <Table rows={versions.data.items} caption="Versions" columns={[
            { label: "Version", render: (v) => `v${v.version}` },
            { label: "Stage", render: (v) => <Badge value={v.stage} /> },
            { label: "Kind", render: (v) => v.kind },
            { label: "Artifact", render: (v) => <code className="text-xs">{v.artifact_uri}</code> },
            { label: "Registered", render: (v) => `${when(v.created_at)} by ${v.created_by}` },
            { label: "Evaluation", render: (v) => { const e = lastEval(v.id); return e ? <><Badge value={e.status} />
              {e.gate_passed !== null && <span className="ml-1 text-xs">{e.gate_passed ? "gate passed" : "gate failed"}</span>}
              <Link className="ml-1 text-xs font-medium text-accent hover:underline" href={`/p/${project.id}/evaluations`}>scores</Link></> : "–"; } },
            { label: "", render: (v) => (can("models", "create") || decide) && (
              <div className="flex flex-wrap items-center gap-2" data-testid={`version-actions-${v.version}`}>
                {can("models", "create") && v.stage === "candidate" && <Button variant="secondary" onClick={() => evaluate(v.id)}>Evaluate</Button>}
                {decide && v.created_by !== me && v.stage === "candidate" &&
                  <span data-testid="version-approve"><Button variant="secondary" onClick={() => stage(v.id, "approve")}>Approve</Button></span>}
                {decide && ["candidate", "approved"].includes(v.stage) &&
                  <span data-testid="version-reject"><Button variant="secondary" onClick={() => stage(v.id, "reject")}>Reject</Button></span>}
                {can("models", "create") && ["approved", "rejected", "candidate"].includes(v.stage) &&
                  <Button variant="secondary" onClick={() => stage(v.id, "archive")}>Archive</Button>}
                {decide && v.created_by === me && v.stage === "candidate" &&
                  <span className="text-xs text-muted" data-testid="version-own">You registered this version: another project admin approves it.</span>}
              </div>) },
          ]} />
        </section>
      )}
    </>
  );
}
