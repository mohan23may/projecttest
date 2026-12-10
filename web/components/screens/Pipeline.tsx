"use client";
// Capacity › Pipeline (docs/FORECAST.md): the GPU work projects plan to run, each with a stage and a likelihood. Members
// add and edit ideas and proposals; organisation admins approve and commit them, and see every project's items.
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { useDraft } from "@/lib/assistant";
import { DemandItem, DemandList, KINDS, monthFrom, monthLabel, Stage, STAGE_TONE, STAGES, termText } from "@/lib/capacity";
import { Regions, send } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useLoad } from "@/lib/useLoad";
import { useProject } from "@/lib/project";
import { Badge, Button, ErrorBox, Field, InfoTip, inputCls, Loading, Panel, Segmented, SideSheet } from "@/components/ui";
import { DraftBanner } from "@/components/Assistant";

type Form = { name: string; kind: string; gpu_type: string; gpu_count: number; start_month: string; term: "ongoing" | "fixed" | "repeat";
  duration_months: number; every_months: number; stage: Stage; likelihood: number; region: string; note: string };
const EMPTY = (): Form => ({ name: "", kind: "training", gpu_type: "H200", gpu_count: 8, start_month: monthFrom(1), term: "fixed", duration_months: 3,
  every_months: 3, stage: "proposed", likelihood: 50, region: "", note: "" });
const DEFAULTS: Record<Stage, number> = { idea: 20, proposed: 50, approved: 80, committed: 100 };

const fromItem = (i: DemandItem): Form => ({ name: i.name, kind: i.kind, gpu_type: i.gpu_type, gpu_count: i.gpu_count, start_month: i.start_month,
  term: i.every_months ? "repeat" : i.duration_months == null ? "ongoing" : "fixed", duration_months: i.duration_months ?? 1, every_months: i.every_months ?? 3,
  stage: i.stage, likelihood: Math.round(i.likelihood * 100), region: i.region, note: i.note ?? "" });

