// Sign-in (auth.py, AUTH_MODE=mock), the permission check (permissions.py) and the audit log.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { deny, HttpError, Req, Row, uuid } from "./core";
import { byId, find, insert, tbl, where } from "./state";
import { stamp } from "./time";

export const OPERATOR_KEY = "dev-operator-key";

export const ROLE_ACTIONS: Record<string, string[]> = {
  project_admin: ["read", "use", "create", "manage"],
  developer: ["read", "use", "create"],
  inference_user: ["read", "use"],
  viewer: ["read"],
};

export function currentUser(r: Req): Row {
  const auth = r.header("authorization");
  const prefix = "Bearer dev:";
  if (!auth.startsWith(prefix))
    throw new HttpError(401, { error: { code: "unauthenticated", message: "Send Authorization: Bearer dev:<email>" } });
  const user = find("users", (u) => u.email === auth.slice(prefix.length));
  if (!user) throw new HttpError(401, { error: { code: "unauthenticated", message: "Unknown user" } });
  return user;
}

export function operator(r: Req): void {
  if (r.header("x-operator-key") !== OPERATOR_KEY)
    throw new HttpError(403, { error: { code: "operator_only", message: "Operator key required" } });
}

export function entitledKeys(orgId: string): Set<string> {
  return new Set(where("entitlements", (e) => e.organisation_id === orgId && e.status === "active").map((e) => e.service_key));
}

export function projectServiceKeys(projectId: string): Set<string> {
  return new Set(where("project_services", (p) => p.project_id === projectId).map((p) => p.service_key));
}

export function getProject(user: Row, projectId: string): Row {
  const p = byId("projects", projectId);
  if (!p || p.organisation_id !== user.organisation_id) deny("not_found", "Project not found", 404);
  return p;
}

export function bindingsFor(user: Row, projectId: string): Row[] {
  const groups = new Set(where("group_members", (m) => m.user_id === user.id).map((m) => m.group_id));
  return where("role_bindings", (b) => b.project_id === projectId &&
    ((b.principal_type === "user" && b.principal_id === user.id) || (b.principal_type === "group" && groups.has(b.principal_id))));
}

export function allowedActions(user: Row, project: Row, serviceKey: string | null): Set<string> {
  if (user.is_org_admin) return new Set(["read", "use", "create", "manage"]);
  const out = new Set<string>();
  for (const b of bindingsFor(user, project.id)) {
    if (serviceKey === null || !b.services || b.services.length === 0 || b.services.includes(serviceKey))
      for (const a of ROLE_ACTIONS[b.role] ?? []) out.add(a);
  }
  return out;
}

export function require(user: Row, projectId: string, action: string, serviceKey: string | null = null): Row {
  const project = getProject(user, projectId);
  if (serviceKey !== null) {
    if (!entitledKeys(user.organisation_id).has(serviceKey)) deny("service_not_in_plan", `${serviceKey} is not in the organisation plan`);
    if (!projectServiceKeys(project.id).has(serviceKey)) deny("service_not_enabled", `${serviceKey} is not enabled in this project`);
  }
  const actions = allowedActions(user, project, serviceKey);
  if (actions.size === 0) deny("not_found", "Project not found", 404);
  if (!actions.has(action)) deny("role_not_allowed", `Your role does not allow '${action}'`);
  return project;
}

export function requireOrgAdmin(user: Row): void {
  if (!user.is_org_admin) deny("role_not_allowed", "Organisation admin required");
}

export function can(user: Row, project: Row, action: string, serviceKey: string): boolean {
  if (project.organisation_id !== user.organisation_id) return false;
  if (!entitledKeys(user.organisation_id).has(serviceKey) || !projectServiceKeys(project.id).has(serviceKey)) return false;
  return allowedActions(user, project, serviceKey).has(action);
}

export const ENDPOINT_SERVICE: Record<string, string> = { serverless: "serverless", dedicated: "inference", batch: "inference" };

export function requireAny(user: Row, projectId: string, action: string, keys: string[]): [Row, string[]] {
  const project = getProject(user, projectId);
  const allowed = keys.filter((k) => can(user, project, action, k));
  if (!allowed.length) {
    for (const k of keys) require(user, projectId, action, k);
    deny("role_not_allowed", `Your role does not allow '${action}'`);
  }
  return [project, allowed];
}

export function audit(user: Row | { organisation_id: string; email: string }, action: string, target: string, detail: any = null) {
  insert("audit_log", { id: uuid(), organisation_id: user.organisation_id, actor: user.email, action, target, detail, at: stamp() });
}

export function auditAs(orgId: string, actor: string, action: string, target: string, detail: any = null) {
  insert("audit_log", { id: uuid(), organisation_id: orgId, actor, action, target, detail, at: stamp() });
}

export const org = (id: string) => byId("organisations", id)!;
export const allTables = () => tbl;
