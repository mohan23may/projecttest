"use client";
// Model catalogue (docs/REDESIGN.md section 4): NVIDIA NIM microservices, open models and your own, as cards with a
// task filter and a detail sheet. Deploy opens the deployment wizard with the model selected.
import { useEffect, useState } from "react";
import { api, Model, Page, qs } from "@/lib/api";
import { CatalogueEntry, InferenceCatalogue } from "@/lib/platform";
import { NimCatalogue, NimItem, notBuilt, TIERS } from "@/lib/deploy";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Hub } from "@/components/Hub";
import { Badge, Card, Chips, CopyId, EmptyState, ErrorBox, inputCls, KeyValue, LinkButton, Loading, SideSheet, Tag } from "@/components/ui";
import { Icon } from "@/components/icons";

export default function ModelCatalogueHub() {
  return <Hub href="/model-catalogue" screens={{ nim: NimTab, open: OpenTab, yours: YoursTab }} />;
}

const tierLabel = (t: string) => TIERS.find((x) => x.key === t)?.title ?? t.replaceAll("_", " ");
const SHORT: Record<string, string> = { serverless: "Serverless", dedicated: "Dedicated", shared: "Shared", bare_metal: "Bare metal" };
const deployHref = (pid: string, source: string) => `/p/${pid}/deployments?tab=new&source=${encodeURIComponent(source)}`;

function SearchBox({ value, onChange, placeholder }: { value: string; onChange: (v: string) => void; placeholder: string }) {
  return (
    <div className="relative w-full max-w-xs">
      <label htmlFor="cat-q" className="sr-only">Search</label>
      <Icon name="search" size={16} className="pointer-events-none absolute left-3 top-[19px] -translate-y-1/2 text-slate-400" />
      <input id="cat-q" value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} className={`${inputCls} mt-0 pl-9`} />
    </div>
  );
}

function ModelCard({ title, publisher, description, tags, footer, onOpen }: {
  title: string; publisher: string; description: string; tags: React.ReactNode; footer: React.ReactNode; onOpen: () => void }) {
  return (
    <article className="flex flex-col rounded-xl border border-line bg-white shadow-[var(--shadow-card)] transition-colors hover:border-slate-300">
      <button type="button" onClick={onOpen} className="flex flex-1 flex-col p-4 text-left">
        <div className="flex items-center gap-2.5">
          <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-slate-900 text-[11px] font-bold uppercase text-white">{publisher.slice(0, 2)}</span>
          <div className="min-w-0">
            <h3 className="truncate text-[14px] font-semibold text-ink" title={title}>{title}</h3>
            <p className="truncate text-xs text-muted">{publisher}</p>
          </div>
        </div>
        <p className="mt-3 line-clamp-2 text-[13px] leading-5 text-muted">{description}</p>
        <div className="mt-3 flex flex-wrap gap-1.5">{tags}</div>
      </button>
      <div className="flex items-center justify-between gap-2 border-t border-line px-4 py-2.5">{footer}</div>
    </article>
  );
}

