"use client";
// The guide panel (docs/REDESIGN.md section 6): next best step, the journey in progress and help for this page.
// Rule-based and deterministic; no model calls.
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect } from "react";
import { useProject } from "@/lib/project";
import { loadJourneys, nextBestStep, progress, useJourneys } from "@/lib/journeys";
import { helpFor } from "@/lib/help";
import { measuresFor } from "@/lib/measures";
import { locate } from "@/lib/nav";
import { Icon } from "./icons";
import { LinkButton, StepDot } from "./ui";

export function GuidePanel({ onClose }: { onClose: () => void }) {
  const { project, can } = useProject();
  const path = usePathname();
  const base = `/p/${project.id}`;
  const rel = path.slice(base.length);
  const j = useJourneys(project.id, can);
  // The panel stays mounted across pages: work it out again on every page change, so a step done on the last page
  // (an upload, a finished job, an approval) moves the next best step on.
  useEffect(() => { loadJourneys(project.id, can, true).catch(() => {}); }, [path, project.id]); // eslint-disable-line react-hooks/exhaustive-deps
  // On a journey page the guide follows that journey; elsewhere the project's own state picks the next step.
  const shownJourney = rel.startsWith("/journey/") ? rel.slice("/journey/".length).split(/[/?]/)[0] : null;
  const next = j.data ? nextBestStep(j.data.journeys, shownJourney) : null;
  const located = locate(rel);
  const help = helpFor(rel.startsWith("/journey") ? rel : located?.entry.href ?? rel);
  const measures = measuresFor(located?.entry.href ?? rel);
  const title = rel.startsWith("/journey") ? "Journeys" : located?.entry.label ?? "This page";

  return (
    <aside aria-label="Guide" className="flex h-full flex-col border-l border-line bg-white">
      <header className="flex h-14 items-center justify-between border-b border-line px-5">
        <div className="flex items-center gap-2">
          <Icon name="guide" className="text-accent" />
          <h2 className="text-[14px] font-semibold">Guide</h2>
        </div>
        <button onClick={onClose} aria-label="Close guide" className="rounded-md p-1 text-muted hover:bg-slate-100 hover:text-ink"><Icon name="close" size={16} /></button>
      </header>
      <div className="flex-1 space-y-6 overflow-y-auto px-5 py-5">
        <section aria-labelledby="g-next">
          <h3 id="g-next" className="text-[11px] font-semibold uppercase tracking-wider text-muted">Next best step</h3>
          {j.loading ? <div className="mt-3 h-24 animate-pulse rounded-xl bg-slate-100" />
            : next && next.step ? (
              <div className="mt-3 rounded-xl border border-accent/20 bg-accent-soft/60 p-4" data-testid="guide-next" data-journey={next.journey.key}>
                <p className="text-xs font-medium text-accent-strong">{next.journey.title}</p>
                <p className="mt-1 text-[14px] font-semibold text-ink">{next.step.title}</p>
                <p className="mt-1 text-[13px] leading-5 text-muted">{next.step.reason}</p>
                <div className="mt-3"><LinkButton href={base + next.step.href} iconRight="arrowRight">{next.step.action_label}</LinkButton></div>
              </div>
            ) : next ? <p className="mt-3 text-[13px] text-muted" data-testid="guide-next" data-journey={next.journey.key}>
                {next.journey.steps.every((s) => s.state === "done") ? `${next.journey.title}: complete.` : `${next.journey.title}: the remaining steps are blocked.`}</p>
              : <p className="mt-3 text-[13px] text-muted">Every journey is complete. Nice work.</p>}
        </section>

        {next && (
          <section aria-labelledby="g-journey">
            <div className="flex items-baseline justify-between">
              <h3 id="g-journey" className="text-[11px] font-semibold uppercase tracking-wider text-muted">Journey in progress</h3>
              <span className="text-xs text-muted tabular">{progress(next.journey)} of {next.journey.steps.length}</span>
            </div>
            <ol className="mt-3 space-y-1">
              {next.journey.steps.map((s, i) => (
                <li key={s.key}>
                  <Link href={base + s.href} className={`flex items-center gap-3 rounded-lg px-2 py-1.5 text-[13px] hover:bg-slate-50 ${s.state === "current" ? "font-medium text-ink" : s.state === "done" ? "text-ink" : "text-muted"}`}>
                    <span className="scale-[0.8]"><StepDot state={s.state} n={i + 1} /></span>
                    <span className="min-w-0 truncate">{s.title}</span>
                  </Link>
                </li>
              ))}
            </ol>
            <Link href={`${base}/journey/${next.journey.key}`} className="mt-2 inline-flex items-center gap-1 text-[13px] font-medium text-accent hover:underline">
              Open the journey <Icon name="arrowRight" size={14} /></Link>
          </section>
        )}

        <section aria-labelledby="g-help">
          <h3 id="g-help" className="text-[11px] font-semibold uppercase tracking-wider text-muted">About {title}</h3>
          <div className="mt-3 space-y-2 text-[13px] leading-5 text-body">{help.text.map((t) => <p key={t}>{t}</p>)}</div>
          <ul className="mt-3 space-y-1">
            {help.links.map((l) => (
              <li key={l.label}><Link href={base + l.href} className="inline-flex items-center gap-1 text-[13px] font-medium text-accent hover:underline">
                {l.label} <Icon name="arrowRight" size={14} /></Link></li>
            ))}
          </ul>
        </section>

        {measures.length > 0 && (
          <section aria-labelledby="g-measures">
            <h3 id="g-measures" className="text-[11px] font-semibold uppercase tracking-wider text-muted">Measures that matter here</h3>
            <div className="mt-3 space-y-4">
              {measures.map((w) => (
                <div key={w.key}>
                  <p className="text-[13px] font-semibold text-ink">{w.title}</p>
                  <ul className="mt-1.5 space-y-2">
                    {w.measures.map((m) => (
                      <li key={m.name} className="text-xs leading-5">
                        <p className="flex items-baseline justify-between gap-2"><span className="font-medium text-ink">{m.name}</span>
                          <span className="shrink-0 text-[11px] text-muted">{m.basis === "programme" ? "programme target" : m.verified ? "industry, verified" : "industry, unverified"}</span></p>
                        <p className="text-body">{m.target}</p>
                        <p className="text-muted">{m.formula}. Source: {m.source}{m.ref ? ` (${m.ref})` : ""}.</p>
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          </section>
        )}
      </div>
    </aside>
  );
}