export default function PipelinePage() {
  const { project, access } = useProject();
  const admin = !!access.is_org_admin;
  const [scope, setScope] = useState<"project" | "all">(admin ? "all" : "project");
  const list = useLoad(() => api<DemandList>(scope === "all" ? "/v1/capacity/demand" : `/v1/projects/${project.id}/capacity-demand`), [scope, project.id]);
  const regions = useLoad(() => api<Regions>("/v1/platform/regions"), []);
  const act = useAction(() => list.reload());
  const [sheet, setSheet] = useState<{ item: DemandItem | null; form: Form } | null>(null);
  const [pending, setPending] = useState<Record<string, unknown> | null>(null);

  // The assistant's or the forecast's draft: a move fills in an existing item, anything else a new one. Save commits.
  const d = useDraft("demand", (f) => setPending(f));
  useEffect(() => {
    if (!pending || (typeof pending.id === "string" && !list.data)) return;
    const f = pending;
    setPending(null);
    const item = typeof f.id === "string" ? list.data?.items.find((i) => i.id === f.id) ?? null : null;
    const form = item ? fromItem(item) : EMPTY();
    if (typeof f.gpu_type === "string") form.gpu_type = f.gpu_type;
    if (typeof f.region === "string") form.region = f.region;
    if (typeof f.gpu_count === "number") form.gpu_count = f.gpu_count;
    if (typeof f.duration_months === "number") form.duration_months = f.duration_months;
    if (typeof f.id !== "string" || item) setSheet({ item, form });
  }, [pending, list.data]);

  const save = async () => {
    if (!sheet) return;
    const f = sheet.form;
    const body: Record<string, unknown> = { name: f.name, kind: f.kind, gpu_type: f.gpu_type, gpu_count: f.gpu_count, start_month: f.start_month,
      stage: f.stage, likelihood: f.likelihood / 100, region: f.region || null, note: f.note || null };
    if (sheet.item) {
      if (f.term === "ongoing") body.ongoing = true;
      else { body.duration_months = f.duration_months; body.every_months = f.term === "repeat" ? f.every_months : 0; }
      if (sheet.item.stage === f.stage && Math.round(sheet.item.likelihood * 100) === f.likelihood) delete body.likelihood;
      const ok = await act.run(() => api(`/v1/projects/${sheet.item!.project_id}/capacity-demand/${sheet.item!.id}`, send("PATCH", body)));
      if (ok) setSheet(null);
    } else {
      if (f.term !== "ongoing") body.duration_months = f.duration_months;
      if (f.term === "repeat") body.every_months = f.every_months;
      const ok = await act.run(() => api(`/v1/projects/${project.id}/capacity-demand`, send("POST", body)));
      if (ok) setSheet(null);
    }
  };
  const setStage = (i: DemandItem, stage: Stage) => act.run(() => api(`/v1/projects/${i.project_id}/capacity-demand/${i.id}`, send("PATCH", { stage })));
  const remove = (i: DemandItem) => { if (confirm(`Delete ${i.name}?`)) void act.run(() => api(`/v1/projects/${i.project_id}/capacity-demand/${i.id}`, { method: "DELETE" })); };
  const items = list.data?.items ?? [];
  const set = (patch: Partial<Form>) => setSheet((s) => (s ? { ...s, form: { ...s.form, ...patch } } : s));

  return (
    <>
      <ErrorBox error={list.error || (sheet ? null : act.error)} />
      <Panel title="Pipeline" padded={false} className="mb-6"
        descriptionVisible description={<span className="inline-flex items-center gap-2">GPU work that is planned but not running yet.
          <InfoTip label="About the pipeline">The forecast weights each item by its likelihood: idea 20%, proposed 50%, approved 80%, committed 100% unless you set another.</InfoTip></span>}
        actions={<>
          {admin && <Segmented label="Show" value={scope} onChange={setScope} options={[{ key: "project", label: project.name }, { key: "all", label: "All projects" }]} />}
          <span id="pipeline"><Button icon="plus" onClick={() => setSheet({ item: null, form: EMPTY() })}>Add demand</Button></span>
        </>}>
        {list.loading && !list.data ? <div className="p-5"><Loading /></div> : (
          <div className="overflow-x-auto"><table className="w-full text-sm" data-testid="pipeline-table">
            <thead><tr className="border-b border-line text-left text-xs text-muted">
              {["Item", ...(scope === "all" ? ["Project"] : []), "GPUs", "From", "Term", "Region", "Stage", ""].map((h) => <th key={h} className="px-3 py-2 font-medium first:pl-5">{h}</th>)}</tr></thead>
            <tbody>{items.map((i) => (
              <tr key={i.id} className="border-b border-line last:border-0" data-testid="pipeline-row">
                <td className="py-2 pl-5 pr-3"><div className="font-medium text-ink">{i.name}</div>
                  <div className="text-xs text-muted">{KINDS.find((k) => k.key === i.kind)?.label}{i.note ? ` · ${i.note}` : ""}</div></td>
                {scope === "all" && <td className="px-3 py-2">{i.project}</td>}
                <td className="tabular px-3 py-2">{i.gpu_count} × {i.gpu_type}</td>
                <td className="px-3 py-2">{monthLabel(i.start_month)}</td>
                <td className="px-3 py-2">{termText(i)}</td>
                <td className="px-3 py-2">{i.region}</td>
                <td className="px-3 py-2"><Badge value={i.stage} tone={STAGE_TONE[i.stage]} label={`${i.stage} · ${Math.round(i.likelihood * 100)}%`} />
                  {i.decided_by && <div className="mt-1 text-2xs text-muted">by {i.decided_by.split("@")[0]}</div>}</td>
                <td className="whitespace-nowrap px-3 py-2 text-right">
                  {admin && (i.stage === "idea" || i.stage === "proposed") && <Button size="sm" variant="secondary" onClick={() => setStage(i, "approved")} disabled={act.busy}>Approve</Button>}
                  {admin && i.stage === "approved" && <Button size="sm" variant="secondary" onClick={() => setStage(i, "committed")} disabled={act.busy}>Commit</Button>}
                  {" "}<Button size="sm" variant="ghost" onClick={() => setSheet({ item: i, form: fromItem(i) })}>Edit</Button>
                  <Button size="sm" variant="ghost" onClick={() => remove(i)}>Delete</Button>
                </td>
              </tr>))}
              {!items.length && <tr><td className="px-5 py-4 text-muted" colSpan={8}>No demand yet. Add planned GPU work to forecast it.</td></tr>}</tbody>
          </table></div>)}
      </Panel>
      {sheet && <SideSheet title={sheet.item ? `Edit ${sheet.item.name}` : "Add demand"} subtitle={sheet.item ? sheet.item.project ?? undefined : project.name}
        onClose={() => setSheet(null)} footer={<div className="flex gap-2"><Button onClick={save} disabled={act.busy || sheet.form.name.trim().length < 2}>Save</Button>
          <Button variant="ghost" onClick={() => setSheet(null)}>Cancel</Button></div>}>
        <div id="demand-create">
          <DraftBanner draft={d.draft} committed={d.committed} onDismiss={d.dismiss} commit="Save" />
          <ErrorBox error={act.error} />
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="sm:col-span-2"><Field label="Name" htmlFor="dname"><input id="dname" className={inputCls} value={sheet.form.name} maxLength={80}
              placeholder="Quarterly model retraining" onChange={(e) => set({ name: e.target.value })} /></Field></div>
            <Field label="Kind" htmlFor="dkind"><select id="dkind" className={inputCls} value={sheet.form.kind} onChange={(e) => set({ kind: e.target.value })}>
              {KINDS.map((k) => <option key={k.key} value={k.key}>{k.label}</option>)}</select></Field>
            <Field label="GPU type" htmlFor="dgpu" suggested={d.has("gpu_type")}><select id="dgpu" className={inputCls} value={sheet.form.gpu_type} onChange={(e) => set({ gpu_type: e.target.value })}>
              {["H200", "H100", "B200"].map((g) => <option key={g}>{g}</option>)}</select></Field>
            <Field label="GPUs" htmlFor="dcount" suggested={d.has("gpu_count")}><input id="dcount" type="number" min={1} max={1024} className={inputCls} value={sheet.form.gpu_count}
              onChange={(e) => set({ gpu_count: Number(e.target.value) })} /></Field>
            <Field label="Start month" htmlFor="dstart"><input id="dstart" type="month" className={inputCls} value={sheet.form.start_month} onChange={(e) => set({ start_month: e.target.value })} /></Field>
            <Field label="How long" htmlFor="dterm" suggested={d.has("duration_months")}><select id="dterm" className={inputCls} value={sheet.form.term}
              onChange={(e) => set({ term: e.target.value as Form["term"] })}>
              <option value="fixed">For a number of months</option><option value="ongoing">Ongoing</option><option value="repeat">Repeats</option></select></Field>
            {sheet.form.term !== "ongoing" && <Field label={sheet.form.term === "repeat" ? "Months each time" : "Months"} htmlFor="dmonths">
              <input id="dmonths" type="number" min={1} max={36} className={inputCls} value={sheet.form.duration_months} onChange={(e) => set({ duration_months: Number(e.target.value) })} /></Field>}
            {sheet.form.term === "repeat" && <Field label="Every (months)" htmlFor="devery"><input id="devery" type="number" min={2} max={12} className={inputCls}
              value={sheet.form.every_months} onChange={(e) => set({ every_months: Number(e.target.value) })} /></Field>}
            <Field label="Region" htmlFor="dregion" suggested={d.has("region")}><select id="dregion" className={inputCls} value={sheet.form.region} onChange={(e) => set({ region: e.target.value })}>
              <option value="">Default ({regions.data?.default_region ?? "…"})</option>
              {(regions.data?.regions ?? []).filter((r) => r.status !== "retired").map((r) => <option key={r.id} value={r.id}>{r.name} ({r.id})</option>)}</select></Field>
            <Field label="Stage" htmlFor="dstage" hint={admin ? undefined : "An organisation admin approves or commits an item."}>
              <select id="dstage" className={inputCls} value={sheet.form.stage} onChange={(e) => { const st = e.target.value as Stage; set({ stage: st, likelihood: DEFAULTS[st] }); }}>
                {STAGES.map((st) => <option key={st} value={st} disabled={!admin && (st === "approved" || st === "committed")}>{st}</option>)}</select></Field>
            <Field label="Likelihood (%)" htmlFor="dlike"><input id="dlike" type="number" min={0} max={100} className={inputCls} value={sheet.form.likelihood}
              onChange={(e) => set({ likelihood: Number(e.target.value) })} /></Field>
            <div className="sm:col-span-2"><Field label="Note (optional)" htmlFor="dnote"><input id="dnote" className={inputCls} maxLength={500} value={sheet.form.note}
              onChange={(e) => set({ note: e.target.value })} /></Field></div>
          </div>
        </div>
      </SideSheet>}
    </>
  );
}
