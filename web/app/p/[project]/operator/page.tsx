"use client";
// Operator views: fleet utilisation, token economics, the weekly report and the data centres (docs/FLEET.md), and the
// bare-metal fleet (B.1 inventory, B.2 lifecycle, B.9 break-fix, B.10 migration) and the platform's
// daily reconciliation (C.6). These routes sit under /v1/internal behind the operator key, not a tenant role: the key
// is typed here, kept for this browser tab only (sessionStorage) and sent as X-Operator-Key.
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { api, AUTH_MODE, qs } from "@/lib/api";
import { when } from "@/lib/format";
import { BmHostDetail, BmOperatorHost, BmTicket, send } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, Code, ErrorBox, Field, inputCls, Loading, Note, PageHeader, Section, Segmented, Table } from "@/components/ui";
import { Commercial } from "@/components/operator/Commercial";
import { Providers } from "@/components/operator/Providers";
import { Dcim } from "@/components/operator/Dcim";
import { FleetOps } from "@/components/operator/FleetOps";
import { opApi } from "@/components/operator/opApi";
import { WeeklyReport } from "@/components/operator/WeeklyReport";

const KEY = "console.operatorKey";
const STATES = ["", "discovered", "firmware_baseline", "burn_in", "tenant_ready", "allocated", "sanitising", "failed", "maintenance"];
const MOVES: Record<string, string[]> = {
  discovered: ["maintenance", "failed"], firmware_baseline: ["maintenance", "failed"], burn_in: ["maintenance", "failed"],
  tenant_ready: ["maintenance", "failed"], sanitising: ["failed"], failed: ["maintenance"], maintenance: ["firmware_baseline"],
};

const VIEWS = [
  { key: "bare-metal", label: "Bare metal" },
  { key: "fleet", label: "Fleet" },
  { key: "weekly", label: "Weekly report" },
  { key: "dcim", label: "Data centre" },
  { key: "commercial", label: "Commercial" },
  { key: "providers", label: "Inference clouds" },
] as const;
type View = (typeof VIEWS)[number]["key"];
const SUBTITLE: Record<View, string> = {
  "bare-metal": "Fleet inventory, host lifecycle and break-fix tickets across all tenants.",
  fleet: "Allocation, utilisation and token economics across every tenant and pool.",
  weekly: "A one-page summary of the last 7 days, to print or share.",
  dcim: "Sites, racks, power and cooling from the DCIM, the capacity left and the alerts.",
  commercial: "Each customer's offer, usage tiers and token commitment, approved by a second person.",
  providers: "External inference clouds, and which customers may call them.",
};

export default function Operator() {
  if (AUTH_MODE === "oidc") return <OperatorSignIn />;
  return <Suspense fallback={<Loading />}><OperatorInner /></Suspense>;
}

// With single sign-on the shared operator key does not exist: operator routes take only a token from the Keycloak
// operator realm (MFA for everyone), which this customer sign-in never carries (docs/SECURITY.md).
function OperatorSignIn() {
  const url = process.env.NEXT_PUBLIC_OPERATOR_CONSOLE_URL;
  return (
    <>
      <PageHeader title="Operator" meta={<Badge value="operator" tone="neutral" label="Operator" />} />
      <Card className="max-w-xl">
        <p className="text-sm">Operator views need an operator sign-in (the operator realm, with multi-factor authentication). Customer accounts cannot open them.</p>
        {url && <p className="mt-3 text-sm"><a className="text-accent underline" href={url}>Open the operator console</a></p>}
      </Card>
    </>
  );
}

