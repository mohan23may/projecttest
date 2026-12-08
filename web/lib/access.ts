// What the signed-in user may open, from /me/access (SPEC.md 15.4). Shared by the sidebar, the hub tabs and the guide.
import type { Access } from "./api";
import type { NavEntry, NavTab } from "./nav";

export type ServiceState = "allowed" | "not_enabled" | "no_access" | "not_in_plan";

export function serviceState(access: Access | null, services?: string[]): ServiceState {
  if (!services || !access) return "allowed";
  const s = access.services.filter((x) => services.includes(x.key));
  if (s.some((x) => x.state === "allowed")) return "allowed";
  if (s.some((x) => x.state === "not_enabled")) return "not_enabled";
  if (s.some((x) => x.state === "no_access")) return "no_access";
  return "not_in_plan";
}

export type TabAccess = { allowed: boolean; hidden: boolean; state: ServiceState | "admin_only"; reason: string; short: string };

const REASONS: Record<ServiceState | "admin_only", [string, string]> = {
  allowed: ["", ""],
  admin_only: ["This screen is for organisation admins.", "Admins only"],
  not_enabled: ["This service is not enabled in this project. A project admin can enable it in Settings.", "Enable in project"],
  no_access: ["Your role in this project does not include this service. Ask a project admin for access.", "Request access"],
  not_in_plan: ["This service is not in your organisation's plan.", "Not in plan"],
};

export function tabAccess(access: Access | null, tab: Pick<NavTab, "services" | "admin">): TabAccess {
  if (tab.admin && !access?.is_org_admin) return { allowed: false, hidden: true, state: "admin_only", reason: REASONS.admin_only[0], short: REASONS.admin_only[1] };
  const state = serviceState(access, tab.services);
  return { allowed: state === "allowed", hidden: state === "no_access", state, reason: REASONS[state][0], short: REASONS[state][1] };
}

// An entry is allowed when any of its tabs is; otherwise it carries the most helpful reason of its tabs.
export function entryAccess(access: Access | null, entry: NavEntry): TabAccess {
  if (!entry.tabs.length) return tabAccess(access, {});
  const tabs = entry.tabs.map((t) => tabAccess(access, t));
  const ok = tabs.find((t) => t.allowed);
  if (ok) return ok;
  const order: TabAccess["state"][] = ["not_enabled", "not_in_plan", "no_access", "admin_only"];
  for (const s of order) {
    const t = tabs.find((x) => x.state === s);
    if (t) return { ...t, hidden: tabs.every((x) => x.hidden) };
  }
  return tabs[0];
}
