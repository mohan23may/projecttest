"""Helpers shared by the workloads routers."""
import hashlib
import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import models, permissions as perm


def iso(t: datetime | None) -> str | None:
    return t.isoformat() if t else None


def ts(value: float | None) -> datetime | None:
    return datetime.fromtimestamp(value, timezone.utc) if value else None


def load(db: Session, table, row_id: str, project: models.Project, what: str, **extra):
    """One row of `table` by id, inside the caller's organisation and project; 404 otherwise."""
    q = select(table).where(table.id == row_id, table.organisation_id == project.organisation_id,
                            table.project_id == project.id)
    for k, v in extra.items():
        q = q.where(getattr(table, k) == v)
    row = db.scalar(q)
    if row is None:
        perm.deny("not_found", f"{what} not found", 404)
    return row


def attached_kubernetes(db: Session, project: models.Project, cluster_id: str | None = None) -> tuple[models.Cluster, str]:
    """A Kubernetes cluster attached to the project (the given one, else the first), and the project's namespace on
    it. Only `models.Cluster` rows in the caller's organisation are read; they must be `ready`."""
    q = (select(models.Cluster, models.ProjectCluster.namespace)
         .join(models.ProjectCluster, models.ProjectCluster.cluster_id == models.Cluster.id)
         .where(models.ProjectCluster.project_id == project.id, models.Cluster.organisation_id == project.organisation_id))
    if cluster_id:
        q = q.where(models.Cluster.id == cluster_id)
    rows = [r for r in db.execute(q.order_by(models.Cluster.name)) if r[0].type == "kubernetes" or cluster_id]
    if not rows:
        perm.deny("no_cluster", "No Kubernetes cluster is attached to the project" if not cluster_id
                  else "Cluster not found in this project", 404 if cluster_id else 409)
    cluster, namespace = rows[0]
    if cluster.type != "kubernetes":
        perm.deny("invalid_request", "This needs a Kubernetes cluster", 422)
    if cluster.status != "ready":
        # A managed cluster's row is refreshed from the ClusterAdapter only when it is read: read it now.
        from ..platform.routes import BUSY, eta_text, readiness
        status, eta = readiness(db, cluster)
        if status in BUSY:
            when = eta_text(eta)
            perm.deny("cluster_not_ready", f"Cluster {cluster.name} is still {status.replace('_', ' ')}"
                      + (f"; {when}" if when else "") + ". Try again when it is ready.", 409)
        if status != "ready":
            perm.deny("cluster_not_ready", f"Cluster {cluster.name} is {status.replace('_', ' ')}", 409)
    return cluster, namespace


def unix_name(email: str) -> str:
    """A POSIX-safe user name from an email, for Slurm and JupyterHub."""
    local = re.sub(r"[^a-z0-9]", "", email.split("@")[0].lower())[:16] or "user"
    return f"{local}-{hashlib.sha256(email.encode()).hexdigest()[:6]}"
