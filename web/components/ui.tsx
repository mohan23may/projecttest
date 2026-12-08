"use client";
import { ApiError } from "@/lib/api";

export function Card({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  return <section className={`rounded-lg border border-line bg-white p-5 ${className}`}>{children}</section>;
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: React.ReactNode; actions?: React.ReactNode }) {
  return (
    <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-muted">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </header>
  );
}

export function Button({ children, onClick, variant = "primary", disabled, type = "button" }: {
  children: React.ReactNode; onClick?: () => void; variant?: "primary" | "secondary" | "danger"; disabled?: boolean;
  type?: "button" | "submit" }) {
  const styles = {
    primary: "bg-teal text-white hover:bg-ink",
    secondary: "border border-line bg-white text-ink hover:border-teal",
    danger: "border border-red-300 bg-white text-red-800 hover:bg-red-50",
  }[variant];
  return (
    <button type={type} onClick={onClick} disabled={disabled}
      className={`rounded-md px-3 py-1.5 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50 ${styles}`}>
      {children}
    </button>
  );
}

export function ErrorBox({ error }: { error: unknown }) {
  if (!error) return null;
  const e = error as ApiError;
  return (
    <div role="alert" className="mb-4 rounded-md border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-900">
      <strong className="font-semibold">{e.code ?? "Error"}</strong>: {e.message}
    </div>
  );
}

export function Loading() {
  return <p className="text-sm text-muted" aria-live="polite">Loading…</p>;
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <p className="rounded-md border border-dashed border-line bg-white px-4 py-8 text-center text-sm text-muted">{children}</p>;
}

const STAGE: Record<string, string> = {
  candidate: "bg-slate-100 text-slate-800", approved: "bg-sky-100 text-sky-900", canary: "bg-amber-100 text-amber-900",
  live: "bg-emerald-100 text-emerald-900", rejected: "bg-red-100 text-red-900", archived: "bg-zinc-100 text-zinc-600",
  succeeded: "bg-emerald-100 text-emerald-900", running: "bg-amber-100 text-amber-900", queued: "bg-slate-100 text-slate-800",
  failed: "bg-red-100 text-red-900", cancelled: "bg-zinc-100 text-zinc-600", ready: "bg-emerald-100 text-emerald-900",
  invalid: "bg-red-100 text-red-900", awaiting_upload: "bg-slate-100 text-slate-800", active: "bg-emerald-100 text-emerald-900",
  provisioning: "bg-amber-100 text-amber-900", revoked: "bg-zinc-100 text-zinc-600",
  // Platform, bare metal, workloads and inference states
  allocated: "bg-emerald-100 text-emerald-900", released: "bg-zinc-100 text-zinc-600", tenant_ready: "bg-sky-100 text-sky-900",
  accepted: "bg-emerald-100 text-emerald-900", pending: "bg-slate-100 text-slate-800", passed: "bg-emerald-100 text-emerald-900",
  preempted: "bg-red-100 text-red-900", deleted: "bg-zinc-100 text-zinc-600", stopped: "bg-zinc-100 text-zinc-600",
  degraded: "bg-amber-100 text-amber-900", unavailable: "bg-red-100 text-red-900", upgrading: "bg-amber-100 text-amber-900",
  upgrade_failed: "bg-red-100 text-red-900", completed: "bg-emerald-100 text-emerald-900", in_progress: "bg-amber-100 text-amber-900",
  expired: "bg-zinc-100 text-zinc-600", compliant: "bg-emerald-100 text-emerald-900", non_compliant: "bg-red-100 text-red-900",
  matched: "bg-emerald-100 text-emerald-900", reconciled: "bg-emerald-100 text-emerald-900", mismatch: "bg-red-100 text-red-900", open: "bg-amber-100 text-amber-900",
  resolved: "bg-emerald-100 text-emerald-900", ok: "bg-emerald-100 text-emerald-900", skipped: "bg-zinc-100 text-zinc-600",
  not_run: "bg-zinc-100 text-zinc-600", loaded: "bg-emerald-100 text-emerald-900", promoted: "bg-emerald-100 text-emerald-900",
  training: "bg-amber-100 text-amber-900", evaluating: "bg-amber-100 text-amber-900", ready_to_promote: "bg-sky-100 text-sky-900",
  RUNNING: "bg-amber-100 text-amber-900", PENDING: "bg-slate-100 text-slate-800", COMPLETED: "bg-emerald-100 text-emerald-900",
  CANCELLED: "bg-zinc-100 text-zinc-600", FAILED: "bg-red-100 text-red-900", maintenance: "bg-amber-100 text-amber-900",
  repair: "bg-red-100 text-red-900", sanitising: "bg-amber-100 text-amber-900", on_demand: "bg-slate-100 text-slate-800",
  reserved: "bg-sky-100 text-sky-900", preemptible: "bg-amber-100 text-amber-900", preview: "bg-amber-100 text-amber-900",
};

