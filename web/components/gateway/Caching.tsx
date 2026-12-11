"use client";
// Prompt caching (A1.14): the serving engine reuses the KV cache of a prompt prefix it has seen; the gateway meters
// those tokens as cached input, priced at a fraction of the input price, and reports the hit rate per resource.
import { useState } from "react";
import { api, Endpoint, Page, qs } from "@/lib/api";
import { compact, money, num } from "@/lib/format";
import { lastDays, ServerlessModel, ThroughputReservation } from "@/lib/platform";
import { Analytics, CacheStats, GatewayOverview, pct } from "@/lib/gateway";
import { notBuilt } from "@/lib/deploy";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Disclosure, EmptyState, ErrorBox, InfoTip, Kpi, Loading, Panel, Segmented } from "@/components/ui";
import { Icon } from "@/components/icons";

export default function Caching() {
  const { project } = useProject();
  const [win, setWin] = useState<"7" | "30">("30");
  const range = lastDays(Number(win));
  const stats = useLoad(() => api<CacheStats>(`/v1/inference/cache-stats${qs({ project_id: project.id, from: range.from, to: range.to })}`), [project.id, win]);
  const a = useLoad(() => api<Analytics>(`/v1/gateway/analytics${qs({ project_id: project.id, days: win })}`).catch(() => null), [project.id, win]);
  const o = useLoad(() => api<GatewayOverview>(`/v1/gateway/overview${qs({ project_id: project.id })}`).catch(() => null), [project.id]);
  const eps = useLoad(() => api<Page<Endpoint>>(`/v1/endpoints${qs({ project_id: project.id })}`).catch(() => null), [project.id]);
  const models = useLoad(() => api<{ items: ServerlessModel[] }>("/v1/inference/serverless/models"), []);
  const res = useLoad(() => api<Page<ThroughputReservation>>(`/v1/inference/reservations${qs({ project_id: project.id })}`).catch(() => null), [project.id]);
  if (notBuilt(stats.error)) return <EmptyState icon="sparkles" title="Cache statistics are not available yet" text="Once the serving engines report cached tokens, the hit rate per deployment shows here." />;
  const items = [...(stats.data?.items ?? [])].sort((x, y) => y.prompt_tokens - x.prompt_tokens);
  const name = (id: string) => {
    const e = eps.data?.items.find((x) => x.id === id);
    if (e) return { title: e.name, sub: `${e.type === "serverless" ? "Serverless endpoint" : "Dedicated"} · ${e.model}` };
    const r = res.data?.items.find((x) => x.id === id);
    if (r) return { title: r.model, sub: "Reserved throughput" };
    const pool = id.match(/^(serverless|shared):(.+)$/);
    return pool ? { title: pool[2], sub: "Serverless pool" } : { title: id.slice(0, 8), sub: "Resource" };
  };
  const prompt = items.reduce((s, i) => s + i.prompt_tokens, 0);
  const cached = items.reduce((s, i) => s + i.cache_read_input_tokens, 0);
  const fraction = Number(o.data?.cached_input_price_fraction ?? 0.25);
  // Money saved, per currency, only from resources with a price; the rest are listed with their reason.
  const priced = items.filter((i) => i.saved !== null && i.saved !== undefined && i.currency);
  const currencies = [...new Set(priced.map((i) => i.currency as string))];
  const savedTotal = currencies.length === 1 ? priced.reduce((s, i) => s + (i.saved ?? 0), 0) : null;
  const unpriced = items.filter((i) => i.saved === null);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2 text-sm text-muted"><p>Prompt caching</p>
          <InfoTip label="About caching">Repeated prompt prefixes are served from cache and billed as cached input. When a request starts with a prefix the engine has already processed (a system prompt, a document, earlier turns), the engine reuses its KV cache. Those tokens skip prefill, arrive faster, and are billed as cached input.</InfoTip></div>
        <Segmented label="Time window" value={win} onChange={setWin} options={[{ key: "7", label: "7 days" }, { key: "30", label: "30 days" }]} />
      </div>
      <ErrorBox error={stats.error} />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Kpi label="Cache hit rate" value={prompt ? pct(cached / prompt) : "–"} note="cached ÷ prompt tokens" />
        <Kpi label="Cached input tokens" value={compact(cached)} note={`of ${compact(prompt)} prompt tokens`} />
        <div data-testid="cache-saved"><Kpi label="Saved by caching" value={savedTotal !== null ? money(savedTotal, currencies[0]) : currencies.length > 1 ? "Several currencies" : "–"}
          note={savedTotal !== null ? `at ${pct(fraction, 0)} of the input price for cached tokens` : unpriced[0]?.saved_reason ?? "No cached tokens in this window"}
          info="Cached input tokens times the difference between the input and cached input price, both from the billing platform. Resources billed by GPU time have no per-token price, so no saving is shown for them." /></div>
        <Kpi label="Time to first token" value={a.data?.totals.p50_ttft_ms ? `${a.data.totals.p50_ttft_ms} ms` : "–"} note="p50" info="Cached prefixes skip prefill." />
      </div>
      <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_380px]">
        <Panel title="Hit rate by serving resource" padded={false} description="Per serving resource, from the engines' own token counters.">
          {stats.loading ? <div className="p-5"><Loading rows={3} /></div> : !items.length ? <p className="px-5 py-10 text-center text-sm text-muted">No prompt tokens in this window yet.</p> : (
            <table className="w-full table-fixed text-left text-sm">
              <thead className="text-xs text-muted"><tr className="border-b border-line">
                <th className="px-5 py-2 font-medium">Serving resource</th><th className="w-[34%] px-3 py-2 font-medium">Hit rate</th>
                <th className="w-28 px-3 py-2 text-right font-medium">Cached</th><th className="w-28 px-3 py-2 text-right font-medium">Prompt</th>
                <th className="w-28 px-5 py-2 text-right font-medium">Saved</th></tr></thead>
              <tbody>{items.map((i) => { const n = name(i.resource_id); return (
                <tr key={i.resource_id} className="border-b border-line last:border-0">
                  <td className="px-5 py-3"><p className="truncate font-medium text-ink">{n.title}</p><p className="truncate text-2xs text-muted">{n.sub}</p></td>
                  <td className="px-3 py-3"><div className="flex items-center gap-2"><span className="h-2 flex-1 rounded-full bg-grid"><span className="block h-2 rounded-full bg-mark" style={{ width: `${i.hit_rate * 100}%` }} /></span>
                    <span className="w-12 text-right tabular text-ink">{pct(i.hit_rate)}</span></div></td>
                  <td className="px-3 py-3 text-right tabular">{num(i.cache_read_input_tokens)}</td>
                  <td className="px-3 py-3 text-right tabular">{num(i.prompt_tokens)}</td>
                  <td className="px-5 py-3 text-right tabular" data-testid="cache-saved-row" title={i.saved_reason ?? undefined}>
                    {i.saved !== null && i.saved !== undefined && i.currency ? money(i.saved, i.currency) : <span className="text-muted">Not priced</span>}</td>
                </tr>); })}</tbody>
            </table>
          )}
        </Panel>
        <div className="space-y-4">
          <Panel title="What cached tokens cost" padded={false} description="Published serverless prices per 1M tokens.">
            <table className="w-full table-fixed text-left text-sm">
              <thead className="text-xs text-muted"><tr className="border-b border-line"><th className="px-4 py-2 font-medium">Model</th>
                <th className="w-24 px-3 py-2 text-right font-medium">Input</th><th className="w-24 px-4 py-2 text-right font-medium">Cached</th></tr></thead>
              <tbody>{(models.data?.items ?? []).filter((m) => m.type === "chat").map((m) => (
                <tr key={m.model} className="border-b border-line last:border-0"><td className="truncate px-4 py-2 font-mono text-xs text-ink" title={m.model}>{m.model}</td>
                  <td className="px-3 py-2 text-right tabular">{money(m.prices_per_million_tokens.input)}</td>
                  <td className="px-4 py-2 text-right font-medium text-ink tabular">{money(m.prices_per_million_tokens.cached_input)}</td></tr>))}</tbody>
            </table>
          </Panel>
          <Disclosure summary="Get more cache hits">
            <ul className="space-y-3 text-sm text-body">
              {["Put what stays the same first: system prompt, tools, documents, then the question.", "Keep the shared prefix byte-for-byte identical across requests.",
                "On a shared llm-d fleet the endpoint picker sends a request to the replica that already holds its prefix."].map((t) => (
                <li key={t} className="flex gap-2"><Icon name="check" size={15} className="mt-1 shrink-0 text-ok" />{t}</li>))}
            </ul>
          </Disclosure>
        </div>
      </div>
    </div>
  );
}