function OperatorInner() {
  const [key, setKey] = useState("");
  // Read after mount so the server render and the first client render agree (see lib/useUser.ts).
  useEffect(() => { setKey(window.sessionStorage.getItem(KEY) ?? ""); }, []);
  const [draft, setDraft] = useState("");
  const params = useSearchParams();
  const pathname = usePathname();
  const router = useRouter();
  const view: View = VIEWS.find((v) => v.key === params.get("view"))?.key ?? "bare-metal";
  const go = (v: View) => {
    const next = new URLSearchParams(params.toString());
    if (v === "bare-metal") next.delete("view"); else next.set("view", v);
    router.push(`${pathname}?${next.toString()}`, { scroll: false });
  };
  const save = () => { window.sessionStorage.setItem(KEY, draft); setKey(draft); setDraft(""); };
  const forget = () => { window.sessionStorage.removeItem(KEY); setKey(""); };
  const op = opApi(key);
  return (
    <>
      <PageHeader title="Operator" subtitle={SUBTITLE[view]} meta={<Badge value="operator" tone="neutral" label="Operator" />}
        actions={key && <Button variant="secondary" onClick={forget}>Forget operator key</Button>} />
      {!key ? (
        <Card className="max-w-xl">
          <p className="mb-3 text-sm">These routes need the operator key (<code>X-Operator-Key</code>). It is kept for this browser tab only.</p>
          <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); if (draft) save(); }}>
            <div className="flex-1"><Field label="Operator key" htmlFor="opkey" hint="In development the API's default is dev-operator-key.">
              <input id="opkey" type="password" autoComplete="off" className={inputCls} value={draft} onChange={(e) => setDraft(e.target.value)} /></Field></div>
            <Button type="submit" disabled={!draft}>Use key</Button>
          </form>
        </Card>
      ) : <>
        <div className="print:hidden"><Segmented label="Operator view" value={view} onChange={go} options={[...VIEWS]} /></div>
        <div className="mt-5">
          {view === "bare-metal" && <Fleet opKey={key} />}
          {view === "fleet" && <FleetOps op={op} />}
          {view === "weekly" && <WeeklyReport op={op} />}
          {view === "dcim" && <Dcim op={op} />}
          {view === "commercial" && <Commercial op={op} />}
          {view === "providers" && <Providers op={op} />}
        </div>
      </>}
    </>
  );
}

