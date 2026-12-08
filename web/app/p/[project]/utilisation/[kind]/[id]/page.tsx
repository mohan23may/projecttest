"use client";
// One resource's GPU utilisation: its GPUs now (per GPU, DCGM) and its hourly readings over the window.
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { api, qs } from "@/lib/api";
import { num } from "@/lib/format";
import { KIND_LABEL, pct, ResourceDetail, usd } from "@/lib/fleet";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { LineChart, SERIES } from "@/components/ColumnChart";
import { DAYS, Days, PctBar, RecommendationBadge } from "@/components/screens/Utilisation";
import { Badge, ErrorBox, KeyValue, Kpi, LinkButton, Loading, PageHeader, Panel, Segmented, Table } from "@/components/ui";

export default function ResourcePage() {
  return <Suspense fallback={<Loading />}><Resource /></Suspense>;
}

const hourLabel = (ts: string) => new Date(ts).toLocaleString("en-AU", { day: "numeric", month: "short", hour: "2-digit", timeZone: "UTC" });

function Resource() {
  const { project } = useProject();
  const { kind, id } = useParams<{ kind: string; id: string }>();
  const params = useSearchParams();
  const router = useRouter();
  const days = (params.get("days") === "30" ? "30" : "7") as Days;
  const { data, error, loading } = useLoad(() => api<ResourceDetail>(`/v1/utilisation/resources/${kind}/${id}${qs({ project_id: project.id, days })}`),
    [project.id, kind, id, days]);
  const r = data?.resource;
  const back = <LinkButton href={`/p/${project.id}/utilisation`} variant="secondary">All resources</LinkButton>;
  return (
    <>
      <PageHeader title={r ? r.name : "Resource"} actions={back}
        subtitle={r ? `${KIND_LABEL[r.kind] ?? r.kind} · ${num(r.gpus, 2)} × ${r.gpu_type} · ${r.region}${r.runs_on ? ` · runs on a ${r.runs_on.kind}` : ""}` : null} />
      <div className="mb-5"><Segmented label="Window" value={days} options={[...DAYS]}
        onChange={(d) => router.replace(`/p/${project.id}/utilisation/${kind}/${id}?days=${d}`)} /></div>
      <ErrorBox error={error} />
      {loading && !data ? <Loading rows={4} /> : data && r && <>
        <div className="mb-5 grid grid-cols-2 gap-4 lg:grid-cols-5">
          <Kpi label="Utilisation" value={pct(r.utilisation_pct)} note={`${num(r.gpu_hours_busy, 1)} of ${num(r.gpu_hours_allocated, 1)} GPU-h busy`} />
          <Kpi label="SM active / GPU util" value={`${pct(r.sm_active_pct, 0)} / ${pct(r.gpu_util_pct, 0)}`} note={`Tensor ${pct(r.tensor_active_pct, 0)}`} />
          <Kpi label="Memory used" value={pct(r.memory_used_pct)} note={r.power_w_avg !== null ? `${num(r.power_w_avg, 0)} W a GPU on average` : "–"} />
          <Kpi label="Cost / idle cost (USD)" value={usd(r.cost, true)} note={`Idle ${usd(r.idle_cost)}${r.cost_basis === "rate_card_estimate" ? " · estimate" : ""}`} />
          <Kpi label="Xid errors" value={num(r.xid_errors)} note={r.temp_c_max !== null ? `Hottest GPU ${num(r.temp_c_max, 1)} °C` : "–"} />
        </div>
        {r.recommendation && <Panel title="Recommendation" className="mb-5"><RecommendationBadge r={r.recommendation} projectId={project.id} /></Panel>}
        <Panel title="Hourly readings" description="Averages over the resource's GPUs in each hour it was held. Busy is SM active; memory is used over total framebuffer." className="mb-5">
          <LineChart bare title="Hourly SM active and memory used" max={100} format={(v) => `${Math.round(v)}%`}
            points={data.series.map((p) => ({ key: p.ts, label: hourLabel(p.ts), values: [p.sm_active_pct, p.memory_used_pct] }))}
            series={[{ key: "sm", label: "SM active", color: SERIES[0] }, { key: "mem", label: "Memory used", color: SERIES[1] }]} />
        </Panel>
        <Panel title="Where it runs" className="mb-5">
          <KeyValue columns={3} items={[
            ["Hosts", data.hosts.length ? data.hosts.map((x) => <div key={x.host}>{x.host} <span className="text-xs text-muted">GPUs {x.gpu_indices.join(", ")}</span></div>) : "–"],
            ["Telemetry coverage", pct(r.telemetry_coverage_pct, 0)],
            ["Counted in totals", r.in_totals ? "Yes" : "No, its GPUs are inside a cluster"],
          ]} />
        </Panel>
        <Panel title="GPUs now" description="Per GPU, from the DCGM exporter." padded={false}>
            <Table rows={data.gpus} caption="GPUs now" maxColumns={9} empty="Not holding GPUs now." columns={[
              { label: "GPU", render: (g) => <><span className="whitespace-nowrap font-medium text-ink">{g.host} #{g.index}</span><p className="font-mono text-[11px] text-muted">{g.uuid.slice(0, 13)}…</p></> },
              { label: "SM active", render: (g) => <PctBar value={g.sm_active_pct} /> },
              { label: "GPU util", align: "right", render: (g) => pct(g.util_pct) },
              { label: "Tensor", align: "right", render: (g) => pct(g.tensor_active_pct) },
              { label: "Memory", align: "right", render: (g) => <span className="whitespace-nowrap">{num(g.mem_used_gb, 0)} / {num(g.mem_total_gb, 0)} GB</span> },
              { label: "Power", align: "right", render: (g) => <span className="whitespace-nowrap">{num(g.power_w, 0)} W</span> },
              { label: "Temp", align: "right", render: (g) => <span className="whitespace-nowrap">{num(g.temp_c, 1)} °C</span> },
              { label: "Xid", align: "right", render: (g) => g.xid_errors ? <Badge value="xid" tone="bad" label={String(g.xid_errors)} /> : "0" },
            ]} />
        </Panel>
      </>}
    </>
  );
}
