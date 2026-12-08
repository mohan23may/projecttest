"use client";
// Serverless models with rate limits and prices (A1.8), service tiers (A1.17), reserved throughput (A1.18) and the
// "use the API" panel (A1.20). Prices are the published placeholders from the API; the console computes none.
import { useState } from "react";
import { api, Page, qs } from "@/lib/api";
import { compact, money, when } from "@/lib/format";
import { send, ServerlessModel, ThroughputReservation } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { ApiSnippets } from "@/components/ApiSnippets";
import { Badge, Button, Card, ErrorBox, Field, inputCls, Loading, PageHeader, Section, Table } from "@/components/ui";

export default function Serverless() {
  const { project, access, can } = useProject();
  const q = qs({ project_id: project.id });
  const models = useLoad(() => api<{ items: ServerlessModel[] }>("/v1/inference/serverless/models"), []);
  const res = useLoad(() => api<Page<ThroughputReservation>>(`/v1/inference/reservations${q}`), [q]);
  const act = useAction(res.reload);
  const serverless = access.services.find((s) => s.key === "serverless");
  const enabled = serverless?.state === "allowed";
  const canCreate = can(["inference", "serverless"], "create");
  const items = models.data?.items ?? [];
  const [model, setModel] = useState("");
  const [tpm, setTpm] = useState(10000);
  const chosen = model || items[0]?.model || "";
  const m = items.find((x) => x.model === chosen);

  const signup = () => act.run(async () => { await api(`/v1/inference/serverless/signup${q}`, send("POST", { accept_terms: true })); window.location.reload(); });

  return (
    <>
      <PageHeader title="Serverless models" subtitle="Shared-pool models billed per token. Published rate limits apply per project unless a policy sets lower ones." />
      <ErrorBox error={models.error || res.error || act.error} />
      {!enabled && <Card className="mb-6">
        <p className="text-sm">Serverless tokens are not enabled in this project.</p>
        {access.is_org_admin ? <div className="mt-3"><Button onClick={signup} disabled={act.busy}>Accept the terms and sign up</Button></div>
          : <p className="mt-1 text-sm text-muted">An organisation admin can sign the project up.</p>}
      </Card>}
      <Section title="Models, rate limits and prices">
        {models.loading ? <Loading /> : <Table rows={items} caption="Serverless models" empty="No serverless models are published." columns={[
          { label: "Model", render: (x) => <><code className="text-xs font-semibold">{x.model}</code><p className="text-xs text-muted">{x.type}</p></> },
          { label: "Requests/min", render: (x) => compact(x.rate_limits.requests_per_minute), align: "right" },
          { label: "Tokens/min", render: (x) => compact(x.rate_limits.tokens_per_minute), align: "right" },
          { label: "Input /M", render: (x) => money(x.prices_per_million_tokens.input), align: "right" },
          { label: "Cached /M", render: (x) => money(x.prices_per_million_tokens.cached_input), align: "right" },
          { label: "Output /M", render: (x) => money(x.prices_per_million_tokens.output), align: "right" },
        ]} />}
      </Section>
      {m && <Section title="Service tiers">
        <Table rows={[
          { tier: "default", what: "Shared pool, published rate limits.", mult: 1 },
          { tier: "priority", what: "Served first when the pool is busy.", mult: m.prices_per_million_tokens.priority_multiplier },
          { tier: "background", what: "Runs on spare capacity; may wait.", mult: m.prices_per_million_tokens.background_multiplier },
          { tier: "batch", what: "Files of requests, done within 24 hours (Batch page).", mult: m.prices_per_million_tokens.batch_multiplier },
        ]} caption="Service tiers" columns={[
          { label: "Tier", render: (t) => <code className="text-xs">{t.tier}</code> },
          { label: "What it does", render: (t) => t.what },
          { label: "Price multiplier", render: (t) => `× ${t.mult}`, align: "right" },
        ]} />
        <p className="mt-2 text-xs text-muted">Send <code>service_tier</code> in the request body to pick a tier.</p>
      </Section>}
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Reserved throughput">
          {canCreate && <Card className="mb-3">
            <div className="grid gap-3 sm:grid-cols-[2fr_1fr_auto] sm:items-end">
              <Field label="Model" htmlFor="rmodel"><select id="rmodel" className={inputCls} value={chosen} onChange={(e) => setModel(e.target.value)}>
                {items.map((x) => <option key={x.model}>{x.model}</option>)}</select></Field>
              <Field label="Tokens/min" htmlFor="rtpm"><input id="rtpm" type="number" step={1000} min={1000} className={inputCls} value={tpm} onChange={(e) => setTpm(Number(e.target.value))} /></Field>
              <Button disabled={act.busy || !chosen} onClick={() => act.run(() => api(`/v1/inference/reservations${q}`, send("POST", { model: chosen, tokens_per_minute: tpm })))}>Reserve</Button>
            </div>
            {m && <p className="mt-2 text-xs text-muted">{money(m.reserved_throughput_per_1k_tpm_hour)} per 1,000 tokens/min per hour, in multiples of 1,000.</p>}
          </Card>}
          {res.loading ? <Loading /> : <Table rows={res.data?.items ?? []} caption="Reserved throughput" empty="No reserved throughput." columns={[
            { label: "Model", render: (r) => <code className="text-xs">{r.model}</code> },
            { label: "Tokens/min", render: (r) => compact(r.tokens_per_minute), align: "right" },
            { label: "Status", render: (r) => <Badge value={r.status} /> },
            { label: "Since", render: (r) => when(r.created_at) },
            { label: "", render: (r) => canCreate && r.status === "active" && <Button variant="danger" disabled={act.busy}
              onClick={() => act.run(() => api(`/v1/inference/reservations/${r.id}${q}`, send("DELETE")))}>Cancel</Button> },
          ]} />}
        </Section>
        <Section title="Use the API">
          <Card><ApiSnippets model={chosen || "llama-3.1-8b-instruct"} /></Card>
        </Section>
      </div>
    </>
  );
}
