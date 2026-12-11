"use client";
// Keys and policies (programme A1.3): API keys held by the gateway (the console keeps the name and last four characters
// only), the project's policy and a policy per key: requests and tokens per minute, a monthly token budget and the
// approved-model list. Over-budget and unapproved requests are refused by the gateway.
import { useState } from "react";
import { api, ApiKey, Endpoint, Page, qs } from "@/lib/api";
import { compact, num, when } from "@/lib/format";
import { Analytics, tokensOf } from "@/lib/gateway";
import { Policy, send, ServerlessModel } from "@/lib/platform";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, CodeBlock, EmptyState, ErrorBox, Field, InfoTip, inputCls, Loading, MultiSelect, Note, Panel, SideSheet, Table, TextLink } from "@/components/ui";
import { DraftBanner } from "@/components/Assistant";
import { useDraft } from "@/lib/assistant";

type AssistantDraft = ReturnType<typeof useDraft>;
import { Icon } from "@/components/icons";

type Draft = { rpm: string; tpm: string; budget: string; models: string[] };
const toDraft = (p?: Policy | null): Draft => ({ rpm: p?.requests_per_minute?.toString() ?? "", tpm: p?.tokens_per_minute?.toString() ?? "",
  budget: p?.token_budget?.toString() ?? "", models: p?.approved_models ?? [] });
const n = (s: string) => s.trim() === "" ? null : Number(s);

export function useModelOptions() {
  const { project } = useProject();
  const models = useLoad(() => api<{ items: ServerlessModel[] }>("/v1/inference/serverless/models"), []);
  const eps = useLoad(() => api<Page<Endpoint>>(`/v1/endpoints${qs({ project_id: project.id })}`).catch(() => ({ items: [], next_cursor: null })), [project.id]);
  return [
    ...(models.data?.items ?? []).map((m) => ({ key: m.model, label: m.model, group: "Serverless" })),
    ...(eps.data?.items ?? []).filter((e) => e.status !== "deleted").map((e) => ({ key: e.model, label: e.model, group: "Your deployments" })),
  ];
}

