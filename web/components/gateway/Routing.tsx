"use client";
// Routing and fallback (A1.19). A route is a model name, `route/<name>`, that clients call; its rules pick a chain of
// targets by task (X-Task header or metadata.task) and price, and the gateway tries each target in order until one
// serves. Changing a rule needs no client change.
import { useState } from "react";
import { api, qs } from "@/lib/api";
import { when } from "@/lib/format";
import { RouteRule, RoutingRule, send } from "@/lib/platform";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Button, CodeBlock, CopyId, EmptyState, ErrorBox, Field, inputCls, Loading, Panel, SideSheet } from "@/components/ui";
import { Icon } from "@/components/icons";
import { useModelOptions } from "./KeysPolicies";
import { GATEWAY_BASE } from "@/lib/gateway";

function Chain({ targets, fallback }: { targets: string[]; fallback?: boolean }) {
  if (!targets.length) return <span className="text-xs text-muted">No targets</span>;
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {targets.map((t, i) => (
        <span key={i} className="flex items-center gap-1.5">
          {i > 0 && <span className="flex items-center gap-1 text-[10px] font-medium uppercase tracking-wider text-slate-400"><Icon name="arrowRight" size={12} />{i === 1 ? "on failure" : ""}</span>}
          <span className={`inline-flex items-center gap-1.5 rounded-lg border px-2 py-1 font-mono text-xs ${i === 0 && !fallback ? "border-accent/30 bg-accent-soft text-accent-strong" : "border-line bg-white text-ink"}`}>
            <span className={`h-1.5 w-1.5 rounded-full ${i === 0 && !fallback ? "bg-accent" : "bg-slate-300"}`} />{t}
          </span>
        </span>
      ))}
    </div>
  );
}

function condition(r: RouteRule) {
  const parts = [r.task ? <>task is <code className="font-semibold text-ink">{r.task}</code></> : <>any task</>];
  if (r.max_price_per_mtok !== null && r.max_price_per_mtok !== undefined) parts.push(<>output ≤ <span className="font-semibold text-ink tabular">${r.max_price_per_mtok}</span> /1M</>);
  return <span className="text-xs text-muted">{parts.map((p, i) => <span key={i}>{i > 0 && " and "}{p}</span>)}</span>;
}

