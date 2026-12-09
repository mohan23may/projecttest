"use client";
// The platform assistant panel (docs/ASSISTANT.md): say what you want to do, get a plan of steps across the console
// grounded in this project, options with their cost, risk and sources at each decision, and "Go to step", which opens
// the page with the form filled in as a draft. The assistant never changes anything: the page's own button commits,
// and the plan then marks the step done and proposes the next one.
//
// The intent is kept in this browser tab's memory only (not in storage, not in the URL); the API neither stores nor
// logs it.
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { api } from "@/lib/api";
import { Answer, costText, encodeDraft, lc, MUTATED, Option, Plan, Step, STATUS_LABEL, withDraft, Workflows } from "@/lib/assistant";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Icon, IconName } from "./icons";
import { Badge, Button, ErrorBox, Note, StepDot, Suggested } from "./ui";

// ---- memory: the plan survives page changes and closing the panel, not a reload

type Memory = { projectId: string | null; intent: string; plan: Plan | null; done: string | null };
let memory: Memory = { projectId: null, intent: "", plan: null, done: null };
const listeners = new Set<() => void>();
function remember(m: Partial<Memory>) { memory = { ...memory, ...m }; listeners.forEach((l) => l()); }
function subscribe(l: () => void) { listeners.add(l); return () => { listeners.delete(l); }; }
const snapshot = () => memory;

// The Projects page starts the assistant before a project is open: it keeps the intent in this tab's memory (never the
// URL), and the project layout then opens the panel, which plans the intent at once.
let request: string | null = null;
export function requestAssistant(projectId: string, intent: string) {
  request = projectId;
  autoplan = !!intent.trim();
  remember({ projectId, intent, plan: null, done: null });
}
export function takeAssistantRequest(projectId: string): boolean {
  if (request !== projectId) return false;
  request = null;
  return true;
}
let autoplan = false;

// The top bar shows where the plan is ("3/6") while the panel is closed.
export function useAssistantPosition(projectId: string): string | null {
  const m = useSyncExternalStore(subscribe, snapshot, snapshot);
  if (!m.plan || m.projectId !== projectId) return null;
  return `${m.plan.position.done}/${m.plan.position.of}`;
}

const QUESTIONS: [string, string][] = [["Explain this page", "What does this page do?"], ["Which option?", "Which option should I pick?"],
  ["What will it cost?", "How much will it cost?"], ["Where am I?", "Where am I in the plan?"]];
const RISK_TONE = { low: "ok", medium: "warn", high: "bad" } as const;
// Insight severity: a critical finding (an Xid error) has its own icon and colour, apart from a warning.
const SEVERITY: Record<string, { icon: IconName; tone: string; text: string }> = {
  info: { icon: "info", tone: "text-sky-600", text: "text-body" },
  warning: { icon: "warning", tone: "text-amber-600", text: "text-body" },
  critical: { icon: "critical", tone: "text-red-600", text: "text-red-900" },
};