export function Badge({ value }: { value: string }) {
  return <span className={`inline-block rounded px-2 py-0.5 text-xs font-medium ${STAGE[value] ?? "bg-slate-100 text-slate-800"}`}>
    {value.replaceAll("_", " ")}</span>;
}

export function Table<T>({ rows, columns, empty = "Nothing here yet.", caption }: {
  rows: T[]; caption?: string; empty?: string;
  columns: { label: string; render: (row: T) => React.ReactNode; align?: "right" }[] }) {
  if (!rows.length) return <Empty>{empty}</Empty>;
  return (
    <div className="overflow-x-auto rounded-lg border border-line bg-white">
      <table className="w-full text-left text-sm">
        {caption && <caption className="sr-only">{caption}</caption>}
        <thead className="border-b border-line bg-ground/60 text-xs uppercase tracking-wide text-muted">
          <tr>{columns.map((c) => <th key={c.label} scope="col" className={`px-4 py-2.5 font-medium ${c.align === "right" ? "text-right" : ""}`}>{c.label}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i} className="border-b border-line last:border-0">
              {columns.map((c) => <td key={c.label} className={`px-4 py-2.5 align-top ${c.align === "right" ? "text-right tabular" : ""}`}>{c.render(row)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function StatTile({ label, value, note }: { label: string; value: React.ReactNode; note?: React.ReactNode }) {
  return (
    <div className="rounded-lg border border-line bg-white p-4">
      <p className="text-xs font-medium uppercase tracking-wide text-muted">{label}</p>
      <p className="mt-1 font-[family-name:var(--font-heading)] text-2xl font-semibold text-ink tabular">{value}</p>
      {note && <p className="mt-1 text-xs text-muted">{note}</p>}
    </div>
  );
}

export const inputCls = "mt-1 w-full rounded-md border border-line bg-white px-2 py-1.5 text-sm focus:border-teal focus:outline-none";

export function Field({ label, htmlFor, hint, children }: { label: string; htmlFor: string; hint?: React.ReactNode; children: React.ReactNode }) {
  return (
    <div>
      <label className="block text-sm font-medium" htmlFor={htmlFor}>{label}</label>
      {children}
      {hint && <p className="mt-1 text-xs text-muted">{hint}</p>}
    </div>
  );
}

export function Progress({ value, label }: { value: number; label: string }) {
  const pct = Math.max(0, Math.min(100, value));
  return (
    <div>
      <div className="h-2.5 overflow-hidden rounded bg-grid" role="progressbar" aria-label={label} aria-valuenow={Math.round(pct)}
        aria-valuemin={0} aria-valuemax={100}>
        <div className="h-full rounded bg-mark transition-[width]" style={{ width: `${pct}%` }} />
      </div>
      <p className="mt-1 text-xs text-muted tabular">{label}</p>
    </div>
  );
}

// Small building blocks for the platform screens.
export function Section({ title, children, actions }: { title: string; children: React.ReactNode; actions?: React.ReactNode }) {
  return (
    <section className="mb-6">
      <div className="mb-2 flex flex-wrap items-end justify-between gap-2">
        <h2 className="text-base font-semibold">{title}</h2>
        {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
      </div>
      {children}
    </section>
  );
}

export function Code({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  return <pre className={`overflow-auto rounded-md bg-ink px-4 py-3 text-xs leading-relaxed text-white ${className}`}><code>{children}</code></pre>;
}

export function Note({ children }: { children: React.ReactNode }) {
  return <p className="mb-4 rounded-md border border-line bg-white px-4 py-3 text-sm text-muted">{children}</p>;
}

export function Tabs<T extends string>({ tabs, value, onChange }: { tabs: { key: T; label: string }[]; value: T; onChange: (t: T) => void }) {
  return (
    <div role="tablist" className="mb-4 flex flex-wrap gap-1 border-b border-line">
      {tabs.map((t) => (
        <button key={t.key} role="tab" aria-selected={value === t.key} onClick={() => onChange(t.key)}
          className={`-mb-px border-b-2 px-3 py-2 text-sm ${value === t.key ? "border-teal font-medium text-ink" : "border-transparent text-muted hover:text-ink"}`}>
          {t.label}</button>
      ))}
    </div>
  );
}
