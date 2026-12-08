"use client";
import Link from "next/link";
import { useParams, usePathname, useRouter } from "next/navigation";
import { Access, api, Project, signOut } from "@/lib/api";
import { useUser } from "@/lib/useUser";
import { ProjectCtx } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { ErrorBox } from "@/components/ui";

// Navigation groups and order from SPEC.md section 9; `services` decides the item's state from /me/access (15.4).
const NAV: { group: string; items: { label: string; href: string; services?: string[]; built?: boolean }[] }[] = [
  { group: "", items: [{ label: "Home", href: "" }] },
  { group: "Build", items: [
    { label: "Models", href: "/models", services: ["models"] },
    { label: "Datasets", href: "/datasets", services: ["models"] },
    { label: "Fine-tuning jobs", href: "/jobs", services: ["models"] },
    { label: "Evaluations", href: "/evaluations", services: ["models"] },
  ] },
  { group: "Serve", items: [
    { label: "Endpoints", href: "/endpoints", services: ["inference", "serverless"] },
    { label: "Playground", href: "/playground", services: ["inference", "serverless"] },
    { label: "Batch", href: "/batch", services: ["inference"], built: false },
    { label: "API keys", href: "/keys", services: ["inference", "serverless"] },
  ] },
  { group: "Account", items: [
    { label: "Usage and billing", href: "/usage" },
    { label: "Monitoring", href: "/monitoring", services: ["observability"], built: false },
  ] },
];

export default function ProjectLayout({ children }: { children: React.ReactNode }) {
  const { project: pid } = useParams<{ project: string }>();
  const path = usePathname();
  const router = useRouter();
  const user = useUser();
  const projects = useLoad(() => api<Project[]>("/v1/projects"), []);
  const access = useLoad(() => api<Access>(`/v1/me/access?project_id=${pid}`), [pid]);
  const project = projects.data?.find((p) => p.id === pid);
  const base = `/p/${pid}`;

  const state = (services?: string[]) => {
    if (!services || !access.data) return "allowed";
    const s = access.data.services.filter((x) => services.includes(x.key));
    if (s.some((x) => x.state === "allowed")) return "allowed";
    if (s.some((x) => x.state === "not_enabled")) return "not_enabled";
    if (s.some((x) => x.state === "no_access")) return "no_access";
    return "not_in_plan";
  };
  const can = (service: string | string[], action = "read") => {
    const keys = Array.isArray(service) ? service : [service];
    return !!access.data?.services.some((s) => keys.includes(s.key) && s.actions.includes(action));
  };

  // The page for the current path, so a URL typed directly gets the same access message as the nav.
  const current = NAV.flatMap((g) => g.items).find((i) => i.href && path.startsWith(base + i.href));
  const currentState = current ? state(current.services) : "allowed";
  const blocked = current && (currentState !== "allowed" || current.built === false) ? {
    title: current.label,
    text: current.built === false ? "This screen comes in a later phase."
      : currentState === "not_enabled" ? "This service is not enabled in this project. A project admin can enable it."
      : currentState === "no_access" ? "Your role in this project does not include this service. Ask a project admin for access."
      : "This service is not in your organisation's plan.",
  } : null;

  return (
    <div className="flex min-h-screen">
      <nav aria-label="Console" className="w-60 shrink-0 bg-ink px-3 py-5 text-sm text-white">
        <Link href="/projects" className="block px-2 font-[family-name:var(--font-heading)] text-base font-semibold">Sharon AI Cloud</Link>
        <label className="mt-4 block px-2 text-xs text-white/60" htmlFor="switcher">Project</label>
        <select id="switcher" value={pid} onChange={(e) => router.push(`/p/${e.target.value}${path.slice(base.length)}`)}
          className="mx-2 mt-1 w-[calc(100%-1rem)] rounded bg-white/10 px-2 py-1.5 text-white">
          {(projects.data ?? []).map((p) => <option key={p.id} value={p.id} className="text-ink">{p.name}</option>)}
        </select>
        {NAV.map((g) => (
          <div key={g.group} className="mt-5">
            {g.group && <p className="px-2 pb-1 text-xs uppercase tracking-wide text-white/50">{g.group}</p>}
            <ul>
              {g.items.map((item) => {
                const st = state(item.services);
                const href = base + item.href;
                const active = item.href ? path.startsWith(href) : path === base;
                if (st === "no_access") return null;
                if (st !== "allowed" || item.built === false) {
                  const note = item.built === false ? "Later phase" : st === "not_enabled" ? "Enable in project" : "Request access";
                  return <li key={item.label} className="flex justify-between px-2 py-1.5 text-white/40"><span>{item.label}</span><span className="text-[11px]">{note}</span></li>;
                }
                return <li key={item.label}><Link href={href} aria-current={active ? "page" : undefined}
                  className={`block rounded px-2 py-1.5 ${active ? "bg-white/15 font-medium" : "hover:bg-white/10"}`}>{item.label}</Link></li>;
              })}
            </ul>
          </div>
        ))}
        <div className="mt-8 border-t border-white/15 px-2 pt-4 text-xs text-white/60">
          <p className="truncate">{user}</p>
          <button className="mt-1 underline" onClick={() => { signOut(); router.push("/"); }}>Sign out</button>
        </div>
      </nav>
      <main className="min-w-0 flex-1 px-8 py-8">
        <ErrorBox error={projects.error || access.error} />
        {project && access.data ? (
          blocked ? (
            <section className="max-w-xl rounded-lg border border-line bg-white p-6">
              <h1 className="font-[family-name:var(--font-heading)] text-xl font-semibold text-ink">{blocked.title}</h1>
              <p className="mt-2 text-sm text-body">{blocked.text}</p>
              <Link className="mt-4 inline-block text-sm text-teal underline" href={base}>Back to project home</Link>
            </section>
          ) : <ProjectCtx.Provider value={{ project, access: access.data, can }}>{children}</ProjectCtx.Provider>
        ) : !(projects.error || access.error) && <p className="text-sm text-muted">Loading…</p>}
      </main>
    </div>
  );
}