export function AssistantPanel({ onClose, onMinimise }: { onClose: () => void; onMinimise: () => void }) {
  const { project } = useProject();
  const router = useRouter();
  const path = usePathname();
  const params = useSearchParams();
  const base = `/p/${project.id}`;
  const tab = params.get("tab");
  const page = path.slice(base.length) + (tab ? `?tab=${tab}` : "");
  const m = useSyncExternalStore(subscribe, snapshot, snapshot);
  const plan = m.projectId === project.id ? m.plan : null;
  const [text, setText] = useState(m.projectId === project.id ? m.intent : "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [answer, setAnswer] = useState<Answer | null>(null);
  const workflows = useLoad(() => api<Workflows>("/v1/assistant/workflows"), []);
  const input = useRef<HTMLTextAreaElement>(null);

  useEffect(() => { if (!plan) input.current?.focus(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  // Opened from the Projects page with an intent: plan it straight away.
  useEffect(() => {
    if (autoplan && !plan && m.projectId === project.id && m.intent.trim()) { autoplan = false; void run(m.intent); }
  }); // eslint-disable-line react-hooks/exhaustive-deps

  const run = useCallback(async (intent: string, opts: { workflow?: string; previous?: Plan | null; quiet?: boolean } = {}) => {
    if (!opts.quiet) { setBusy(true); setAnswer(null); }
    setError(null);
    try {
      const body = { project_id: project.id, intent, page, ...(opts.workflow ? { workflow_id: opts.workflow, parameters: opts.previous?.parameters } : {}) };
      const p = await api<Plan>("/v1/assistant/plan", { method: "POST", body: JSON.stringify(body) });
      let done: string | null = null;
      if (opts.previous) {
        const was = new Map(opts.previous.steps.map((s) => [s.id, s.status]));
        const newly = p.steps.filter((s) => s.status === "done" && was.get(s.id) !== "done");
        if (newly.length) {
          const nxt = p.steps.find((s) => s.id === p.current_step);
          done = `Step ${newly.map((s) => `${s.n}, ${lc(s.title)},`).join(" and step ")} ${newly.length === 1 ? "is" : "are"} done.` + (nxt ? ` Next: step ${nxt.n}, ${lc(nxt.title)}.` : " Every step is done.");
          setSelected(p.current_step);
        }
      } else setSelected(p.decision?.step_id ?? p.current_step);
      remember({ projectId: project.id, intent, plan: p, done: done ?? (opts.previous ? memory.done : null) });
    } catch (e) { setError(e); }
    if (!opts.quiet) setBusy(false);
  }, [project.id, page]);

  // A commit on any page (the page's own button) re-plans, so the step shows as done and the next one is proposed.
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const onChange = () => {
      clearTimeout(timer);
      timer = setTimeout(() => { const cur = snapshot(); if (cur.plan && cur.projectId === project.id) void run(cur.intent, { workflow: cur.plan.workflow_id, previous: cur.plan, quiet: true }); }, 700);
    };
    window.addEventListener(MUTATED, onChange);
    return () => { window.removeEventListener(MUTATED, onChange); clearTimeout(timer); };
  }, [run, project.id]);
  // A new page: work out which step it is (and pick up anything done elsewhere).
  useEffect(() => {
    const cur = snapshot();
    if (cur.plan && cur.projectId === project.id) void run(cur.intent, { workflow: cur.plan.workflow_id, previous: cur.plan, quiet: true });
  }, [page]); // eslint-disable-line react-hooks/exhaustive-deps

  const ask = async (question: string) => {
    setBusy(true); setError(null);
    try {
      setAnswer(await api<Answer>("/v1/assistant/ask", { method: "POST", body: JSON.stringify({ project_id: project.id, question, page,
        workflow_id: plan?.workflow_id, step_id: question.startsWith("What does this page") ? null : selected, parameters: plan?.parameters }) }));
    } catch (e) { setError(e); }
    setBusy(false);
  };

  const go = (step: Step, option?: Option) => {
    const href = option?.draft ? withDraft(step.page, encodeDraft(plan!.workflow_id, step.id, option.draft.form, option.draft.fields)) : step.href;
    router.push(base + href);
    // Below 1280px the panel would sit over the form: fold it into the top bar button until it is opened again.
    if (window.innerWidth < 1280) onMinimise();
  };

  const submit = (e: React.FormEvent) => { e.preventDefault(); const t = text.trim(); if (t) void run(t); };
  const reset = () => { remember({ plan: null, intent: "", done: null }); setText(""); setAnswer(null); setSelected(null); setTimeout(() => input.current?.focus(), 0); };
  const sel = plan?.steps.find((s) => s.id === selected) ?? null;
  const cites = new Map((plan?.citations ?? []).concat(answer?.citations ?? []).map((c) => [c.id, c]));

  return (
    <aside aria-label="Assistant" className="flex h-full flex-col border-l border-line bg-white"
      onKeyDown={(e) => { if (e.key === "Escape" && !(e.target as HTMLElement).closest("textarea")) onClose(); }}>
      <header className="flex h-14 shrink-0 items-center justify-between border-b border-line px-5">
        <div className="flex items-center gap-2">
          <Icon name="sparkles" className="text-violet-600" />
          <h2 className="text-[14px] font-semibold">Assistant</h2>
          <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10.5px] font-medium text-slate-600">reads only</span>
        </div>
        <div className="flex items-center gap-1">
          {plan && <button type="button" onClick={reset} className="rounded-md px-2 py-1 text-xs font-medium text-muted hover:bg-slate-100 hover:text-ink">New plan</button>}
          <button type="button" onClick={onClose} aria-label="Close assistant" className="rounded-md p-1 text-muted hover:bg-slate-100 hover:text-ink"><Icon name="close" size={16} /></button>
        </div>
      </header>

      <div className="flex-1 space-y-5 overflow-y-auto px-5 py-5">
        <form onSubmit={submit} aria-label="Ask the assistant for a plan">
          <label htmlFor="assistant-intent" className="text-[13px] font-medium text-ink">What do you want to do?</label>
          <textarea id="assistant-intent" ref={input} rows={2} value={text} onChange={(e) => setText(e.target.value)} maxLength={2000}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); const t = text.trim(); if (t) void run(t); } }}
            placeholder="For example: we need a sovereign training cluster for 3 months"
            className="mt-1.5 block w-full resize-none rounded-lg border border-line bg-white px-3 py-2 text-[13px] text-ink shadow-sm placeholder:text-slate-400 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20" />
          <div className="mt-2 flex items-center justify-between gap-2">
            <p className="text-[11px] text-muted">Not stored or logged. Enter to plan.</p>
            <Button type="submit" icon="sparkles" disabled={busy || !text.trim()}>{busy && !answer ? "Planning…" : "Plan"}</Button>
          </div>
        </form>

        {!plan && (
          <section aria-labelledby="as-try">
            <h3 id="as-try" className="text-[11px] font-semibold uppercase tracking-wider text-muted">Try</h3>
            <ul className="mt-2 flex flex-wrap gap-1.5">
              {(workflows.data?.suggested_prompts ?? []).map((p) => (
                <li key={p}><button type="button" onClick={() => { setText(p); void run(p); }}
                  className="rounded-full border border-line bg-white px-2.5 py-1 text-left text-xs text-ink hover:border-violet-300 hover:bg-violet-50">{p}</button></li>
              ))}
            </ul>
            <p className="mt-4 text-xs leading-5 text-muted">The assistant reads this project (quotas, prices, usage, datasets, clusters, latency) and plans the
              steps. It changes nothing: you commit each step with the page&apos;s own button.</p>
          </section>
        )}

        <ErrorBox error={error} />

        {plan && (
          <>
            <section aria-labelledby="as-plan" aria-busy={busy}>
              <p className="text-xs font-medium text-violet-700">{plan.matched_by === "chosen" ? "Workflow" : "Plan"} · {plan.title}</p>
              <h3 id="as-plan" className="mt-1 text-[14px] font-semibold text-ink" data-testid="assistant-position">{plan.position.text}</h3>
              <p className="mt-1 text-[12.5px] leading-5 text-muted">{plan.summary}</p>
              <div aria-live="polite">{m.done && <p className="mt-3 flex gap-2 rounded-lg bg-emerald-50 px-3 py-2 text-[13px] text-emerald-900" data-testid="assistant-done">
                <Icon name="check" size={16} className="mt-0.5 shrink-0" />{m.done}</p>}</div>
              {plan.fallback && <p className="mt-2 text-[11px] text-muted">The model could not plan ({plan.fallback.replaceAll("_", " ")}), so the rules did.</p>}
            </section>

            <section aria-labelledby="as-steps">
              <h3 id="as-steps" className="sr-only">Steps</h3>
              <ol className="space-y-1">
                {plan.steps.map((s) => {
                  const open = s.id === selected;
                  return (
                    <li key={s.id} className={`rounded-xl border ${open ? "border-violet-200 bg-violet-50/40" : "border-transparent"}`}>
                      <button type="button" onClick={() => setSelected(open ? null : s.id)} aria-expanded={open} aria-controls={`as-step-${s.id}`}
                        className="flex w-full items-start gap-3 rounded-xl px-2 py-2 text-left hover:bg-slate-50">
                        <span className="scale-[0.8]"><StepDot state={s.status === "next" ? "current" : s.status} n={s.n} /></span>
                        <span className="min-w-0 flex-1">
                          <span className="flex items-center gap-2">
                            <span className={`truncate text-[13px] ${s.status === "next" ? "font-semibold text-ink" : s.status === "done" ? "text-ink" : "text-body"}`}>{s.title}</span>
                            {plan.on_page_step === s.id && <span className="shrink-0 rounded bg-slate-100 px-1.5 text-[10px] font-medium text-slate-600">this page</span>}
                          </span>
                          <span className="mt-0.5 block text-xs leading-5 text-muted">{STATUS_LABEL[s.status]} · {s.reason}</span>
                        </span>
                      </button>
                      {open && <StepDetail id={`as-step-${s.id}`} step={s} cites={cites} base={base} onGo={go} />}
                    </li>
                  );
                })}
              </ol>
            </section>

            <section aria-labelledby="as-ask">
              <h3 id="as-ask" className="text-[11px] font-semibold uppercase tracking-wider text-muted">Ask</h3>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {QUESTIONS.map(([label, q]) => <button key={label} type="button" disabled={busy} onClick={() => void ask(q)}
                  className="rounded-full border border-line bg-white px-2.5 py-1 text-xs font-medium text-ink hover:border-violet-300 hover:bg-violet-50 disabled:opacity-50">{label}</button>)}
              </div>
              <div aria-live="polite">{answer && <div className="mt-3 rounded-lg border border-line bg-slate-50 px-3 py-2.5 text-[13px] leading-5 text-body" data-testid="assistant-answer">
                {answer.answer}
                {answer.step_id && answer.step_id !== selected && <button type="button" onClick={() => setSelected(answer.step_id)}
                  className="ml-1 font-medium text-accent hover:underline">Show step</button>}
                {answer.citations.length > 0 && <p className="mt-2 border-t border-line pt-1.5 text-[11px] text-muted" data-testid="assistant-answer-sources">
                  Sources: <Sources ids={answer.citations.map((c) => c.id)} cites={cites} base={base} /></p>}</div>}</div>
            </section>

            {plan.insights.length > 0 && (
              <section aria-labelledby="as-insights">
                <h3 id="as-insights" className="text-[11px] font-semibold uppercase tracking-wider text-muted">Worth knowing</h3>
                <ul className="mt-2 space-y-1.5">
                  {plan.insights.map((i) => { const s = SEVERITY[i.severity] ?? SEVERITY.warning; return <li key={i.id} className={`flex gap-2 text-xs leading-5 ${s.text}`} data-severity={i.severity}>
                    <Icon name={s.icon} size={14} className={`mt-0.5 shrink-0 ${s.tone}`} />
                    <span>{i.severity === "critical" && <strong className="font-semibold">Critical: </strong>}{i.text} <Sources ids={i.citations} cites={cites} base={base} /></span></li>; })}
                </ul>
              </section>
            )}

            {plan.data_gaps.length > 0 && (
              <Note tone="warn">Some data is not available to you, so the plan says so instead of guessing: {plan.data_gaps.map((g) => `${g.source} (${g.reason.replace(/\.$/, "")})`).join("; ")}.</Note>
            )}

            <section aria-labelledby="as-sources">
              <h3 id="as-sources" className="text-[11px] font-semibold uppercase tracking-wider text-muted">Sources</h3>
              <ul className="mt-2 space-y-1">
                {plan.citations.map((c) => <li key={c.id} className="text-xs"><CitationLink c={c} base={base} /> <code className="text-[10.5px] text-muted">{c.resource.split("?")[0]}</code></li>)}
              </ul>
            </section>
          </>
        )}
      </div>
      <footer className="shrink-0 border-t border-line px-5 py-2.5 text-[11px] leading-4 text-muted">
        Read-only: the assistant suggests, you commit with the page&apos;s button. <kbd className="rounded border border-line px-1">Alt</kbd>+<kbd className="rounded border border-line px-1">Shift</kbd>+<kbd className="rounded border border-line px-1">A</kbd> opens and closes it.
      </footer>
    </aside>
  );
}

