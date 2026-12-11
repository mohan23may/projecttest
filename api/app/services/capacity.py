"""One capacity ledger for a project's GPUs (docs/CAPACITY-LEDGER.md).

Every way a project holds GPUs falls in one of three groups:

- cluster:   platform clusters the project owns (`platform_allocations`, kind `cluster`). Their nodes are held
             whether anything runs on them or not.
- workloads: dedicated and batch endpoints and queued or running training jobs. They run **on** the project's
             clusters, so they hold nothing beyond the cluster until they need more than the cluster has (for
             example on a cluster attached from outside the platform, which has no allocation row).
- direct:    resources that hold GPUs by themselves: instances and enclaves (`platform_allocations`) and bare-metal
             nodes (`bare_metal_allocations` with status `allocated`; that table is the source for bare metal, so
             the matching `platform_allocations` row of kind `bare_metal`, which exists for pool accounting, is not
             counted a second time).

    in_use = max(cluster, workloads) + direct

This is the figure checked against `projects.gpu_quota` (every create and scale path) and summed for the
contract's `in_use`. Pool accounting (tenant quota and regional pools, app/products/platform/placement.py) reads
`platform_allocations` only; bare metal writes a row there so it is seen by both.
"""
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models
from ..products.platform import models as pm

KINDS = ("cluster", "workload", "direct")


@dataclass(frozen=True)
class ProjectLedger:
    cluster: float
    workloads: float
    direct: float

    @property
    def in_use(self) -> float:
        return max(self.cluster, self.workloads) + self.direct

    def after(self, gpus: float, kind: str) -> float:
        """in_use once `gpus` more of `kind` are added."""
        if kind not in KINDS:
            raise ValueError(kind)
        return ProjectLedger(self.cluster + (gpus if kind == "cluster" else 0),
                             self.workloads + (gpus if kind == "workload" else 0),
                             self.direct + (gpus if kind == "direct" else 0)).in_use

    def out(self) -> dict:
        return {"cluster_gpus": round(self.cluster, 2), "workload_gpus": round(self.workloads, 2),
                "direct_gpus": round(self.direct, 2), "in_use": round(self.in_use, 2)}


def project_ledger(db: Session, project: models.Project) -> ProjectLedger:
    org, pid = project.organisation_id, project.id
    endpoints = db.scalar(select(func.coalesce(func.sum(models.Endpoint.max_replicas * models.Endpoint.gpus_per_replica), 0))
                          .where(models.Endpoint.organisation_id == org, models.Endpoint.project_id == pid,
                                 models.Endpoint.type != "serverless", models.Endpoint.status != "deleted"))
    jobs = db.scalar(select(func.coalesce(func.sum(models.TrainingJob.gpu_count), 0))
                     .where(models.TrainingJob.organisation_id == org, models.TrainingJob.project_id == pid,
                            models.TrainingJob.status.in_(("queued", "running"))))
    bare_metal = db.scalar(select(func.coalesce(func.sum(models.BareMetalAllocation.nodes * models.BareMetalAllocation.gpus_per_node), 0))
                           .where(models.BareMetalAllocation.organisation_id == org, models.BareMetalAllocation.project_id == pid,
                                  models.BareMetalAllocation.status == "allocated"))
    cluster = direct = 0.0
    for a in db.scalars(select(pm.Allocation).where(pm.Allocation.organisation_id == org, pm.Allocation.project_id == pid,
                                                    pm.Allocation.ended_at.is_(None))):
        if a.resource_kind == "cluster":
            cluster += a.gpus
        elif a.resource_kind != "bare_metal":
            direct += a.gpus
    return ProjectLedger(cluster, float(endpoints + jobs), direct + float(bare_metal))


def fits(db: Session, project: models.Project, gpus: float, kind: str) -> bool:
    return project_ledger(db, project).after(gpus, kind) <= project.gpu_quota


def organisation_in_use(db: Session, org_id: str) -> tuple[float, list[dict]]:
    """The contract's in-use figure: the sum of every project's ledger, with the breakdown per project."""
    rows = []
    for p in db.scalars(select(models.Project).where(models.Project.organisation_id == org_id).order_by(models.Project.name)):
        led = project_ledger(db, p)
        if led.in_use:
            rows.append({"project_id": p.id, "name": p.name, **led.out()})
    return round(sum(r["in_use"] for r in rows), 2), rows
