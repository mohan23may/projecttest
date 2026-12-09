"use client";
// The platform assistant in the console (docs/ASSISTANT.md): types for /v1/assistant, drafts and the commit signal.
//
// A draft travels only in the URL (`?draft=`, URL-safe base64 of the form and its field values) and in page state.
// It never carries the person's intent and is never sent to the API until the person presses the page's own button.
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { MUTATED } from "./events";

export { MUTATED };

export type Cost = { amount: string | null; currency: string | null; unit: string | null; basis: string; sku: string | null; missing: string | null };
export type Option = { id: string; title: string; recommended: boolean; why: string; tradeoffs: string[]; cost: Cost;
  risk: { level: "low" | "medium" | "high"; text: string }; citations: string[]; in_place: string | null; draft: { form: string; fields: Record<string, unknown> } | null };
export type StepStatus = "done" | "next" | "todo" | "blocked";
export type Step = { id: string; n: number; title: string; page: string; page_label: string; section: string | null; action: string;
  prerequisites: string[]; status: StepStatus; reason: string; citations: string[]; decision: string | null; options: Option[];
  draft: { form: string; fields: Record<string, unknown> } | null; href: string };
export type Citation = { id: string; label: string; resource: string; page: string };
export type Insight = { id: string; severity: string; text: string; citations: string[] };
export type Params = { months: number | null; gpus: number | null; gpu_type: string | null; prefer_cost: boolean; sovereign: boolean; scheduler: string | null };
export type Plan = { workflow_id: string; title: string; description: string; project: { id: string; name: string }; parameters: Params;
  steps: Step[]; current_step: string | null; position: { n: number | null; of: number; done: number; text: string };
  on_page_step: string | null; decision: { step_id: string; question: string } | null; options: Option[]; insights: Insight[];
  citations: Citation[]; data_gaps: { source: string; reason: string }[]; summary: string; planner: string; matched_by: string;
  fallback: string | null };
export type Answer = { kind: "page" | "choose" | "cost" | "progress"; answer: string; step_id: string | null; options: Option[];
  workflow_id: string; current_step: string | null; position: Plan["position"]; planner: string; fallback: string | null; citations: Citation[] };
export type Workflows = { version: number; workflows: { id: string; title: string; description: string; examples: string[];
  steps: { id: string; title: string; page: string }[] }[]; suggested_prompts: string[] };

// ---- drafts

export type Draft = { v: number; w: string; s: string; f: string; d: Record<string, unknown> };

function sorted(v: unknown): unknown {
  if (Array.isArray(v)) return v.map(sorted);
  if (v && typeof v === "object") return Object.fromEntries(Object.keys(v).sort().map((k) => [k, sorted((v as Record<string, unknown>)[k])]));
  return v;
}

export function encodeDraft(workflow: string, step: string, form: string, fields: Record<string, unknown>): string {
  const raw = JSON.stringify(sorted({ v: 1, w: workflow, s: step, f: form, d: fields }));
  const bytes = new TextEncoder().encode(raw);
  let bin = "";
  bytes.forEach((b) => { bin += String.fromCharCode(b); });
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function decodeDraft(token: string | null): Draft | null {
  if (!token) return null;
  try {
    const b64 = token.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (token.length % 4)) % 4);
    const bin = atob(b64);
    const d = JSON.parse(new TextDecoder().decode(Uint8Array.from(bin, (c) => c.charCodeAt(0))));
    return d && typeof d === "object" && typeof d.f === "string" && d.d && typeof d.d === "object" ? d : null;
  } catch {
    return null;
  }
}

export function withDraft(page: string, token: string | null): string {
  return token ? `${page}${page.includes("?") ? "&" : "?"}draft=${token}` : page;
}

// The draft for one form, from `?draft=`. `apply` runs once per draft with its fields; the page decides what to set.
// `has(field)` marks a field as suggested until the person commits (any change through the API) or dismisses it.
export function useDraft(form: string, apply?: (fields: Record<string, unknown>) => void) {
  const params = useSearchParams();
  const token = params.get("draft");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [committed, setCommitted] = useState(false);
  const seen = useRef<string | null>(null);
  const applyRef = useRef(apply);
  applyRef.current = apply;
  useEffect(() => {
    if (!token || seen.current === token) return;
    const d = decodeDraft(token);
    if (!d || d.f !== form) return;
    seen.current = token;
    setDraft(d);
    setCommitted(false);
    applyRef.current?.(d.d);
  }, [token, form]);
  useEffect(() => {
    if (!draft) return;
    const done = () => setCommitted(true);
    window.addEventListener(MUTATED, done);
    return () => window.removeEventListener(MUTATED, done);
  }, [draft]);
  const live = draft && !committed ? draft : null;
  return { draft: live, committed: !!draft && committed, has: (field: string) => !!live && field in live.d, dismiss: () => setDraft(null) };
}

// ---- words

// A step title inside a sentence: the first letter lowercased, unless the first word is an acronym (GPU, VAST).
export const lc = (text: string) => {
  const first = text.split(" ")[0];
  return first.length > 1 && first === first.toUpperCase() && /[A-Z]/.test(first) ? text : text.slice(0, 1).toLowerCase() + text.slice(1);
};
export const STATUS_LABEL: Record<StepStatus, string> = { done: "Done", next: "Next", todo: "To do", blocked: "Blocked" };
export const costText = (c: Cost) => (c.amount !== null ? `${Number(c.amount).toLocaleString("en-AU", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${c.currency} ${c.unit}` : null);