export default function KeysPolicies() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const keys = useLoad(() => api<Page<ApiKey>>(`/v1/api-keys${q}`), [q]);
  const policies = useLoad(() => api<{ items: Policy[] }>(`/v1/inference/policies${q}`), [q]);
  const usage = useLoad(() => api<Analytics>(`/v1/gateway/analytics${qs({ project_id: project.id, days: 30 })}`).catch(() => null), [q]);
  const options = useModelOptions();
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<{ key: ApiKey | null } | null>(null);
  const [err, setErr] = useState<unknown>(null);
  // The assistant's drafts (docs/ASSISTANT.md) open the key or project-policy sheet filled in; their buttons commit.
  const keyDraft = useDraft("api-key", () => setCreating(true));
  const policyDraft = useDraft("policy", () => setEditing({ key: null }));
  // An `inference` key calls models and needs only `use` (routers/api_keys.py SCOPE_ACTION): inference users create their own.
  const canCreate = can(["inference", "serverless"], "use");
  const canManage = can(["inference", "serverless"], "manage");
  const all = keys.data?.items ?? [];
  const active = all.filter((k) => !k.revoked_at);
  const projectPolicy = policies.data?.items.find((p) => p.scope === "project") ?? null;
  const policyOf = (k: ApiKey) => policies.data?.items.find((p) => p.api_key_id === k.id) ?? null;
  // The analytics name keys by their display name; match on it.
  const usedBy = (k: ApiKey) => usage.data?.by_key.find((b) => b.key === k.name);
  const revoke = async (k: ApiKey) => {
    try { await api(`/v1/api-keys/${k.id}${q}`, { method: "DELETE" }); keys.reload(); } catch (e) { setErr(e); }
  };
  const limits = (p: Policy | null) => p ? [p.requests_per_minute && `${compact(p.requests_per_minute)} req/min`, p.tokens_per_minute && `${compact(p.tokens_per_minute)} tok/min`,
    p.token_budget !== null && `${compact(p.token_budget)} / month`].filter(Boolean).join(" · ") || "No limits set" : null;

  return (
    <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_340px]">
      <div className="min-w-0 space-y-4">
        <ErrorBox error={keys.error || policies.error || err} />
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0 flex-1">
            <h2 className="text-lg font-semibold">API keys</h2>
            <div className="flex items-center gap-2 text-sm text-muted"><p>{active.length} active.</p>
              <InfoTip label="About API keys">The gateway holds the secret; the console keeps the name and the last four characters.</InfoTip></div>
          </div>
          {canCreate && <Button icon="plus" onClick={() => setCreating(true)}>Create API key</Button>}
        </div>
        {keys.loading ? <Loading rows={3} /> : <Table rows={all} caption="API keys"
          empty={<EmptyState icon="key" title="No API keys yet" text="Create one key per application to limit and revoke it."
            action={canCreate ? <Button icon="plus" onClick={() => setCreating(true)}>Create API key</Button> : undefined} />}
          columns={[
            { label: "Name", render: (k) => <><p className="font-medium text-ink">{k.name}</p><p className="text-xs text-muted">{when(k.created_at)} · {k.created_by}</p></> },
            { label: "Key", render: (k) => <code className="rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-700">sk-…{k.last_four}</code> },
            { label: "Policy", render: (k) => { const p = policyOf(k); return p
              ? <div><p className="text-xs text-ink">{limits(p)}</p><p className="text-xs text-muted">{p.approved_models?.length ? `${p.approved_models.length} approved models` : "All models"}</p></div>
              : <span className="text-xs text-muted">Project policy</span>; } },
            { label: "Last 30 days", render: (k) => { const u = usedBy(k); const p = policyOf(k);
              if (!u) return <span className="text-xs text-muted">No traffic</span>;
              const used = tokensOf(u);
              return <div className="min-w-28"><p className="text-xs tabular text-ink">{num(u.requests)} req · {compact(used)} tok</p>
                {p?.token_budget ? <span className="mt-1 block h-1 w-28 rounded-full bg-grid"><span className="block h-1 rounded-full bg-mark" style={{ width: `${Math.min(100, (used / p.token_budget) * 100)}%` }} /></span> : null}</div>; } },
            { label: "", render: (k) => k.revoked_at ? <Badge value="revoked" tone="neutral" /> : <div className="flex gap-2">
              {canManage && <Button variant="secondary" onClick={() => setEditing({ key: k })}>Policy</Button>}
              <Button variant="ghost" onClick={() => revoke(k)}>Revoke</Button></div> },
          ]} />}
      </div>

      <aside className="space-y-4">
        <Panel title="Project policy" description="Applies to every key. A key's own policy can only be tighter."
          actions={canManage ? <Button variant="secondary" onClick={() => setEditing({ key: null })}>Edit</Button> : undefined}>
          {policies.loading ? <Loading rows={2} /> : <dl className="space-y-3 text-sm">
            {[["Requests per minute", projectPolicy?.requests_per_minute ? num(projectPolicy.requests_per_minute) : "Published limit"],
              ["Tokens per minute", projectPolicy?.tokens_per_minute ? num(projectPolicy.tokens_per_minute) : "Published limit"],
              ["Monthly token budget", projectPolicy?.token_budget !== null && projectPolicy?.token_budget !== undefined ? num(projectPolicy.token_budget) : "None"]].map(([k, v]) => (
              <div key={k} className="flex items-baseline justify-between gap-3"><dt className="text-muted">{k}</dt><dd className="font-medium text-ink tabular">{v}</dd></div>))}
            <div>
              <dt className="text-muted">Approved models</dt>
              <dd className="mt-2 flex flex-wrap gap-2">{projectPolicy?.approved_models?.length
                ? projectPolicy.approved_models.map((m) => <code key={m} className="rounded bg-slate-100 px-1.5 py-0.5 text-2xs text-slate-700">{m}</code>)
                : <span className="text-sm font-medium text-ink">All models</span>}</dd>
            </div>
          </dl>}
        </Panel>
        <Panel title="What the gateway refuses">
          <ul className="space-y-3 text-sm text-body">
            {[["rate_limit_exceeded", "429 with Retry-After when a per-minute limit is reached"], ["token_budget_exceeded", "429 once the month's budget is used"],
              ["model_not_approved", "403 for a model outside the approved list"], ["invalid_api_key", "401 for a revoked or unknown key"]].map(([c, t]) => (
              <li key={c}><code className="text-xs font-semibold text-ink">{c}</code><p className="text-xs text-muted">{t}</p></li>))}
          </ul>
        </Panel>
      </aside>

      {creating && <CreateKey ad={keyDraft} onClose={() => setCreating(false)} onCreated={() => keys.reload()} />}
      {editing && <PolicySheet ad={editing.key ? null : policyDraft} apiKey={editing.key} policy={editing.key ? policyOf(editing.key) : projectPolicy} options={options}
        onClose={() => setEditing(null)} onSaved={() => { policies.reload(); setEditing(null); }} />}
    </div>
  );
}

