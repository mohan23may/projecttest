"use client";
// The project's Kueue queue (A2.4): ClusterQueue quota, admitted GPUs, priority classes and the manifests applied.
import { useState } from "react";
import { api, apiText, Page, qs } from "@/lib/api";
import { when } from "@/lib/format";
import { notReady, Queue, send, WorkloadJob } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, Code, ErrorBox, Field, inputCls, Loading, Note, PageHeader, Section, StatTile, Table } from "@/components/ui";

export default function Queues() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const queue = useLoad(() => api<Queue>(`/v1/workloads/queue${q}`), [q]);
  const jobs = useLoad(() => api<Page<WorkloadJob>>(`/v1/workloads/jobs${q}`), [q]);
  const act = useAction(() => { queue.reload(); jobs.reload(); });
  const [quota, setQuota] = useState<number | "">("");
  const [yaml, setYaml] = useState<string | null>(null);
  const qd = queue.data;
  const waiting = (jobs.data?.items ?? []).filter((j) => ["queued", "running"].includes(j.status));
  // A cluster still provisioning is a wait, not an error: say when it will be ready and hold the actions until then.
  const wait = notReady(queue.error) ?? notReady(jobs.error) ?? notReady(act.error);

  return (
    <>
      <PageHeader title="Queues" subtitle="Kueue admits jobs when the project's GPU quota has room, higher priority first. Jobs wait in the queue instead of failing." />
      {wait && <div data-testid="cluster-not-ready"><Note>{wait}</Note></div>}
      <ErrorBox error={[queue.error, jobs.error, act.error].find((e) => e && !notReady(e)) ?? null} />
      {queue.loading ? <Loading /> : qd && <>
        <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-4">
          <StatTile label="ClusterQueue" value={<code className="text-base">{qd.cluster_queue}</code>} note={`LocalQueue ${qd.local_queue} in ${qd.namespace}`} />
          <StatTile label="GPU quota" value={`${qd.gpu_quota} × ${qd.gpu_type}`} note={qd.borrowing ? "Borrowing allowed" : "No borrowing"} />
          <StatTile label="Admitted" value={qd.gpus_admitted} note={`GPUs of ${qd.gpu_quota} running now`} />
          <StatTile label="Strategy" value={qd.queueing_strategy} note={qd.applied_at ? `Applied ${when(qd.applied_at)}` : "Applied with the first job"} />
        </div>
        <div className="grid gap-4 lg:grid-cols-2">
          <Section title="Priority classes">
            <Table rows={Object.entries(qd.priority_classes)} caption="Priority classes" columns={[
              { label: "Class", render: ([k]) => k }, { label: "Value", render: ([, v]) => v, align: "right" },
            ]} />
          </Section>
          {can("jobs", "manage") && <Section title="Change the quota">
            <Card>
              <div className="flex items-end gap-2">
                <div className="flex-1"><Field label="GPU quota" htmlFor="qq" hint={`At most the project quota (${project.gpu_quota}).`}>
                  <input id="qq" type="number" min={0} className={inputCls} value={quota} placeholder={String(qd.gpu_quota)} onChange={(e) => setQuota(e.target.value === "" ? "" : Number(e.target.value))} /></Field></div>
                <Button disabled={act.busy || quota === ""} onClick={() => act.run(() => api(`/v1/workloads/queue${q}`, send("PUT", { gpu_quota: quota })))}>Apply</Button>
              </div>
            </Card>
          </Section>}
        </div>
      </>}
      <Section title="Waiting and running" actions={<Button variant="secondary" disabled={!!wait} onClick={() => act.run(async () => setYaml(await apiText(`/v1/workloads/queue/manifests${q}`)))}>Show Kueue manifests</Button>}>
        {jobs.loading ? <Loading /> : <Table rows={waiting} caption="Queue" empty="The queue is empty." columns={[
          { label: "Job", render: (j) => j.name }, { label: "Priority", render: (j) => j.priority_class },
          { label: "GPUs", render: (j) => j.gpus, align: "right" }, { label: "Status", render: (j) => <Badge value={j.status} /> },
          { label: "Admitted", render: (j) => j.admitted_at ? when(j.admitted_at) : "waiting" },
        ]} />}
        {yaml && <div className="mt-3"><Code className="max-h-80">{yaml}</Code></div>}
      </Section>
    </>
  );
}
