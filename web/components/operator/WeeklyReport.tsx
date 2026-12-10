"use client";
// Operator: the weekly fleet report (docs/FLEET.md, F.7). One printable page for the last 7 days, read from the fleet and
// DCIM routes: headline numbers against targets, where idle GPU time sits, the token economics decision and open alerts.
import { compact, num, when } from "@/lib/format";
import { Alerts, FleetUtilisation, KIND_LABEL, pct, PRODUCT_LABEL, REC_LABEL, TokenEconomics, usd, UtilResource, Utilisation } from "@/lib/fleet";
import { useLoad } from "@/lib/useLoad";
import { Button, ErrorBox, Loading } from "@/components/ui";
import { AlertBadge } from "./Dcim";
import { Decision } from "./FleetOps";
import { OpApi } from "./opApi";

type Idle = UtilResource & { tenant: string };

function Head({ children }: { children: React.ReactNode }) {
  return <h2 className="mb-2 mt-6 border-b border-line pb-1 text-sm font-semibold text-muted print:mt-4">{children}</h2>;
}

function Num({ label, value, note, off }: { label: string; value: string; note: string; off?: boolean }) {
  return (
    <div className="rounded-lg border border-line px-3 py-2.5">
      <p className="text-xs text-muted">{label}</p>
      <p className={`text-xl font-semibold tabular ${off ? "text-[var(--color-warn)]" : "text-ink"}`}>{value}</p>
      <p className="text-2xs text-muted">{note}</p>
    </div>
  );
}

const cell = "px-2 py-1.5";

