"use client";
// Shadow invoice, usage-against-invoice check and the daily reconciliation report (F.5, C.6; tests E8 and E9).
// Amounts come from the ledger and the billing platform; the console computes nothing.
import { useState } from "react";
import { api, qs } from "@/lib/api";
import { compact, money, when } from "@/lib/format";
import { Invoice, InvoiceCheck, lastDays, ReconciliationRun, ShadowInvoice } from "@/lib/platform";
import { useLoad } from "@/lib/useLoad";
import { Badge, ErrorBox, Loading, PageHeader, Section, StatTile, Table } from "@/components/ui";

type Check = { check: string; key: string; ledger: string; other: string; difference_pct: number; within_tolerance: boolean };

// A run's checks are lists per comparison (ledger against billing, inventory, shadow against invoice).
function checkRows(checks: unknown): Check[] {
  return Object.entries((checks ?? {}) as Record<string, unknown>).flatMap(([check, v]) =>
    Array.isArray(v) ? v.map((x) => ({ check, ...(x as Omit<Check, "check">) })) : []);
}

export default function Billing() {
  const [days, setDays] = useState(30);
  const period = lastDays(days);
  const p = qs(period);
  const shadow = useLoad(() => api<ShadowInvoice>(`/v1/platform/billing/shadow-invoice${p}`), [p]);
  const check = useLoad(() => api<InvoiceCheck>(`/v1/platform/billing/invoice-check${p}`), [p]);
  const invoices = useLoad(() => api<{ items: Invoice[] }>("/v1/platform/billing/invoices"), []);
  const runs = useLoad(() => api<{ items: ReconciliationRun[] }>("/v1/platform/billing/reconciliation"), []);
  const cur = shadow.data?.currency ?? "USD";
  const c = check.data;

  return (
    <>
      <PageHeader title="Invoices and reconciliation" subtitle="The shadow invoice is rebuilt from the usage ledger and checked against the billing platform's invoice for the same period."
        actions={<><label className="sr-only" htmlFor="period">Period</label>
          <select id="period" className="rounded-md border border-line bg-white px-2 py-1.5 text-sm" value={days} onChange={(e) => setDays(Number(e.target.value))}>
            <option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={60}>Last 60 days</option></select></>} />
      <ErrorBox error={shadow.error || check.error || invoices.error || runs.error} />
      {check.loading ? <Loading /> : c && <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-4">
        <StatTile label="Console total" value={money(c.console_total, cur)} note="From the usage ledger" />
        <StatTile label="Invoice total" value={c.invoice_total === null ? "–" : money(c.invoice_total, cur)} note={c.invoice_id ?? "No invoice for this period"} />
        <StatTile label="Difference" value={c.difference === null ? "–" : money(c.difference, cur)} note={c.pending_lines ? `${c.pending_lines} lines not yet rated` : "All lines rated"} />
        <div data-testid="invoice-check" title={c.tolerance_pct != null ? `Totals compared as shown, to the cent. Within tolerance when the difference is at most ${c.tolerance_pct}% of the larger total` +
          `${c.tolerance_amount != null ? ` (${money(c.tolerance_amount, cur)} here)` : ""}: the same rule as the daily reconciliation.` : undefined}>
          <StatTile label="Check" value={<Badge value={c.matches ? "matched" : "mismatch"} label={c.matches ? "within tolerance" : "mismatch"} />}
            note={c.tolerance_pct != null ? `Tolerance ${c.tolerance_pct}%${c.difference_pct != null ? ` · difference ${c.difference_pct.toFixed(2)}%` : ""}` : "Usage view against the invoice (E9)"} /></div>
      </div>}
      <Section title="Shadow invoice">
        {shadow.loading ? <Loading /> : <Table rows={shadow.data?.lines ?? []} caption="Shadow invoice" empty="No usage in this period." columns={[
          { label: "SKU", render: (l) => <code className="text-xs">{l.sku}</code> },
          { label: "Quantity", render: (l) => `${compact(Number(l.quantity))} ${l.unit}`, align: "right" },
          { label: "Amount", render: (l) => money(Number(l.amount), cur), align: "right" },
          { label: "Pending", render: (l) => l.pending_events || "–", align: "right" },
        ]} />}
        {shadow.data && <p className="mt-2 text-right text-sm font-semibold">Total {money(Number(shadow.data.total), cur)}</p>}
      </Section>
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Invoices from the billing platform">
          {invoices.loading ? <Loading /> : <Table rows={invoices.data?.items ?? []} caption="Invoices" empty="No invoices yet." columns={[
            { label: "Invoice", render: (i) => <code className="text-xs">{i.invoice_id}</code> },
            { label: "Period", render: (i) => `${i.period_start.slice(0, 10)} – ${i.period_end.slice(0, 10)}` },
            { label: "Lines", render: (i) => i.lines.length, align: "right" },
            { label: "Total", render: (i) => money(Number(i.total), i.currency), align: "right" },
          ]} />}
        </Section>
        <Section title="Daily reconciliation report">
          {runs.loading ? <Loading /> : <Table rows={[...(runs.data?.items ?? [])].reverse()} caption="Reconciliation runs"
            empty="No reconciliation runs yet. The platform's daily job records one per day." columns={[
            { label: "Day", render: (r) => r.period_start.slice(0, 10) },
            { label: "Status", render: (r) => <Badge value={r.status} /> },
            { label: "Tolerance", render: (r) => `${r.tolerance_pct}%`, align: "right" },
            { label: "Run", render: (r) => when(r.created_at) },
          ]} />}
          {runs.data?.items.length ? <div className="mt-3"><p className="mb-1 text-xs text-muted">Checks of the latest run</p>
            <Table rows={checkRows(runs.data.items[runs.data.items.length - 1].checks)} caption="Reconciliation checks" columns={[
              { label: "Check", render: (r) => r.check.replaceAll("_", " ") },
              { label: "Key", render: (r) => <code className="text-xs">{r.key}</code> },
              { label: "Ledger", render: (r) => compact(Number(r.ledger)), align: "right" },
              { label: "Other side", render: (r) => compact(Number(r.other)), align: "right" },
              { label: "Difference", render: (r) => `${r.difference_pct}%`, align: "right" },
              { label: "", render: (r) => <Badge value={r.within_tolerance ? "ok" : "mismatch"} /> },
            ]} /></div> : null}
        </Section>
      </div>
    </>
  );
}