function StepDetail({ id, step, cites, base, onGo }: { id: string; step: Step; cites: Map<string, Plan["citations"][number]>; base: string;
  onGo: (s: Step, o?: Option) => void }) {
  return (
    <div id={id} className="space-y-3 px-3 pb-3 pl-12">
      <p className="text-[13px] leading-5 text-body">{step.action}</p>
      <div className="flex flex-wrap items-center gap-2">
        {step.status !== "done" && step.status !== "blocked" && <Button icon="arrowRight" onClick={() => onGo(step)}>Go to step</Button>}
        {(step.status === "done" || step.status === "blocked") && <Button variant="secondary" onClick={() => onGo(step)}>Open {step.page_label}</Button>}
        {step.draft && step.status !== "done" && <span className="text-[11px] text-muted">Opens {step.page_label} {Object.keys(step.draft.fields).length ? "with the form filled in" : "at the form, with no values suggested"}.</span>}
      </div>
      {step.decision && step.options.length > 0 && (
        <div>
          <p className="text-xs font-semibold text-ink">{step.decision}</p>
          {step.status === "done" && <p className="mt-0.5 text-[11px] leading-4 text-muted">This step is done. The options are here to review the choice; <strong>Use this</strong> on another one opens its form, and the step stays done.</p>}
          <ul className="mt-2 space-y-2">
            {step.options.map((o) => <li key={o.id}><OptionCard o={o} cites={cites} base={base} onUse={() => onGo(step, o)} /></li>)}
          </ul>
        </div>
      )}
    </div>
  );
}

