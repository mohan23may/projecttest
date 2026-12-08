"use client";
// Import weights (docs/FINE-TUNING.md): files uploaded to project storage or a pinned Hugging Face commit. Safetensors
// only, every file's sha256 pinned (computed here in the browser before upload), a supported architecture and a licence.
import { useState } from "react";
import { api, Page, qs } from "@/lib/api";
import { when } from "@/lib/format";
import { send } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { bytes, WeightsImport as Import } from "@/lib/finetune";
import { Icon } from "@/components/icons";
import { Badge, Button, Card, ErrorBox, Field, inputCls, Loading, Note, Section, Segmented, Table } from "@/components/ui";

const LICENCES = ["apache-2.0", "mit", "llama3.1", "llama3.3", "gemma", "cc-by-4.0", "other"];
type Picked = { file: File; path: string; sha256: string };

async function sha256(f: File) {
  const d = await crypto.subtle.digest("SHA-256", await f.arrayBuffer());
  return Array.from(new Uint8Array(d), (b) => b.toString(16).padStart(2, "0")).join("");
}

export default function WeightsImport() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const list = useLoad(() => api<Page<Import>>(`/v1/workloads/weights-imports${q}`), [q]);
  const act = useAction(list.reload);
  const [source, setSource] = useState<"s3" | "hf">("s3");
  const [name, setName] = useState("");
  const [kind, setKind] = useState<"full" | "lora">("lora");
  const [licence, setLicence] = useState("apache-2.0");
  const [files, setFiles] = useState<Picked[]>([]);
  const [hashing, setHashing] = useState(false);
  const [repo, setRepo] = useState("");
  const [revision, setRevision] = useState("");
  const [result, setResult] = useState<Import | null>(null);

  const pick = async (list: FileList | null) => {
    if (!list) return;
    setHashing(true);
    try { setFiles(await Promise.all(Array.from(list, async (file) => ({ file, path: file.name, sha256: await sha256(file) })))); }
    finally { setHashing(false); }
  };

  const submit = () => act.run(async () => {
    setResult(null);
    let body: Record<string, unknown>;
    if (source === "s3") {
      const up = await api<{ uri: string; uploads: { path: string; url: string }[] }>(`/v1/workloads/weights-imports/uploads${q}`,
        send("POST", { name, files: files.map((f) => f.path) }));
      for (const u of up.uploads) {
        const f = files.find((x) => x.path === u.path)!;
        const res = await fetch(u.url, { method: "PUT", body: f.file });
        if (!res.ok) throw new Error(`Upload of ${u.path} failed (${res.status})`);
      }
      body = { name, source, uri: up.uri, kind, licence_id: licence, files: files.map((f) => ({ path: f.path, sha256: f.sha256 })) };
    } else {
      body = { name, source, uri: repo.startsWith("hf://") ? repo : `hf://${repo}`, revision: revision || null, kind, licence_id: licence, files: [] };
    }
    setResult(await api<Import>(`/v1/workloads/weights-imports${q}`, send("POST", body)));
  });

  const ready = name.length >= 2 && licence.trim() && (source === "s3" ? files.length > 0 && !hashing : repo.includes("/"));
  return (
    <>
      {can("models", "create") && <Section title="Import weights" description="Bring a model or LoRA adapter trained elsewhere. It is registered as a model version you can evaluate and deploy.">
        <Card>
          <div className="mb-4"><Segmented label="Source" value={source} onChange={(v) => setSource(v)}
            options={[{ key: "s3", label: "Upload to project storage" }, { key: "hf", label: "Hugging Face" }]} /></div>
          <div className="grid gap-4 md:grid-cols-4">
            <Field label="Model name" htmlFor="wi-name"><input id="wi-name" className={inputCls} value={name} placeholder="support-adapter" onChange={(e) => setName(e.target.value)} /></Field>
            <Field label="Kind" htmlFor="wi-kind" hint={kind === "lora" ? "Hot-loads onto a running deployment of its base." : "Gets a dedicated deployment."}>
              <select id="wi-kind" className={inputCls} value={kind} onChange={(e) => setKind(e.target.value as "full" | "lora")}>
                <option value="lora">LoRA adapter</option><option value="full">Full model</option></select></Field>
            <Field label="Licence" htmlFor="wi-lic" hint="Required. Recorded with the model's provenance.">
              <input id="wi-lic" list="wi-lics" className={inputCls} value={licence} onChange={(e) => setLicence(e.target.value)} />
              <datalist id="wi-lics">{LICENCES.map((l) => <option key={l} value={l} />)}</datalist></Field>
          </div>
          {source === "s3" ? <div className="mt-4">
            <Field label="Files" htmlFor="wi-files" hint="Safetensors weights plus config.json (adapter_config.json for an adapter). Pickle files (.bin, .pt, .pkl) are refused.">
              <input id="wi-files" type="file" multiple className="block w-full text-[13px] file:mr-3 file:rounded-md file:border-0 file:bg-slate-100 file:px-3 file:py-1.5 file:text-[13px] file:font-medium"
                onChange={(e) => pick(e.target.files)} /></Field>
            {hashing && <p className="mt-2 text-[13px] text-muted">Computing sha256…</p>}
            {!!files.length && <ul className="mt-3 divide-y divide-line rounded-lg border border-line text-[13px]">
              {files.map((f) => <li key={f.path} className="grid grid-cols-[minmax(0,1fr)_5rem_minmax(0,14rem)] gap-3 px-3 py-1.5">
                <span className="truncate font-medium text-ink">{f.path}</span><span className="tabular text-muted">{bytes(f.file.size)}</span>
                <code className="truncate text-xs text-muted" title={f.sha256}>sha256 {f.sha256.slice(0, 16)}…</code></li>)}
            </ul>}
          </div> : <div className="mt-4 grid gap-4 md:grid-cols-2">
            <Field label="Repository" htmlFor="wi-repo" hint="hf://owner/repo"><input id="wi-repo" className={inputCls} value={repo} placeholder="hf://acme/support-adapter" onChange={(e) => setRepo(e.target.value)} /></Field>
            <Field label="Revision (commit)" htmlFor="wi-rev" hint="A 40-character commit; branches and tags move."><input id="wi-rev" className={`${inputCls} font-mono`} value={revision}
              onChange={(e) => setRevision(e.target.value.trim())} /></Field>
          </div>}
          <ErrorBox error={act.error} />
          <div className="mt-4"><Button onClick={submit} disabled={act.busy || !ready} icon="upload">{act.busy ? "Checking…" : "Import"}</Button></div>
        </Card>
        {result && <div className="mt-4"><ImportReport w={result} /></div>}
      </Section>}
      <Section title="Imports">
        {list.loading && !list.data ? <Loading /> : <Table rows={list.data?.items ?? []} caption="Weights imports" empty="No imports yet." maxColumns={5}
          sheetTitle={(w) => w.name} columns={[
          { label: "Name", render: (w) => <><p className="font-medium text-ink">{w.name}</p><p className="truncate text-xs text-muted">{w.uri}{w.revision ? `@${w.revision.slice(0, 10)}` : ""}</p></> },
          { label: "Status", render: (w) => <Badge value={w.status} tone={w.status === "imported" ? "ok" : "bad"} /> },
          { label: "Model", render: (w) => w.architecture ? `${w.kind === "lora" ? "LoRA on " + (w.base_model ?? "?") : w.architecture}` : "–" },
          { label: "Licence", render: (w) => w.licence_id },
          { label: "Checks", render: (w) => <Checks w={w} compact /> },
          { label: "Imported", render: (w) => when(w.created_at) },
        ]} />}
      </Section>
    </>
  );
}

