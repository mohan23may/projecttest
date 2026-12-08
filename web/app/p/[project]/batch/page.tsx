"use client";
// Batch inference (A1.9) through the OpenAI-shaped data plane: upload a JSONL file, create a batch, follow its status
// and download the output. The data plane takes an API key, not the console sign-in: the key typed here stays in
// this page's memory only and is never stored.
import { useState } from "react";
import { API_URL, ApiError } from "@/lib/api";
import { when } from "@/lib/format";
import { Batch } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, ErrorBox, Field, inputCls, Loading, Note, PageHeader, Progress, Section, Table } from "@/components/ui";

const SAMPLE = [
  { custom_id: "q1", method: "POST", url: "/v1/chat/completions", body: { model: "llama-3.1-8b-instruct", messages: [{ role: "user", content: "Summarise our refund policy." }] } },
  { custom_id: "q2", method: "POST", url: "/v1/chat/completions", body: { model: "llama-3.1-8b-instruct", messages: [{ role: "user", content: "List three opening-hours questions." }] } },
].map((l) => JSON.stringify(l)).join("\n");

async function gateway<T>(key: string, path: string, init?: RequestInit, raw = false): Promise<T> {
  const res = await fetch(`${API_URL}/v1/inference${path}`, { ...init, headers: { Authorization: `Bearer ${key}`,
    ...(init?.body && !(init.body instanceof FormData) ? { "Content-Type": "application/json" } : {}) } });
  if (!res.ok) {
    let code = "error", message = res.statusText;
    try { const b = await res.json(); code = b.error?.code ?? b.error?.type ?? code; message = b.error?.message ?? message; } catch { /* not JSON */ }
    throw new ApiError(res.status, code, message);
  }
  return (raw ? await res.text() : await res.json()) as T;
}

export default function BatchPage() {
  const [key, setKey] = useState("");
  const [draft, setDraft] = useState("");
  return (
    <>
      <PageHeader title="Batch" subtitle="Files of requests run on spare capacity within 24 hours, at the batch price. Same shape as the OpenAI Batch API." />
      {!key ? <Card className="max-w-xl">
        <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); if (draft) { setKey(draft); setDraft(""); } }}>
          <div className="flex-1"><Field label="API key" htmlFor="bkey" hint="Batches belong to the key's project. The key stays in this page only; reload to forget it.">
            <input id="bkey" type="password" autoComplete="off" className={inputCls} value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="sk-…" /></Field></div>
          <Button type="submit" disabled={!draft}>Use key</Button>
        </form>
      </Card> : <Batches apiKey={key} onForget={() => setKey("")} />}
    </>
  );
}

function Batches({ apiKey, onForget }: { apiKey: string; onForget: () => void }) {
  const list = useLoad(() => gateway<{ data: Batch[] }>(apiKey, "/batches"), [apiKey]);
  const act = useAction(list.reload);
  const [text, setText] = useState(SAMPLE);
  const [file, setFile] = useState<File | null>(null);
  const [output, setOutput] = useState<string | null>(null);

  const submit = () => act.run(async () => {
    const form = new FormData();
    form.append("purpose", "batch");
    form.append("file", file ?? new Blob([text], { type: "application/jsonl" }), file?.name ?? "batch.jsonl");
    const f = await gateway<{ id: string }>(apiKey, "/files", { method: "POST", body: form });
    await gateway(apiKey, "/batches", { method: "POST", body: JSON.stringify({ input_file_id: f.id, endpoint: "/v1/chat/completions", completion_window: "24h" }) });
  });
  const show = (id: string) => act.run(async () => setOutput(await gateway<string>(apiKey, `/files/${id}/content`, undefined, true)));

  return (
    <>
      <ErrorBox error={list.error || act.error} />
      <Card className="mb-6">
        <div className="mb-3 flex items-center justify-between"><h2 className="text-base font-semibold">New batch</h2>
          <Button variant="secondary" onClick={onForget}>Forget key</Button></div>
        <Field label="Requests (JSONL, one per line)" htmlFor="bjsonl" hint="Each line: custom_id, method POST, url /v1/chat/completions, body with a model. Or choose a file instead.">
          <textarea id="bjsonl" rows={4} className={`${inputCls} font-mono text-xs`} value={text} onChange={(e) => setText(e.target.value)} disabled={!!file} /></Field>
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <label className="text-sm" htmlFor="bfile">File</label>
          <input id="bfile" type="file" accept=".jsonl,application/jsonl" className="text-sm" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          <Button onClick={submit} disabled={act.busy || (!file && !text.trim())}>Upload and start batch</Button>
          <Button variant="secondary" onClick={list.reload}>Refresh</Button>
        </div>
      </Card>
      <Section title="Batches">
        {list.loading ? <Loading /> : <Table rows={list.data?.data ?? []} caption="Batches" empty="No batches for this key's project yet." columns={[
          { label: "Batch", render: (b) => <><code className="text-xs">{b.id}</code><p className="text-xs text-muted">{b.endpoint}</p></> },
          { label: "Created", render: (b) => when(new Date(b.created_at * 1000).toISOString()) },
          { label: "Status", render: (b) => <Badge value={b.status} /> },
          { label: "Progress", render: (b) => <div className="min-w-40"><Progress value={b.request_counts.total ? 100 * (b.request_counts.completed + b.request_counts.failed) / b.request_counts.total : 0}
            label={`${b.request_counts.completed} done, ${b.request_counts.failed} failed of ${b.request_counts.total}`} /></div> },
          { label: "", render: (b) => <div className="flex gap-1.5">
            {b.output_file_id && <Button variant="secondary" onClick={() => show(b.output_file_id!)}>Output</Button>}
            {b.error_file_id && <Button variant="secondary" onClick={() => show(b.error_file_id!)}>Errors</Button>}
            {["validating", "in_progress"].includes(b.status) && <Button variant="danger" disabled={act.busy}
              onClick={() => act.run(() => gateway(apiKey, `/batches/${b.id}/cancel`, { method: "POST" }))}>Cancel</Button>}</div> },
        ]} />}
      </Section>
      {output !== null && <Section title="File content"><pre className="max-h-72 overflow-auto rounded-md bg-ink px-4 py-3 text-xs text-white">{output}</pre></Section>}
      <Note>The output is read from object storage by the API for this request only; the console keeps no copy.</Note>
    </>
  );
}
