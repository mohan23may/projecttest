"use client";
// Commercial: the commercial team's page to define each customer account and its usage (api/app/products/platform/
// commercial.py). One person proposes the offer, the usage tiers the customer's keys may call and the monthly token
// commitment; a different person approves it. The gateway enforces only the approved profile. Prices and discounts
// are not set here: they live in the billing platform. Usage is month to date from the MeteringAdapter.
import { useEffect, useState } from "react";
import { AUTH_MODE } from "@/lib/api";
import { compact, when } from "@/lib/format";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, ErrorBox, Field, inputCls, Loading, Note, Panel, SideSheet, StatTile, Table } from "@/components/ui";
import type { OpApi } from "@/components/operator/opApi";

type Profile = { offer: string; allowed_tiers: string[]; monthly_token_commit_millions: number; billing_plan_ref: string; note: string };
type Usage = { available: boolean; total_tokens?: number; as_of?: string };
type Account = {
  organisation_id: string; organisation_name: string; billing_mode: string; status: "not_set" | "pending_approval" | "approved";
  version: number; approved: Profile | null; approved_by: string | null; approved_at: string | null;
  pending: Profile | null; requested_by: string | null; requested_at: string | null;
  history: { at: string; by: string; action: string }[]; usage?: Usage;
};
type Accounts = { offers: { key: string; label: string }[]; tiers: string[]; items: Account[] };

const NAME_KEY = "console.operatorName";
const TIER_LABEL: Record<string, string> = { batch: "Batch", background: "Background", standard: "Standard", priority: "Priority" };
const TIER_HINT: Record<string, string> = {
  batch: "Spare capacity, results within 24 hours",
  background: "Best effort, shed early under load",
  standard: "The default class; always included",
  priority: "Shed last; keeps its latency under load",
};
const STATUS: Record<Account["status"], { label: string; tone: "ok" | "warn" | "neutral" }> = {
  approved: { label: "Approved", tone: "ok" }, pending_approval: { label: "Waiting for approval", tone: "warn" },
  not_set: { label: "Not set: all tiers open", tone: "neutral" },
};

