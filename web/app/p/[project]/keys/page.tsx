"use client";
import { useState } from "react";
import { api, ApiKey, Page, qs } from "@/lib/api";
import { when } from "@/lib/format";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, ErrorBox, Loading, PageHeader, Table } from "@/components/ui";

export default function Keys() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const { data, error, loading, reload } = useLoad(() => api<Page<ApiKey>>(`/v1/api-keys${q}`), [q]);
  const [name, setName] = useState("");
  const [secret, setSecret] = useState<string | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const create = async () => {
    try { const k = await api<ApiKey & { secret: string }>(`/v1/api-keys${q}`, { method: "POST", body: JSON.stringify({ name }) });
      setSecret(k.secret); setName(""); setErr(null); reload(); } catch (e) { setErr(e); }
  };
  const revoke = async (id: string) => {
    try { await api(`/v1/api-keys/${id}${q}`, { method: "DELETE" }); reload(); } catch (e) { setErr(e); }
  };
  const canCreate = can(["inference", "serverless"], "create");
  return (
    <>
      <PageHeader title="API keys" subtitle="Keys live in the gateway. The console keeps only the name and last four characters." />
      <ErrorBox error={error || err} />
      {canCreate && <Card className="mb-4">
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (name) create(); }}>
          <label className="sr-only" htmlFor="kn">Key name</label>
          <input id="kn" value={name} onChange={(e) => setName(e.target.value)} placeholder="Key name, e.g. web-app" className="flex-1 rounded-md border border-line px-3 py-1.5 text-sm" />
          <Button type="submit">Create key</Button>
        </form>
        {secret && <p className="mt-3 rounded-md bg-amber-50 p-3 text-sm">Copy it now; it is not shown again: <code className="break-all font-semibold">{secret}</code></p>}
      </Card>}
      {loading ? <Loading /> : <Table rows={data?.items ?? []} caption="API keys" columns={[
        { label: "Name", render: (k) => k.name },
        { label: "Key", render: (k) => <code>…{k.last_four}</code> },
        { label: "Created", render: (k) => `${when(k.created_at)} by ${k.created_by}` },
        { label: "Status", render: (k) => <Badge value={k.revoked_at ? "revoked" : "active"} /> },
        { label: "", render: (k) => !k.revoked_at && <Button variant="danger" onClick={() => revoke(k.id)}>Revoke</Button> },
      ]} />}
    </>
  );
}
