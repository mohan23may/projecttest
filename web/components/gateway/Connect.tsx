"use client";
// Connect (A1.20): the gateway's base URL, the API formats it speaks, and copyable code in curl, Python and JavaScript
// for the OpenAI and Anthropic SDKs. The key is never shown; the code reads it from an environment variable.
import { useState } from "react";
import { api, qs } from "@/lib/api";
import { ApiFormat, codeFor, CodeLang, GATEWAY_BASE, GatewayOverview } from "@/lib/gateway";
import { ServerlessModel } from "@/lib/platform";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, CodeBlock, CopyId, LinkButton, Panel, Segmented, TextLink } from "@/components/ui";
import { Icon } from "@/components/icons";
import { useModelOptions } from "./KeysPolicies";

export const LANGS: { key: CodeLang; label: string }[] = [{ key: "curl", label: "curl" }, { key: "python", label: "Python" }, { key: "javascript", label: "JavaScript" }];
export const FORMATS: { key: ApiFormat; label: string }[] = [{ key: "openai", label: "OpenAI" }, { key: "anthropic", label: "Anthropic" }];

type ExternalModels = { items: { model: string; provider: string; enabled: boolean; region_note: string }[]; notice: string | null };

export default function Connect() {
  const { project } = useProject();
  const o = useLoad(() => api<GatewayOverview>(`/v1/gateway/overview${qs({ project_id: project.id })}`).catch(() => null), [project.id]);
  const routes = useLoad(() => api<{ items: { model: string }[] }>(`/v1/inference/routes${qs({ project_id: project.id })}`).catch(() => ({ items: [] })), [project.id]);
  const serverless = useLoad(() => api<{ items: ServerlessModel[] }>("/v1/inference/serverless/models"), []);
  // External inference clouds this organisation is approved for (operator page "Inference clouds").
  const external = useLoad(() => api<ExternalModels>(`/v1/providers/models${qs({ project_id: project.id })}`).catch(() => ({ items: [], notice: null })), [project.id]);
  const options = [...useModelOptions().filter((x) => !x.group || x.group !== "Serverless" || serverless.data?.items.find((m) => m.model === x.key)?.type === "chat"),
    ...(routes.data?.items ?? []).map((r) => ({ key: r.model, label: r.model, group: "Routes" })),
    ...(external.data?.items ?? []).filter((m) => m.enabled).map((m) => ({ key: m.model, label: m.model, group: "External clouds" }))];
  const [lang, setLang] = useState<CodeLang>("python");
  const [format, setFormat] = useState<ApiFormat>("openai");
  const [model, setModel] = useState("");
  const [stream, setStream] = useState(false);
  const chosen = model || options[0]?.key || "llama-3.1-8b-instruct";
  const base = o.data?.base_url ?? GATEWAY_BASE;
  const formats = o.data?.formats ?? [];

  return (
    <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_380px]">
      <Panel title="Call the gateway from your code" description="Any OpenAI- or Anthropic-compatible SDK works: point it at the base URL and use a key from this project."
        actions={<><Segmented label="API format" value={format} onChange={setFormat} options={FORMATS} /><Segmented label="Language" value={lang} onChange={setLang} options={LANGS} /></>}>
        <div className="mb-4 flex flex-wrap items-end gap-3">
          <label className="text-xs font-medium text-muted">Model
            <select className="mt-1 block h-8 min-w-64 rounded-lg border border-line bg-white px-2 font-mono text-xs text-ink" value={chosen} onChange={(e) => setModel(e.target.value)}>
              {[...new Set(options.map((x) => x.group ?? ""))].map((g) => <optgroup key={g} label={g}>
                {options.filter((x) => (x.group ?? "") === g).map((x) => <option key={x.key} value={x.key}>{x.key}</option>)}</optgroup>)}
            </select></label>
          {format === "openai" && <label className="flex h-8 items-center gap-2 text-xs text-muted"><input type="checkbox" checked={stream} onChange={(e) => setStream(e.target.checked)} className="accent-[var(--color-accent)]" />Stream the reply</label>}
        </div>
        <CodeBlock code={codeFor(lang, format, { model: chosen, system: "You are a helpful assistant.", prompt: "Write a haiku about GPUs.", max_tokens: 256, stream: format === "openai" && stream })} />
        <div className="mt-4 grid gap-3 sm:grid-cols-3">
          {[["key", "1. Create a key", "Keys and policies", "keys"], ["external", "2. Export it", "export API_KEY=sk-…", null], ["playground", "3. Try it", "Open the playground", "playground"]].map(([icon, t, s, href]) => (
            <div key={t} className="rounded-lg border border-line px-3 py-2.5">
              <p className="flex items-center gap-2 text-sm font-medium text-ink"><Icon name={icon as "key"} size={14} className="text-accent" />{t}</p>
              {href ? <span className="text-xs"><TextLink href={href === "keys" ? `/p/${project.id}/gateway?tab=keys` : `/p/${project.id}/playground?model=${encodeURIComponent(chosen)}`}>{s}</TextLink></span>
                : <code className="text-xs text-muted">{s}</code>}
            </div>))}
        </div>
      </Panel>
      <aside className="space-y-4">
        <Panel title="Base URLs">
          <dl className="space-y-3 text-sm">
            <div><dt className="text-xs font-medium text-muted">OpenAI clients</dt><dd className="mt-1"><CopyId value={base} chars={52} /></dd></div>
            <div><dt className="text-xs font-medium text-muted">Anthropic clients</dt><dd className="mt-1"><CopyId value={`${base}/anthropic`} chars={52} /></dd></div>
            <div><dt className="text-xs font-medium text-muted">Authentication</dt><dd className="mt-1 text-xs text-body"><code>Authorization: Bearer</code> or <code>x-api-key</code></dd></div>
          </dl>
        </Panel>
        <Panel title="Endpoints" padded={false}>
          <ul className="divide-y divide-line">
            {formats.map((f) => (
              <li key={f.path} className="flex items-center justify-between gap-3 px-5 py-2.5">
                <div className="min-w-0"><p className="text-sm font-medium text-ink">{f.name}</p><code className="text-2xs text-muted">POST {f.path}</code></div>
                {f.stream ? <Badge value="streaming" tone="accent" /> : <span className="text-2xs text-muted">JSON</span>}
              </li>))}
            <li className="flex items-center justify-between gap-3 px-5 py-2.5">
              <div><p className="text-sm font-medium text-ink">List models</p><code className="text-2xs text-muted">GET /models</code></div><span className="text-2xs text-muted">JSON</span></li>
          </ul>
        </Panel>
        {!!external.data?.items.length && (
          <Panel title="External inference clouds" description="Approved for your organisation by your account team." descriptionVisible padded={false}>
            <ul className="divide-y divide-line" data-external-models>
              {external.data.items.map((m) => (
                <li key={m.model} className="flex items-center justify-between gap-3 px-5 py-2.5">
                  <div className="min-w-0"><code className="text-xs text-ink">{m.model}</code><p className="text-2xs text-muted">{m.provider}{m.region_note ? ` · ${m.region_note}` : ""}</p></div>
                  {m.enabled ? <Badge value="external" tone="warn" label="Leaves our GPUs" /> : <Badge value="off" label="Switched off" />}
                </li>))}
            </ul>
            {external.data.notice && <p className="border-t border-line px-5 py-3 text-2xs text-muted">{external.data.notice}</p>}
          </Panel>)}
        <div className="flex gap-2"><LinkButton href={`/p/${project.id}/gateway?tab=keys`} icon="key" variant="secondary">Create a key</LinkButton>
          <LinkButton href={`/p/${project.id}/playground?model=${encodeURIComponent(chosen)}`} icon="playground" variant="secondary">Open in playground</LinkButton></div>
      </aside>
    </div>
  );
}