export default function RoutingTab() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const routes = useLoad(() => api<{ items: RoutingRule[] }>(`/v1/inference/routes${q}`), [q]);
  const [editing, setEditing] = useState<RoutingRule | "new" | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const canCreate = can(["inference", "serverless"], "create");
  const remove = async (r: RoutingRule) => {
    try { await api(`/v1/inference/routes/${r.name}${q}`, send("DELETE")); routes.reload(); } catch (e) { setErr(e); }
  };
  const items = routes.data?.items ?? [];
  return (
    <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_360px]">
      <div className="min-w-0 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div><h2 className="text-[15px] font-semibold">Routes</h2>
            <p className="text-[13px] text-muted">Rules are checked top to bottom; the first that matches picks the chain. Each chain falls back target by target.</p></div>
          {canCreate && <Button icon="plus" onClick={() => setEditing("new")}>New route</Button>}
        </div>
        <ErrorBox error={routes.error || err} />
        {routes.loading ? <Loading rows={3} /> : !items.length ? (
          <EmptyState icon="gateway" title="No routes yet" text="A route gives clients one stable model name, such as route/support, and lets you change which models answer, by task and price, without a client release."
            action={canCreate ? <Button icon="plus" onClick={() => setEditing("new")}>New route</Button> : undefined} />
        ) : items.map((r) => (
          <Panel key={r.id} padded={false}
            title={<span className="flex items-center gap-2"><Icon name="gateway" size={15} className="text-accent" /><code>{r.model}</code></span>}
            description={`Revision ${r.revision} · updated ${when(r.updated_at)} by ${r.updated_by}`}
            actions={canCreate && <><Button variant="secondary" onClick={() => setEditing(r)}>Edit</Button><Button variant="ghost" onClick={() => remove(r)}>Delete</Button></>}>
            <ol className="divide-y divide-line">
              {r.rules.map((rule, i) => (
                <li key={i} className="grid gap-2 px-5 py-3 md:grid-cols-[13rem_minmax(0,1fr)] md:items-center">
                  <div className="flex items-center gap-2">
                    <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-slate-100 text-[10px] font-bold text-slate-600">{i + 1}</span>
                    <span><span className="block text-[11px] font-semibold uppercase tracking-wider text-muted">When</span>{condition(rule)}</span>
                  </div>
                  <Chain targets={rule.targets} />
                </li>
              ))}
              <li className="grid gap-2 bg-slate-50/60 px-5 py-3 md:grid-cols-[13rem_minmax(0,1fr)] md:items-center">
                <div className="flex items-center gap-2">
                  <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-slate-200 text-slate-600"><Icon name="arrowRight" size={11} /></span>
                  <span><span className="block text-[11px] font-semibold uppercase tracking-wider text-muted">Otherwise</span><span className="text-xs text-muted">default chain</span></span>
                </div>
                {r.default.length ? <Chain targets={r.default} fallback /> : <span className="text-xs text-muted">Refused with routes_exhausted</span>}
              </li>
            </ol>
          </Panel>
        ))}
      </div>
      <aside className="space-y-4">
        <Panel title="Call a route">
          <p className="mb-3 text-[13px] text-muted">Send the route as the model. Pass the task in <code className="text-ink">X-Task</code> or <code className="text-ink">metadata.task</code>.</p>
          <CodeBlock code={`curl ${GATEWAY_BASE}/chat/completions \\
  -H "Authorization: Bearer $API_KEY" \\
  -H "X-Task: summarise" \\
  -d '{"model": "${items[0]?.model ?? "route/support"}",
       "messages": [{"role": "user", "content": "…"}]}'`} />
          <p className="mt-3 text-xs text-muted">The response names the model that answered and the route that chose it.</p>
        </Panel>
        <Panel title="How fallback works">
          <ul className="space-y-2.5 text-[13px] text-body">
            <li className="flex gap-2"><Icon name="check" size={15} className="mt-0.5 shrink-0 text-ok" />A target over the rule's price cap is skipped; one that is overloaded or unavailable falls through to the next.</li>
            <li className="flex gap-2"><Icon name="check" size={15} className="mt-0.5 shrink-0 text-ok" /><span>When no target can serve, the caller gets 503 <code>routes_exhausted</code> with the attempts.</span></li>
            <li className="flex gap-2"><Icon name="check" size={15} className="mt-0.5 shrink-0 text-ok" />Serverless models, your deployments and LoRA adapters can all be targets.</li>
            <li className="flex gap-2"><Icon name="check" size={15} className="mt-0.5 shrink-0 text-ok" />Each change is a new revision and an audit record.</li>
          </ul>
        </Panel>
      </aside>
      {editing && <RouteSheet route={editing === "new" ? null : editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); routes.reload(); }} />}
    </div>
  );
}

function ChainEditor({ value, onChange, options, id }: { value: string[]; onChange: (v: string[]) => void; options: { key: string; group?: string }[]; id: string }) {
  const move = (i: number, d: number) => { const v = [...value]; [v[i], v[i + d]] = [v[i + d], v[i]]; onChange(v); };
  return (
    <div className="mt-1.5 space-y-1.5">
      {value.map((t, i) => (
        <div key={i} className="flex items-center gap-2 rounded-lg border border-line bg-white px-2.5 py-1.5 shadow-sm">
          <span className="w-4 text-center text-[11px] font-semibold text-muted tabular">{i + 1}</span>
          <code className="flex-1 truncate text-xs text-ink">{t}</code>
          <button type="button" aria-label="Move up" disabled={i === 0} onClick={() => move(i, -1)} className="rounded p-0.5 text-muted hover:bg-slate-100 disabled:opacity-30"><Icon name="chevronDown" size={14} className="rotate-180" /></button>
          <button type="button" aria-label="Move down" disabled={i === value.length - 1} onClick={() => move(i, 1)} className="rounded p-0.5 text-muted hover:bg-slate-100 disabled:opacity-30"><Icon name="chevronDown" size={14} /></button>
          <button type="button" aria-label={`Remove ${t}`} onClick={() => onChange(value.filter((_, k) => k !== i))} className="rounded p-0.5 text-muted hover:bg-slate-100 hover:text-red-700"><Icon name="close" size={14} /></button>
        </div>
      ))}
      <select id={id} aria-label="Add a target" className={`${inputCls} mt-0 text-muted`} value="" onChange={(e) => e.target.value && onChange([...value, e.target.value])}>
        <option value="">{value.length ? "Add a fallback target…" : "Add a target…"}</option>
        {[...new Set(options.map((o) => o.group ?? ""))].map((g) => <optgroup key={g} label={g}>
          {options.filter((o) => (o.group ?? "") === g && !value.includes(o.key)).map((o) => <option key={o.key} value={o.key}>{o.key}</option>)}</optgroup>)}
      </select>
    </div>
  );
}