function Checks({ w, compact }: { w: Import; compact?: boolean }) {
  if (compact) {
    const failed = w.checks.filter((c) => !c.passed);
    return failed.length ? <span className="text-[13px] text-red-700">{failed.map((c) => c.check).join(", ")} failed</span>
      : <span className="text-[13px] text-muted">{w.checks.length} passed</span>;
  }
  return (
    <ul className="space-y-1.5 text-[13px]">
      {w.checks.map((c) => <li key={c.check} className="flex gap-2">
        <Icon name={c.passed ? "check" : "warning"} size={15} className={`mt-0.5 shrink-0 ${c.passed ? "text-emerald-600" : "text-red-600"}`} />
        <span><strong className="font-medium text-ink">{c.check.replaceAll("_", " ")}</strong> <span className="text-muted">{c.detail}</span></span></li>)}
    </ul>
  );
}

export function ImportReport({ w }: { w: Import }) {
  return (
    <Card>
      <div className="mb-3 flex items-center gap-3"><h3 className="text-[14px] font-semibold text-ink">{w.name}</h3>
        <Badge value={w.status} tone={w.status === "imported" ? "ok" : "bad"} /></div>
      {w.status === "refused" && <Note tone="warn">Nothing was registered. Fix the failed checks and import again.</Note>}
      <Checks w={w} />
    </Card>
  );
}