function CreateKey({ ad, onClose, onCreated }: { ad: AssistantDraft; onClose: () => void; onCreated: () => void }) {
  const { project } = useProject();
  const [name, setName] = useState(typeof ad.draft?.d.name === "string" ? ad.draft.d.name : "");
  const [secret, setSecret] = useState<string | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const create = async () => {
    setBusy(true);
    try { const k = await api<ApiKey & { secret: string }>(`/v1/api-keys${qs({ project_id: project.id })}`, send("POST", { name, scopes: ["inference"] }));
      setSecret(k.secret); setErr(null); onCreated(); } catch (e) { setErr(e); }
    setBusy(false);
  };
  return (
    <SideSheet title={secret ? "Copy your API key" : "Create API key"} subtitle={secret ? name : "One key per application makes limits and revocation precise."} onClose={onClose}
      footer={<div className="flex justify-end gap-2">{secret ? <Button onClick={onClose}>Done</Button> : <>
        <Button variant="secondary" onClick={onClose}>Cancel</Button><Button onClick={create} disabled={busy || name.length < 2}>{busy ? "Creating…" : "Create key"}</Button></>}</div>}>
      <ErrorBox error={err} />
      {!secret ? (
        <form onSubmit={(e) => { e.preventDefault(); if (name.length >= 2) create(); }}>
          <DraftBanner draft={ad.draft} committed={false} onDismiss={ad.dismiss} commit="Create key" />
          <Field label="Name" htmlFor="kname" hint="For example web-app, mobile-app or nightly-evals." suggested={ad.has("name")}><input id="kname" autoFocus className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field>
        </form>
      ) : (
        <>
          <Note tone="warn">This is the only time the key is shown. Store it in your secret manager now; the console keeps the last four characters only.</Note>
          <CodeBlock code={secret} />
          <h3 className="mb-2 mt-6 text-sm font-semibold">Try it</h3>
          <CodeBlock code={`export API_KEY=${secret.slice(0, 10)}…\ncurl ${process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"}/v1/inference/models -H "Authorization: Bearer $API_KEY"`} />
          <p className="mt-3 flex items-center gap-2 text-xs text-muted"><Icon name="info" size={14} />Paste the key into the <TextLink href={`/p/${project.id}/playground`}>playground</TextLink> to chat through the gateway.</p>
        </>
      )}
    </SideSheet>
  );
}

function PolicySheet({ ad, apiKey, policy, options, onClose, onSaved }: { ad: AssistantDraft | null; apiKey: ApiKey | null; policy: Policy | null;
  options: { key: string; label: string; group?: string }[]; onClose: () => void; onSaved: () => void }) {
  const { project } = useProject();
  const q = qs({ project_id: project.id });
  const suggested = ad?.has("token_budget") ? String(ad.draft!.d.token_budget) : null;
  const [d, setD] = useState<Draft>(() => ({ ...toDraft(policy), ...(suggested ? { budget: suggested } : {}) }));
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const path = apiKey ? `/v1/inference/policies/keys/${apiKey.id}${q}` : `/v1/inference/policies/project${q}`;
  const save = async () => {
    setBusy(true);
    try { await api(path, send("PUT", { requests_per_minute: n(d.rpm), tokens_per_minute: n(d.tpm), token_budget: n(d.budget),
      approved_models: d.models.length ? d.models : null })); onSaved(); } catch (e) { setErr(e); }
    setBusy(false);
  };
  const remove = async () => {
    setBusy(true);
    try { await api(path, send("DELETE")); onSaved(); } catch (e) { setErr(e); }
    setBusy(false);
  };
  const extra = d.models.filter((m) => !options.some((o) => o.key === m)).map((m) => ({ key: m, label: m, group: "Other" }));
  return (
    <SideSheet title={apiKey ? `Policy for ${apiKey.name}` : "Project policy"} subtitle={apiKey ? `Key sk-…${apiKey.last_four}. Tighter than the project policy, never looser.` : "Applies to every key in the project."}
      onClose={onClose} footer={<div className="flex justify-between gap-2">
        {apiKey && policy ? <Button variant="danger" onClick={remove} disabled={busy}>Remove key policy</Button> : <span />}
        <div className="flex gap-2"><Button variant="secondary" onClick={onClose}>Cancel</Button><Button onClick={save} disabled={busy}>{busy ? "Saving…" : "Save policy"}</Button></div>
      </div>}>
      <ErrorBox error={err} />
      <form className="space-y-5" onSubmit={(e) => { e.preventDefault(); save(); }}>
        {ad && <DraftBanner draft={ad.draft} committed={false} onDismiss={ad.dismiss} commit="Save policy" />}
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Requests per minute" htmlFor="p-rpm" hint="Empty uses the published limit."><input id="p-rpm" type="number" min={1} className={`${inputCls} tabular`} value={d.rpm} onChange={(e) => setD({ ...d, rpm: e.target.value })} placeholder="Published" /></Field>
          <Field label="Tokens per minute" htmlFor="p-tpm" hint="Input and output together."><input id="p-tpm" type="number" min={1} className={`${inputCls} tabular`} value={d.tpm} onChange={(e) => setD({ ...d, tpm: e.target.value })} placeholder="Published" /></Field>
        </div>
        <Field label="Monthly token budget" htmlFor="p-bud" suggested={!!suggested && d.budget === suggested} hint="Resets on the first of each month (UTC). Requests over it are refused with token_budget_exceeded.">
          <input id="p-bud" type="number" min={0} className={`${inputCls} tabular`} value={d.budget} onChange={(e) => setD({ ...d, budget: e.target.value })} placeholder="No budget" /></Field>
        <div>
          <label htmlFor="p-models" className="block text-sm font-medium text-ink">Approved models</label>
          <div className="mt-1 flex items-center gap-2 text-xs text-muted"><p>Empty allows every model.</p>
            <InfoTip label="About approved models">Leave empty to allow every model the project can reach. Routes resolve to a model, which must be approved.</InfoTip></div>
          <MultiSelect id="p-models" options={[...options, ...extra]} value={d.models} onChange={(models) => setD({ ...d, models })} />
        </div>
      </form>
    </SideSheet>
  );
}