function OptionCard({ o, cites, base, onUse }: { o: Option; cites: Map<string, Plan["citations"][number]>; base: string; onUse: () => void }) {
  const amount = costText(o.cost);
  return (
    <article className={`rounded-xl border bg-white p-3 ${o.recommended ? "border-violet-300 shadow-[var(--shadow-card)]" : "border-line"}`} data-testid="assistant-option"
      aria-label={`${o.title}${o.recommended ? " (recommended)" : ""}`}>
      <div className="flex items-start justify-between gap-2">
        <h4 className="text-[13px] font-semibold leading-5 text-ink">{o.title}</h4>
        {o.recommended && <span className="shrink-0"><Suggested text="Recommended" /></span>}
      </div>
      {o.in_place && <p className="mt-1 inline-flex items-center gap-1 rounded bg-emerald-50 px-1.5 py-0.5 text-[11px] font-medium text-emerald-800" data-testid="assistant-in-place">
        <Icon name="check" size={12} />{o.in_place.charAt(0).toUpperCase() + o.in_place.slice(1)}</p>}
      <p className="mt-1 text-xs leading-5 text-body">{o.why}</p>
      <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs leading-5">
        <dt className="text-muted">Cost</dt>
        <dd className="text-ink">{amount ? <><span className="font-semibold tabular">{amount}</span><span className="block text-[11px] text-muted">{o.cost.basis}</span></> : <span className="text-muted">{o.cost.basis}</span>}</dd>
        <dt className="text-muted">Risk</dt>
        <dd><Badge value={o.risk.level} tone={RISK_TONE[o.risk.level]} /> <span className="text-body">{o.risk.text}</span></dd>
      </dl>
      {o.tradeoffs.length > 0 && <ul className="mt-2 list-disc space-y-0.5 pl-4 text-xs leading-5 text-body">{o.tradeoffs.map((t) => <li key={t}>{t}</li>)}</ul>}
      <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
        <span className="text-[11px] text-muted">Sources: <Sources ids={o.citations} cites={cites} base={base} /></span>
        {o.draft && <Button variant={o.recommended ? "primary" : "secondary"} onClick={onUse}>Use this</Button>}
      </div>
    </article>
  );
}

