"use client";
// Gateway policies (A1.3: rate limits, token budgets, approved models) and routing rules (A1.19: `route/<name>`).
import { useState } from "react";
import { api, ApiKey, Page, qs } from "@/lib/api";
import { compact, when } from "@/lib/format";
import { Policy, RoutingRule, send, ServerlessModel } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Button, Card, ErrorBox, Field, inputCls, Loading, PageHeader, Section, Table } from "@/components/ui";

const num = (s: string) => s.trim() === "" ? null : Number(s);
const list = (s: string) => s.split(",").map((x) => x.trim()).filter(Boolean);

export default function Routing() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const policies = useLoad(() => api<{ items: Policy[] }>(`/v1/inference/policies${q}`), [q]);
  const routes = useLoad(() => api<{ items: RoutingRule[] }>(`/v1/inference/routes${q}`), [q]);
  const keys = useLoad(() => api<Page<ApiKey>>(`/v1/api-keys${q}`), [q]);
  const models = useLoad(() => api<{ items: ServerlessModel[] }>("/v1/inference/serverless/models"), []);
  const act = useAction(() => { policies.reload(); routes.reload(); });
  const canManage = can(["inference", "serverless"], "manage");
  const canCreate = can(["inference", "serverless"], "create");

  const [scope, setScope] = useState("project");
  const [rpm, setRpm] = useState("");
  const [tpm, setTpm] = useState("");
  const [budget, setBudget] = useState("");
  const [approved, setApproved] = useState("");
  const savePolicy = () => act.run(() => api(scope === "project" ? `/v1/inference/policies/project${q}` : `/v1/inference/policies/keys/${scope}${q}`,
    send("PUT", { requests_per_minute: num(rpm), tokens_per_minute: num(tpm), token_budget: num(budget),
      approved_models: approved.trim() ? list(approved) : null })));

  const [rname, setRname] = useState("support");
  const [task, setTask] = useState("summarise");
  const [targets, setTargets] = useState("llama-3.1-8b-instruct");
  const [maxPrice, setMaxPrice] = useState("");
  const [fallback, setFallback] = useState("llama-3.3-70b-instruct, qwen2.5-7b-instruct");
  const saveRoute = () => act.run(() => api(`/v1/inference/routes/${rname}${q}`, send("PUT", {
    rules: task.trim() || targets.trim() ? [{ task: task.trim() || null, max_price_per_mtok: num(maxPrice), targets: list(targets) }] : [],
    default: list(fallback) })));
  const keyName = (id: string | null) => keys.data?.items.find((k) => k.id === id)?.name ?? id;

  return (
    <>
      <PageHeader title="Routing and limits" subtitle="Policies the gateway enforces for this project and its keys, and routes that pick a model per request." />
      <ErrorBox error={policies.error || routes.error || act.error} />
      <Section title="Rate limits and budgets">
        {canManage && <Card className="mb-3">
          <div className="grid gap-3 sm:grid-cols-5">
            <Field label="Applies to" htmlFor="pscope"><select id="pscope" className={inputCls} value={scope} onChange={(e) => setScope(e.target.value)}>
              <option value="project">Whole project</option>
              {(keys.data?.items ?? []).filter((k) => !k.revoked_at).map((k) => <option key={k.id} value={k.id}>Key {k.name}</option>)}</select></Field>
            <Field label="Requests/min" htmlFor="prpm"><input id="prpm" type="number" className={inputCls} value={rpm} onChange={(e) => setRpm(e.target.value)} placeholder="published" /></Field>
            <Field label="Tokens/min" htmlFor="ptpm"><input id="ptpm" type="number" className={inputCls} value={tpm} onChange={(e) => setTpm(e.target.value)} placeholder="published" /></Field>
            <Field label="Monthly token budget" htmlFor="pbud"><input id="pbud" type="number" className={inputCls} value={budget} onChange={(e) => setBudget(e.target.value)} placeholder="none" /></Field>
            <Field label="Approved models" htmlFor="pmod" hint="Comma-separated; empty allows all.">
              <input id="pmod" className={inputCls} value={approved} onChange={(e) => setApproved(e.target.value)} /></Field>
          </div>
          <div className="mt-3"><Button onClick={savePolicy} disabled={act.busy}>Save policy</Button></div>
        </Card>}
        {policies.loading ? <Loading /> : <Table rows={policies.data?.items ?? []} caption="Policies" empty="No policies: the published serverless limits apply." columns={[
          { label: "Applies to", render: (p) => p.scope === "project" ? "Whole project" : `Key ${keyName(p.api_key_id)}` },
          { label: "Requests/min", render: (p) => p.requests_per_minute ?? "published", align: "right" },
          { label: "Tokens/min", render: (p) => p.tokens_per_minute ? compact(p.tokens_per_minute) : "published", align: "right" },
          { label: "Budget", render: (p) => p.token_budget !== null ? compact(p.token_budget) : "none", align: "right" },
          { label: "Models", render: (p) => <span className="text-xs">{p.approved_models?.join(", ") ?? "all"}</span> },
          { label: "Updated", render: (p) => `${when(p.updated_at)} by ${p.updated_by}` },
          { label: "", render: (p) => canManage && p.api_key_id && <Button variant="danger" disabled={act.busy}
            onClick={() => act.run(() => api(`/v1/inference/policies/keys/${p.api_key_id}${q}`, send("DELETE")))}>Remove</Button> },
        ]} />}
      </Section>
      <Section title="Routes">
        {canCreate && <Card className="mb-3">
          <div className="grid gap-3 sm:grid-cols-5">
            <Field label="Route name" htmlFor="rname" hint={`Clients call model route/${rname}`}><input id="rname" className={inputCls} value={rname} onChange={(e) => setRname(e.target.value)} /></Field>
            <Field label="When task is" htmlFor="rtask" hint="Header X-Task"><input id="rtask" className={inputCls} value={task} onChange={(e) => setTask(e.target.value)} /></Field>
            <Field label="Send to" htmlFor="rtargets" hint="Comma-separated, in order."><input id="rtargets" className={inputCls} value={targets} onChange={(e) => setTargets(e.target.value)} list="models" /></Field>
            <Field label="Max output price /M" htmlFor="rprice"><input id="rprice" type="number" step="0.01" className={inputCls} value={maxPrice} onChange={(e) => setMaxPrice(e.target.value)} placeholder="any" /></Field>
            <Field label="Otherwise (fallback chain)" htmlFor="rdef"><input id="rdef" className={inputCls} value={fallback} onChange={(e) => setFallback(e.target.value)} /></Field>
          </div>
          <datalist id="models">{(models.data?.items ?? []).map((m) => <option key={m.model} value={m.model} />)}</datalist>
          <div className="mt-3"><Button onClick={saveRoute} disabled={act.busy || rname.length < 2}>Save route</Button></div>
        </Card>}
        {routes.loading ? <Loading /> : <Table rows={routes.data?.items ?? []} caption="Routes" empty="No routes. Clients call models by name." columns={[
          { label: "Model name", render: (r) => <code className="text-xs font-semibold">{r.model}</code> },
          { label: "Rules", render: (r) => <ul className="text-xs">{r.rules.map((x, i) => <li key={i}>{x.task ? `task ${x.task}` : "any task"}{x.max_price_per_mtok != null ? `, ≤ ${x.max_price_per_mtok}/M` : ""} → {x.targets.join(" → ")}</li>)}</ul> },
          { label: "Fallback", render: (r) => <span className="text-xs">{r.default.join(" → ") || "–"}</span> },
          { label: "Revision", render: (r) => r.revision, align: "right" },
          { label: "", render: (r) => canCreate && <Button variant="danger" disabled={act.busy}
            onClick={() => act.run(() => api(`/v1/inference/routes/${r.name}${q}`, send("DELETE")))}>Delete</Button> },
        ]} />}
      </Section>
    </>
  );
}
