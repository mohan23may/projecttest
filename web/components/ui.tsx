"use client";
// The console's design system (docs/REDESIGN.md section 7). Every screen builds from these pieces.
import Link from "next/link";
import { createContext, useContext, useEffect, useId, useRef, useState } from "react";
import { ApiError } from "@/lib/api";
import { Icon, IconName } from "./icons";

// A screen shown as a tab of a hub page renders its header as a compact intro line instead of a second page title.
export const EmbeddedCtx = createContext(false);

export function Card({ children, className = "", padded = true }: { children: React.ReactNode; className?: string; padded?: boolean }) {
  return <section className={`rounded-xl border border-line bg-white shadow-[var(--shadow-card)] ${padded ? "p-5" : ""} ${className}`}>{children}</section>;
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: React.ReactNode; actions?: React.ReactNode }) {
  const embedded = useContext(EmbeddedCtx);
  if (embedded) {
    if (!subtitle && !actions) return null;
    return (
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        {subtitle && <p className="max-w-3xl text-[13px] leading-5 text-muted">{subtitle}</p>}
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
    );
  }
  return (
    <header className="mb-6 flex flex-wrap items-start justify-between gap-4">
      <div className="min-w-0">
        <h1 className="text-[22px] font-semibold leading-8">{title}</h1>
        {subtitle && <p className="mt-1 max-w-3xl text-[13px] leading-5 text-muted">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </header>
  );
}

type Variant = "primary" | "secondary" | "danger" | "ghost";
const BTN: Record<Variant, string> = {
  primary: "bg-accent text-white shadow-sm hover:bg-accent-strong",
  secondary: "border border-line bg-white text-ink shadow-sm hover:border-slate-300 hover:bg-slate-50",
  danger: "border border-red-200 bg-white text-red-700 hover:bg-red-50",
  ghost: "text-muted hover:bg-slate-100 hover:text-ink",
};
const btnCls = (variant: Variant, size: "sm" | "md") =>
  `inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-lg font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${size === "sm" ? "h-8 px-3 text-[13px]" : "h-9 px-4 text-sm"} ${BTN[variant]}`;

export function Button({ children, onClick, variant = "primary", disabled, type = "button", size = "sm", icon, title }: {
  children: React.ReactNode; onClick?: () => void; variant?: Variant; disabled?: boolean; type?: "button" | "submit";
  size?: "sm" | "md"; icon?: IconName; title?: string }) {
  return (
    <button type={type} onClick={onClick} disabled={disabled} title={title} className={btnCls(variant, size)}>
      {icon && <Icon name={icon} size={16} />}{children}
    </button>
  );
}

export function LinkButton({ href, children, variant = "primary", size = "sm", icon, iconRight }: {
  href: string; children: React.ReactNode; variant?: Variant; size?: "sm" | "md"; icon?: IconName; iconRight?: IconName }) {
  return (
    <Link href={href} className={btnCls(variant, size)}>
      {icon && <Icon name={icon} size={16} />}{children}{iconRight && <Icon name={iconRight} size={16} />}
    </Link>
  );
}

export function ErrorBox({ error }: { error: unknown }) {
  if (!error) return null;
  const e = error as ApiError;
  return (
    <div role="alert" className="mb-4 flex gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-[13px] text-red-900">
      <Icon name="warning" className="mt-0.5 text-red-600" size={16} />
      <div><p><strong className="font-semibold">{e.code ?? "Error"}</strong>: {e.message}</p>
        {!!e.errors?.length && <ul className="mt-1 list-disc pl-4">{e.errors.map((x, i) => <li key={i}><code>{x.field}</code>: {x.reason}</li>)}</ul>}</div>
    </div>
  );
}

export function Loading({ rows = 3 }: { rows?: number }) {
  return (
    <div aria-live="polite" aria-busy className="space-y-2">
      <span className="sr-only">Loading…</span>
      {Array.from({ length: rows }, (_, i) => <div key={i} className="h-10 animate-pulse rounded-lg bg-slate-200/60" />)}
    </div>
  );
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <p className="rounded-xl border border-dashed border-slate-300 bg-white px-4 py-8 text-center text-[13px] text-muted">{children}</p>;
}

export function EmptyState({ icon = "sparkles", title, text, action, secondary }: {
  icon?: IconName; title: string; text?: React.ReactNode; action?: React.ReactNode; secondary?: React.ReactNode }) {
  return (
    <div className="flex flex-col items-center rounded-xl border border-dashed border-slate-300 bg-white px-6 py-12 text-center">
      <span className="grid h-11 w-11 place-items-center rounded-full bg-accent-soft text-accent"><Icon name={icon} size={22} /></span>
      <h3 className="mt-4 text-[15px] font-semibold">{title}</h3>
      {text && <p className="mt-1 max-w-md text-[13px] leading-5 text-muted">{text}</p>}
      {(action || secondary) && <div className="mt-5 flex flex-wrap justify-center gap-2">{action}{secondary}</div>}
    </div>
  );
}

// Status as a dot and a label. The tone comes from the state's meaning, not its name.
type Tone = "ok" | "warn" | "bad" | "info" | "neutral" | "accent";
const TONES: Record<Tone, string[]> = {
  ok: ["live", "succeeded", "ready", "active", "allocated", "accepted", "passed", "completed", "compliant", "matched", "reconciled",
    "resolved", "ok", "loaded", "promoted", "COMPLETED", "approved", "done", "allowed", "rated", "healthy", "enabled", "imported"],
  warn: ["canary", "running", "provisioning", "degraded", "upgrading", "in_progress", "open", "training", "evaluating", "RUNNING",
    "maintenance", "sanitising", "preemptible", "preview", "pending", "current", "not_enabled"],
  bad: ["rejected", "failed", "invalid", "preempted", "unavailable", "upgrade_failed", "non_compliant", "mismatch", "FAILED", "repair",
    "blocked", "no_access", "error", "refused", "training_failed", "evaluation_failed"],
  info: ["tenant_ready", "ready_to_promote", "reserved"],
  neutral: [],
  accent: [],
};
const toneOf = (v: string): Tone => (Object.keys(TONES) as Tone[]).find((t) => TONES[t].includes(v)) ?? "neutral";
const DOT: Record<Tone, string> = { ok: "bg-ok", warn: "bg-warn", bad: "bg-bad", info: "bg-info", neutral: "bg-slate-400", accent: "bg-accent" };
const PILL: Record<Tone, string> = {
  ok: "bg-emerald-50 text-emerald-800 ring-emerald-600/15", warn: "bg-amber-50 text-amber-800 ring-amber-600/20",
  bad: "bg-red-50 text-red-800 ring-red-600/15", info: "bg-sky-50 text-sky-800 ring-sky-600/15",
  neutral: "bg-slate-50 text-slate-700 ring-slate-500/15", accent: "bg-accent-soft text-accent-strong ring-accent/20",
};

export function Badge({ value, tone, label }: { value: string; tone?: Tone; label?: string }) {
  const t = tone ?? toneOf(value);
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${PILL[t]}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${DOT[t]}`} aria-hidden />{label ?? value.replaceAll("_", " ")}
    </span>
  );
}

export function Tag({ children }: { children: React.ReactNode }) {
  return <span className="inline-flex items-center whitespace-nowrap rounded-md bg-slate-100 px-1.5 py-0.5 text-[11px] font-medium text-slate-700">{children}</span>;
}

// A long id, shortened, with a copy button.
export function CopyId({ value, chars = 8 }: { value: string; chars?: number }) {
  const [done, setDone] = useState(false);
  const short = value.length > chars + 2 ? `${value.slice(0, chars)}…` : value;
  return (
    <span className="inline-flex max-w-full items-center gap-1 align-middle">
      <code className="truncate rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-700" title={value}>{short}</code>
      <button type="button" aria-label={`Copy ${value}`} title="Copy"
        onClick={(e) => { e.stopPropagation(); navigator.clipboard?.writeText(value); setDone(true); setTimeout(() => setDone(false), 1200); }}
        className="rounded p-0.5 text-muted hover:bg-slate-100 hover:text-ink">
        <Icon name={done ? "check" : "copy"} size={13} />
      </button>
    </span>
  );
}

type Column<T> = { label: string; render: (row: T) => React.ReactNode; align?: "right" };

// A compact table: at most five columns. Other columns, and the row's actions, open in a side sheet on row click.
export function Table<T>({ rows, columns, empty = "Nothing here yet.", caption, maxColumns = 5, onRowClick, sheetTitle }: {
  rows: T[]; caption?: string; empty?: React.ReactNode; maxColumns?: number;
  columns: Column<T>[]; onRowClick?: (row: T) => void; sheetTitle?: (row: T) => React.ReactNode }) {
  const [open, setOpen] = useState<number | null>(null);
  if (!rows.length) return typeof empty === "string" ? <Empty>{empty}</Empty> : <>{empty}</>;
  const actions = columns.filter((c) => c.label === "");
  const data = columns.filter((c) => c.label !== "");
  const room = Math.max(1, maxColumns - (actions.length ? 1 : 0));
  const visible = data.slice(0, room);
  const hidden = data.slice(room);
  const hasSheet = !onRowClick && hidden.length > 0;
  const clickable = !!onRowClick || hasSheet;
  const onClick = (e: React.MouseEvent, i: number) => {
    if ((e.target as HTMLElement).closest("button, a, input, select, textarea, label")) return;
    if (onRowClick) onRowClick(rows[i]); else if (hasSheet) setOpen(i);
  };
  const shown: Column<T>[] = [...visible, ...(actions.length ? [{ label: "", render: (r: T) => <div className="flex justify-end gap-1.5">{actions.map((a, k) => <div key={k}>{a.render(r)}</div>)}</div> }] : [])];
  return (
    <>
      <div className="overflow-x-auto rounded-xl border border-line bg-white shadow-[var(--shadow-card)]">
        <table className="w-full text-left text-[13px]">
          {caption && <caption className="sr-only">{caption}</caption>}
          <thead className="border-b border-line bg-slate-50/70 text-[11px] font-medium uppercase tracking-wider text-muted">
            <tr>
              {shown.map((c, k) => <th key={k} scope="col" className={`whitespace-nowrap px-4 py-2.5 font-medium ${c.align === "right" ? "text-right" : ""}`}>{c.label || <span className="sr-only">Actions</span>}</th>)}
              {hasSheet && <th scope="col" className="w-8"><span className="sr-only">Details</span></th>}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => (
              <tr key={i} onClick={clickable ? (e) => onClick(e, i) : undefined}
                className={`border-b border-line last:border-0 ${clickable ? "cursor-pointer hover:bg-slate-50" : ""}`}>
                {shown.map((c, k) => <td key={k} className={`px-4 py-3 align-middle ${c.label === "" ? "min-w-[9rem] [&_.flex-wrap]:justify-end" : "max-w-[28rem]"} ${c.align === "right" ? "text-right tabular" : ""}`}>{c.render(row)}</td>)}
                {hasSheet && <td className="pr-3 text-right">
                  <button type="button" onClick={() => setOpen(i)} aria-label="Details" className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-ink">
                    <Icon name="chevronRight" size={16} /></button>
                </td>}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {hasSheet && open !== null && rows[open] && (
        <SideSheet title={sheetTitle ? sheetTitle(rows[open]) : data[0].render(rows[open])} onClose={() => setOpen(null)}
          footer={actions.length ? <div className="flex flex-wrap gap-2">{actions.map((a, k) => <div key={k}>{a.render(rows[open])}</div>)}</div> : undefined}>
          <KeyValue items={data.map((c) => [c.label, c.render(rows[open])])} />
        </SideSheet>
      )}
    </>
  );
}

export function KeyValue({ items, columns = 1 }: { items: [React.ReactNode, React.ReactNode][]; columns?: 1 | 2 | 3 }) {
  return (
    <dl className={`grid gap-x-6 ${columns === 1 ? "" : columns === 2 ? "sm:grid-cols-2" : "sm:grid-cols-3"}`}>
      {items.map(([k, v], i) => (
        <div key={i} className={`grid gap-1 border-b border-line py-2.5 last:border-0 ${columns === 1 ? "sm:grid-cols-[10rem_1fr] sm:gap-4" : ""}`}>
          <dt className="text-xs font-medium text-muted">{k}</dt>
          <dd className="min-w-0 break-words text-[13px] text-ink">{v ?? "–"}</dd>
        </div>
      ))}
    </dl>
  );
}

export function SideSheet({ title, subtitle, onClose, children, footer, width = "w-[min(560px,100vw)]" }: {
  title: React.ReactNode; subtitle?: React.ReactNode; onClose: () => void; children: React.ReactNode; footer?: React.ReactNode; width?: string }) {
  const id = useId();
  const ref = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  // Focus the sheet once when it opens. Callers often pass an inline onClose, so depending on it would re-run this on
  // every render and pull focus out of the field being typed in.
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === "Escape" && close.current();
    window.addEventListener("keydown", key);
    ref.current?.focus();
    return () => window.removeEventListener("keydown", key);
  }, []);
  return (
    // From 1280 px the sheet stops at the open side panel (--side-panel, set by the project layout), so the assistant
    // stays usable next to the form; below that the panel overlays the page and folds away on Go to step.
    <div className="fixed inset-y-0 left-0 right-0 z-50 flex justify-end xl:right-[var(--side-panel,0px)]">
      <button aria-label="Close" className="animate-fade absolute inset-0 cursor-default bg-slate-900/30" onClick={onClose} />
      <div ref={ref} tabIndex={-1} role="dialog" aria-modal aria-labelledby={id}
        className={`animate-sheet relative flex h-full ${width} flex-col bg-white shadow-[var(--shadow-pop)] outline-none`}>
        <header className="flex items-start justify-between gap-4 border-b border-line px-6 py-4">
          <div className="min-w-0">
            <h2 id={id} className="truncate text-base font-semibold">{title}</h2>
            {subtitle && <p className="mt-0.5 text-[13px] text-muted">{subtitle}</p>}
          </div>
          <button onClick={onClose} aria-label="Close panel" className="rounded-md p-1 text-muted hover:bg-slate-100 hover:text-ink"><Icon name="close" /></button>
        </header>
        <div className="flex-1 overflow-y-auto px-6 py-4">{children}</div>
        {footer && <footer className="border-t border-line bg-slate-50 px-6 py-3">{footer}</footer>}
      </div>
    </div>
  );
}

export function StatTile({ label, value, note, icon }: { label: string; value: React.ReactNode; note?: React.ReactNode; icon?: IconName }) {
  return (
    <div className="rounded-xl border border-line bg-white p-4 shadow-[var(--shadow-card)]">
      <div className="flex items-center justify-between">
        <p className="text-xs font-medium text-muted">{label}</p>
        {icon && <Icon name={icon} size={16} className="text-slate-400" />}
      </div>
      <p className="mt-2 text-2xl font-semibold tracking-tight text-ink tabular">{value}</p>
      {note && <p className="mt-1 text-xs text-muted">{note}</p>}
    </div>
  );
}

export const inputCls = "mt-1.5 block h-9 w-full rounded-lg border border-line bg-white px-3 text-[13px] text-ink shadow-sm placeholder:text-slate-400 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20 disabled:bg-slate-50";

// A whole-number field. Empty is allowed while typing (the caller gets ""), leading zeros are dropped ("04" reads 4)
// and anything but digits is ignored. It keeps its own text, so clearing it and typing does not show a stale value.
export function NumberInput({ value, onChange, ...rest }: { value: number | ""; onChange: (v: number | "") => void } &
  Omit<React.InputHTMLAttributes<HTMLInputElement>, "value" | "onChange" | "type">) {
  const [text, setText] = useState(value === "" ? "" : String(value));
  useEffect(() => {
    if ((text === "" ? "" : Number(text)) !== value) setText(value === "" ? "" : String(value));
  }, [value]); // eslint-disable-line react-hooks/exhaustive-deps
  return <input {...rest} type="text" inputMode="numeric" pattern="[0-9]*" value={text}
    onChange={(e) => {
      const t = e.target.value.replace(/\D/g, "").replace(/^0+(?=\d)/, "");
      setText(t);
      onChange(t === "" ? "" : Number(t));
    }} />;
}

// `suggested`: the value came from the assistant's draft (docs/ASSISTANT.md). It is only a suggestion: the page's own
// button still commits it.
export function Field({ label, htmlFor, hint, children, suggested }: { label: string; htmlFor: string; hint?: React.ReactNode; children: React.ReactNode;
  suggested?: boolean }) {
  return (
    <div className={`min-w-0 ${suggested ? "rounded-md outline outline-2 outline-offset-4 outline-violet-200" : ""}`} data-suggested={suggested ? "true" : undefined}>
      <label className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[13px] font-medium text-ink" htmlFor={htmlFor}>{label}{suggested && <Suggested />}</label>
      {children}
      {hint && <p className="mt-1 text-xs text-muted">{hint}</p>}
    </div>
  );
}

export function Suggested({ text = "Suggested by assistant" }: { text?: string }) {
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-violet-100 px-1.5 py-px text-[10.5px] font-medium text-violet-800">
      <Icon name="sparkles" size={11} />{text}</span>
  );
}

export function Progress({ value, label }: { value: number; label: string }) {
  const pct = Math.max(0, Math.min(100, value));
  return (
    <div>
      <div className="h-2 overflow-hidden rounded-full bg-grid" role="progressbar" aria-label={label} aria-valuenow={Math.round(pct)}
        aria-valuemin={0} aria-valuemax={100}>
        <div className="h-full rounded-full bg-mark transition-[width]" style={{ width: `${pct}%` }} />
      </div>
      <p className="mt-1 text-xs text-muted tabular">{label}</p>
    </div>
  );
}

export function Section({ title, children, actions, description }: { title: string; children: React.ReactNode; actions?: React.ReactNode; description?: React.ReactNode }) {
  return (
    <section className="mb-8">
      <div className="mb-3 flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 className="text-[15px] font-semibold">{title}</h2>
          {description && <p className="mt-0.5 text-[13px] text-muted">{description}</p>}
        </div>
        {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
      </div>
      {children}
    </section>
  );
}

export function Code({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  return <pre className={`max-h-[28rem] overflow-auto rounded-lg bg-[#0d1424] px-4 py-3 text-xs leading-relaxed text-slate-100 ${className}`}><code>{children}</code></pre>;
}

export function Note({ children, tone = "info" }: { children: React.ReactNode; tone?: "info" | "warn" }) {
  return (
    <div className={`mb-4 flex gap-3 rounded-xl border px-4 py-3 text-[13px] ${tone === "warn" ? "border-amber-200 bg-amber-50 text-amber-900" : "border-line bg-white text-muted"}`}>
      <Icon name={tone === "warn" ? "warning" : "info"} size={16} className={`mt-0.5 ${tone === "warn" ? "text-amber-600" : "text-accent"}`} />
      <div className="min-w-0">{children}</div>
    </div>
  );
}

export type TabItem<T extends string> = { key: T; label: string; disabled?: boolean; note?: string; count?: number };
export function Tabs<T extends string>({ tabs, value, onChange, label = "Sections" }: { tabs: TabItem<T>[]; value: T; onChange: (t: T) => void; label?: string }) {
  return (
    <div role="tablist" aria-label={label} className="mb-6 flex gap-1 overflow-x-auto border-b border-line">
      {tabs.map((t) => (
        <button key={t.key} role="tab" type="button" aria-selected={value === t.key} aria-disabled={t.disabled || undefined}
          title={t.note} onClick={() => !t.disabled && onChange(t.key)}
          className={`-mb-px inline-flex items-center gap-2 whitespace-nowrap border-b-2 px-3 py-2.5 text-[13px] transition-colors ${
            value === t.key ? "border-accent font-semibold text-ink" : t.disabled ? "cursor-not-allowed border-transparent text-slate-400" : "border-transparent text-muted hover:text-ink"}`}>
          {t.disabled && <Icon name="lock" size={13} />}
          {t.label}
          {t.count !== undefined && <span className="rounded-full bg-slate-100 px-1.5 text-[11px] font-medium text-muted">{t.count}</span>}
        </button>
      ))}
    </div>
  );
}

export function Chips<T extends string>({ options, value, onChange, label }: { options: { key: T; label: string }[]; value: T; onChange: (v: T) => void; label: string }) {
  return (
    <div role="radiogroup" aria-label={label} className="flex flex-wrap gap-2">
      {options.map((o) => (
        <button key={o.key} type="button" role="radio" aria-checked={value === o.key} onClick={() => onChange(o.key)}
          className={`h-8 rounded-full border px-3 text-[13px] transition-colors ${value === o.key
            ? "border-accent bg-accent-soft font-medium text-accent-strong" : "border-line bg-white text-muted hover:border-slate-300 hover:text-ink"}`}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

// Journey steps: a vertical rail with done, current, to-do and blocked states.
export type StepState = "done" | "current" | "todo" | "blocked";
export function Stepper({ steps, selected, onSelect }: {
  steps: { key: string; title: string; state: StepState; reason?: string }[]; selected?: string; onSelect?: (key: string) => void }) {
  return (
    <ol className="relative">
      {steps.map((s, i) => {
        const last = i === steps.length - 1;
        const active = selected === s.key;
        return (
          <li key={s.key} className="relative flex gap-3 pb-1">
            {!last && <span aria-hidden className={`absolute left-[13px] top-8 h-[calc(100%-28px)] w-0.5 ${s.state === "done" ? "bg-accent" : "bg-line"}`} />}
            <StepDot state={s.state} n={i + 1} />
            <button type="button" onClick={() => onSelect?.(s.key)} disabled={!onSelect} aria-current={active ? "step" : undefined}
              className={`mb-3 min-w-0 flex-1 rounded-lg px-3 py-1.5 text-left transition-colors ${active ? "bg-accent-soft" : onSelect ? "hover:bg-slate-50" : ""}`}>
              <span className={`block text-[13px] font-medium ${s.state === "todo" ? "text-muted" : "text-ink"}`}>{s.title}</span>
              {s.reason && <span className="mt-0.5 block text-xs leading-5 text-muted">{s.reason}</span>}
              <span className="sr-only">{` (${s.state})`}</span>
            </button>
          </li>
        );
      })}
    </ol>
  );
}

export function StepDot({ state, n }: { state: StepState; n: number }) {
  const cls = {
    done: "bg-accent text-white border-accent",
    current: "bg-white text-accent border-accent ring-4 ring-accent/15",
    todo: "bg-white text-slate-400 border-line",
    blocked: "bg-white text-bad border-red-200",
  }[state];
  return (
    <span aria-hidden className={`relative z-10 mt-1 grid h-7 w-7 shrink-0 place-items-center rounded-full border-2 text-xs font-semibold ${cls}`}>
      {state === "done" ? <Icon name="check" size={14} /> : state === "blocked" ? <Icon name="lock" size={12} /> : n}
    </span>
  );
}

// A selectable card for a choice between options (deployment tiers, compute shapes).
export function ChoiceCard({ title, description, bullets, price, selected, onSelect, badge, icon, disabled }: {
  title: string; description?: string; bullets?: [string, string][]; price?: React.ReactNode; selected: boolean; onSelect: () => void;
  badge?: string; icon?: IconName; disabled?: boolean }) {
  return (
    <button type="button" role="radio" aria-checked={selected} onClick={onSelect} disabled={disabled}
      className={`relative flex h-full flex-col rounded-xl border bg-white p-4 text-left transition-all disabled:cursor-not-allowed disabled:opacity-50 ${selected
        ? "border-accent shadow-[0_0_0_3px_rgb(79_70_229_/_0.15)]" : "border-line shadow-[var(--shadow-card)] hover:border-slate-300"}`}>
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2">
          {icon && <span className={`grid h-8 w-8 place-items-center rounded-lg ${selected ? "bg-accent text-white" : "bg-accent-soft text-accent"}`}><Icon name={icon} size={16} /></span>}
          <span className="text-[14px] font-semibold text-ink">{title}</span>
        </div>
        <span aria-hidden className={`mt-1 grid h-4 w-4 shrink-0 place-items-center rounded-full border ${selected ? "border-accent bg-accent" : "border-slate-300"}`}>
          {selected && <span className="h-1.5 w-1.5 rounded-full bg-white" />}
        </span>
      </div>
      {badge && <span className="mt-2 self-start"><Tag>{badge}</Tag></span>}
      {description && <p className="mt-2 text-[13px] leading-5 text-muted">{description}</p>}
      {bullets && <dl className="mt-3 space-y-1.5 border-t border-line pt-3 text-xs">
        {bullets.map(([k, v]) => <div key={k} className="grid grid-cols-[5.5rem_1fr] gap-2"><dt className="text-muted">{k}</dt><dd className="text-ink">{v}</dd></div>)}
      </dl>}
      {price && <p className="mt-auto pt-3 text-[13px] font-medium text-ink">{price}</p>}
    </button>
  );
}

export function Toggle({ checked, onChange, label, description, id }: { checked: boolean; onChange: (v: boolean) => void; label: string; description?: string; id: string }) {
  return (
    <div className="flex items-start justify-between gap-4 py-3">
      <div className="min-w-0">
        <label htmlFor={id} className="text-[13px] font-medium text-ink">{label}</label>
        {description && <p className="mt-0.5 text-xs leading-5 text-muted">{description}</p>}
      </div>
      <button id={id} type="button" role="switch" aria-checked={checked} onClick={() => onChange(!checked)}
        className={`relative mt-0.5 h-5 w-9 shrink-0 rounded-full transition-colors ${checked ? "bg-accent" : "bg-slate-300"}`}>
        <span className={`absolute left-0 top-0.5 h-4 w-4 rounded-full bg-white shadow transition-transform ${checked ? "translate-x-4" : "translate-x-0.5"}`} />
      </button>
    </div>
  );
}

// A card with a header row (title, optional description and actions) and a body.
export function Panel({ title, description, actions, children, padded = true, className = "" }: {
  title: React.ReactNode; description?: React.ReactNode; actions?: React.ReactNode; children: React.ReactNode; padded?: boolean; className?: string }) {
  return (
    <section className={`flex min-w-0 flex-col rounded-xl border border-line bg-white shadow-[var(--shadow-card)] ${className}`}>
      <header className="flex items-start justify-between gap-3 border-b border-line px-5 py-3.5">
        <div className="min-w-0 flex-1">
          <h2 className="text-[14px] font-semibold text-ink">{title}</h2>
          {description && <p className="mt-0.5 text-xs leading-5 text-muted">{description}</p>}
        </div>
        {actions && <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">{actions}</div>}
      </header>
      <div className={`min-w-0 flex-1 ${padded ? "p-5" : ""}`}>{children}</div>
    </section>
  );
}

// A small segmented control (time windows, languages, formats).
export function Segmented<T extends string>({ options, value, onChange, label }: { options: { key: T; label: string }[]; value: T; onChange: (v: T) => void; label: string }) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex rounded-lg border border-line bg-slate-50 p-0.5">
      {options.map((o) => (
        <button key={o.key} type="button" role="radio" aria-checked={value === o.key} onClick={() => onChange(o.key)}
          className={`h-7 whitespace-nowrap rounded-md px-2.5 text-xs font-medium transition-colors ${value === o.key ? "bg-white text-ink shadow-sm ring-1 ring-line" : "text-muted hover:text-ink"}`}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

// A KPI tile: label, big value, an optional note, and an optional sparkline under it.
export function Kpi({ label, value, note, children }: { label: string; value: React.ReactNode; note?: React.ReactNode; children?: React.ReactNode }) {
  return (
    <div className="min-w-0 rounded-xl border border-line bg-white px-4 pb-3 pt-3.5 shadow-[var(--shadow-card)]">
      <p className="truncate text-xs font-medium text-muted">{label}</p>
      <p className="mt-1.5 truncate text-[22px] font-semibold leading-7 tracking-tight text-ink tabular">{value}</p>
      {note && <p className="mt-0.5 truncate text-xs text-muted">{note}</p>}
      {children && <div className="mt-2">{children}</div>}
    </div>
  );
}

// A checklist for picking several values (approved models), with a filter box.
export function MultiSelect({ options, value, onChange, id, empty = "All models allowed" }: {
  options: { key: string; label: string; group?: string }[]; value: string[]; onChange: (v: string[]) => void; id: string; empty?: string }) {
  const [q, setQ] = useState("");
  const shown = options.filter((o) => !q || o.label.toLowerCase().includes(q.toLowerCase()));
  const groups = [...new Set(shown.map((o) => o.group ?? ""))];
  const toggle = (k: string) => onChange(value.includes(k) ? value.filter((x) => x !== k) : [...value, k]);
  return (
    <div className="mt-1.5 rounded-lg border border-line bg-white shadow-sm">
      <div className="flex items-center gap-2 border-b border-line px-3">
        <Icon name="search" size={14} className="text-slate-400" />
        <input id={id} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter models" className="h-8 min-w-0 flex-1 bg-transparent text-[13px] outline-none" />
        <span className="whitespace-nowrap text-xs text-muted">{value.length ? `${value.length} selected` : empty}</span>
      </div>
      <div className="max-h-52 overflow-y-auto py-1">
        {groups.map((g) => (
          <div key={g}>
            {g && <p className="px-3 pb-0.5 pt-2 text-[10.5px] font-semibold uppercase tracking-wider text-muted">{g}</p>}
            {shown.filter((o) => (o.group ?? "") === g).map((o) => (
              <label key={o.key} className="flex cursor-pointer items-center gap-2.5 px-3 py-1.5 text-[13px] hover:bg-slate-50">
                <input type="checkbox" checked={value.includes(o.key)} onChange={() => toggle(o.key)} className="h-3.5 w-3.5 accent-[var(--color-accent)]" />
                <span className="truncate font-mono text-xs text-ink">{o.label}</span>
              </label>
            ))}
          </div>
        ))}
        {!shown.length && <p className="px-3 py-2 text-xs text-muted">No model matches.</p>}
      </div>
      {value.length > 0 && <div className="flex justify-end border-t border-line px-3 py-1.5">
        <button type="button" onClick={() => onChange([])} className="text-xs font-medium text-accent hover:text-accent-strong">Clear, allow all</button></div>}
    </div>
  );
}

// A code block with a copy button.
export function CodeBlock({ code, className = "" }: { code: string; className?: string }) {
  const [done, setDone] = useState(false);
  return (
    <div className={`relative ${className}`}>
      <Code className="pt-10">{code}</Code>
      <button type="button" onClick={() => { navigator.clipboard?.writeText(code); setDone(true); setTimeout(() => setDone(false), 1200); }}
        className="absolute right-2 top-2 inline-flex items-center gap-1 rounded-md bg-white/10 px-2 py-1 text-[11px] font-medium text-slate-200 hover:bg-white/20">
        <Icon name={done ? "check" : "copy"} size={12} />{done ? "Copied" : "Copy"}
      </button>
    </div>
  );
}

// An inline link in body text: accent colour, underline on hover only.
export function TextLink({ href, children }: { href: string; children: React.ReactNode }) {
  return <Link href={href} className="font-medium text-accent hover:text-accent-strong hover:underline">{children}</Link>;
}
