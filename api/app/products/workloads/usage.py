"""Usage sources for the mock metering system (rule 5 of docs/PROGRAMME-BUILD.md; SPEC.md 16.4 "Kueue, Slurm
accounting"). The console does not count usage: these functions play the metering system reading the job systems'
own accounting, and `app.adapters.metering.MockMetering` calls them.

- Slurm (A2.1, E7): slurmdbd accounting per Slurm cluster, GPU-seconds = elapsed x allocated GPUs. The tenant comes
  from the cluster the record was read from (each Slurm cluster belongs to one project), never from a field a user
  can set on the job; the job's comment is used only to name the console job when it matches one on that cluster.
- Kueue jobs (A2.2, A2.4): GPU time from admission to finish, as the mock job system recorded it.
"""
from sqlalchemy import select

from ...adapters.metering import UsageLine, _dt, split_by_day
from ...db import SessionLocal
from .adapters import kube, slurm
from .tables import SlurmCluster, SlurmJob, WorkloadJob


def slurm_usage(org_id: str, start: float, end: float) -> list[UsageLine]:
    adapter = slurm.get_slurm()
    lines = []
    with SessionLocal() as db:
        clusters = list(db.scalars(select(SlurmCluster).where(SlurmCluster.organisation_id == org_id,
                                                              SlurmCluster.external_id.is_not(None))))
        for c in clusters:
            known = dict(db.execute(select(SlurmJob.slurm_job_id, SlurmJob.id).where(
                SlurmJob.organisation_id == org_id, SlurmJob.cluster_id == c.id)).all())
            for r in adapter.accounting(c.external_id, start, end):
                if r.start is None or not r.gpus:
                    continue
                console_id = known.get(r.job_id)
                resource = console_id if console_id and r.comment == f"console:{console_id}" else f"slurm:{c.id}:{r.job_id}"
                for a, b in split_by_day(r.start, r.start + r.elapsed, start, end):
                    lines.append(UsageLine(org_id, c.project_id, "slurm", resource, "gpu_seconds", (b - a) * r.gpus,
                                           "GPU-seconds", f"gpu.{c.gpu_type}.slurm", _dt(a), _dt(b)))
    return lines


def jobs_usage(org_id: str, start: float, end: float) -> list[UsageLine]:
    system = kube.get_jobs()
    clusters = getattr(system, "clusters", None)
    if not clusters:                          # only the mock job system is read here; Rafay meters real clusters
        return []
    lines = []
    with SessionLocal() as db:
        for cid, c in clusters.items():
            system._advance(c, system.clock())
            for job in c["jobs"].values():
                console_id = job["manifest"]["metadata"].get("labels", {}).get("console/job-id")
                if job["admitted"] is None or not console_id:
                    continue
                row = db.scalar(select(WorkloadJob).where(WorkloadJob.id == console_id, WorkloadJob.organisation_id == org_id))
                if row is None:
                    continue
                stop = job["finished"] if job["finished"] is not None else system.clock()
                for a, b in split_by_day(job["admitted"], stop, start, end):
                    lines.append(UsageLine(org_id, row.project_id, "jobs", row.id, "gpu_seconds", (b - a) * job["gpus"],
                                           "GPU-seconds", f"gpu.{row.gpu_type}.jobs", _dt(a), _dt(b)))
    return lines
