"use client";
// Project settings: what the project is, which services are enabled in it, and who has access (role bindings).
// Members and services are managed by anyone whose role allows `manage` on the project (/v1/me/access: organisation
// admins and project admins), as the API's role-binding and services routes require.
import { useState } from "react";
import { api, qs } from "@/lib/api";
import { send } from "@/lib/platform";
import { money } from "@/lib/format";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { useAction } from "@/lib/useAction";
import { Badge, Button, Card, CopyId, ErrorBox, Field, inputCls, KeyValue, Loading, Section, Table, Toggle } from "@/components/ui";

const ROLES = ["project_admin", "developer", "inference_user", "viewer"];

type Binding = { id: string; principal_type: string; principal_id: string; role: string; services: string[] | null };

export default function ProjectSettings() {
  const { project, access } = useProject();
  const manage = access.is_org_admin || access.services.some((s) => s.actions.includes("manage"));
  const bindings = useLoad(() => manage ? api<Binding[]>(`/v1/projects/${project.id}/role-bindings`) : Promise.resolve(null), [project.id, manage]);
  const groups = useLoad(() => manage ? api<{ id: string; name: string }[]>("/v1/groups") : Promise.resolve(null), [manage]);
  const act = useAction(() => window.location.reload());
  const enabled = new Set(access.services.filter((s) => s.state === "allowed" || s.state === "no_access").map((s) => s.key));
  const toggle = (key: string, on: boolean) => {
    const next = new Set(enabled);
    if (on) next.add(key); else next.delete(key);
    act.run(() => api(`/v1/projects/${project.id}/services${qs({})}`, send("PUT", { services: [...next] })));
  };
  const groupName = (id: string) => groups.data?.find((g) => g.id === id)?.name ?? id;
  const members = useAction(() => bindings.reload());
  const [group, setGroup] = useState("");
  const [role, setRole] = useState("developer");
  const chosenGroup = group || groups.data?.[0]?.id || "";
  const grant = () => members.run(() => api(`/v1/projects/${project.id}/role-bindings`, send("POST", { principal_type: "group", principal_id: chosenGroup, role })));
  const revoke = (id: string) => members.run(() => api(`/v1/projects/${project.id}/role-bindings/${id}`, { method: "DELETE" }));
  return (
    <div className="grid gap-6 lg:grid-cols-[1fr_1.2fr]">
      <div>
        <Section title="Project">
          <Card>
            <KeyValue items={[
              ["Name", project.name],
              ["Id", <CopyId key="id" value={project.id} />],
              ["Environment", <Badge key="e" value={project.environment} tone={project.environment === "production" ? "ok" : "warn"} />],
              ["GPU quota", `${project.gpu_quota} GPUs`],
              ["Monthly budget", project.monthly_budget === null ? "None" : money(project.monthly_budget)],
              ["Clusters", project.clusters.map((c) => c.name).join(", ") || "Serverless only"],
            ]} />
          </Card>
        </Section>
        <Section title="Members and roles" description="Groups bound to this project and their role.">
          {!manage ? <p className="text-sm text-muted">Organisation admins and project admins manage members.</p>
            : bindings.loading ? <Loading /> : <div data-testid="settings-members">
              <ErrorBox error={members.error} />
              <Table rows={bindings.data ?? []} caption="Role bindings" empty="No bindings." columns={[
                { label: "Group", render: (b) => b.principal_type === "group" ? groupName(b.principal_id) : b.principal_id },
                { label: "Role", render: (b) => b.role.replaceAll("_", " ") },
                { label: "Services", render: (b) => b.services?.join(", ") ?? "All enabled" },
                { label: "", render: (b) => <Button variant="ghost" onClick={() => revoke(b.id)} disabled={members.busy}>Remove</Button>, align: "right" },
              ]} />
              {(groups.data?.length ?? 0) > 0 && <form data-testid="settings-members-form" className="mt-3 grid items-end gap-3 sm:grid-cols-[1fr_1fr_auto]"
                onSubmit={(e) => { e.preventDefault(); grant(); }}>
                <Field label="Group" htmlFor="mb-group"><select id="mb-group" className={inputCls} value={chosenGroup} onChange={(e) => setGroup(e.target.value)}>
                  {(groups.data ?? []).map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select></Field>
                <Field label="Role" htmlFor="mb-role"><select id="mb-role" className={inputCls} value={role} onChange={(e) => setRole(e.target.value)}>
                  {ROLES.map((x) => <option key={x} value={x}>{x.replaceAll("_", " ")}</option>)}</select></Field>
                <Button type="submit" disabled={members.busy || !chosenGroup}>Add</Button>
              </form>}
            </div>}
        </Section>
      </div>
      <Section title="Services" description="A service must be in the organisation's plan before it can be enabled here.">
        <ErrorBox error={act.error} />
        <Card className="divide-y divide-line py-1">
          {access.services.map((s) => (
            <div key={s.key} className="flex items-center gap-4">
              <div className="flex-1">
                {manage && s.state !== "not_in_plan" ? (
                  <Toggle id={`svc-${s.key}`} label={s.name} description={s.layer} checked={enabled.has(s.key)} onChange={(v) => toggle(s.key, v)} />
                ) : (
                  <div className="py-3"><p className="text-sm font-medium text-ink">{s.name}</p><p className="text-xs text-muted">{s.layer}</p></div>
                )}
              </div>
              {!(manage && s.state !== "not_in_plan") && <Badge value={s.state} label={s.state === "allowed" ? "enabled" : s.state.replaceAll("_", " ")} />}
            </div>
          ))}
        </Card>
      </Section>
    </div>
  );
}
