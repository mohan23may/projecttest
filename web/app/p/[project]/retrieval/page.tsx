"use client";
// Data and retrieval (A2.8): collections of documents, chunked and embedded, searched by similarity. Search queries
// are embedded in memory and not stored.
import { useState } from "react";
import { api, Page, qs } from "@/lib/api";
import { num, when } from "@/lib/format";
import { Collection, CollectionDoc, send } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Button, Card, ErrorBox, Field, inputCls, Loading, PageHeader, Section, Table } from "@/components/ui";

const toBase64 = async (f: Blob) => {
  const bytes = new Uint8Array(await f.arrayBuffer());
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
};

export default function Retrieval() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const cols = useLoad(() => api<Page<Collection>>(`/v1/workloads/collections${q}`), [q]);
  const act = useAction(cols.reload);
  const canCreate = can("retrieval", "create");
  const [sel, setSel] = useState("");
  const [name, setName] = useState("policies");
  const items = cols.data?.items ?? [];
  const chosen = items.find((c) => c.id === sel) ?? items[0];

  return (
    <>
      <PageHeader title="Retrieval" subtitle="Collections of your documents for retrieval-augmented generation. Text is chunked, embedded and stored per project." />
      <ErrorBox error={cols.error || act.error} />
      {canCreate && <Card className="mb-6">
        <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); act.run(async () => setSel((await api<Collection>(`/v1/workloads/collections${q}`, send("POST", { name }))).id)); }}>
          <div className="flex-1"><Field label="New collection" htmlFor="cname"><input id="cname" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field></div>
          <Button type="submit" disabled={act.busy || name.length < 2}>Create</Button>
        </form>
      </Card>}
      <Section title="Collections">
        {cols.loading ? <Loading /> : <Table rows={items} caption="Collections" empty="No collections yet." columns={[
          { label: "Collection", render: (c) => <button className={`font-medium hover:underline ${c.id === chosen?.id ? "text-ink" : "text-accent"}`} onClick={() => setSel(c.id)}>{c.name}</button> },
          { label: "Embedder", render: (c) => <span className="text-xs">{c.embedder} · {c.dims} dims</span> },
          { label: "Documents", render: (c) => c.documents, align: "right" },
          { label: "Chunks", render: (c) => c.chunks, align: "right" },
          { label: "Created", render: (c) => when(c.created_at) },
          { label: "", render: (c) => canCreate && <Button variant="danger" disabled={act.busy}
            onClick={() => act.run(() => api(`/v1/workloads/collections/${c.id}${q}`, send("DELETE")))}>Delete</Button> },
        ]} />}
      </Section>
      {chosen && <CollectionView key={chosen.id} c={chosen} onChange={cols.reload} />}
    </>
  );
}

function CollectionView({ c, onChange }: { c: Collection; onChange: () => void }) {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const base = `/v1/workloads/collections/${c.id}`;
  const docs = useLoad(() => api<Page<CollectionDoc>>(`${base}/documents${q}`), [base, q]);
  const act = useAction(() => { docs.reload(); onChange(); });
  const [file, setFile] = useState<File | null>(null);
  const [text, setText] = useState("International transfers cost $10 and most arrive within 1 to 3 business days. A scheduled payment can be cancelled any time before its due date.");
  const [query, setQuery] = useState("How long do refunds take?");
  const [hits, setHits] = useState<{ chunk_id: string; document_id: string; score: number; text?: string }[] | null>(null);

  const ingest = () => act.run(async () => {
    const blob = file ?? new Blob([text], { type: "text/plain" });
    await api(`${base}/documents${q}`, send("POST", { filename: file?.name ?? "note.txt", content_base64: await toBase64(blob) }));
    setFile(null);
  });
  const search = () => act.run(async () => {
    const r = await api<{ results: { chunk_id: string; document_id: string; score: number }[] }>(`${base}/search${q}`, send("POST", { query, top_k: 5 }));
    setHits(await Promise.all(r.results.map(async (h) => ({ ...h, text: (await api<{ text: string }>(`${base}/chunks/${h.chunk_id}${q}`)).text }))));
  });
  const docName = (id: string) => docs.data?.items.find((d) => d.id === id)?.filename ?? id.slice(0, 8);

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Section title={`Documents in ${c.name}`}>
        <ErrorBox error={docs.error || act.error} />
        {can("retrieval", "create") && <Card className="mb-3">
          <Field label="Text to ingest" htmlFor="dtext" hint="Or choose a file: text, Markdown, PDF, DOCX, HTML or JSON.">
            <textarea id="dtext" rows={3} className={inputCls} value={text} onChange={(e) => setText(e.target.value)} disabled={!!file} /></Field>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <input aria-label="Document file" type="file" className="text-sm" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
            <Button onClick={ingest} disabled={act.busy || (!file && !text.trim())}>Ingest</Button>
          </div>
        </Card>}
        {docs.loading ? <Loading /> : <Table rows={docs.data?.items ?? []} caption="Documents" empty="No documents in this collection." columns={[
          { label: "File", render: (d) => d.filename }, { label: "Size", render: (d) => `${num(d.size_bytes)} B`, align: "right" },
          { label: "Chunks", render: (d) => d.chunks, align: "right" }, { label: "Added", render: (d) => when(d.created_at) },
          { label: "", render: (d) => can("retrieval", "create") && <Button variant="danger" disabled={act.busy}
            onClick={() => act.run(() => api(`${base}/documents/${d.id}${q}`, send("DELETE")))}>Remove</Button> },
        ]} />}
      </Section>
      <Section title="Search">
        <Card>
          {can("retrieval", "use") ? <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); search(); }}>
            <label className="sr-only" htmlFor="squery">Query</label>
            <input id="squery" className="flex-1 rounded-md border border-line px-2 py-1.5 text-sm" value={query} onChange={(e) => setQuery(e.target.value)} />
            <Button type="submit" disabled={act.busy || !query.trim()}>Search</Button>
          </form> : <p className="text-sm text-muted">Your role does not include searching this collection.</p>}
          {hits && (hits.length ? <ol className="mt-3 space-y-2 text-sm">{hits.map((h) => <li key={h.chunk_id} className="rounded-md border border-line p-2">
            <p className="text-xs text-muted">{docName(h.document_id)} · score {h.score.toFixed(3)}</p><p>{h.text}</p></li>)}</ol>
            : <p className="mt-3 text-sm text-muted">No matches.</p>)}
        </Card>
      </Section>
    </div>
  );
}
