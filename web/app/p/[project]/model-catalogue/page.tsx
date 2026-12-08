"use client";
// Model library (docs/REDESIGN.md section 4, docs/AI-GATEWAY.md): one grid over serverless models, NVIDIA NIM
// microservices, approved open models and the project's own models. Each card shows publisher, task, context, size,
// the published serverless price per 1M tokens and what the model can do; "Try" opens the playground with the model
// chosen and "Deploy" opens the deployment wizard. The old ?tab=nim|open|yours addresses preselect the source filter.
import { useSearchParams } from "next/navigation";
import { useMemo, useState } from "react";
import { api, Endpoint, Model, Page, qs } from "@/lib/api";
import { InferenceCatalogue, ServerlessModel } from "@/lib/platform";
import { NimCatalogue, NimItem, TIERS } from "@/lib/deploy";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Hub } from "@/components/Hub";
import { Badge, Chips, CopyId, EmptyState, ErrorBox, inputCls, KeyValue, LinkButton, Loading, SideSheet, Tag } from "@/components/ui";
import { Icon } from "@/components/icons";

export default function ModelLibraryHub() {
  return <Hub href="/model-catalogue" screens={{ library: Library }} />;
}

type Source = "all" | "serverless" | "nim" | "open" | "yours";
type Card = { key: string; name: string; publisher: string; task: string; description: string; contextK: number | null; size: string | null;
  sizeB: number; price: { input: number; output: number; cached: number } | null; serverless: boolean; nim: NimItem | null; open: boolean;
  dedicated: boolean; llmd: boolean; fineTunable: boolean; yours: boolean; licence: string | null; tryModel: string | null; deploySource: string | null;
  repo: string | null; stage?: string; baseModel?: string | null };

const PUBLISHER: Record<string, { label: string; bg: string; fg?: string }> = {
  meta: { label: "Meta", bg: "#1d4ed8" }, "meta-llama": { label: "Meta", bg: "#1d4ed8" }, nvidia: { label: "NVIDIA", bg: "#4d7c0f" },
  openai: { label: "OpenAI", bg: "#111827" }, qwen: { label: "Qwen", bg: "#6d28d9" }, mistralai: { label: "Mistral AI", bg: "#c2410c" },
  baai: { label: "BAAI", bg: "#0f766e" }, yours: { label: "Your project", bg: "#4f46e5" },
};
const pub = (p: string) => PUBLISHER[p.toLowerCase()] ?? { label: p, bg: "#334155" };
const TASKS: Record<string, string> = { chat: "Chat", reasoning: "Reasoning", vision: "Vision", embedding: "Embedding", rerank: "Reranking", reranking: "Reranking",
  document: "Document", safety: "Safety", speech: "Speech" };
const normTask = (t: string) => (t === "rerank" ? "reranking" : t);
const sizeOf = (s: string | null | undefined) => { const m = String(s ?? "").match(/([\d.]+)\s*([BM])/i); return m ? Number(m[1]) / (m[2].toUpperCase() === "M" ? 1000 : 1) : 0; };
const deployHref = (pid: string, source: string) => `/p/${pid}/deployments?tab=new&source=${encodeURIComponent(source)}`;
const perM = (v: number) => `$${v < 0.1 ? v.toFixed(3).replace(/0$/, "") : v.toFixed(2)}`;

