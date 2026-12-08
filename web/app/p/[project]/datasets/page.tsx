"use client";
import { useState } from "react";
import { api, Dataset, Page, qs } from "@/lib/api";
import { num, when } from "@/lib/format";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, ErrorBox, Field, inputCls, Loading, PageHeader, Table } from "@/components/ui";

const ACCEPT = ".jsonl,.json,.zip,.pdf,.docx,.txt,.md,.html,.htm,.csv,.tsv";

function slug(filename: string) {
  const s = filename.replace(/\.[^.]+$/, "").toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^[^a-z0-9]+/, "").slice(0, 50);
  return s.length >= 2 ? s : "dataset";
}

function Report({ d }: { d: Dataset }) {
  const v = d.validation;
  if (!v) return null;
  return (
    <div className="text-sm">
      <p><strong>{d.name}</strong>: <Badge value={d.status} /> {num(v.valid_rows)} training examples
        {Object.entries(v.shape).filter(([, n]) => n).map(([k, n]) => ` · ${num(n)} ${k}`).join("")}</p>
      {v.documents && <>
        <p className="mt-2 text-muted">{num(v.documents.words)} words read from {v.documents.files.length} file(s), cut into chunks of about 300 words.</p>
        <ul className="mt-1 max-h-48 overflow-y-auto text-xs">
          {v.documents.files.map((f) => <li key={f.file}>✓ {f.file}: {num(f.words)} words, {f.chunks} chunks{f.records ? `, ${f.records} chat records` : ""}</li>)}
          {v.documents.skipped.map((f) => <li key={f.file} className="text-red-800">✗ {f.file}: {f.reason}</li>)}
        </ul>
      </>}
      {v.error_count > 0 && <ul className="mt-2 text-xs text-red-800">{v.errors.slice(0, 10).map((e) => <li key={e.line}>line {e.line}: {e.reason}</li>)}</ul>}
    </div>
  );
}

export default function Datasets() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const { data, error, loading, reload } = useLoad(() => api<Page<Dataset>>(`/v1/datasets${q}`), [q]);
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [step, setStep] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const [last, setLast] = useState<Dataset | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [picker, setPicker] = useState(0);              // changes to clear the file input after an upload

  const upload = async () => {
    if (!file) return;
    setErr(null); setLast(null);
    try {
      const documents = !file.name.toLowerCase().endsWith(".jsonl");
      setStep("Creating the dataset…");
      const d = await api<Dataset>(`/v1/datasets${q}`, { method: "POST",
        body: JSON.stringify({ name: name || slug(file.name), format: documents ? "documents" : "jsonl", ...(documents ? { filename: file.name } : {}) }) });
      setStep(`Uploading ${num(file.size / 1048576, 1)} MB…`);
      const put = await fetch(d.upload!.url, { method: "PUT", body: file });
      if (!put.ok) throw new Error(`Upload failed: ${put.status} ${await put.text()}`);
      setStep(documents ? "Reading the documents and making training text…" : "Checking every line…");
      setLast(await api<Dataset>(`/v1/datasets/${d.id}/complete${q}`, { method: "POST" }));
      setFile(null); setName(""); setPicker(picker + 1); reload();
    } catch (e) { setErr(e); }
    setStep("");
  };

  return (
    <>
      <PageHeader title="Datasets" subtitle="Training data for fine-tuning. Validation keeps counts and line numbers, never content." />
      <ErrorBox error={error || err} />
      {can("models", "create") && <Card className="mb-6">
        <h2 className="mb-3 text-base font-semibold">Upload a dataset</h2>
        <div className="grid gap-4 md:grid-cols-[2fr_1fr_auto] md:items-end">
          <Field label="File" htmlFor="file" hint={<>A <b>.jsonl</b> of chats (<code>messages</code>, or <code>prompt</code> and <code>completion</code>), or documents:
            .pdf .docx .txt .md .html .csv .json, or a <b>.zip</b> of a whole folder. Documents become plain-text training examples.</>}>
            <input key={picker} id="file" type="file" accept={ACCEPT} className={inputCls}
              onChange={(e) => { const f = e.target.files?.[0] ?? null; setFile(f); if (f) setName(slug(f.name)); }} />
          </Field>
          <Field label="Name" htmlFor="dsname" hint="Lower case, digits, . _ -">
            <input id="dsname" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <div className="pb-5"><Button onClick={upload} disabled={!file || !!step}>{step ? "Working…" : "Upload"}</Button></div>
        </div>
        {step && <p className="mt-2 text-sm text-muted" aria-live="polite">{step}</p>}
        {last && <div className="mt-4 rounded-md bg-ground p-3"><Report d={last} /></div>}
      </Card>}
      {loading ? <Loading /> : <Table rows={data?.items ?? []} caption="Datasets" columns={[
        { label: "Dataset", render: (d) => <button className="font-medium text-teal underline" onClick={() => setOpen(open === d.id ? null : d.id)}>{d.name}</button> },
        { label: "Status", render: (d) => <Badge value={d.status} /> },
        { label: "Examples", render: (d) => d.rows === null ? "–" : num(d.rows), align: "right" },
        { label: "Size", render: (d) => d.size_bytes === null ? "–" : `${num(d.size_bytes / 1024, 1)} KB`, align: "right" },
        { label: "Source", render: (d) => d.validation?.documents ? `${d.validation.documents.files.length} document(s)` : "JSONL" },
        { label: "Created", render: (d) => when(d.created_at) },
      ]} />}
      {open && data?.items.find((d) => d.id === open) && <Card className="mt-4"><Report d={data.items.find((d) => d.id === open)!} /></Card>}
    </>
  );
}