function Fleet({ opKey }: { opKey: string }) {
  const h = { headers: { "X-Operator-Key": opKey } };
  const op = <T,>(path: string, init?: RequestInit) => api<T>(path, { ...init, ...h });
  const [state, setState] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const hostsPath = `/v1/internal/bare-metal/hosts${qs({ state, limit: 100 })}`;
  const hosts = useLoad(() => op<{ items: BmOperatorHost[] }>(hostsPath), [hostsPath, opKey]);
  const tickets = useLoad(() => op<{ items: BmTicket[] }>("/v1/internal/bare-metal/tickets"), [opKey]);
  const coverage = useLoad(() => op<{ hosts: number; not_in_inventory: string[]; complete: boolean }>("/v1/internal/bare-metal/inventory/coverage"), [opKey]);
  const migration = useLoad(() => op<Record<string, unknown>>("/v1/internal/bare-metal/migrations/report"), [opKey]);
  const detail = useLoad(() => selected ? op<BmHostDetail>(`/v1/internal/bare-metal/hosts/${selected}`) : Promise.resolve(null), [selected, opKey]);
  const [result, setResult] = useState<unknown>(null);
  const act = useAction(() => { hosts.reload(); tickets.reload(); coverage.reload(); detail.reload(); });
  const run = (path: string, body?: unknown) => act.run(async () => setResult(await op(path, send("POST", body))));

  const counts = (hosts.data?.items ?? []).reduce<Record<string, number>>((m, x) => ({ ...m, [x.state]: (m[x.state] ?? 0) + 1 }), {});
  const d = detail.data;
  return (
    <>
      <ErrorBox error={hosts.error || tickets.error || act.error} />
      <Card className="mb-6">
        <div className="flex flex-wrap items-center gap-2">
          <Button disabled={act.busy} onClick={() => run("/v1/internal/bare-metal/reconcile")}>Run lifecycle pass</Button>
          <Button variant="secondary" disabled={act.busy} onClick={() => run("/v1/internal/bare-metal/inventory/sync")}>Sync inventory</Button>
          <Button variant="secondary" disabled={act.busy} onClick={() => run("/v1/internal/platform/reconcile")}>Run daily billing reconciliation</Button>
          <span className="ml-auto text-sm text-muted">
            Inventory: {coverage.data ? `${coverage.data.hosts} hosts, ${coverage.data.complete ? "complete" : `${coverage.data.not_in_inventory.length} missing`}` : "…"}
          </span>
        </div>
        {result !== null && <div className="mt-3"><Code>{JSON.stringify(result, null, 2)}</Code></div>}
      </Card>
      <Section title="Hosts" actions={<>
        <label className="sr-only" htmlFor="hstate">State</label>
        <select id="hstate" className="rounded-md border border-line bg-white px-2 py-1.5 text-sm" value={state} onChange={(e) => setState(e.target.value)}>
          {STATES.map((s) => <option key={s} value={s}>{s ? s.replaceAll("_", " ") : "All states"}</option>)}</select></>}>
        {!state && Object.keys(counts).length > 0 && <p className="mb-2 text-sm text-muted">{Object.entries(counts).map(([k, v]) => `${v} ${k.replaceAll("_", " ")}`).join(" · ")}</p>}
        {hosts.loading ? <Loading /> : <Table rows={hosts.data?.items ?? []} caption="Hosts" empty="No hosts. Run a lifecycle pass to read the inventory." columns={[
          { label: "Host", render: (x) => <button className="font-medium text-accent hover:underline" onClick={() => setSelected(x.id)}>{x.name}</button> },
          { label: "Server", render: (x) => <>{x.server_type}<p className="text-xs text-muted">{x.serial}</p></> },
          { label: "Site", render: (x) => `${x.site} · ${x.rack}` },
          { label: "State", render: (x) => <Badge value={x.state} /> },
          { label: "Tenant", render: (x) => x.organisation_id ? <code className="text-xs">{x.organisation_id.slice(0, 8)}</code> : "–" },
          { label: "Since", render: (x) => when(x.state_changed_at) },
        ]} />}
      </Section>
      {selected && <Card className="mb-6">
        <div className="mb-3 flex items-center justify-between"><h2 className="text-base font-semibold">{d?.name ?? "Host"}</h2>
          <Button variant="secondary" onClick={() => setSelected(null)}>Close</Button></div>
        <ErrorBox error={detail.error} />
        {detail.loading && !d ? <Loading /> : d && <>
          <p className="mb-3 text-sm">State <Badge value={d.state} /> · BMC {d.bmc_address} · firmware {Object.entries(d.firmware ?? {}).map(([k, v]) => `${k} ${v}`).join(", ")}</p>
          <div className="mb-4 flex flex-wrap gap-2">
            {(MOVES[d.state] ?? []).map((to) => <Button key={to} variant="secondary" disabled={act.busy}
              onClick={() => run(`/v1/internal/bare-metal/hosts/${d.id}/transition`, { to, reason: "operator console" })}>Move to {to.replaceAll("_", " ")}</Button>)}
            {["discovered", "firmware_baseline", "burn_in"].includes(d.state) && <Button disabled={act.busy} onClick={() => run(`/v1/internal/bare-metal/hosts/${d.id}/onboard`)}>Onboard</Button>}
            {d.state === "allocated" && <Button variant="danger" disabled={act.busy}
              onClick={() => run("/v1/internal/bare-metal/health-events", { events: [{ host_id: d.id, source: "dcgm", code: "XID_79" }] })}>Inject health event: fatal GPU error (XID 79)</Button>}
          </div>
          <div className="grid gap-4 lg:grid-cols-[3fr_2fr]">
            <div><h3 className="mb-1 text-sm font-semibold">Lifecycle events</h3>
              <Table rows={d.events} caption="Lifecycle events" empty="No events." columns={[
                { label: "From", render: (e) => e.from ?? "–" }, { label: "To", render: (e) => e.to },
                { label: "Reason", render: (e) => <span className="text-xs">{e.reason}</span> }, { label: "At", render: (e) => when(e.at) },
              ]} /></div>
            <div><h3 className="mb-1 text-sm font-semibold">Burn-in</h3>
              <Table rows={d.burn_in} caption="Burn-in results" empty="No burn-in runs." columns={[
                { label: "Suite", render: (r) => r.suite }, { label: "Result", render: (r) => <Badge value={r.passed ? "passed" : "failed"} /> },
                { label: "At", render: (r) => when(r.at) },
              ]} /></div>
          </div>
        </>}
      </Card>}
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Break-fix tickets">
          {tickets.loading ? <Loading /> : <Table rows={tickets.data?.items ?? []} caption="Break-fix tickets" empty="No tickets." columns={[
            { label: "Reason", render: (t) => t.reason },
            { label: "Tenant", render: (t) => <code className="text-xs">{t.organisation_id?.slice(0, 8)}</code> },
            { label: "Status", render: (t) => <Badge value={t.status} /> },
            { label: "Replacement", render: (t) => t.replacement_host_id ? "assigned" : "waiting" },
            { label: "Opened", render: (t) => when(t.created_at) },
          ]} />}
        </Section>
        <Section title="Migration of manual allocations">
          {migration.loading ? <Loading /> : migration.error ? <ErrorBox error={migration.error} /> : <Code>{JSON.stringify(migration.data, null, 2)}</Code>}
        </Section>
      </div>
      <Note>Every action here is recorded in the tenant's audit log with the actor <code>operator</code>.</Note>
    </>
  );
}
