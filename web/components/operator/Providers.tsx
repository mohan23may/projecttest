"use client";
// Inference clouds: the operator connects an external inference cloud (Baseten, Fireworks AI, Together AI or any
// OpenAI-compatible endpoint, such as another neocloud or a private VPC deployment) and approves, per customer, who
// may call it (api/app/products/platform/providers.py). The provider's API key is never entered here: the connection
// names the secret (PROVIDER_KEY_<NAME>) that the deployment fills from its secret store. One person requests a
// customer's access, a different person approves it. Customers call ext/<connection>/<model> through the AI gateway.
import { useEffect, useState } from "react";
import { AUTH_MODE } from "@/lib/api";
import { when } from "@/lib/format";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, ErrorBox, Field, inputCls, Loading, Note, Panel, SideSheet, StatTile, Table } from "@/components/ui";
import type { OpApi } from "@/components/operator/opApi";

type Kind = { key: string; label: string; base_url: string | null };
type Grant = { id: string; organisation_id: string; organisation_name: string; status: "pending" | "approved" | "revoked";
  requested_by: string; requested_at: string; approved_by: string | null; approved_at: string | null };
type Conn = { id: string; slug: string; kind: string; name: string; label: string; effective_base_url: string; key_ref: string;
  key_present: boolean; region_note: string; enabled: boolean; models: { id: string; alias: string }[];
  callable_models: string[]; grants: Grant[] };
type List = { kinds: Kind[]; adapter: "mock" | "http"; items: Conn[] };
type Check = { ok: boolean; status: number; message: string; models: { id: string; alias: string; listed_by_provider: boolean | null }[] };
type Accounts = { items: { organisation_id: string; organisation_name: string }[] };

const NAME_KEY = "console.operatorName";
const GRANT: Record<Grant["status"], { label: string; tone: "ok" | "warn" | "neutral" }> = {
  approved: { label: "Approved", tone: "ok" }, pending: { label: "Waiting for approval", tone: "warn" }, revoked: { label: "Revoked", tone: "neutral" },
};

