"use client";
import { useState } from "react";
import { api, Dataset, Page, qs } from "@/lib/api";
import { num, when } from "@/lib/format";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, EmptyState, ErrorBox, Field, inputCls, Loading, PageHeader, Segmented, SideSheet, Suggested, Table } from "@/components/ui";
import { DraftBanner } from "@/components/Assistant";
import { useDraft } from "@/lib/assistant";
import { Icon } from "@/components/icons";

const ACCEPT = ".jsonl,.json,.zip,.pdf,.docx,.txt,.md,.html,.htm,.csv,.tsv";

function slug(filename: string) {
  const s = filename.replace(/\.[^.]+$/, "").toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^[^a-z0-9]+/, "").slice(0, 50);
  return s.length >= 2 ? s : "dataset";
}

function Report({ d }: { d: Dataset }) {
  const v = d.validation;
  if (!v) return null;
  return (
    <div className="text-[13px]">
      <div className="flex flex-wrap items-center gap-2"><Badge value={d.status} /><span className="font-medium text-ink">{num(v.valid_rows)} training examples</span>
        <span className="text-muted">{Object.entries(v.shape).filter(([, n]) => n).map(([k, n]) => `${num(n)} ${k}`).join(" · ")}</span></div>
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
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState<Dataset | null>(null);
  const canCreate = can("models", "create");
  // The assistant's draft (docs/ASSISTANT.md) opens the sheet filled in; Upload or Register dataset commits.
  const d = useDraft("dataset", () => setAdding(true));
  return (
    <>
      <PageHeader title="Datasets" subtitle="Training data for fine-tuning. Validation keeps counts and line numbers, never content."
        actions={canCreate && <Button icon="upload" onClick={() => setAdding(true)}>Add dataset</Button>} />
      <ErrorBox error={error} />
      {loading ? <Loading /> : <Table rows={data?.items ?? []} caption="Datasets" onRowClick={setOpen} maxColumns={6}
        empty={<EmptyState icon="data" title="No datasets yet" text="Upload chat examples as JSONL, or documents (PDF, Word, text, a zip of a folder) that become training text."
          action={canCreate ? <Button icon="upload" onClick={() => setAdding(true)}>Upload dataset</Button> : undefined} />}
        columns={[
          { label: "Dataset", render: (d) => <><p className="font-medium text-ink">{d.name}</p><p className="text-xs text-muted">{when(d.created_at)}</p></> },
          { label: "Status", render: (d) => <Badge value={d.status} /> },
          { label: "Classification", render: (d) => <Badge value={d.classification ?? "internal"} tone={["confidential", "restricted"].includes(d.classification ?? "") ? "warn" : "neutral"} /> },
          { label: "Examples", render: (d) => d.rows === null ? "–" : num(d.rows), align: "right" },
          { label: "Size", render: (d) => d.size_bytes === null ? "–" : `${num(d.size_bytes / 1024, 1)} KB`, align: "right" },
          { label: "Source", render: (d) => d.validation?.documents ? `${d.validation.documents.files.length} document${d.validation.documents.files.length === 1 ? "" : "s"}` : "JSONL chats" },
        ]} />}
      {open && <SideSheet title={open.name} subtitle="Validation report" onClose={() => setOpen(null)}><Report d={open} /></SideSheet>}
      {adding && <UploadSheet d={d} waiting={(data?.items ?? []).filter((x) => x.status === "awaiting_upload")} onClose={() => setAdding(false)} onDone={reload} />}
    </>
  );
}

const CLASSIFICATIONS = [["public", "Public"], ["internal", "Internal"], ["confidential", "Confidential"], ["restricted", "Restricted"]];
type Draft = ReturnType<typeof useDraft>;

type Mode = "upload" | "import" | "complete";

// `waiting`: datasets registered without their file yet. "Finish an upload" checks the file put at such a dataset's
// location (POST /datasets/{id}/complete), so a dataset waiting for its data is completed rather than registered twice.
function UploadSheet({ onClose, onDone, d, waiting }: { onClose: () => void; onDone: () => void; d: Draft; waiting: Dataset[] }) {
  const { project } = useProject();
  const q = qs({ project_id: project.id });
  const f = d.draft?.d ?? {};
  // The draft names the dataset to finish; the list may still be loading when the draft opens the sheet.
  const drafted: Dataset | null = f.mode === "complete" && typeof f.dataset_id === "string"
    ? { id: f.dataset_id, name: String(f.name ?? ""), uri: String(f.uri ?? ""), status: "awaiting_upload", format: "jsonl", rows: null,
        size_bytes: null, created_at: "", validation: null }
    : null;
  const choices = waiting.length ? waiting : drafted ? [drafted] : [];
  const [mode, setMode] = useState<Mode>(f.mode === "import" ? "import" : drafted ? "complete" : "upload");
  const [target, setTarget] = useState<string>(drafted?.id ?? "");
  const pending = choices.find((x) => x.id === target) ?? choices[0] ?? null;
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState(typeof f.name === "string" ? f.name : "");
  const [uri, setUri] = useState(typeof f.uri === "string" ? f.uri : "");
  const [classification, setClassification] = useState(typeof f.classification === "string" ? f.classification : "internal");
  const [step, setStep] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const [last, setLast] = useState<Dataset | null>(null);
  // Import: the data already sits under the project's prefix in object storage (VAST S3); it is validated in place.
  const register = async () => {
    setErr(null); setLast(null);
    try {
      setStep("Registering the dataset…");
      const ds = await api<Dataset>(`/v1/datasets${q}`, { method: "POST", body: JSON.stringify({ name, format: "jsonl", uri, classification }) });
      setStep("Checking every line…");
      setLast(await api<Dataset>(`/v1/datasets/${ds.id}/complete${q}`, { method: "POST" }));
      onDone();
    } catch (e) { setErr(e); }
    setStep("");
  };
  // Finish: the file is already at the dataset's location in object storage; check it in place.
  const check = async () => {
    if (!pending) return;
    setErr(null); setLast(null);
    try {
      setStep("Checking every line…");
      setLast(await api<Dataset>(`/v1/datasets/${pending.id}/complete${q}`, { method: "POST" }));
      onDone();
    } catch (e) { setErr(e); }
    setStep("");
  };
  const upload = async () => {
    if (!file) return;
    setErr(null); setLast(null);
    try {
      const documents = !file.name.toLowerCase().endsWith(".jsonl");
      setStep("Creating the dataset…");
      const d = await api<Dataset>(`/v1/datasets${q}`, { method: "POST",
        body: JSON.stringify({ name: name || slug(file.name), format: documents ? "documents" : "jsonl", classification, ...(documents ? { filename: file.name } : {}) }) });
      setStep(`Uploading ${num(file.size / 1048576, 1)} MB…`);
      const put = await fetch(d.upload!.url, { method: "PUT", body: file });
      if (!put.ok) throw new Error(`Upload failed: ${put.status} ${await put.text()}`);
      setStep(documents ? "Reading the documents and making training text…" : "Checking every line…");
      setLast(await api<Dataset>(`/v1/datasets/${d.id}/complete${q}`, { method: "POST" }));
      setFile(null); onDone();
    } catch (e) { setErr(e); }
    setStep("");
  };
  return (
    <SideSheet title="Add a dataset" subtitle="Validated when it arrives; only counts and line numbers are kept." onClose={onClose}
      footer={<div className="flex justify-end gap-2">{last ? <Button onClick={onClose}>Done</Button> : <>
        <Button variant="secondary" onClick={onClose}>Cancel</Button>
        {mode === "upload" ? <Button icon="upload" onClick={upload} disabled={!file || !!step}>{step ? "Working…" : "Upload"}</Button>
          : mode === "complete" ? <Button onClick={check} disabled={!pending || !!step}>{step ? "Working…" : "Check upload"}</Button>
          : <Button onClick={register} disabled={!uri || name.length < 2 || !!step}>{step ? "Working…" : "Register dataset"}</Button>}</>}</div>}>
      <ErrorBox error={err} />
      {last ? <Report d={last} /> : <div className="space-y-4" id="dataset-create">
        <DraftBanner draft={d.draft} committed={d.committed} onDismiss={d.dismiss} commit={mode === "upload" ? "Upload" : mode === "complete" ? "Check upload" : "Register dataset"} />
        <Segmented label="Source" value={mode} onChange={setMode} options={[{ key: "upload" as Mode, label: "Upload a file" }, { key: "import" as Mode, label: "From object storage (VAST S3)" },
          ...(choices.length ? [{ key: "complete" as Mode, label: "Finish an upload" }] : [])]} />
        {d.has("mode") && <Suggested text={`Suggested: ${mode === "import" ? "register from object storage" : mode === "complete" ? "finish the dataset already registered" : "upload a file"}`} />}
        {mode === "complete" ? (
          <div className="space-y-3">
            <Field label="Dataset waiting for its file" htmlFor="dswait" suggested={d.has("dataset_id")}>
              <select id="dswait" className={inputCls} value={pending?.id ?? ""} onChange={(e) => setTarget(e.target.value)}>
                {choices.map((x) => <option key={x.id} value={x.id}>{x.name}{x.classification ? ` (${x.classification})` : ""}</option>)}</select></Field>
            {pending && <div className="rounded-lg border border-line bg-slate-50 px-3 py-2.5 text-xs leading-5 text-body">
              <p>Put the JSONL file at this location in the project&apos;s object storage (VAST S3), then press <strong>Check upload</strong>. The name and classification already recorded are kept.</p>
              <code className="mt-1 block break-all font-mono text-[11px] text-ink" data-testid="dataset-location">{pending.uri}</code></div>}
          </div>
        ) : mode === "upload" ? (
          <label htmlFor="file" className="flex cursor-pointer flex-col items-center rounded-xl border-2 border-dashed border-slate-300 bg-slate-50 px-4 py-8 text-center hover:border-accent/50">
            <Icon name="upload" size={22} className="text-accent" />
            <span className="mt-2 text-[13px] font-medium text-ink">{file ? file.name : "Choose a file"}</span>
            <span className="mt-1 text-xs text-muted">{file ? `${num(file.size / 1024, 1)} KB` : ".jsonl chats, or .pdf .docx .txt .md .html .csv .json, or a .zip of a folder"}</span>
            <input id="file" type="file" accept={ACCEPT} className="sr-only" onChange={(e) => { const f = e.target.files?.[0] ?? null; setFile(f); if (f) setName(slug(f.name)); }} />
          </label>
        ) : (
          <Field label="Object storage URI" htmlFor="dsuri" suggested={d.has("uri")} hint="A JSONL file under this project's prefix; other locations are refused.">
            <input id="dsuri" className={`${inputCls} font-mono`} value={uri} onChange={(e) => setUri(e.target.value)} placeholder="s3://…/your-file.jsonl" /></Field>
        )}
        {mode !== "complete" && <>
          <Field label="Name" htmlFor="dsname" hint="Lower case, digits, . _ -" suggested={d.has("name")}><input id="dsname" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Classification" htmlFor="dsclass" suggested={d.has("classification")} hint="Confidential and restricted data should stay in a sovereign region.">
            <select id="dsclass" className={inputCls} value={classification} onChange={(e) => setClassification(e.target.value)}>
              {CLASSIFICATIONS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>
        </>}
        <p className="text-xs leading-5 text-muted">A JSONL line holds <code>messages</code>, or <code>prompt</code> and <code>completion</code>. Documents are cut into pieces of about 300 words and become plain-text training examples.</p>
        {step && <p className="text-[13px] text-muted" aria-live="polite">{step}</p>}
      </div>}
    </SideSheet>
  );
}