function NimTab() {
  const { project } = useProject();
  const [task, setTask] = useState("all");
  const [q, setQ] = useState("");
  const [term, setTerm] = useState("");
  useEffect(() => { const t = setTimeout(() => setTerm(q), 250); return () => clearTimeout(t); }, [q]);
  const all = useLoad(() => api<NimCatalogue>("/v1/inference/nim-catalogue"), []);
  const list = useLoad(() => api<NimCatalogue>(`/v1/inference/nim-catalogue${qs({ task: task === "all" ? "" : task, q: term })}`), [task, term]);
  const [open, setOpen] = useState<NimItem | null>(null);
  if (notBuilt(all.error)) return <EmptyState icon="catalogue" title="The NVIDIA NIM catalogue is not connected yet"
    text="Once the catalogue adapter is enabled, NIM microservices appear here with their GPU profiles and the tiers they deploy to. Open models are available now."
    action={<LinkButton href={`/p/${project.id}/model-catalogue?tab=open`}>Browse open models</LinkButton>} />;
  const tasks = all.data?.tasks ?? [...new Set((all.data?.items ?? []).map((i) => i.task))].map((key) => ({ key, count: 0 }));
  const items = list.data?.items ?? [];
  return (
    <>
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <Chips label="Task" value={task} onChange={setTask} options={[{ key: "all", label: "All tasks" }, ...tasks.map((t) => ({ key: t.key, label: t.key.replaceAll("_", " ") }))]} />
        <SearchBox value={q} onChange={setQ} placeholder="Search NIM microservices" />
      </div>
      <ErrorBox error={all.error || list.error} />
      {list.loading && !list.data ? <Loading rows={4} /> : !items.length ? (
        <EmptyState icon="search" title="No microservices match" text="Try another task or a shorter search." />
      ) : (
        <div className="grid gap-4 [grid-template-columns:repeat(auto-fill,minmax(260px,1fr))]">
          {items.map((m) => (
            <ModelCard key={m.id} title={m.name} publisher={m.publisher} description={m.description} onOpen={() => setOpen(m)}
              tags={<><Tag>{m.task.replaceAll("_", " ")}</Tag>{!!m.params_b && <Tag>{m.params_b}B{m.active_params_b ? ` (${m.active_params_b}B active)` : ""}</Tag>}
                {m.gpus[0] && <Tag>from {m.gpus[0].count} × {m.gpus[0].gpu_type}</Tag>}
                {!!m.context_length && <Tag>{Math.round(m.context_length / 1024)}k context</Tag>}</>}
              footer={<>
                <span className="truncate text-xs text-muted" title={m.tiers.map(tierLabel).join(", ")}>{m.tiers.map((t) => SHORT[t] ?? t).join(" · ")}</span>
                <LinkButton href={deployHref(project.id, `nim:${m.id}`)} variant="secondary">Deploy</LinkButton>
              </>} />
          ))}
        </div>
      )}
      {open && (
        <SideSheet title={open.name} subtitle={`${open.publisher} · NVIDIA NIM`} onClose={() => setOpen(null)}
          footer={<div className="flex justify-end"><LinkButton href={deployHref(project.id, `nim:${open.id}`)} icon="deploy">Deploy</LinkButton></div>}>
          <p className="mb-4 text-[13px] leading-6 text-body">{open.description}</p>
          <KeyValue items={[
            ["Task", open.task.replaceAll("_", " ")],
            ["Parameters", open.params_b ? `${open.params_b}B${open.active_params_b ? `, ${open.active_params_b}B active` : ""}` : "–"],
            ["Container image", <CopyId key="i" value={open.image} chars={36} />],
            ["Context length", open.context_length ? `${open.context_length.toLocaleString("en-AU")} tokens` : "–"],
            ["Licence", open.licence],
            ["Deploys to", <div key="t" className="flex flex-wrap gap-1.5">{open.tiers.map((t) => <Tag key={t}>{tierLabel(t)}</Tag>)}</div>],
          ]} />
          <h3 className="mb-2 mt-6 text-[13px] font-semibold">GPU profiles{open.profiles_source === "estimated" && <span className="ml-2 font-normal text-muted">estimated</span>}</h3>
          <div className="overflow-hidden rounded-lg border border-line">
            <table className="w-full text-left text-[13px]">
              <thead className="bg-slate-50 text-[11px] uppercase tracking-wider text-muted"><tr>
                <th className="px-3 py-2 font-medium">GPUs</th><th className="px-3 py-2 font-medium">Precision</th><th className="px-3 py-2 font-medium">Engine</th></tr></thead>
              <tbody>{open.gpus.map((g, i) => <tr key={i} className="border-t border-line">
                <td className="px-3 py-2">{g.count} × {g.gpu_type}</td><td className="px-3 py-2">{g.precision}</td><td className="px-3 py-2">{g.engine}</td></tr>)}</tbody>
            </table>
          </div>
        </SideSheet>
      )}
    </>
  );
}