export function Providers({ op }: { op: OpApi }) {
  const [name, setName] = useState("");
  useEffect(() => { setName(window.sessionStorage.getItem(NAME_KEY) ?? ""); }, []);
  const as = (n: string) => { setName(n); window.sessionStorage.setItem(NAME_KEY, n); };
  const call = <T,>(path: string, init?: RequestInit) =>
    op<T>(path, { ...init, headers: { "Content-Type": "application/json", ...(init?.headers ?? {}), ...(name ? { "X-Operator-Name": name } : {}) } });
  const list = useLoad(() => call<List>("/v1/internal/providers"), [name]);
  const orgs = useLoad(() => call<Accounts>("/v1/internal/commercial/accounts"), []);
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState<Conn | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const items = list.data?.items ?? [];
  const grants = items.flatMap((c) => c.grants.map((g) => ({ ...g, conn: c })));
  const me = `dev-operator${name ? `:${name}` : ""}`;
  const act = async (path: string, body: unknown = {}) => {
    setErr(null);
    try { await call(path, { method: "POST", body: JSON.stringify(body) }); list.reload(); } catch (e) { setErr(e); }
  };

  return (
    <div className="space-y-5">
      <Note>Connect an external inference cloud and choose which customers may call it. Requests to these models leave your GPUs, so each customer is approved by a second person and can be revoked at any time. Customers call <code>ext/&lt;connection&gt;/&lt;model&gt;</code> with their usual key; tokens are metered on their own SKUs and priced in the billing platform.</Note>
      {AUTH_MODE === "mock" && (
        <Field label="Acting as (development only)" htmlFor="pv-name" hint="With single sign-on your operator account names you.">
          <input id="pv-name" className={`${inputCls} w-64`} placeholder="for example partner.lead" value={name} onChange={(e) => as(e.target.value)} />
        </Field>
      )}
      <div className="grid gap-3 sm:grid-cols-3">
        <StatTile label="Connections" value={items.length} note={list.data ? (list.data.adapter === "mock" ? "Mock provider: no network calls" : "Live provider calls") : undefined} />
        <StatTile label="Customers approved" value={grants.filter((g) => g.status === "approved").length} tone="ok" />
        <StatTile label="Waiting for approval" value={grants.filter((g) => g.status === "pending").length} tone={grants.some((g) => g.status === "pending") ? "warn" : undefined} />
      </div>
      <ErrorBox error={list.error || err} />
      <Panel title="Connected inference clouds" description="Click a connection to check it, switch it off or give a customer access." descriptionVisible padded={false}
        actions={<Button onClick={() => setAdding(true)}>Connect a cloud</Button>}>
        {list.loading ? <Loading rows={2} /> : <Table rows={items} caption="Inference cloud connections" maxColumns={6} onRowClick={(c) => setOpen(c)}
          empty="No inference cloud connected yet."
          columns={[
            { label: "Connection", render: (c) => <span><span className="font-medium text-ink">{c.name}</span><span className="block text-xs text-muted">{c.label}</span></span> },
            { label: "Models customers call", render: (c) => <span className="font-mono text-xs">{c.callable_models.join(", ")}</span> },
            { label: "Secret", render: (c) => <span className="font-mono text-xs" title={c.key_present ? "Set in this deployment" : "Not set in this deployment"}>{c.key_ref}{c.key_present ? "" : " (not set)"}</span> },
            { label: "Region", render: (c) => c.region_note || "—" },
            { label: "Customers", align: "right", render: (c) => c.grants.filter((g) => g.status === "approved").length },
            { label: "Status", render: (c) => <Badge value={c.enabled ? "on" : "off"} tone={c.enabled ? "ok" : "neutral"} label={c.enabled ? "On" : "Switched off"} /> },
          ]} />}
      </Panel>
      {grants.some((g) => g.status === "pending") && (
        <Panel title="Customer access waiting for approval" description="Approve as a different person from the one who asked." descriptionVisible>
          <ul className="space-y-2 text-sm">
            {grants.filter((g) => g.status === "pending").map((g) => (
              <li key={g.id} className="flex flex-wrap items-center gap-3" data-grant={g.organisation_name}>
                <span className="min-w-0 flex-1"><span className="font-medium text-ink">{g.organisation_name}</span> to call {g.conn.name} ({g.conn.callable_models.join(", ")}).
                  <span className="text-muted"> Asked by {g.requested_by}, {when(g.requested_at)}.</span></span>
                <Button onClick={() => act(`/v1/internal/providers/grants/${g.id}/approve`)} disabled={g.requested_by === me}
                  title={g.requested_by === me ? "A different person must approve" : undefined}>Approve</Button>
                <Button variant="secondary" onClick={() => act(`/v1/internal/providers/grants/${g.id}/revoke`)}>Refuse</Button>
              </li>))}
          </ul>
        </Panel>
      )}
      {adding && list.data && <ConnectSheet kinds={list.data.kinds} call={call} onClose={() => setAdding(false)} onDone={() => { setAdding(false); list.reload(); }} />}
      {open && <ConnSheet conn={items.find((c) => c.id === open.id) ?? open} orgs={orgs.data?.items ?? []} call={call}
        onClose={() => setOpen(null)} onChange={() => list.reload()} />}
    </div>
  );
}

function ConnectSheet({ kinds, call, onClose, onDone }: { kinds: Kind[]; call: OpApi; onClose: () => void; onDone: () => void }) {
  const [kind, setKind] = useState(kinds[0]?.key ?? "baseten");
  const [slug, setSlug] = useState("");
  const [base, setBase] = useState("");
  const [keyRef, setKeyRef] = useState("PROVIDER_KEY_");
  const [region, setRegion] = useState("");
  const [models, setModels] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const k = kinds.find((x) => x.key === kind);
  const save = async () => {
    setBusy(true); setErr(null);
    const parsed = models.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
      const [id, alias] = l.split(/\s+as\s+/);
      return { id: id.trim(), alias: (alias ?? id.split("/").pop() ?? id).trim().toLowerCase() };
    });
    try {
      await call("/v1/internal/providers", { method: "POST", body: JSON.stringify({ kind, slug, key_ref: keyRef, region_note: region, models: parsed,
        ...(k?.base_url ? {} : { base_url: base }) }) });
      onDone();
    } catch (e) { setErr(e); }
    setBusy(false);
  };
  return (
    <SideSheet title="Connect an inference cloud" subtitle="The provider's API key is not entered here: name the secret that holds it." onClose={onClose}
      footer={<div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancel</Button><Button onClick={save} disabled={busy}>{busy ? "Connecting…" : "Connect"}</Button></div>}>
      <ErrorBox error={err} />
      <div className="space-y-4">
        <Field label="Provider" htmlFor="pv-kind">
          <select id="pv-kind" className={inputCls} value={kind} onChange={(e) => setKind(e.target.value)}>
            {kinds.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}
          </select>
        </Field>
        {k?.base_url ? <p className="text-xs text-muted">Base URL: <span className="font-mono">{k.base_url}</span></p> : (
          <Field label="Base URL" htmlFor="pv-base" hint="https only, for example https://llm.example.com/v1">
            <input id="pv-base" className={inputCls} value={base} onChange={(e) => setBase(e.target.value)} />
          </Field>)}
        <Field label="Connection name" htmlFor="pv-slug" hint="Lower-case; customers call ext/<name>/<model>.">
          <input id="pv-slug" className={inputCls} value={slug} onChange={(e) => setSlug(e.target.value.toLowerCase())} maxLength={31} />
        </Field>
        <Field label="Secret holding the API key" htmlFor="pv-key" hint="An environment variable PROVIDER_KEY_<NAME>, filled from your secret store.">
          <input id="pv-key" className={`${inputCls} font-mono`} value={keyRef} onChange={(e) => setKeyRef(e.target.value.toUpperCase())} />
        </Field>
        <Field label="Region and terms note" htmlFor="pv-region" hint="Shown to customers: where their requests are processed.">
          <input id="pv-region" className={inputCls} value={region} onChange={(e) => setRegion(e.target.value)} maxLength={200} />
        </Field>
        <Field label="Models customers may call" htmlFor="pv-models" hint="One per line: the provider's model id, optionally 'as <alias>'.">
          <textarea id="pv-models" className={`${inputCls} font-mono`} rows={4} value={models} onChange={(e) => setModels(e.target.value)} />
        </Field>
      </div>
    </SideSheet>
  );
}

