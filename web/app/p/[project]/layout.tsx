"use client";
// The project shell: dark icon sidebar grouped by the customer's lifecycle (lib/nav.ts), a white top bar with the
// breadcrumb, project switcher, guide toggle and user menu, and the guide panel on the right.
import Link from "next/link";
import { useParams, usePathname, useRouter } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import { Access, api, AUTH_MODE, Project, signOut } from "@/lib/api";
import { useUser } from "@/lib/useUser";
import { ProjectCtx } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { isRafayEntry, NAV, locate } from "@/lib/nav";
import { entryAccess, tabAccess } from "@/lib/access";
import { JOURNEY_META } from "@/lib/journeys";
import { EmptyState, ErrorBox, LinkButton, Loading } from "@/components/ui";
import { Icon, Logo } from "@/components/icons";
import { GuidePanel } from "@/components/Guide";
import { AssistantPanel, takeAssistantRequest, useAssistantPosition } from "@/components/Assistant";

const GUIDE_KEY = "console.guide";

export default function ProjectLayout({ children }: { children: React.ReactNode }) {
  const { project: pid } = useParams<{ project: string }>();
  const path = usePathname();
  const router = useRouter();
  const user = useUser();
  const projects = useLoad(() => api<Project[]>("/v1/projects"), []);
  const access = useLoad(() => api<Access>(`/v1/me/access?project_id=${pid}`), [pid]);
  const project = projects.data?.find((p) => p.id === pid);
  const base = `/p/${pid}`;
  const rel = path.slice(base.length);
  const [guide, setGuide] = useState(false);
  useEffect(() => { setGuide(window.localStorage.getItem(GUIDE_KEY) !== "closed"); }, []);
  const toggleGuide = (open: boolean) => { setGuide(open); window.localStorage.setItem(GUIDE_KEY, open ? "open" : "closed"); if (open) setAssistant(false); };
  // The assistant (docs/ASSISTANT.md) takes the guide's place on the right while it is open; Alt+Shift+A opens and closes it.
  const [assistant, setAssistant] = useState(false);
  const assistantButton = useRef<HTMLButtonElement>(null);
  const position = useAssistantPosition(pid);
  const toggleAssistant = (open: boolean) => {
    setAssistant(open);
    if (!open) setTimeout(() => assistantButton.current?.focus(), 0);
  };
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.altKey && e.shiftKey && e.code === "KeyA") { e.preventDefault(); setAssistant((a) => !a); }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, []);
  // Asked for from the Projects page: open the panel on arrival.
  useEffect(() => { if (takeAssistantRequest(pid)) setAssistant(true); }, [pid]);
  const side = assistant ? "assistant" : guide ? "guide" : null;

  const can = (service: string | string[], action = "read") => {
    const keys = Array.isArray(service) ? service : [service];
    return !!access.data?.services.some((s) => keys.includes(s.key) && s.actions.includes(action));
  };

  // The page for the current path, so a URL typed directly gets the same access message as the nav.
  const here = locate(rel);
  const journeyKey = rel.startsWith("/journey/") ? rel.split("/")[2] : null;
  const hereAccess = access.data && here ? (here.tab ? tabAccess(access.data, here.tab) : entryAccess(access.data, here.entry)) : null;
  const blocked = hereAccess && !hereAccess.allowed ? { title: here!.tab?.label ?? here!.entry.label, text: hereAccess.reason } : null;
  const crumbs = journeyKey ? ["Home", JOURNEY_META[journeyKey]?.title ?? "Journey"]
    : here ? [here.entry.group || null, here.entry.label, here.tab?.label].filter(Boolean) as string[] : [];

  return (
    <div className="min-h-screen">
      <nav aria-label="Console" className="fixed inset-y-0 left-0 z-30 flex w-60 flex-col bg-side text-sm text-slate-300">
        <Link href="/projects" className="flex h-14 items-center gap-3 border-b border-white/5 px-5">
          <Logo size={26} /><span className="text-lg font-semibold tracking-tight text-white">AI Cloud</span>
        </Link>
        <div className="flex-1 overflow-y-auto px-3 pb-6 pt-3">
          {NAV.filter((g) => g.entries.some((e) => !entryAccess(access.data, e).hidden)).map((g) => (
            <div key={g.group || "top"} className={g.group ? "mt-5" : ""}>
              {g.group && <p className="px-3 pb-2 text-xs font-medium text-slate-500">{g.group}</p>}
              <ul className="space-y-1">
                {g.entries.map((entry) => {
                  const st = entryAccess(access.data, entry);
                  const href = base + entry.href;
                  const active = entry.href ? here?.entry.href === entry.href : rel === "" || rel.startsWith("/journey");
                  if (st.hidden) return null;
                  if (!st.allowed) return (
                    <li key={entry.label} title={st.reason} className="flex items-center gap-3 rounded-lg px-3 py-2 text-slate-600">
                      <Icon name={entry.icon} size={17} /><span className="flex-1 truncate">{entry.label}</span>
                      <span className="rounded bg-white/5 px-1.5 py-0.5 text-2xs text-slate-500">{st.short}</span>
                    </li>);
                  return (
                    <li key={entry.label}>
                      <Link href={href} aria-current={active ? "page" : undefined}
                        className={`relative flex items-center gap-3 rounded-lg px-3 py-2 transition-colors ${active ? "bg-white/10 font-medium text-white" : "hover:bg-white/5 hover:text-white"}`}>
                        {active && <span aria-hidden className="absolute -left-3 top-1.5 h-[calc(100%-12px)] w-[3px] rounded-r bg-indigo-400" />}
                        <Icon name={entry.icon} size={17} className={active ? "text-indigo-300" : "text-slate-400"} />
                        <span className="flex-1 truncate">{entry.label}</span>
                        {isRafayEntry(entry) && <span title="Rafay screens" className="rounded border border-orange-300/60 px-1 text-[10px] font-semibold uppercase tracking-wide text-orange-200">Rafay</span>}
                      </Link>
                    </li>);
                })}
              </ul>
            </div>
          ))}
        </div>
        {AUTH_MODE === "mock"
          ? <div className="border-t border-white/5 px-5 py-3 text-2xs text-slate-500">Prototype · mock sign-in</div>
          : <div className="border-t border-white/5 px-5 py-3 text-2xs text-slate-500">Signed in with single sign-on</div>}
      </nav>

      <div className="pl-60">
        <header className="sticky top-0 z-20 flex h-14 items-center justify-between gap-4 border-b border-line bg-white/95 px-6 backdrop-blur">
          <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-2 text-sm text-muted">
            <Link href="/projects" className="hover:text-ink">Projects</Link>
            <Icon name="chevronRight" size={14} className="text-slate-300" />
            <label htmlFor="switcher" className="sr-only">Project</label>
            <span className="relative inline-flex items-center">
              <select id="switcher" value={pid} onChange={(e) => router.push(`/p/${e.target.value}${rel}`)}
                className="h-8 appearance-none rounded-lg border border-line bg-white pl-3 pr-8 text-sm font-medium text-ink shadow-sm hover:border-slate-300">
                {(projects.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
              <Icon name="chevronDown" size={14} className="pointer-events-none absolute right-2.5 text-muted" />
            </span>
            {crumbs.map((c, i) => (
              <span key={i} className="flex min-w-0 items-center gap-2">
                <Icon name="chevronRight" size={14} className="text-slate-300" />
                {i === 0 && c === "Home" ? <Link href={base} className="hover:text-ink">Home</Link>
                  : <span className={`truncate ${i === crumbs.length - 1 ? "font-medium text-ink" : ""}`} aria-current={i === crumbs.length - 1 ? "page" : undefined}>{c}</span>}
              </span>
            ))}
          </nav>
          <div className="flex shrink-0 items-center gap-2">
            {project && <span className="hidden items-center gap-2 rounded-full bg-slate-100 px-3 py-1 text-2xs font-medium text-slate-600 lg:inline-flex">
              <span className={`h-1.5 w-1.5 rounded-full ${project.environment === "production" ? "bg-ok" : "bg-warn"}`} />{project.environment}</span>}
            <button type="button" ref={assistantButton} onClick={() => toggleAssistant(!assistant)} aria-pressed={assistant} aria-keyshortcuts="Alt+Shift+A"
              title="Assistant (Alt+Shift+A)"
              className={`inline-flex h-8 items-center gap-2 rounded-md border px-3 text-sm font-medium transition-colors ${assistant ? "border-accent/30 bg-accent-soft text-accent-strong" : "border-line bg-white text-ink hover:bg-subtle"}`}>
              <Icon name="sparkles" size={16} />Assistant
              {position && !assistant && <span className="rounded bg-accent-soft px-1 text-2xs tabular text-accent-strong" aria-label={`${position} steps done`}>{position}</span>}
            </button>
            <button type="button" onClick={() => toggleGuide(!(guide && !assistant))} aria-pressed={side === "guide"}
              className={`inline-flex h-8 items-center gap-2 rounded-md border px-3 text-sm font-medium transition-colors ${side === "guide" ? "border-accent/30 bg-accent-soft text-accent-strong" : "border-line bg-white text-ink hover:bg-subtle"}`}>
              <Icon name="guide" size={16} />Guide
            </button>
            <UserMenu user={user} onSignOut={() => { void signOut().then(() => router.push("/")); }} />
          </div>
        </header>

        {/* --side-panel: the width of the open side panel, so a side sheet (Add dataset, ...) stops at its edge from 1280 px
            instead of covering it, as the page itself does (docs/ASSISTANT.md, "Layout"). */}
        <div className={`transition-[padding] ${!project || !access.data ? "" : side === "assistant" ? "xl:pr-[400px]" : side === "guide" ? "xl:pr-[340px]" : ""}`}
          style={{ "--side-panel": !project || !access.data ? "0px" : side === "assistant" ? "400px" : side === "guide" ? "340px" : "0px" } as React.CSSProperties}>
          <main className="mx-auto max-w-[1240px] px-8 py-6">
            <ErrorBox error={projects.error || access.error} />
            {project && access.data ? (
              <ProjectCtx.Provider value={{ project, access: access.data, can }}>
                {blocked ? (
                  <div className="mx-auto max-w-xl pt-8">
                    <EmptyState icon="lock" title={blocked.title} text={blocked.text}
                      action={<LinkButton href={base} variant="secondary">Back to project home</LinkButton>}
                      secondary={access.data.is_org_admin ? <LinkButton href={`${base}/settings`}>Open settings</LinkButton> : undefined} />
                  </div>
                ) : children}
                {side === "guide" && <div className="fixed bottom-0 right-0 top-14 z-10 w-[340px] shadow-[var(--shadow-pop)] xl:shadow-none"><GuidePanel onClose={() => toggleGuide(false)} /></div>}
                {side === "assistant" && <div className="fixed bottom-0 right-0 top-14 z-40 w-full shadow-[var(--shadow-pop)] sm:w-[400px] xl:z-10 xl:shadow-none">
                  <Suspense fallback={null}><AssistantPanel onClose={() => toggleAssistant(false)} onMinimise={() => setAssistant(false)} /></Suspense></div>}
              </ProjectCtx.Provider>
            ) : !(projects.error || access.error) && <Loading rows={4} />}
          </main>
        </div>
      </div>
    </div>
  );
}

function UserMenu({ user, onSignOut }: { user: string | null; onSignOut: () => void }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const close = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);
  const initial = (user ?? "?").slice(0, 1).toUpperCase();
  return (
    <div ref={ref} className="relative">
      <button type="button" onClick={() => setOpen(!open)} aria-haspopup="menu" aria-expanded={open} aria-label="Account"
        className="grid h-8 w-8 place-items-center rounded-full bg-accent text-sm font-semibold text-white">
        {initial}
      </button>
      {open && (
        <div role="menu" className="absolute right-0 mt-2 w-64 rounded-lg border border-line bg-white p-1.5 shadow-[var(--shadow-pop)]">
          <div className="px-3 py-2">
            <p className="text-2xs text-muted">Signed in as</p>
            <p className="truncate text-sm font-medium text-ink">{user}</p>
          </div>
          <div className="my-1 border-t border-line" />
          <Link role="menuitem" href="/projects" className="flex items-center gap-2 rounded-lg px-3 py-2 text-sm text-ink hover:bg-slate-50">
            <Icon name="catalogue" size={15} className="text-muted" />All projects</Link>
          <button role="menuitem" onClick={onSignOut} className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm text-ink hover:bg-slate-50">
            <Icon name="logout" size={15} className="text-muted" />Sign out</button>
        </div>
      )}
    </div>
  );
}
