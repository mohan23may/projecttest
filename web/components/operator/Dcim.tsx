"use client";
// Operator: the data centres from the DCIM (docs/FLEET.md, F.5). Sites, racks and their elevation, power feeds, the
// capacity a GPU server type still fits, and the alerts. The DCIM is the source of truth for placement; "Sync from DCIM"
// pulls it again and records a sync run.
import { useState } from "react";
import { qs } from "@/lib/api";
import { num, when } from "@/lib/format";
import { Alerts, Capacity, DcimAlert, Device, pct, RackDetail, Rack, Sites, SyncRun } from "@/lib/fleet";
import { useAction } from "@/lib/useAction";
import { useLoad } from "@/lib/useLoad";
import { PctBar } from "@/components/screens/Utilisation";
import { Badge, Button, EmptyState, ErrorBox, KeyValue, Kpi, Loading, Panel, Segmented, Table, Tag } from "@/components/ui";
import { selectCls } from "./FleetOps";
import { OpApi } from "./opApi";

const VIEWS = [{ key: "racks", label: "Racks" }, { key: "capacity", label: "Capacity" }, { key: "alerts", label: "Alerts" }, { key: "sync", label: "Sync runs" }] as const;
type View = (typeof VIEWS)[number]["key"];
const HEALTH_TONE = { ok: "ok", warning: "warn", critical: "bad" } as const;
const HEALTH_FILL = {
  ok: "border-emerald-300 bg-emerald-50 text-emerald-900",
  warning: "border-amber-300 bg-amber-50 text-amber-900",
  critical: "border-red-300 bg-red-50 text-red-900",
} as const;
const GPU_TYPES = ["H200", "H100", "B200", "L40S"];

function syncSummary(s: SyncRun) {
  return Object.entries(s.summary).map(([k, v]) => `${v.total} ${k.replaceAll("_", " ")}s (+${v.added} −${v.removed} ~${v.changed})`).join(", ");
}

export function AlertBadge({ a }: { a: DcimAlert }) {
  return <Badge value={a.severity} tone={a.severity === "critical" ? "bad" : "warn"} />;
}