function ConnSheet({ conn, orgs, call, onClose, onChange }: { conn: Conn; orgs: Accounts["items"]; call: OpApi; onClose: () => void; onChange: () => void }) {
  const [check, setCheck] = useState<Check | null>(null);
  const [org, setOrg] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const run = async (fn: () => Promise<unknown>) => { setErr(null); try { await fn(); onChange(); } catch (e) { setErr(e); } };
  return (
    <SideSheet title={conn.name} subtitle={`${conn.label} · ${conn.effective_base_url}`} onClose={onClose}
      footer={<div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Close</Button></div>}>
      <ErrorBox error={err} />
      <div className="space-y-4 text-sm">
        <div className="flex flex-wrap gap-2">
          <Button variant="secondary" onClick={() => run(async () => setCheck(await call<Check>(`/v1/internal/providers/${conn.id}/check`, { method: "POST", body: "{}" })))}>Check connection</Button>
          <Button variant="secondary" onClick={() => run(() => call(`/v1/internal/providers/${conn.id}`, { method: "PATCH", body: JSON.stringify({ enabled: !conn.enabled }) }))}>
            {conn.enabled ? "Switch off" : "Switch on"}</Button>
        </div>
        {check && <p data-check={check.ok ? "ok" : "failed"} className={check.ok ? "text-ok" : "text-bad"}>{check.ok ? "Connected" : "Not connected"}: {check.message}
          {check.models.some((m) => m.listed_by_provider === false) ? ` Not listed by the provider: ${check.models.filter((m) => m.listed_by_provider === false).map((m) => m.id).join(", ")}.` : ""}</p>}
        <div>
          <p className="mb-1 font-medium text-ink">Models</p>
          <ul className="space-y-1">{conn.models.map((m) => <li key={m.alias}><span className="font-mono text-xs">ext/{conn.slug}/{m.alias}</span> <span className="text-muted">→ {m.id}</span></li>)}</ul>
        </div>
        <div>
          <p className="mb-1 font-medium text-ink">Customers</p>
          {conn.grants.length === 0 ? <p className="text-muted">No customer has access yet.</p> : (
            <ul className="space-y-1">{conn.grants.map((g) => (
              <li key={g.id} className="flex items-center gap-2"><span className="flex-1">{g.organisation_name}</span>
                <Badge value={g.status} tone={GRANT[g.status].tone} label={GRANT[g.status].label} />
                {g.status === "approved" && <Button variant="secondary" onClick={() => run(() => call(`/v1/internal/providers/grants/${g.id}/revoke`, { method: "POST", body: "{}" }))}>Revoke</Button>}
              </li>))}</ul>)}
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Give a customer access" htmlFor="pv-org" hint="A different person approves it.">
            <select id="pv-org" className={`${inputCls} w-64`} value={org} onChange={(e) => setOrg(e.target.value)}>
              <option value="">Choose a customer</option>
              {orgs.map((o) => <option key={o.organisation_id} value={o.organisation_id}>{o.organisation_name}</option>)}
            </select>
          </Field>
          <Button disabled={!org} onClick={() => run(async () => { await call(`/v1/internal/providers/${conn.id}/grants`, { method: "POST", body: JSON.stringify({ organisation_id: org }) }); setOrg(""); })}>Ask for approval</Button>
        </div>
      </div>
    </SideSheet>
  );
}