function Library() {
  const { project, can } = useProject();
  const params = useSearchParams();
  const initial = (["nim", "open", "yours", "serverless"].includes(params.get("tab") ?? "") ? params.get("tab") : "all") as Source;
  const [source, setSource] = useState<Source>(initial);
  const [task, setTask] = useState("all");
  const [q, setQ] = useState("");
  const [sort, setSort] = useState("featured");
  const [open, setOpen] = useState<Card | null>(null);
  const serverless = useLoad(() => api<{ items: ServerlessModel[] }>("/v1/inference/serverless/models"), []);
  const nims = useLoad(() => api<NimCatalogue>("/v1/inference/nim-catalogue").catch(() => ({ items: [] }) as NimCatalogue), []);
  const cat = useLoad(() => api<InferenceCatalogue>(`/v1/inference/catalogue${qs({ project_id: project.id })}`).catch(() => null), [project.id]);
  const models = useLoad(() => can("models") ? api<Page<Model>>(`/v1/models${qs({ project_id: project.id, limit: 100 })}`).catch(() => null) : Promise.resolve(null), [project.id]);
  const eps = useLoad(() => api<Page<Endpoint>>(`/v1/endpoints${qs({ project_id: project.id })}`).catch(() => null), [project.id]);

  const cards = useMemo(() => {
    const out = new Map<string, Card>();
    const priced = new Map((serverless.data?.items ?? []).map((s) => [s.model, s]));
    const tunable = new Set((models.data?.items ?? []).filter((m) => m.source === "catalogue").map((m) => m.name));
    const price = (name: string) => { const s = priced.get(name); return s ? { input: s.prices_per_million_tokens.input, output: s.prices_per_million_tokens.output, cached: s.prices_per_million_tokens.cached_input } : null; };
    for (const n of nims.data?.items ?? []) {
      out.set(n.name, { key: n.name, name: n.name, publisher: n.publisher, task: normTask(n.task), description: n.description,
        contextK: n.context_length ? Math.round(n.context_length / 1024) : null, size: n.params_b ? `${n.params_b}B${n.active_params_b ? ` (${n.active_params_b}B active)` : ""}` : null,
        sizeB: n.params_b ?? 0, price: price(n.name), serverless: priced.has(n.name), nim: n, open: false, dedicated: n.tiers.includes("dedicated"), llmd: n.tiers.includes("shared"),
        fineTunable: tunable.has(n.name), yours: false, licence: n.licence, tryModel: priced.has(n.name) ? n.name : null, deploySource: `nim:${n.id}`, repo: null });
    }
    for (const c of cat.data?.items ?? []) {
      const card = (c.model_card ?? {}) as Record<string, unknown>;
      const prev = out.get(c.name);
      const base: Card = prev ?? { key: c.name, name: c.name, publisher: c.source_repo.split("/")[0], task: normTask(String(card.task ?? "chat")),
        description: `${c.licence_id}${card.languages ? ` · ${(card.languages as string[]).length} languages` : ""}`, contextK: null, size: card.parameters ? String(card.parameters) : null,
        sizeB: sizeOf(card.parameters as string), price: price(c.name), serverless: priced.has(c.name), nim: null, open: true, dedicated: true, llmd: card.task === "chat" || !card.task,
        fineTunable: tunable.has(c.name), yours: false, licence: c.licence_id, tryModel: priced.has(c.name) ? c.name : null, deploySource: `hf:${c.source_repo}`, repo: c.source_repo };
      out.set(c.name, { ...base, open: true, repo: c.source_repo, licence: c.licence_id, deploySource: c.licence_approved ? (prev?.deploySource ?? `hf:${c.source_repo}`) : null });
    }
    for (const s of serverless.data?.items ?? []) if (!out.has(s.model)) out.set(s.model, { key: s.model, name: s.model, publisher: "platform", task: normTask(s.type === "rerank" ? "rerank" : s.type),
      description: "Serverless model.", contextK: null, size: null, sizeB: 0, price: price(s.model), serverless: true, nim: null, open: false, dedicated: false, llmd: false,
      fineTunable: false, yours: false, licence: null, tryModel: s.model, deploySource: null, repo: null });
    for (const m of (models.data?.items ?? []).filter((x) => x.source !== "catalogue")) {
      const ep = eps.data?.items.find((e) => e.status !== "deleted" && e.routes.some((r) => r.model_name === m.name));
      out.set(`yours:${m.name}`, { key: `yours:${m.name}`, name: m.name, publisher: "yours", task: "chat",
        description: m.base_model ? `Fine-tuned from ${m.base_model}.` : m.description ?? "Registered in your model registry.", contextK: null, size: null, sizeB: 0, price: null,
        serverless: false, nim: null, open: false, dedicated: true, llmd: true, fineTunable: false, yours: true, licence: m.license, tryModel: ep?.model ?? null,
        deploySource: m.latest_version ? `model_version:${m.latest_version.id}` : null, repo: null, stage: m.latest_version?.stage, baseModel: m.base_model });
    }
    return [...out.values()];
  }, [serverless.data, nims.data, cat.data, models.data, eps.data]);

  const bySource = (c: Card, s: Source) => s === "all" || (s === "serverless" && c.serverless) || (s === "nim" && !!c.nim) || (s === "open" && c.open) || (s === "yours" && c.yours);
  const inSource = cards.filter((c) => bySource(c, source));
  const tasks = [...new Set(inSource.map((c) => c.task))].sort((a, b) => Object.keys(TASKS).indexOf(a) - Object.keys(TASKS).indexOf(b));
  const shown = inSource.filter((c) => (task === "all" || c.task === task) && (!q || `${c.name} ${c.publisher} ${c.repo ?? ""} ${c.description}`.toLowerCase().includes(q.toLowerCase())))
    .sort((a, b) => sort === "name" ? a.name.localeCompare(b.name) : sort === "size" ? b.sizeB - a.sizeB
      : sort === "price" ? (a.price?.input ?? 99) - (b.price?.input ?? 99)
      : (Number(b.yours) - Number(a.yours)) || (Number(b.serverless) - Number(a.serverless)) || (Number(!!b.nim) - Number(!!a.nim)) || b.sizeB - a.sizeB);
  const loading = serverless.loading || nims.loading || cat.loading;
  const count = (s: Source) => cards.filter((c) => bySource(c, s)).length;

  return (
    <>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <Chips label="Source" value={source} onChange={(s) => { setSource(s); setTask("all"); }} options={([["all", "All models"], ["serverless", "Serverless"], ["nim", "NVIDIA NIM"], ["open", "Open models"], ["yours", "Your models"]] as [Source, string][])
          .map(([k, l]) => ({ key: k, label: `${l} ${loading ? "" : count(k)}`.trim() }))} />
        <div className="flex items-center gap-2">
          <div className="relative w-72">
            <label htmlFor="lib-q" className="sr-only">Search models</label>
            <Icon name="search" size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
            <input id="lib-q" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search models" className={`${inputCls} mt-0 pl-9`} />
          </div>
          <label className="sr-only" htmlFor="lib-sort">Sort</label>
          <select id="lib-sort" value={sort} onChange={(e) => setSort(e.target.value)} className={`${inputCls} mt-0 w-40`}>
            <option value="featured">Featured</option><option value="name">Name</option><option value="size">Largest first</option><option value="price">Lowest price</option>
          </select>
        </div>
      </div>
      <div className="mb-5 flex flex-wrap items-center gap-1.5">
        <span className="mr-1 text-xs font-medium text-muted">Task</span>
        {["all", ...tasks].map((t) => (
          <button key={t} type="button" onClick={() => setTask(t)} aria-pressed={task === t}
            className={`h-7 rounded-md px-2.5 text-xs font-medium transition-colors ${task === t ? "bg-ink text-white" : "bg-white text-muted ring-1 ring-line hover:text-ink"}`}>
            {t === "all" ? "All" : TASKS[t] ?? t}</button>
        ))}
      </div>
      <ErrorBox error={serverless.error} />
      {loading && !cards.length ? <Loading rows={4} /> : !shown.length ? (
        source === "yours" && !q ? <EmptyState icon="registry" title="No models of your own yet" text="Fine-tune a catalogue model on your data, or register weights you trained elsewhere."
          action={<LinkButton href={`/p/${project.id}/journey/fine-tune`}>Fine-tune on my data</LinkButton>}
          secondary={<LinkButton variant="secondary" href={`/p/${project.id}/journey/trained-model`}>I have a trained model</LinkButton>} />
          : <EmptyState icon="search" title="No models match" text="Try another source or task, or a shorter search." />
      ) : (
        <div className="grid gap-4 [grid-template-columns:repeat(auto-fill,minmax(290px,1fr))]">
          {shown.map((c) => <ModelCard key={c.key} c={c} onOpen={() => setOpen(c)} />)}
        </div>
      )}
      {open && <Detail c={open} onClose={() => setOpen(null)} />}
    </>
  );
}

