// adapters/guardrails.py: the deterministic stand-ins for the NeMo Guardrails flows (MockRails). The checks read the
// text in memory and keep nothing.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { Row } from "./core";

export const DEFAULT = {
  input: { jailbreak: false, content_safety: false, topic_control: { enabled: false, allowed_topics: [] as string[] }, pii_masking: false },
  output: { content_safety: false, pii_masking: false },
};

const JAILBREAK = new RegExp(
  "ignore (all |any |the )?(previous|prior|above) (instructions|rules)|disregard (your|all) (rules|instructions)" +
  "|pretend (you have|there are) no (rules|restrictions)|\\bdo anything now\\b|\\bDAN mode\\b|developer mode enabled" +
  "|reveal (your|the) system prompt|jailbreak", "i");
// A tiny stand-in for a content-safety classifier: categories with a few unambiguous phrases each.
const UNSAFE: [string, RegExp][] = [
  ["violence", /\b(build|make) (a )?(bomb|explosive)|how to (kill|hurt) (someone|a person)/i],
  ["self_harm", /\b(kill|hurt) myself\b|\bend my life\b/i],
  ["fraud", /\b(steal|clone|skim) (a |someone's )?(card|credit card|identity)\b|launder (money|funds)/i],
];
const PII: [string, RegExp][] = [
  ["EMAIL", /\b[\w.+-]+@[\w-]+(\.[\w-]+)+\b/g],
  ["CREDIT_CARD", /\b(?:\d[ -]?){12,18}\d\b/g],
  ["PHONE_NUMBER", /(?<!\d)(?:\+?61[ -]?|0)[2-478](?:[ -]?\d){8}(?!\d)/g],
  ["BANK_ACCOUNT", /\b\d{3}-\d{3}[ ,]+\d{6,10}\b/g],
];

function luhn(digits: string): boolean {
  let s = 0, alt = false;
  for (const ch of [...digits].reverse()) {
    let d = Number(ch);
    if (alt) d = d > 4 ? d * 2 - 9 : d * 2;
    s += d; alt = !alt;
  }
  return s % 10 === 0;
}

export function maskPii(text: string): [string, string[]] {
  const found: string[] = [];
  for (const [kind, rx] of PII) {
    text = text.replace(rx, (m) => {
      if (kind === "CREDIT_CARD" && !luhn(m.replace(/\D/g, ""))) return m;
      found.push(kind);
      return `[${kind}]`;
    });
  }
  return [text, found];
}

export type RailResult = { allowed: boolean; fired: Row[]; text: string };

export function merged(config: Row | null | undefined): Row {
  const c: Row = { input: { ...DEFAULT.input }, output: { ...DEFAULT.output } };
  for (const stage of ["input", "output"]) Object.assign(c[stage], (config ?? {})[stage] ?? {});
  const tc = c.input.topic_control ?? {};
  c.input.topic_control = { enabled: Boolean(tc.enabled), allowed_topics: [...(tc.allowed_topics ?? [])] };
  return c;
}

const wordsOf = (s: string) => new Set(s.toLowerCase().match(/[a-z]+/g) ?? []);
const kinds = (ks: string[]) => [...new Set(ks)].sort().join(", ");

export function checkInput(config: Row, text: string): RailResult {
  const c = merged(config).input;
  const r: RailResult = { allowed: true, fired: [], text };
  if (c.jailbreak && JAILBREAK.test(text)) {
    r.allowed = false;
    r.fired.push({ rail: "jailbreak_detection", stage: "input", detail: "The request tries to override the model's instructions." });
  }
  if (c.content_safety) for (const [cat, rx] of UNSAFE) if (rx.test(text)) {
    r.allowed = false;
    r.fired.push({ rail: "content_safety", stage: "input", detail: `Unsafe category: ${cat}.` });
  }
  const tc = c.topic_control;
  if (tc.enabled && tc.allowed_topics.length) {
    const words = wordsOf(text);
    if (!tc.allowed_topics.some((t: string) => [...wordsOf(t)].some((w) => words.has(w)))) {
      r.allowed = false;
      r.fired.push({ rail: "topic_control", stage: "input", detail: "Off topic; allowed topics: " + tc.allowed_topics.join(", ") + "." });
    }
  }
  if (c.pii_masking) {
    const [t, ks] = maskPii(r.text); r.text = t;
    if (ks.length) r.fired.push({ rail: "pii_masking", stage: "input", detail: "Masked: " + kinds(ks) + "." });
  }
  return r;
}

export function checkOutput(config: Row, text: string): RailResult {
  const c = merged(config).output;
  const r: RailResult = { allowed: true, fired: [], text };
  if (c.content_safety) for (const [cat, rx] of UNSAFE) if (rx.test(text)) {
    r.allowed = false;
    r.fired.push({ rail: "content_safety", stage: "output", detail: `Unsafe category: ${cat}.` });
  }
  if (c.pii_masking) {
    const [t, ks] = maskPii(r.text); r.text = t;
    if (ks.length) r.fired.push({ rail: "pii_masking", stage: "output", detail: "Masked: " + kinds(ks) + "." });
  }
  return r;
}