export function WeeklyReport({ op }: { op: OpApi }) {
  const fleet = useLoad(() => op<FleetUtilisation>("/v1/internal/fleet/utilisation?days=7"), []);
  const eco = useLoad(() => op<TokenEconomics>("/v1/internal/fleet/token-economics?days=7"), []);
  const alerts = useLoad(() => op<Alerts>("/v1/internal/dcim/alerts"), []);
  const tenants = (fleet.data?.by_tenant ?? []).filter((t) => t.organisation_id)
    .map((t) => ({ ...t, idle: t.gpu_hours_allocated - t.gpu_hours_busy })).sort((a, b) => b.idle - a.idle);
  const top = tenants.slice(0, 5);
  const idle = useLoad(async () => {
    const per = await Promise.all(top.map(async (t) => {
      const u = await op<Utilisation>(`/v1/internal/fleet/tenants/${t.organisation_id}/utilisation?days=7`);
      return u.resources.filter((r) => r.in_totals).map((r): Idle => ({ ...r, tenant: t.organisation }));
    }));
    return per.flat().sort((a, b) => Number(b.idle_cost) - Number(a.idle_cost)).slice(0, 8);
  }, [top.map((t) => t.organisation_id).join(",")]);
  const f = fleet.data;
  const e = eco.data;
  const decisions = e ? e.pools.reduce<Record<string, number>>((m, p) => (p.decision ? { ...m, [p.decision]: (m[p.decision] ?? 0) + 1 } : m), {}) : {};
  const totalIdle = tenants.reduce((s, t) => s + t.idle, 0);
  return (
    <>
      <div className="mb-4 flex items-center gap-3 print:hidden">
        <Button variant="secondary" onClick={() => window.print()}>Print</Button>
        <span className="text-xs text-muted">Prints on one A4 page; the navigation is left out.</span>
      </div>
      <ErrorBox error={fleet.error || eco.error || alerts.error || idle.error} />
      {!f ? <Loading rows={5} /> : (
        <article className="weekly-report mx-auto max-w-[60rem] rounded-lg border border-line bg-white p-8 text-sm print:max-w-none print:rounded-none print:border-0 print:p-0 print:shadow-none">
          <header className="flex flex-wrap items-baseline justify-between gap-2">
            <div>
              <p className="text-xs font-medium text-accent">AI Cloud · Operations</p>
              <h1 className="text-xl font-semibold">Weekly fleet report</h1>
            </div>
            <p className="text-xs text-muted">{when(f.window.start)} to {when(f.window.end)}</p>
          </header>

          <Head>Headline</Head>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Num label="Allocation" value={pct(f.allocation_pct)} note={`Target ${num(f.targets.allocation_pct, 0)}%`} off={f.allocation_pct < f.targets.allocation_pct} />
            <Num label="Utilisation" value={pct(f.utilisation_pct)} note={`Target ${num(f.targets.utilisation_pct, 0)}%`} off={f.utilisation_pct < f.targets.utilisation_pct} />
            <Num label="Effective" value={pct(f.effective_pct)} note={`${num(f.gpus_busy_equiv, 1)} of ${num(f.gpus_total)} GPUs busy`} />
            <Num label="Idle GPU-hours" value={num(f.gpu_hours_allocated - f.gpu_hours_busy, 0)} note={`of ${num(f.gpu_hours_allocated, 0)} held`} />
          </div>
          <table className="mt-3 w-full max-w-md text-left" aria-label="By product">
            <thead className="text-xs text-muted"><tr><th className={cell}>Product</th><th className={`${cell} text-right`}>GPUs</th><th className={`${cell} text-right`}>Utilisation</th></tr></thead>
            <tbody>{f.by_product.filter((p) => p.product !== "unallocated").map((p) => (
              <tr key={p.product} className="border-t border-line"><td className={cell}>{PRODUCT_LABEL[p.product] ?? p.product}</td>
                <td className={`${cell} text-right tabular`}>{num(p.gpus, 1)}</td><td className={`${cell} text-right tabular`}>{pct(p.utilisation_pct, 0)}</td></tr>))}</tbody>
          </table>

          <div className="grid gap-x-8 md:grid-cols-2 print:grid-cols-2">
            <section>
              <Head>Most idle tenants</Head>
              <table className="w-full text-left">
                <thead className="text-xs text-muted"><tr><th className={cell}>Tenant</th><th className={`${cell} text-right`}>GPUs</th><th className={`${cell} text-right`}>Utilisation</th><th className={`${cell} text-right`}>Idle GPU-h</th></tr></thead>
                <tbody>{top.map((t) => <tr key={t.organisation_id} className="border-t border-line">
                  <td className={cell}>{t.organisation}</td><td className={`${cell} text-right tabular`}>{num(t.gpus, 1)}</td>
                  <td className={`${cell} text-right tabular`}>{pct(t.utilisation_pct, 0)}</td>
                  <td className={`${cell} text-right tabular`}>{num(t.idle, 0)}<span className="text-muted"> ({pct(totalIdle ? (100 * t.idle) / totalIdle : 0, 0)})</span></td></tr>)}</tbody>
              </table>
            </section>
            <section>
              <Head>Token economics</Head>
              {!e ? <Loading rows={2} /> : <>
                <p className="mb-2">{e.pools.length} inference pools in week {e.week}: <b>{decisions.serve_tokens ?? 0}</b> earn more serving tokens, <b>{decisions.rent_gpus ?? 0}</b> would earn more rented out as GPUs.</p>
                <table className="w-full text-left">
                  <thead className="text-xs text-muted"><tr><th className={cell}>Pool</th><th className={`${cell} text-right`}>Tokens / GPU-h</th><th className={`${cell} text-right`}>Rev. / GPU-h</th><th className={cell}>Decision</th></tr></thead>
                  <tbody>{e.pools.map((p, i) => <tr key={i} className="border-t border-line">
                    <td className={cell}><span className="whitespace-nowrap">{p.gpu_type} {PRODUCT_LABEL[p.product] ?? p.product}</span><p className="text-2xs text-muted">{p.region}</p></td>
                    <td className={`${cell} text-right tabular`}>{p.tokens_per_gpu_hour === null ? "–" : compact(p.tokens_per_gpu_hour)}</td>
                    <td className={`${cell} text-right tabular`}>{usd(p.revenue_per_gpu_hour)}</td>
                    <td className={cell}><Decision value={p.decision} /></td></tr>)}</tbody>
                </table>
              </>}
            </section>
          </div>

          <Head>Most idle resources</Head>
          {!idle.data ? <Loading rows={2} /> : !idle.data.length ? <p className="text-muted">No tenant resources held GPUs this week.</p> : (
            <table className="w-full text-left">
              <thead className="text-xs text-muted"><tr><th className={cell}>Resource</th><th className={cell}>Tenant</th><th className={`${cell} text-right`}>GPUs</th><th className={`${cell} text-right`}>Utilisation</th><th className={`${cell} text-right`}>Idle cost</th><th className={cell}>Recommendation</th></tr></thead>
              <tbody>{idle.data.map((r) => <tr key={`${r.kind}/${r.id}`} className="border-t border-line align-top">
                <td className={cell}>{r.name}<span className="text-muted"> · {KIND_LABEL[r.kind] ?? r.kind}, {r.gpu_type}</span></td>
                <td className={cell}>{r.tenant}</td>
                <td className={`${cell} text-right tabular`}>{num(r.gpus, 1)}</td>
                <td className={`${cell} text-right tabular`}>{pct(r.utilisation_pct, 0)}</td>
                <td className={`${cell} text-right tabular`}>{usd(r.idle_cost)}</td>
                <td className={cell}>{r.recommendation ? REC_LABEL[r.recommendation.code] ?? r.recommendation.code : <span className="text-muted">–</span>}</td></tr>)}</tbody>
            </table>
          )}

          <Head>Open data centre alerts</Head>
          {!alerts.data ? <Loading rows={1} /> : !alerts.data.items.length ? <p className="text-muted">None.</p> : (
            <ul className="space-y-2">{alerts.data.items.map((a) => <li key={a.id} className="flex items-start gap-2"><AlertBadge a={a} /><span>{a.message} <span className="text-muted">({a.site}, {a.rack})</span></span></li>)}</ul>
          )}
          <p className="mt-6 text-2xs text-muted">Utilisation is DCGM SM active over GPU-hours held, from metering. Idle cost is cost × (1 − utilisation).</p>
          <p className="text-2xs text-muted">Generated {when(new Date().toISOString())}.</p>
        </article>
      )}
    </>
  );
}
