"use client";
// Confidential AI enclaves with attestation (C.13). The API answers `not_available` until the partner's general
// availability; the screen then says so instead of showing an error.
import { useState } from "react";
import { api, ApiError, qs } from "@/lib/api";
import { when } from "@/lib/format";
import { Enclave, send } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, Code, ErrorBox, Field, inputCls, Loading, PageHeader, Table } from "@/components/ui";

export default function Confidential() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const list = useLoad(() => api<{ items: Enclave[] }>(`/v1/platform/enclaves${q}`), [q]);
  const act = useAction(list.reload);
  const [name, setName] = useState("secure-infer");
  const [evidence, setEvidence] = useState<unknown>(null);
  const notAvailable = list.error instanceof ApiError && list.error.code === "not_available";
  const canCreate = can("confidential_ai", "create");

  const attest = (e: Enclave) => act.run(async () => {
    const nonce = Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
    setEvidence(await api(`/v1/platform/enclaves/${e.id}/attestation${qs({ project_id: project.id, nonce })}`));
  });

  return (
    <>
      <PageHeader title="Confidential AI" subtitle="GPU enclaves with attestation evidence bound to your nonce. The evidence is not stored." />
      {notAvailable ? (
        <Card className="max-w-2xl">
          <p className="mb-2"><Badge value="not_available" /></p>
          <p className="text-sm">{(list.error as ApiError).message}.</p>
          <p className="mt-2 text-sm text-muted">The service is in your plan and enabled in this project. It opens here when the platform turns it on.</p>
        </Card>
      ) : <>
        <ErrorBox error={list.error || act.error} />
        {canCreate && <Card className="mb-6">
          <div className="flex items-end gap-2">
            <div className="flex-1"><Field label="Enclave name" htmlFor="ename"><input id="ename" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field></div>
            <Button disabled={act.busy || name.length < 2} onClick={() => act.run(() => api(`/v1/platform/enclaves${q}`, send("POST", { name })))}>Create enclave</Button>
          </div>
        </Card>}
        {list.loading ? <Loading /> : <Table rows={list.data?.items ?? []} caption="Enclaves" empty="No enclaves." columns={[
          { label: "Enclave", render: (e) => e.name },
          { label: "SKU", render: (e) => <code className="text-xs">{e.sku_id}</code> },
          { label: "Region", render: (e) => e.region },
          { label: "Status", render: (e) => <Badge value={e.status} /> },
          { label: "Created", render: (e) => when(e.created_at) },
          { label: "", render: (e) => e.status === "running" && <div className="flex gap-1.5">
            <Button variant="secondary" disabled={act.busy} onClick={() => attest(e)}>Attest</Button>
            {canCreate && <Button variant="danger" disabled={act.busy} onClick={() => act.run(() => api(`/v1/platform/enclaves/${e.id}${q}`, send("DELETE")))}>Delete</Button>}</div> },
        ]} />}
        {evidence !== null && <div className="mt-4"><Code>{JSON.stringify(evidence, null, 2)}</Code></div>}
      </>}
    </>
  );
}