function RouteSheet({ route, onClose, onSaved }: { route: RoutingRule | null; onClose: () => void; onSaved: () => void }) {
  const { project } = useProject();
  const options = useModelOptions();
  const [name, setName] = useState(route?.name ?? "");
  const [rules, setRules] = useState<RouteRule[]>(route?.rules ?? [{ task: "summarise", max_price_per_mtok: null, targets: [] }]);
  const [def, setDef] = useState<string[]>(route?.default ?? []);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const setRule = (i: number, r: Partial<RouteRule>) => setRules(rules.map((x, k) => k === i ? { ...x, ...r } : x));
  const save = async () => {
    setBusy(true);
    try {
      await api(`/v1/inference/routes/${name}${qs({ project_id: project.id })}`, send("PUT", {
        rules: rules.filter((r) => r.targets.length).map((r) => ({ task: r.task?.trim() || null, max_price_per_mtok: r.max_price_per_mtok ?? null, targets: r.targets })), default: def }));
      onSaved();
    } catch (e) { setErr(e); }
    setBusy(false);
  };
  return (
    <SideSheet title={route ? `Edit ${route.model}` : "New route"} subtitle="Rules are checked in order; the first match picks its chain." width="w-[min(640px,100vw)]" onClose={onClose}
      footer={<div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancel</Button>
        <Button onClick={save} disabled={busy || name.length < 2 || (!def.length && !rules.some((r) => r.targets.length))}>{busy ? "Saving…" : "Save route"}</Button></div>}>
      <ErrorBox error={err} />
      <div className="space-y-6">
        <Field label="Route name" htmlFor="rt-name" hint={<>Clients call <code>route/{name || "name"}</code>. Lower-case letters, digits and hyphens.</>}>
          <input id="rt-name" className={inputCls} value={name} disabled={!!route} onChange={(e) => setName(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, "-"))} placeholder="support" /></Field>
        <div>
          <div className="mb-2 flex items-center justify-between"><h3 className="text-[13px] font-semibold">Rules</h3>
            <Button variant="ghost" icon="plus" onClick={() => setRules([...rules, { task: "", max_price_per_mtok: null, targets: [] }])}>Add rule</Button></div>
          <div className="space-y-3">
            {rules.map((r, i) => (
              <div key={i} className="rounded-xl border border-line bg-slate-50/60 p-3">
                <div className="flex items-center justify-between"><span className="text-xs font-semibold text-muted">Rule {i + 1}</span>
                  <button type="button" onClick={() => setRules(rules.filter((_, k) => k !== i))} className="text-xs font-medium text-muted hover:text-red-700">Remove</button></div>
                <div className="mt-2 grid gap-3 sm:grid-cols-2">
                  <Field label="When task is" htmlFor={`rt-task-${i}`} hint="Empty matches any task."><input id={`rt-task-${i}`} className={inputCls} value={r.task ?? ""} onChange={(e) => setRule(i, { task: e.target.value })} placeholder="any" /></Field>
                  <Field label="Max output price per 1M" htmlFor={`rt-price-${i}`} hint="Targets above it are skipped."><input id={`rt-price-${i}`} type="number" step="0.01" min={0} className={inputCls}
                    value={r.max_price_per_mtok ?? ""} onChange={(e) => setRule(i, { max_price_per_mtok: e.target.value === "" ? null : Number(e.target.value) })} placeholder="any" /></Field>
                </div>
                <div className="mt-3"><label className="text-[13px] font-medium text-ink" htmlFor={`rt-t-${i}`}>Send to, in order</label>
                  <ChainEditor id={`rt-t-${i}`} value={r.targets} onChange={(targets) => setRule(i, { targets })} options={options} /></div>
              </div>
            ))}
          </div>
        </div>
        <div>
          <label className="text-[13px] font-semibold text-ink" htmlFor="rt-def">Otherwise (default chain)</label>
          <p className="text-xs text-muted">Used when no rule matches. Each target is tried in order.</p>
          <ChainEditor id="rt-def" value={def} onChange={setDef} options={options} />
        </div>
        {route && <p className="text-xs text-muted">Saving creates revision {route.revision + 1}. Route id <CopyId value={route.id} /></p>}
      </div>
    </SideSheet>
  );
}
