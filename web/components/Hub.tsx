"use client";
// A nav entry's page: one header with the entry's description and primary action, then its screens as tabs
// (`?tab=`). A tab the user cannot open shows disabled with the reason.
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { ComponentType, Suspense } from "react";
import { ENTRIES } from "@/lib/nav";
import { tabAccess } from "@/lib/access";
import { useProject } from "@/lib/project";
import { EmbeddedCtx, EmptyState, LinkButton, Loading, PageHeader, Tabs } from "./ui";

type HubProps = { href: string; screens: Record<string, ComponentType>; action?: React.ReactNode | ((tab: string) => React.ReactNode) };

export function Hub(props: HubProps) {
  return <Suspense fallback={<Loading />}><HubInner {...props} /></Suspense>;
}

function HubInner({ href, screens, action }: HubProps) {
  const entry = ENTRIES.find((e) => e.href === href)!;
  const { project, access } = useProject();
  const params = useSearchParams();
  const router = useRouter();
  const path = usePathname();
  const all = entry.tabs.map((t) => ({ ...t, access: tabAccess(access, t) }));
  const tabs = all.filter((t) => !t.access.hidden);
  const wanted = params.get("tab");
  // A tab hidden from this user (organisation admins only), asked for by its link: say so rather than open another.
  const refused = all.find((t) => t.access.hidden && t.access.state === "admin_only" && t.key === wanted);
  const current = tabs.find((t) => t.key === wanted || (!!wanted && !!t.aliases?.includes(wanted))) ?? tabs.find((t) => t.access.allowed) ?? tabs[0];
  const Screen = current && screens[current.key];
  const act = typeof action === "function" ? action(current?.key ?? "") : action;
  return (
    <>
      <PageHeader title={entry.label} subtitle={entry.description} actions={act} />
      {tabs.length > 1 && <Tabs label={entry.label} value={current.key} onChange={(k) => router.push(`${path}?tab=${k}`, { scroll: false })}
        tabs={tabs.map((t) => ({ key: t.key, label: t.label, disabled: !t.access.allowed, note: t.access.reason || undefined }))} />}
      {refused ? (
        <EmptyState icon="lock" title={refused.label} text={`Only organisation admins can open ${refused.label.toLowerCase()}.`} />
      ) : !current ? null : !current.access.allowed ? (
        <EmptyState icon="lock" title={`${current.label} is not available`} text={current.access.reason}
          action={access.is_org_admin && current.access.state === "not_enabled" ? <LinkButton href={`/p/${project.id}/settings`}>Open settings</LinkButton> : undefined} />
      ) : Screen ? <EmbeddedCtx.Provider value={true}><Screen /></EmbeddedCtx.Provider> : null}
    </>
  );
}