function OpenTab() {
  const { project } = useProject();
  const cat = useLoad(() => api<InferenceCatalogue>(`/v1/inference/catalogue${qs({ project_id: project.id })}`), [project.id]);
  const [task, setTask] = useState("all");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<CatalogueEntry | null>(null);
  const taskOf = (m: CatalogueEntry) => String((m.model_card as Record<string, unknown> | null)?.task ?? "chat");
  const all = cat.data?.items ?? [];
  const tasks = [...new Set(all.map(taskOf))].sort();
  const items = all.filter((m) => (task === "all" || taskOf(m) === task) && (!q || `${m.name} ${m.source_repo}`.toLowerCase().includes(q.toLowerCase())));
  return (
    <>
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <Chips label="Task" value={task} onChange={setTask} options={[{ key: "all", label: "All tasks" }, ...tasks.map((t) => ({ key: t, label: t }))]} />
        <SearchBox value={q} onChange={setQ} placeholder="Search open models" />
      </div>
      <ErrorBox error={cat.error} />
      {cat.loading ? <Loading rows={4} /> : !items.length ? <EmptyState icon="search" title="No models match" text="Try another task or a shorter search." /> : (
        <div className="grid gap-4 [grid-template-columns:repeat(auto-fill,minmax(260px,1fr))]">
          {items.map((m) => {
            const card = (m.model_card ?? {}) as Record<string, unknown>;
            const publisher = m.source_repo.split("/")[0];
            return (
              <ModelCard key={m.name} title={m.name} publisher={publisher} onOpen={() => setOpen(m)}
                description={`${card.parameters ? `${card.parameters} parameters. ` : ""}${m.licence_id}. ${m.serverless ? "Available serverless, per token." : "Dedicated GPUs only."}`}
                tags={<><Tag>{taskOf(m)}</Tag>{!!card.parameters && <Tag>{String(card.parameters)}</Tag>}{m.serverless && <Tag>serverless</Tag>}</>}
                footer={<>
                  <Badge value={m.licence_approved ? "approved" : "rejected"} label={m.licence_approved ? "Licence approved" : "Licence not approved"} />
                  <LinkButton href={deployHref(project.id, `hf:${m.source_repo}`)} variant="secondary">Deploy</LinkButton>
                </>} />
            );
          })}
        </div>
      )}
      {open && (
        <SideSheet title={open.name} subtitle={open.source_repo} onClose={() => setOpen(null)}
          footer={<div className="flex justify-end">{open.licence_approved
            ? <LinkButton href={deployHref(project.id, `hf:${open.source_repo}`)} icon="deploy">Deploy</LinkButton>
            : <span className="text-[13px] text-muted">A model without an approved licence is neither deployed nor served.</span>}</div>}>
          <KeyValue items={[
            ["Source", <CopyId key="s" value={open.source_repo} chars={40} />],
            ["Licence", <span key="l" className="inline-flex items-center gap-2">{open.licence_id}<Badge value={open.licence_approved ? "approved" : "rejected"} /></span>],
            ["Revision", open.revision ?? "latest"],
            ["Mirrored", open.mirrored ? "yes" : "no"],
            ...Object.entries(open.model_card ?? {}).map(([k, v]) => [k.replaceAll("_", " "), Array.isArray(v) ? v.join(", ") : String(v)] as [string, string]),
            ["Serverless", open.serverless ? "yes, per token" : "no"],
          ]} />
        </SideSheet>
      )}
    </>
  );
}

function YoursTab() {
  const { project, can } = useProject();
  const models = useLoad(() => can("models") ? api<Page<Model>>(`/v1/models${qs({ project_id: project.id, limit: 100 })}`) : Promise.resolve(null), [project.id]);
  const cat = useLoad(() => api<InferenceCatalogue>(`/v1/inference/catalogue${qs({ project_id: project.id })}`), [project.id]);
  const gate = (id: string) => cat.data?.project_models.find((p) => p.model_id === id);
  const own = (models.data?.items ?? []).filter((m) => m.source !== "catalogue");
  if (!can("models")) return <EmptyState icon="lock" title="Models are not enabled here" text="Your own models live in the model registry, which needs the Models service." />;
  return (
    <>
      <ErrorBox error={models.error || cat.error} />
      {models.loading ? <Loading rows={3} /> : !own.length ? (
        <EmptyState icon="registry" title="No models of your own yet" text="Fine-tune a catalogue model on your data, or register weights you trained elsewhere."
          action={<LinkButton href={`/p/${project.id}/journey/fine-tune`}>Fine-tune on my data</LinkButton>}
          secondary={<LinkButton variant="secondary" href={`/p/${project.id}/journey/trained-model`}>I have a trained model</LinkButton>} />
      ) : (
        <div className="grid gap-4 [grid-template-columns:repeat(auto-fill,minmax(260px,1fr))]">
          {own.map((m) => {
            const g = gate(m.id);
            const v = m.latest_version;
            return (
              <Card key={m.id} padded={false} className="flex flex-col">
                <div className="flex-1 p-4">
                  <div className="flex items-start justify-between gap-2">
                    <h3 className="truncate text-[14px] font-semibold">{m.name}</h3>
                    {v && <Badge value={v.stage} />}
                  </div>
                  <p className="mt-1 text-xs text-muted">{m.base_model ? `Fine-tuned from ${m.base_model}` : m.source}</p>
                  <div className="mt-3 flex flex-wrap gap-1.5">
                    {v && <Tag>v{v.version} · {v.kind}</Tag>}
                    {g && <Tag>{g.licence_id ?? "no licence"}</Tag>}
                  </div>
                </div>
                <div className="flex items-center justify-between gap-2 border-t border-line px-4 py-2.5">
                  {g ? <Badge value={g.approved ? "approved" : "rejected"} label={g.approved ? "Gate passed" : "Gate not passed"} /> : <span />}
                  {v && <LinkButton href={deployHref(project.id, `model_version:${v.id}`)} variant="secondary">Deploy</LinkButton>}
                </div>
              </Card>
            );
          })}
        </div>
      )}
    </>
  );
}