export function Dcim({ op }: { op: OpApi }) {
  const [view, setView] = useState<View>("racks");
  const sites = useLoad(() => op<Sites>("/v1/internal/dcim/sites"), []);
  const runs = useLoad(() => op<{ items: SyncRun[] }>("/v1/internal/dcim/sync-runs"), []);
  const [synced, setSynced] = useState<SyncRun | null>(null);
  const act = useAction(() => { sites.reload(); runs.reload(); });
  const sync = () => act.run(async () => setSynced(await op<SyncRun>("/v1/internal/dcim/sync", { method: "POST" })));
  const s = sites.data;
  const totals = (s?.items ?? []).reduce((m, x) => ({ racks: m.racks + x.racks, gpus: m.gpus + x.gpus, kw: m.kw + x.it_power_kw, cap: m.cap + x.power_capacity_kw,
    crit: m.crit + x.alerts.critical, warn: m.warn + x.alerts.warning }), { racks: 0, gpus: 0, kw: 0, cap: 0, crit: 0, warn: 0 });
  return (
    <>
      <ErrorBox error={sites.error || act.error} />
      <div className="mb-5 flex flex-wrap items-center gap-3">
        <Button disabled={act.busy} onClick={sync}>{act.busy ? "Syncing…" : "Sync from DCIM"}</Button>
        <span className="text-xs text-muted">
          {s ? <>Adapter <Tag>{s.adapter}</Tag> · {s.last_sync ? `last sync ${when(s.last_sync.at)}` : "never synced"}</> : "…"}
        </span>
        {synced && <span className="text-xs text-[var(--color-ok)]" role="status">Synced: {syncSummary(synced)}{synced.unplaced_hosts.length ? `; ${synced.unplaced_hosts.length} hosts not placed` : ""}.</span>}
      </div>
      {!s ? <Loading rows={3} /> : <>
        <div className="mb-5 grid grid-cols-2 gap-4 lg:grid-cols-4">
          <Kpi label="Sites / racks" value={`${s.items.length} / ${totals.racks}`} note={`${num(totals.gpus)} GPUs placed`} />
          <Kpi label="IT power" value={`${num(totals.kw, 1)} kW`} note={`of ${num(totals.cap, 0)} kW rack capacity (${pct(totals.cap ? (100 * totals.kw) / totals.cap : 0)})`} />
          <Kpi label="Critical alerts" value={num(totals.crit)} note="Xid, rack power, failed hosts" />
          <Kpi label="Warnings" value={num(totals.warn)} note="Inlet, rack power, phase imbalance" />
        </div>
        <Panel title="Sites" padded={false} className="mb-5">
          <Table caption="Data centre sites" rows={s.items} maxColumns={8} columns={[
            { label: "Site", render: (x) => <><span className="font-medium text-ink">{x.name}</span><p className="text-xs text-muted">{x.region}{x.region_name ? ` · ${x.region_name}` : ""}{x.sovereign ? " · sovereign" : ""}</p></> },
            { label: "Rooms", render: (x) => <span className="text-xs">{x.rooms.map((r) => `${r.name} (${r.racks})`).join(", ")}</span> },
            { label: "Racks", align: "right", render: (x) => num(x.racks) },
            { label: "Servers / GPUs", align: "right", render: (x) => `${num(x.servers)} / ${num(x.gpus)}` },
            { label: "IT power", align: "right", render: (x) => <>{num(x.it_power_kw, 1)} kW<p className="text-xs text-muted">of {num(x.power_capacity_kw, 0)} kW</p></> },
            { label: "PUE", align: "right", render: (x) => x.pue === null ? "–" : num(x.pue, 2) },
            { label: "Alerts", render: (x) => x.alerts.critical || x.alerts.warning ? <div className="flex gap-1">
              {x.alerts.critical > 0 && <Badge value="critical" tone="bad" label={`${x.alerts.critical} critical`} />}
              {x.alerts.warning > 0 && <Badge value="warning" tone="warn" label={`${x.alerts.warning} warning`} />}</div> : <span className="text-xs text-muted">None</span> },
          ]} />
        </Panel>
        <div className="mb-5"><Segmented label="Data centre view" value={view} onChange={setView} options={[...VIEWS]} /></div>
        {view === "racks" && <RacksView op={op} sites={s} />}
        {view === "capacity" && <CapacityView op={op} />}
        {view === "alerts" && <AlertsView op={op} />}
        {view === "sync" && (
          <Panel title="Sync runs" description="Each pull from the DCIM, newest first." padded={false}>
            <ErrorBox error={runs.error} />
            <Table caption="DCIM sync runs" rows={runs.data?.items ?? []} maxColumns={4} empty="No sync runs yet." columns={[
              { label: "When", render: (r) => <span className="whitespace-nowrap">{when(r.at)}</span> },
              { label: "Adapter", render: (r) => <Tag>{r.adapter}</Tag> },
              { label: "Summary", render: (r) => <span className="text-xs">{syncSummary(r)}</span> },
              { label: "Unplaced hosts", align: "right", render: (r) => num(r.unplaced_hosts.length) },
            ]} />
          </Panel>
        )}
      </>}
    </>
  );
}

