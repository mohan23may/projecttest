"use client";
// The rendered objects of a deployment plan or deployment (docs/SERVING.md). For vLLM dedicated and shared deployments
// they come from the one serving definition, the vllm-endpoint chart: production applies the Argo CD Application that
// installs the pinned chart with the values shown; the chart's objects are a preview rendered from the same values.
import { useState } from "react";
import { Manifest, Serving } from "@/lib/deploy";
import { Badge, CodeBlock, Tabs } from "@/components/ui";

const ROLE: Record<string, { label: string; tone: "accent" | "info" | "ok" | "neutral"; text: string }> = {
  gitops: { label: "Applied by Argo CD", tone: "accent", text: "What production applies." },
  chart: { label: "Preview", tone: "info", text: "Rendered from the chart with these values; Argo CD applies the same objects." },
  pool: { label: "llm-d pool", tone: "ok", text: "The project's llm-d pool, shared by its shared deployments." },
  apply: { label: "Manifest", tone: "neutral", text: "" },
};

export function ServingManifests({ manifests, serving }: { manifests: Manifest[]; serving?: Serving | null }) {
  const [tab, setTab] = useState("0");
  if (!manifests.length) return null;
  const m = manifests[Number(tab)] ?? manifests[0];
  const role = ROLE[m.role ?? "apply"] ?? ROLE.apply;
  return (
    <div className="min-w-0">
      {serving && <p className="mb-3 text-[13px] text-muted">
        <code>{serving.chart}</code> chart {serving.chart_version} · vLLM {serving.vllm_version} · release <code>{serving.release}</code> in <code>{serving.namespace}</code>
        {serving.pool ? <> · pool <code>{serving.pool}</code></> : null}</p>}
      <Tabs label="Manifests" value={tab} onChange={setTab} tabs={manifests.map((x, i) => ({ key: String(i), label: x.kind }))} />
      <div className="-mt-3 mb-2 flex flex-wrap items-center gap-2 text-xs text-muted">
        {m.role && m.role !== "apply" && <Badge value={m.role} label={role.label} tone={role.tone} />}
        <span>{m.kind} <code>{m.name}</code>{role.text ? ` · ${role.text}` : ""}</span>
      </div>
      <CodeBlock code={m.yaml} />
    </div>
  );
}
