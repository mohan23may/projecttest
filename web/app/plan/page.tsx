"use client";
// Plan your organisation: a public page reached from sign-in, before anyone has an account. It reads nothing from the
// API and holds no tenant data: eight numbered steps (what to decide, who owns it, what to have ready, and the console
// screen where it is done), a ready-to-start checklist kept in the page only, and the way back to sign-in.
import { useState } from "react";
import { LinkButton } from "@/components/ui";
import { Logo } from "@/components/icons";

type Step = { title: string; line: string; decide: string[]; owner: string; ready: string; where: string };

const PLAN_STEPS: Step[] = [
  { title: "Objective and pipeline", line: "Name the first use cases and when each needs GPUs.",
    decide: ["First use cases", "Training or inference", "GPU type and count", "Start month"],
    owner: "Head of AI", ready: "A list of planned projects with a rough size", where: "Capacity → Pipeline" },
  { title: "Data and residency", line: "Decide where data lives and how it is classified.",
    decide: ["Region", "Sovereign or standard", "Data classes", "What may leave the region"],
    owner: "Data protection officer", ready: "Data classification policy", where: "Capacity → Regions and sovereignty; Data → Datasets" },
  { title: "Identity and access", line: "Connect your identity provider and map groups to roles.",
    decide: ["Entra ID or Okta, over SAML or OIDC", "MFA policy", "SCIM provisioning",
      "Groups for org admin, developer and inference user"],
    owner: "Identity team", ready: "IdP metadata, SCIM token owner, group names", where: "Set up with your AI Cloud contact; roles in Settings → Project and members" },
  { title: "Projects, quotas and billing", line: "Split work into projects with a GPU quota and a budget each.",
    decide: ["Project list", "GPU quota per project", "Budgets", "Usage or committed billing"],
    owner: "Finance and platform lead", ready: "Cost centres and a monthly budget", where: "Projects; Usage and billing" },
  { title: "Capacity", line: "Check the forecast, then reserve or stay on demand.",
    decide: ["Reserved or on demand", "Reservation term", "When to raise quotas"],
    owner: "Platform lead", ready: "The pipeline from step 1", where: "Capacity → Forecast; Quotas and reservations" },
  { title: "Security and guardrails", line: "Set key policies, approved models and guardrails before go-live.",
    decide: ["API key policies and rate limits", "Approved model list", "Input and output guardrails", "Audit review owner"],
    owner: "Security officer", ready: "Model approval policy", where: "AI gateway → Keys and policies; Guardrails" },
  { title: "Measures of success", line: "Agree the numbers each project is judged on.",
    decide: ["Latency SLOs: TTFT and ITL", "Goodput", "MFU for training", "GPU utilisation and idle cost"],
    owner: "Head of AI and platform lead", ready: "Target values per use case", where: "Deployments; Fine-tune → Compare runs; GPU utilisation" },
  { title: "Sign in and start", line: "The first organisation admin sets up the projects.",
    decide: ["Create the projects", "Enter the pipeline", "Check the forecast"],
    owner: "First organisation admin", ready: "Steps 1 to 7 decided", where: "Projects; Capacity → Pipeline and Forecast" },
];

const PLAN_CHECKLIST = [
  "Use cases and pipeline listed",
  "Region and data classes agreed",
  "Identity provider, MFA and groups ready",
  "Projects, quotas and budgets drafted",
  "Billing model chosen",
  "Key policy and approved models agreed",
  "Success measures and targets set",
  "First organisation admin named",
];

export default function PlanOrganisation() {
  const [done, setDone] = useState<boolean[]>(() => PLAN_CHECKLIST.map(() => false));
  const count = done.filter(Boolean).length;
  return (
    <main className="mx-auto max-w-4xl px-8 py-10">
      <div className="flex items-center justify-between gap-4 border-b border-line pb-4">
        <p className="flex items-center gap-2 text-sm font-semibold text-ink"><Logo size={24} />AI Cloud</p>
        <LinkButton href="/" variant="secondary">Sign in</LinkButton>
      </div>
      <h1 className="mt-8 text-xl font-semibold" data-testid="plan-title">Plan your organisation</h1>
      <p className="mt-1 text-sm text-muted">Eight decisions to make before the first sign-in.</p>

      <ol className="mt-6 overflow-hidden rounded-lg border border-line bg-white" data-testid="plan-steps">
        {PLAN_STEPS.map((s, i) => (
          <li key={s.title} data-testid={`plan-step-${i + 1}`} className="border-b border-line px-4 py-4 last:border-0">
            <div className="flex items-start gap-4">
              <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-line text-xs font-semibold text-muted tabular">{i + 1}</span>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                  <h2 className="text-base font-semibold text-ink">{s.title}</h2>
                  <p className="text-sm text-muted">{s.line}</p>
                </div>
                <ul className="mt-2 flex flex-wrap gap-1" aria-label="What to decide">
                  {s.decide.map((d) => <li key={d} className="rounded bg-slate-100 px-1.5 py-0.5 text-2xs font-medium text-slate-700">{d}</li>)}
                </ul>
                <dl className="mt-3 grid gap-x-6 gap-y-2 text-xs sm:grid-cols-[1fr_1.2fr_1.4fr]">
                  <div><dt className="text-2xs text-muted">Owner</dt><dd className="text-ink">{s.owner}</dd></div>
                  <div><dt className="text-2xs text-muted">Have ready</dt><dd className="text-ink">{s.ready}</dd></div>
                  <div><dt className="text-2xs text-muted">Where</dt><dd className="text-ink">{s.where}</dd></div>
                </dl>
              </div>
            </div>
          </li>
        ))}
      </ol>

      <section className="mt-6 rounded-lg border border-line bg-white p-4" data-testid="plan-checklist">
        <div className="flex items-center justify-between gap-4">
          <h2 className="text-base font-semibold text-ink">Ready to start</h2>
          <span className="text-xs text-muted" data-testid="plan-checklist-count">{count} of {PLAN_CHECKLIST.length}</span>
        </div>
        <ul className="mt-3 grid gap-2 sm:grid-cols-2">
          {PLAN_CHECKLIST.map((c, i) => (
            <li key={c}>
              <label className="flex items-center gap-2 text-sm text-ink">
                <input type="checkbox" className="h-4 w-4 accent-[var(--color-accent)]" checked={done[i]} data-testid={`plan-check-${i + 1}`}
                  onChange={(e) => setDone((d) => d.map((x, j) => (j === i ? e.target.checked : x)))} />
                {c}
              </label>
            </li>
          ))}
        </ul>
        <div className="mt-4 flex items-center justify-between gap-4 border-t border-line pt-4">
          <p className="text-xs text-muted">Nothing on this page is saved.</p>
          <span data-testid="plan-sign-in"><LinkButton href="/" iconRight="arrowRight">Sign in</LinkButton></span>
        </div>
      </section>
    </main>
  );
}