function RacksView({ op, sites }: { op: OpApi; sites: Sites }) {
  const [site, setSite] = useState(sites.items.find((x) => x.alerts.critical || x.alerts.warning)?.id ?? sites.items[0]?.id ?? "");
  const racks = useLoad(() => op<{ items: Rack[] }>(`/v1/internal/dcim/racks${qs({ site_id: site })}`), [site]);
  const [rackId, setRackId] = useState<string | null>(null);
  const items = racks.data?.items ?? [];
  const current = rackId && items.some((r) => r.id === rackId) ? rackId : (items.find((r) => r.gpus > 0)?.id ?? items[0]?.id ?? null);
  return (
    <>
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <label className="text-[13px] font-medium text-ink" htmlFor="dcim-site">Site</label>
        <select id="dcim-site" className={`${selectCls} w-56`} value={site} onChange={(e) => { setSite(e.target.value); setRackId(null); }}>
          {sites.items.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select>
      </div>
      <ErrorBox error={racks.error} />
      <Panel title="Racks" description="Select a rack for its elevation, power feeds and alerts." padded={false} className="mb-5">
        {racks.loading && !racks.data ? <div className="p-5"><Loading rows={3} /></div> :
          <div className="[&_td]:whitespace-nowrap"><Table caption="Racks" rows={items} maxColumns={9} onRowClick={(r) => setRackId(r.id)} empty="No racks at this site." columns={[
            { label: "Rack", render: (r) => <><button type="button" onClick={() => setRackId(r.id)}
              className={`font-medium hover:underline ${r.id === current ? "text-accent" : "text-ink"}`} aria-pressed={r.id === current}>{r.name}</button>
              <p className="text-xs text-muted">{r.room} · row {r.row} · {r.cooling}{r.status !== "active" ? ` · ${r.status}` : ""}</p></> },
            { label: "Servers / GPUs", align: "right", render: (r) => `${num(r.servers)} / ${num(r.gpus)}` },
            { label: "Space", align: "right", render: (r) => `${r.u_used} of ${r.u_height} U` },
            { label: "Power draw", align: "right", render: (r) => <>{num(r.power_draw_kw, 1)} kW<p className="text-xs text-muted">of {num(r.power_capacity_kw, 1)} kW</p></> },
            { label: "Committed", align: "right", render: (r) => r.power_utilisation_pct === null ? "–" : <PctBar value={(100 * r.committed_kw) / r.power_capacity_kw} warnAbove={80} /> },
            { label: "Inlet / outlet", align: "right", render: (r) => <><span className={r.inlet_c > 27 || r.inlet_c < 18 ? "font-medium text-[var(--color-warn)]" : ""}>{num(r.inlet_c, 1)} / {num(r.outlet_c, 1)} °C</span>
              {r.gpu_temp_max_c !== null && <p className="text-xs text-muted">hottest GPU {num(r.gpu_temp_max_c, 1)} °C</p>}</> },
          ]} /></div>}
      </Panel>
      {current && <RackView op={op} rackId={current} />}
    </>
  );
}

const ROW = 15; // px a rack unit

function Elevation({ d, selected, onSelect }: { d: RackDetail; selected: string | null; onSelect: (id: string) => void }) {
  const byId = new Map(d.devices.map((x) => [x.id, x]));
  const cells: React.ReactNode[] = [];
  for (const unit of d.units) {
    const dev = unit.device_id ? byId.get(unit.device_id) : undefined;
    if (dev && dev.top_u !== unit.u) continue;   // a lower unit of a device drawn from its top unit
    const height = (dev ? dev.u_height : 1) * ROW;
    cells.push(
      <div key={unit.u} className="flex" style={{ height }}>
        <span className="w-7 shrink-0 pr-1.5 text-right font-mono text-[10px] leading-[15px] text-slate-400">{unit.u}</span>
        {dev ? (
          <button type="button" onClick={() => onSelect(dev.id)} aria-pressed={selected === dev.id}
            title={`${dev.name} · U${dev.position}${dev.u_height > 1 ? `-${dev.top_u}` : ""} · ${dev.health}${dev.health_reasons.length ? `: ${dev.health_reasons.join("; ")}` : ""}`}
            className={`flex min-w-0 flex-1 items-center justify-between gap-2 overflow-hidden rounded-sm border px-2 text-left text-[11px] leading-none ${HEALTH_FILL[dev.health]} ${selected === dev.id ? "ring-2 ring-accent" : ""}`}>
            <span className="truncate font-medium">{dev.name}</span>
            {dev.u_height > 1 && <span className="shrink-0 tabular opacity-80">{dev.gpu_count ? `${dev.gpu_count} × ${dev.gpu_type}` : dev.role}</span>}
          </button>
        ) : <span className="flex-1 border-b border-dashed border-slate-200" aria-hidden />}
      </div>,
    );
  }
  return (
    <div className="rounded-lg border border-slate-300 bg-slate-50 p-2" role="group" aria-label={`Elevation of ${d.rack.name}, ${d.rack.u_height} U, top unit first`}>
      {cells}
    </div>
  );
}

function RackView({ op, rackId }: { op: OpApi; rackId: string }) {
  const rack = useLoad(() => op<RackDetail>(`/v1/internal/dcim/racks/${rackId}`), [rackId]);
  const [devId, setDevId] = useState<string | null>(null);
  const d = rack.data;
  if (rack.error) return <ErrorBox error={rack.error} />;
  if (!d || d.rack.id !== rackId) return <Loading rows={4} />;
  const dev: Device | undefined = d.devices.find((x) => x.id === devId) ?? d.devices.find((x) => x.health !== "ok") ?? d.devices.find((x) => x.gpu_count > 0);
  return (
    <div className="grid gap-5 lg:grid-cols-[22rem_1fr]">
      <Panel title={`Elevation: ${d.rack.name}`} description={`${d.rack.u_used} of ${d.rack.u_height} U used. Colour is health.`}>
        <div className="mb-3 flex flex-wrap gap-3 text-[11px] text-muted">
          {(["ok", "warning", "critical"] as const).map((h) => <span key={h} className="inline-flex items-center gap-1.5">
            <span className={`h-2.5 w-2.5 rounded-sm border ${HEALTH_FILL[h]}`} aria-hidden />{h === "ok" ? "Healthy" : h === "warning" ? "Warning" : "Critical"}</span>)}
        </div>
        <Elevation d={d} selected={dev?.id ?? null} onSelect={setDevId} />
      </Panel>
      <div className="min-w-0 space-y-5">
        {d.alerts.length > 0 && <Panel title="Rack alerts" padded={false}>
          <ul className="divide-y divide-line">{d.alerts.map((a) => <li key={a.id} className="flex items-start gap-3 px-5 py-3 text-[13px]"><AlertBadge a={a} /><span>{a.message}</span></li>)}</ul>
        </Panel>}
        {dev && <Panel title={dev.name} actions={<Badge value={dev.health} tone={HEALTH_TONE[dev.health]} label={dev.health === "ok" ? "Healthy" : dev.health} />}>
          <KeyValue columns={2} items={[
            ["Role", dev.role.replaceAll("_", " ")],
            ["Position", dev.position === null ? "Not placed" : `U${dev.position}${dev.u_height > 1 ? ` to U${dev.top_u}` : ""} (${dev.u_height} U, ${dev.face})`],
            ["GPUs", dev.gpu_count ? `${dev.gpu_count} × ${dev.gpu_type}${dev.gpus_allocated !== null ? `, ${dev.gpus_allocated} held` : ""}` : "–"],
            ["Tenant", dev.tenants.length ? dev.tenants.map((t) => t.organisation ?? "Shared pool").join(", ") : "–"],
            ["Host state", dev.lifecycle_state ? dev.lifecycle_state.replaceAll("_", " ") : "–"],
            ["Power", `${num(dev.power_w, 0)} W of ${num(dev.max_draw_w, 0)} W`],
            ["Hottest GPU / SM active", `${dev.gpu_temp_max_c === null ? "–" : `${num(dev.gpu_temp_max_c, 1)} °C`} / ${pct(dev.sm_active_pct, 0)}`],
            ["Xid errors", num(dev.xid_errors)],
            ...(dev.health_reasons.length ? [["Why", dev.health_reasons.join("; ")] as [string, string]] : []),
            ...(dev.serial ? [["Serial", <span key="s" className="font-mono text-xs">{dev.serial}</span>] as [string, React.ReactNode]] : []),
          ]} />
        </Panel>}
        <Panel title="Power feeds" description="Load per feed and the current on each phase. Available power is volts × amps × √3 × the feed's maximum utilisation." padded={false}>
          <div className="[&_td]:whitespace-nowrap"><Table caption="Power feeds" rows={d.feeds} maxColumns={6} empty="No power feeds recorded." columns={[
            { label: "Feed", render: (f) => <><span className="font-medium text-ink">{f.name}</span><p className="text-xs text-muted">Leg {f.leg} · {num(f.voltage, 0)} V {num(f.amperage, 0)} A</p></> },
            { label: "Load", align: "right", render: (f) => <>{num(f.load_kw, 2)} kW<p className="text-xs text-muted">of {num(f.available_kw, 1)} kW · {pct(f.utilisation_pct)}</p></> },
            { label: "L1 / L2 / L3", align: "right", render: (f) => <span className="tabular">{f.phase_currents_a.map((a) => num(a, 1)).join(" / ")} A</span> },
            { label: "Imbalance", align: "right", render: (f) => <span className={f.phase_imbalance_pct > 10 ? "font-medium text-[var(--color-warn)]" : ""}>{pct(f.phase_imbalance_pct)}</span> },
          ]} /></div>
        </Panel>
        <Panel title="Rack" padded>
          <KeyValue columns={2} items={[
            ["Cooling", `${d.rack.cooling} · ${num(d.rack.cooling_kw, 0)} kW`],
            ["Committed power", `${num(d.rack.committed_kw, 1)} of ${num(d.rack.power_capacity_kw, 1)} kW`],
            ["Inlet / outlet", `${num(d.rack.inlet_c, 1)} / ${num(d.rack.outlet_c, 1)} °C`],
            ["Free space", `${d.rack.u_free} U`],
          ]} />
        </Panel>
      </div>
    </div>
  );
}

function CapacityView({ op }: { op: OpApi }) {
  const [gpu, setGpu] = useState("H200");
  const cap = useLoad(() => op<Capacity>(`/v1/internal/dcim/capacity${qs({ gpu_type: gpu })}`), [gpu]);
  const c = cap.data;
  return (
    <>
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <Segmented label="GPU server type" value={gpu} onChange={setGpu} options={GPU_TYPES.map((g) => ({ key: g, label: g }))} />
        {c && <span className="text-xs text-muted">{c.server.model}: {num(c.server.max_power_kw, 1)} kW, {c.server.u_height} U, {c.server.gpus} GPUs. {num(c.servers_fit)} more fit across all sites.</span>}
      </div>
      <ErrorBox error={cap.error} />
      {!c ? <Loading rows={3} /> : c.sites.map((s) => (
        <Panel key={s.site_id} padded={false} className="mb-5" title={`${s.site} · ${s.region}`}
          description={`${num(s.servers_fit)} servers (${num(s.gpus_fit)} GPUs) fit. ${Object.entries(s.binding_constraints).map(([k, v]) => `${v} racks limited by ${k}`).join(", ") || "No rack has room."}`}
          actions={<span className="text-xs text-muted">Pool {num(s.committed.pool_gpus)} GPUs · reserved {num(s.committed.reserved_gpus)} · in use {num(s.committed.in_use_gpus)} · headroom {num(s.committed.headroom_gpus)}</span>}>
          <div className="[&_td]:whitespace-nowrap"><Table caption={`Capacity at ${s.site}`} rows={s.racks} maxColumns={8} empty="No racks." columns={[
            { label: "Rack", render: (r) => <><span className="font-medium text-ink">{r.rack}</span><p className="text-xs text-muted">{r.room} · row {r.row} · {r.cooling} · {r.status}</p></> },
            { label: "Free power / cooling", align: "right", render: (r) => `${num(r.power_free_kw, 1)} / ${num(r.cooling_free_kw, 1)} kW` },
            { label: "Free U runs", align: "right", render: (r) => r.u_free_runs.length ? r.u_free_runs.join(", ") : "–" },
            { label: "Fit by power / cooling / space", align: "right", render: (r) => `${r.fits_by_power} / ${r.fits_by_cooling} / ${r.fits_by_space}` },
            { label: "Fits, limited by", render: (r) => <span className="inline-flex items-center gap-2"><span className="w-4 text-right font-semibold tabular">{r.fits}</span>
              <Badge value={r.binding_constraint} tone={r.fits ? "neutral" : "warn"} /></span> },
          ]} /></div>
        </Panel>
      ))}
    </>
  );
}

const limit = (v: unknown) => (Array.isArray(v) ? v.join("–") : String(v ?? "–"));

function AlertsView({ op }: { op: OpApi }) {
  const [sev, setSev] = useState<"" | "critical" | "warning">("");
  const alerts = useLoad(() => op<Alerts>(`/v1/internal/dcim/alerts${qs({ severity: sev || null })}`), [sev]);
  const a = alerts.data;
  return (
    <>
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <Segmented label="Severity" value={sev} onChange={setSev} options={[{ key: "", label: "All" }, { key: "critical", label: "Critical" }, { key: "warning", label: "Warning" }]} />
        {a && <span className="text-xs text-muted">Evaluated {when(a.at)}. Inlet {limit(a.thresholds.inlet_c)} °C; rack power warning at {limit(a.thresholds.rack_power_pct)}%.</span>}
      </div>
      <ErrorBox error={alerts.error} />
      {!a ? <Loading rows={2} /> : !a.items.length ? <EmptyState icon="check" title="No alerts" text="Nothing over a threshold." /> : (
        <Table caption="DCIM alerts" rows={a.items} maxColumns={5} columns={[
          { label: "Severity", render: (x) => <AlertBadge a={x} /> },
          { label: "Alert", render: (x) => <><span className="font-medium text-ink">{x.message}</span><p className="text-xs text-muted">{x.code.replaceAll("_", " ")}</p></> },
          { label: "Where", render: (x) => <span className="text-xs">{x.site} · {x.rack}{x.device ? ` · ${x.device}` : ""}</span> },
          { label: "Value", align: "right", render: (x) => <span className="whitespace-nowrap">{limit(x.value)}<p className="text-xs text-muted">limit {limit(x.threshold)}</p></span> },
        ]} />
      )}
    </>
  );
}
