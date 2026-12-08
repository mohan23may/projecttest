"use client";
// Managed Slurm on Kubernetes (A2.1: Slinky, login node, shared filesystem, slurmdbd accounting).
import { useState } from "react";
import { api, Page, qs } from "@/lib/api";
import { num, when } from "@/lib/format";
import { Accounting, lastDays, send, SlurmCluster, SlurmJob } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, Card, Code, ErrorBox, Field, inputCls, Loading, PageHeader, Section, Table } from "@/components/ui";

const SCRIPT = `#!/bin/bash
#SBATCH --job-name=nccl-check
srun nvidia-smi -L
srun python /shared/train.py --epochs 1`;
const ACTIVE = ["PENDING", "RUNNING", "CONFIGURING", "COMPLETING", "SUSPENDED"];

export default function Slurm() {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const clusters = useLoad(() => api<Page<SlurmCluster>>(`/v1/workloads/slurm/clusters${q}`), [q]);
  const act = useAction(clusters.reload);
  const canCreate = can("slurm", "create");
  const [sel, setSel] = useState("");
  const [name, setName] = useState("hpc");
  const [host, setHost] = useState("");
  const [fs, setFs] = useState(1024);
  const items = clusters.data?.items ?? [];
  const chosen = items.find((c) => c.id === sel) ?? items[0];
  const chosenHost = host || project.clusters[0]?.id || "";

  return (
    <>
      <PageHeader title="Slurm" subtitle="Slurm clusters on your Kubernetes capacity, with a login node and a shared filesystem. Batch scripts go to Slurm and are not stored." />
      <ErrorBox error={clusters.error || act.error} />
      {canCreate && <Card className="mb-6">
        <h2 className="mb-3 text-base font-semibold">Create a Slurm cluster</h2>
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Name" htmlFor="sname"><input id="sname" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Kubernetes cluster" htmlFor="shost" hint="One partition uses its GPUs.">
            <select id="shost" className={inputCls} value={chosenHost} onChange={(e) => setHost(e.target.value)}>
              {project.clusters.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
          <Field label="Shared filesystem (GB)" htmlFor="sfs"><input id="sfs" type="number" min={10} className={inputCls} value={fs} onChange={(e) => setFs(Number(e.target.value))} /></Field>
        </div>
        <div className="mt-3"><Button disabled={act.busy || !chosenHost || name.length < 2}
          onClick={() => act.run(async () => { const c = await api<SlurmCluster>(`/v1/workloads/slurm/clusters${q}`, send("POST", { name, host_cluster_id: chosenHost, shared_fs_gb: fs })); setSel(c.id); })}>Create</Button></div>
      </Card>}
      <Section title="Clusters">
        {clusters.loading ? <Loading /> : <Table rows={items} caption="Slurm clusters" empty="No Slurm clusters in this project." columns={[
          { label: "Cluster", render: (c) => <button className={`font-medium hover:underline ${c.id === chosen?.id ? "text-ink" : "text-accent"}`} onClick={() => setSel(c.id)}>{c.name}</button> },
          { label: "Partitions", render: (c) => <span className="text-xs">{c.partitions.map((p) => `${p.name}: ${p.nodes} × ${p.gpus_per_node} ${c.gpu_type}`).join(", ")}</span> },
          { label: "Login", render: (c) => c.login ? <code className="text-xs">{c.login.ssh}</code> : "–" },
          { label: "Status", render: (c) => <Badge value={c.status} /> },
          { label: "", render: (c) => canCreate && <Button variant="danger" disabled={act.busy}
            onClick={() => act.run(() => api(`/v1/workloads/slurm/clusters/${c.id}${q}`, send("DELETE")))}>Delete</Button> },
        ]} />}
      </Section>
      {chosen && <ClusterJobs key={chosen.id} c={chosen} />}
    </>
  );
}

function ClusterJobs({ c }: { c: SlurmCluster }) {
  const { project, can } = useProject();
  const q = qs({ project_id: project.id });
  const base = `/v1/workloads/slurm/clusters/${c.id}`;
  const jobs = useLoad(() => api<Page<SlurmJob>>(`${base}/jobs${q}`), [base, q]);
  const acct = useLoad(() => api<Accounting>(`${base}/accounting${qs({ project_id: project.id, ...lastDays(7) })}`), [base, project.id]);
  const act = useAction(() => { jobs.reload(); acct.reload(); });
  const canCreate = can("slurm", "create");
  const part = c.partitions[0];
  const [name, setName] = useState("nccl-check");
  const [script, setScript] = useState(SCRIPT);
  const [nodes, setNodes] = useState(1);
  const [gpn, setGpn] = useState(Math.min(1, part?.gpus_per_node ?? 0));
  const [mins, setMins] = useState(30);

  return (
    <>
      <ErrorBox error={jobs.error || acct.error || act.error} />
      {canCreate && c.status === "ready" && <Card className="mb-6">
        <h2 className="mb-3 text-base font-semibold">Submit a job to {c.name}</h2>
        <div className="grid gap-4 lg:grid-cols-[2fr_1fr]">
          <Field label="Batch script" htmlFor="jscript"><textarea id="jscript" rows={5} className={`${inputCls} font-mono text-xs`} value={script} onChange={(e) => setScript(e.target.value)} /></Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Job name" htmlFor="jname"><input id="jname" className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field>
            <Field label="Nodes" htmlFor="jnodes"><input id="jnodes" type="number" min={1} max={part?.nodes} className={inputCls} value={nodes} onChange={(e) => setNodes(Number(e.target.value))} /></Field>
            <Field label="GPUs per node" htmlFor="jgpn"><input id="jgpn" type="number" min={0} max={part?.gpus_per_node} className={inputCls} value={gpn} onChange={(e) => setGpn(Number(e.target.value))} /></Field>
            <Field label="Time limit (min)" htmlFor="jmins"><input id="jmins" type="number" min={1} className={inputCls} value={mins} onChange={(e) => setMins(Number(e.target.value))} /></Field>
          </div>
        </div>
        <div className="mt-3"><Button disabled={act.busy || !name} onClick={() => act.run(() => api(`${base}/jobs${q}`,
          send("POST", { name, script, nodes, gpus_per_node: gpn, time_limit_minutes: mins })))}>Submit (sbatch)</Button></div>
      </Card>}
      <Section title={`Jobs on ${c.name}`} actions={<Button variant="secondary" onClick={() => { jobs.reload(); acct.reload(); }}>Refresh</Button>}>
        {jobs.loading ? <Loading /> : <Table rows={jobs.data?.items ?? []} caption="Slurm jobs" empty="No jobs on this cluster." columns={[
          { label: "Job", render: (j) => <><p className="font-medium">{j.name}</p><p className="text-xs text-muted">Slurm id {j.slurm_job_id ?? "–"} · {j.partition}</p></> },
          { label: "GPUs", render: (j) => `${j.nodes} × ${j.gpus_per_node}`, align: "right" },
          { label: "State", render: (j) => <Badge value={j.state} /> },
          { label: "Elapsed", render: (j) => `${num(j.elapsed_seconds)} s`, align: "right" },
          { label: "Script", render: (j) => <code className="text-xs" title={j.script_sha256}>sha256 {j.script_sha256.slice(0, 12)}…</code> },
          { label: "Submitted", render: (j) => `${when(j.created_at)} by ${j.created_by}` },
          { label: "", render: (j) => canCreate && ACTIVE.includes(j.state) && <Button variant="danger" disabled={act.busy}
            onClick={() => act.run(() => api(`${base}/jobs/${j.id}/cancel${q}`, send("POST")))}>Cancel</Button> },
        ]} />}
      </Section>
      <Section title="Accounting (last 7 days, from slurmdbd)">
        {acct.loading ? <Loading /> : <>
          <Table rows={acct.data?.jobs ?? []} caption="Accounting" empty="No finished or running jobs in the period." columns={[
            { label: "Slurm id", render: (r) => r.slurm_job_id }, { label: "Name", render: (r) => r.name },
            { label: "State", render: (r) => <Badge value={r.state} /> }, { label: "GPUs", render: (r) => r.gpus, align: "right" },
            { label: "Elapsed", render: (r) => `${num(r.elapsed_seconds)} s`, align: "right" },
            { label: "GPU-seconds", render: (r) => num(r.gpu_seconds), align: "right" },
          ]} />
          {acct.data && <p className="mt-2 text-sm text-muted">Total {num(acct.data.gpu_seconds)} GPU-seconds. Billing uses the usage ledger, which receives the same numbers.</p>}
        </>}
        {c.shared_fs && <div className="mt-3"><p className="mb-1 text-xs text-muted">Shared filesystem</p><Code>{JSON.stringify(c.shared_fs, null, 2)}</Code></div>}
      </Section>
    </>
  );
}