function Sources({ ids, cites, base }: { ids: string[]; cites: Map<string, Plan["citations"][number]>; base: string }) {
  // A middle dot between sources: a label may hold a comma of its own, and each source must read as one link.
  return <>{ids.map((id, i) => { const c = cites.get(id); return <span key={id}>{i > 0 && <span aria-hidden className="px-1 text-slate-400">·</span>}{c ? <CitationLink c={c} base={base} /> : id}</span>; })}</>;
}

function CitationLink({ c, base }: { c: Plan["citations"][number]; base: string }) {
  return c.page ? <Link href={base + c.page} title={c.resource} className="font-medium text-accent hover:underline">{c.label}</Link>
    : <span title={c.resource} className="font-medium text-ink">{c.label}</span>;
}

// ---- the banner a page shows above a form the assistant filled in

export function DraftBanner({ draft, committed, onDismiss, commit }: { draft: { s: string; d?: Record<string, unknown> } | null; committed: boolean; onDismiss: () => void; commit: string }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!draft) return;
    ref.current?.scrollIntoView({ block: "center", behavior: "smooth" });
    ref.current?.focus({ preventScroll: true });
  }, [draft]);
  if (committed) return (
    <div role="status" className="mb-4 flex items-start gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-[13px] text-emerald-900">
      <Icon name="check" size={16} className="mt-0.5 shrink-0" />Committed. The assistant marks the step done and proposes the next one.</div>
  );
  if (!draft) return null;
  return (
    <div ref={ref} tabIndex={-1} role="region" aria-label="Draft from the assistant" data-testid="assistant-draft"
      className="mb-4 flex items-start gap-3 rounded-xl border border-violet-200 bg-violet-50 px-4 py-3 text-[13px] text-violet-950 outline-none focus:ring-2 focus:ring-violet-300">
      <Icon name="sparkles" size={16} className="mt-0.5 shrink-0 text-violet-600" />
      {Object.keys(draft.d ?? {}).length > 0
        ? <p className="flex-1 leading-5">The assistant filled in the fields marked <Suggested />. Check them, then press <strong>{commit}</strong> to commit. Nothing changes until you do.</p>
        // The recommended option needs no form here (staying on demand, for example): say so instead of claiming fields.
        : <p className="flex-1 leading-5">The assistant opened this form but suggests no values: its recommended option needs no change here. To go ahead anyway, pick an option in the panel with <strong>Use this</strong>, or fill the form and press <strong>{commit}</strong>.</p>}
      <button type="button" onClick={onDismiss} className="shrink-0 rounded-md px-2 py-0.5 text-xs font-medium text-violet-800 hover:bg-violet-100">Dismiss</button>
    </div>
  );
}