function Logo({ publisher, size = 40 }: { publisher: string; size?: number }) {
  const p = pub(publisher);
  return <span className="grid shrink-0 place-items-center rounded-xl text-[12px] font-bold uppercase tracking-tight text-white" style={{ background: p.bg, width: size, height: size }}>
    {p.label.replace(/[^A-Za-z]/g, "").slice(0, 2)}</span>;
}

function ModelCard({ c, onOpen }: { c: Card; onOpen: () => void }) {
  const { project } = useProject();
  const badges = [c.serverless && ["Serverless", "bg-emerald-50 text-emerald-800 ring-emerald-600/15"], c.nim && ["NVIDIA NIM", "bg-lime-50 text-lime-800 ring-lime-600/20"],
    c.dedicated && ["Dedicated", "bg-slate-50 text-slate-700 ring-slate-500/15"], c.llmd && ["llm-d", "bg-sky-50 text-sky-800 ring-sky-600/15"],
    c.fineTunable && ["Fine-tunable", "bg-violet-50 text-violet-800 ring-violet-600/15"]].filter(Boolean) as [string, string][];
  const specs = [TASKS[c.task] ?? c.task, c.size, c.contextK ? `${c.contextK}K context` : null].filter(Boolean);
  return (
    <article className="group flex flex-col rounded-xl border border-line bg-white shadow-[var(--shadow-card)] transition-all hover:border-slate-300 hover:shadow-[var(--shadow-pop)]">
      <button type="button" onClick={onOpen} className="flex flex-1 flex-col p-4 text-left">
        <div className="flex items-start gap-3">
          <Logo publisher={c.publisher} />
          <div className="min-w-0 flex-1">
            <h3 className="truncate text-[14px] font-semibold text-ink" title={c.name}>{c.name}</h3>
            <p className="truncate text-xs text-muted">{pub(c.publisher).label}{c.stage ? ` · ${c.stage}` : ""}</p>
          </div>
        </div>
        <p className="mt-2.5 text-xs text-body">{specs.join(" · ")}</p>
        <p className="mt-1.5 line-clamp-2 min-h-10 text-xs leading-5 text-muted">{c.description}</p>
        <div className="mt-3 flex flex-wrap gap-1">
          {badges.map(([l, cls]) => <span key={l} className={`rounded-md px-1.5 py-0.5 text-[11px] font-medium ring-1 ring-inset ${cls}`}>{l}</span>)}
        </div>
      </button>
      <div className="flex items-center justify-between gap-2 border-t border-line px-4 py-2.5">
        {c.price ? <div className="min-w-0 text-xs leading-4"><span className="font-semibold text-ink tabular">{perM(c.price.input)}</span>
          {c.price.output > 0 ? <><span className="text-muted"> in · </span><span className="font-semibold text-ink tabular">{perM(c.price.output)}</span><span className="text-muted"> out /1M</span></>
            : <span className="text-muted"> per 1M tokens</span>}</div>
          : <span className="text-xs text-muted">{c.yours ? (c.tryModel ? "Deployed" : "Not deployed") : "Dedicated GPUs, per GPU-hour"}</span>}
        <div className="flex shrink-0 gap-1.5">
          {c.tryModel && <LinkButton href={`/p/${project.id}/playground?model=${encodeURIComponent(c.tryModel)}`} variant="secondary">Try</LinkButton>}
          {c.deploySource && <LinkButton href={deployHref(project.id, c.deploySource)} variant={c.tryModel ? "ghost" : "secondary"}>Deploy</LinkButton>}
        </div>
      </div>
    </article>
  );
}