export function Commercial({ op }: { op: OpApi }) {
  const [name, setName] = useState("");
  useEffect(() => { setName(window.sessionStorage.getItem(NAME_KEY) ?? ""); }, []);
  const as = (n: string) => { setName(n); window.sessionStorage.setItem(NAME_KEY, n); };
  // In development one shared operator key stands for everyone, so the page names the person (X-Operator-Name).
  // With single sign-on the operator realm token names them and the header is ignored.
  const call = <T,>(path: string, init?: RequestInit) =>
    op<T>(path, { ...init, headers: { ...(init?.headers ?? {}), ...(name ? { "X-Operator-Name": name } : {}) } });
  const list = useLoad(() => call<Accounts>("/v1/internal/commercial/accounts"), [name]);
  const [editing, setEditing] = useState<Account | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const items = list.data?.items ?? [];
  const offerLabel = (k?: string) => list.data?.offers.find((o) => o.key === k)?.label.split(":")[0] ?? "—";
  const decide = async (a: Account, verb: "approve" | "reject") => {
    setErr(null);
    try { await call(`/v1/internal/commercial/accounts/${a.organisation_id}/${verb}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }); list.reload(); }
    catch (e) { setErr(e); }
  };
  const count = (s: Account["status"]) => items.filter((a) => a.status === s).length;

  return (
    <div className="space-y-5">
      <Note>Define what each customer has bought: the offer, the usage tiers its keys may call and the monthly token commitment. One person proposes, a different person approves, and only the approved profile is enforced at the AI gateway. Prices and discounts are set in the billing platform.</Note>
      {AUTH_MODE === "mock" && (
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Acting as (development only)" htmlFor="cm-name" hint="With single sign-on your operator account names you.">
            <input id="cm-name" className={`${inputCls} w-64`} placeholder="for example sales.lead" value={name} onChange={(e) => as(e.target.value)} />
          </Field>
        </div>
      )}
      <div className="grid gap-3 sm:grid-cols-3">
        <StatTile label="Approved" value={count("approved")} tone="ok" />
        <StatTile label="Waiting for approval" value={count("pending_approval")} tone={count("pending_approval") ? "warn" : undefined} />
        <StatTile label="Not set" value={count("not_set")} note="Set every account before go-live" tone={count("not_set") ? "warn" : undefined} />
      </div>
      <ErrorBox error={list.error || err} />
      <Panel title="Accounts and usage tiers" description="Click an account to set up or change its profile." descriptionVisible padded={false}>
        {list.loading ? <Loading rows={3} /> : <Table rows={items} caption="Customer accounts" maxColumns={6} onRowClick={(a) => setEditing(a)}
          columns={[
            { label: "Customer", render: (a) => <span className="font-medium text-ink">{a.organisation_name}</span> },
            { label: "Offer", render: (a) => offerLabel(a.approved?.offer) },
            { label: "Usage tiers", render: (a) => a.approved
              ? <span className="flex flex-wrap gap-1">{a.approved.allowed_tiers.map((t) => <Badge key={t} value={t} tone={t === "priority" ? "accent" : "neutral"} label={TIER_LABEL[t]} />)}</span>
              : <span className="text-xs text-muted">All open</span> },
            { label: "Commitment", align: "right", render: (a) => a.approved?.monthly_token_commit_millions ? `${compact(a.approved.monthly_token_commit_millions * 1e6)} tokens/mo` : "—" },
            { label: "Used this month", align: "right", render: (a) => a.usage?.available ? <span title={a.usage.as_of ? `Data as of ${when(a.usage.as_of)}` : undefined}>{compact(a.usage.total_tokens ?? 0)}</span> : "—" },
            { label: "Status", render: (a) => <Badge value={a.status} tone={STATUS[a.status].tone} label={STATUS[a.status].label} /> },
          ]} />}
      </Panel>
      {items.some((a) => a.pending) && (
        <Panel title="Waiting for approval" description="Approve or reject as a different person from the one who proposed." descriptionVisible>
          <ul className="space-y-2 text-sm">
            {items.filter((a) => a.pending).map((a) => (
              <li key={a.organisation_id} className="flex flex-wrap items-center gap-3" data-pending={a.organisation_name}>
                <span className="min-w-0 flex-1"><span className="font-medium text-ink">{a.organisation_name}</span>: {offerLabel(a.pending?.offer)}, tiers {a.pending?.allowed_tiers.map((t) => TIER_LABEL[t]).join(", ")}
                {a.pending?.monthly_token_commit_millions ? `, ${compact(a.pending.monthly_token_commit_millions * 1e6)} tokens a month` : ""}.
                <span className="text-muted"> Proposed by {a.requested_by}{a.requested_at ? `, ${when(a.requested_at)}` : ""}.</span></span>
                <Button onClick={() => decide(a, "approve")} disabled={`dev-operator:${name}` === a.requested_by || (!name && a.requested_by === "dev-operator")}
                  title={`dev-operator:${name}` === a.requested_by ? "A different person must approve" : undefined}>Approve</Button>
                <Button variant="secondary" onClick={() => decide(a, "reject")}>Reject</Button>
              </li>))}
          </ul>
        </Panel>
      )}
      {editing && list.data && <ProfileSheet account={editing} data={list.data} call={call}
        onClose={() => setEditing(null)} onDone={() => { setEditing(null); list.reload(); }} />}
    </div>
  );
}

function ProfileSheet({ account, data, call, onClose, onDone }: { account: Account; data: Accounts; call: OpApi; onClose: () => void; onDone: () => void }) {
  const base = account.pending ?? account.approved;
  const [offer, setOffer] = useState(base?.offer ?? "self_serve");
  const [tiers, setTiers] = useState<string[]>(base?.allowed_tiers ?? ["standard", "batch"]);
  const [commit, setCommit] = useState(base?.monthly_token_commit_millions ?? 0);
  const [plan, setPlan] = useState(base?.billing_plan_ref ?? "");
  const [note, setNote] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const toggle = (t: string) => t !== "standard" && setTiers((cur) => cur.includes(t) ? cur.filter((x) => x !== t) : [...cur, t]);
  const save = async () => {
    setBusy(true); setErr(null);
    try {
      await call(`/v1/internal/commercial/accounts/${account.organisation_id}`, { method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ offer, allowed_tiers: tiers, monthly_token_commit_millions: commit, billing_plan_ref: plan, note }) });
      onDone();
    } catch (e) { setErr(e); }
    setBusy(false);
  };
  return (
    <SideSheet title={`Commercial profile: ${account.organisation_name}`} subtitle="Sent for approval by a different person. The current profile stays in force until then." onClose={onClose}
      footer={<div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancel</Button><Button onClick={save} disabled={busy}>{busy ? "Sending…" : "Send for approval"}</Button></div>}>
      <ErrorBox error={err} />
      <div className="space-y-4">
        <Field label="Offer" htmlFor="cm-offer">
          <select id="cm-offer" className={inputCls} value={offer} onChange={(e) => setOffer(e.target.value)}>
            {data.offers.map((o) => <option key={o.key} value={o.key}>{o.label}</option>)}
          </select>
        </Field>
        <fieldset>
          <legend className="mb-2 text-sm font-medium text-ink">Usage tiers the customer's keys may call</legend>
          <div className="grid gap-2 sm:grid-cols-2">
            {data.tiers.map((t) => (
              <label key={t} className={`flex cursor-pointer gap-2 rounded-lg border p-3 text-sm ${tiers.includes(t) ? "border-accent/50 bg-accent-soft/40" : "border-line"}`}>
                <input type="checkbox" checked={tiers.includes(t)} disabled={t === "standard"} onChange={() => toggle(t)} />
                <span><span className="font-medium text-ink">{TIER_LABEL[t]}</span><span className="block text-xs text-muted">{TIER_HINT[t]}</span></span>
              </label>))}
          </div>
        </fieldset>
        <Field label="Monthly token commitment (millions)" htmlFor="cm-commit" hint="0 for pay as you go.">
          <input id="cm-commit" type="number" min={0} step={50} className={`${inputCls} tabular`} value={commit} onChange={(e) => setCommit(Math.max(0, Number(e.target.value)))} />
        </Field>
        <Field label="Billing plan reference" htmlFor="cm-plan" hint="The plan in the billing platform that holds the prices.">
          <input id="cm-plan" className={inputCls} value={plan} onChange={(e) => setPlan(e.target.value)} maxLength={120} />
        </Field>
        <Field label="Note for the approver" htmlFor="cm-note">
          <textarea id="cm-note" className={inputCls} rows={2} value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} />
        </Field>
        {account.history.length > 0 && (
          <div className="rounded-lg bg-slate-50 p-3 text-xs text-muted">
            <p className="mb-1 font-medium text-ink">History</p>
            {account.history.slice().reverse().map((h, i) => <p key={i}>{when(h.at)}: {h.action} by {h.by}</p>)}
          </div>
        )}
      </div>
    </SideSheet>
  );
}