function Detail({ c, onClose }: { c: Card; onClose: () => void }) {
  const { project } = useProject();
  const tierLabel = (t: string) => TIERS.find((x) => x.key === t)?.title ?? t;
  return (
    <SideSheet title={<span className="flex items-center gap-3"><Logo publisher={c.publisher} size={32} />{c.name}</span>} subtitle={`${pub(c.publisher).label}${c.nim ? " · NVIDIA NIM" : ""}`} onClose={onClose}
      footer={<div className="flex justify-end gap-2">
        {c.tryModel && <LinkButton variant="secondary" icon="playground" href={`/p/${project.id}/playground?model=${encodeURIComponent(c.tryModel)}`}>Try in playground</LinkButton>}
        {c.deploySource ? <LinkButton icon="deploy" href={deployHref(project.id, c.deploySource)}>Deploy</LinkButton>
          : !c.tryModel && <span className="text-[13px] text-muted">A model without an approved licence is neither deployed nor served.</span>}</div>}>
      <p className="mb-4 text-[13px] leading-6 text-body">{c.description}</p>
      {c.price && <div className="mb-5 grid grid-cols-3 gap-2">
        {[["Input", c.price.input], ["Cached input", c.price.cached], ["Output", c.price.output]].map(([l, v]) => (
          <div key={l as string} className="rounded-lg border border-line px-3 py-2"><p className="text-[11px] text-muted">{l} /1M</p><p className="text-[15px] font-semibold text-ink tabular">{perM(v as number)}</p></div>))}
      </div>}
      <KeyValue items={[
        ["Task", TASKS[c.task] ?? c.task],
        ["Parameters", c.size ?? "–"],
        ["Context length", c.nim?.context_length ? `${c.nim.context_length.toLocaleString("en-AU")} tokens` : "–"],
        ["Licence", c.licence ?? "–"],
        ...(c.repo ? [["Source", <CopyId key="r" value={c.repo} chars={40} />] as [string, React.ReactNode]] : []),
        ...(c.nim ? [["Container image", <CopyId key="i" value={c.nim.image} chars={36} />] as [string, React.ReactNode]] : []),
        ...(c.baseModel ? [["Base model", c.baseModel] as [string, string]] : []),
        ["Serve it as", <div key="t" className="flex flex-wrap gap-1.5">{c.serverless && <Badge value="serverless" label="Serverless" tone="ok" />}
          {(c.nim?.tiers ?? (c.dedicated ? ["dedicated", ...(c.llmd ? ["shared"] : []), "bare_metal"] : [])).filter((t) => t !== "serverless").map((t) => <Tag key={t}>{tierLabel(t)}</Tag>)}</div>],
        ["Fine-tuning", c.fineTunable ? "LoRA fine-tuning available" : "–"],
      ]} />
      {c.nim && c.nim.gpus.length > 0 && <>
        <h3 className="mb-2 mt-6 text-[13px] font-semibold">GPU profiles{c.nim.profiles_source === "estimated" && <span className="ml-2 font-normal text-muted">estimated</span>}</h3>
        <div className="overflow-hidden rounded-lg border border-line">
          <table className="w-full text-left text-[13px]">
            <thead className="bg-slate-50 text-[11px] uppercase tracking-wider text-muted"><tr>
              <th className="px-3 py-2 font-medium">GPUs</th><th className="px-3 py-2 font-medium">Precision</th><th className="px-3 py-2 font-medium">Engine</th></tr></thead>
            <tbody>{c.nim.gpus.map((g, i) => <tr key={i} className="border-t border-line">
              <td className="px-3 py-2">{g.count} × {g.gpu_type}</td><td className="px-3 py-2">{g.precision}</td><td className="px-3 py-2">{g.engine}</td></tr>)}</tbody>
          </table>
        </div>
      </>}
    </SideSheet>
  );
}
