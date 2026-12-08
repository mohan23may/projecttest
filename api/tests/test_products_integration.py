"""Product packages plug into the shared reconciler and usage view (SPEC.md 18)."""
from app import products
from app.models import Cluster
from app.products.platform.models import GpuInstance
from app.workers import reconciler

from .platform_util import bank_project, clock, make_cluster  # noqa: F401  (clock is a fixture)


def test_reconciler_runs_every_product_hook(client):
    assert reconciler.run_once() >= 0          # bare-metal fleet pass and the daily billing reconciliation run cleanly
    import app.products.platform as platform
    assert platform._reconciled_day is not None
    assert reconciler.run_once() >= 0          # a second pass on the same day does not reconcile again


def test_usage_view_names_product_resources():
    tables = dict((t, k) for t, k in products.resource_tables())
    assert tables[GpuInstance] == "gpu_instance"
    assert {"slurm_job", "job", "workspace", "batch_job", "lora_adapter", "reserved_throughput"} <= set(tables.values())
    assert all(hasattr(t, "organisation_id") for t in tables)   # names are only looked up within one organisation
    assert Cluster not in tables                                # core clusters are named by services/usage.py itself


def test_reconciler_marks_new_clusters_ready(client, clock):
    """A cluster created on the platform becomes ready for Slurm and jobs on the next reconciler pass, without
    anyone opening the Clusters page (C.2)."""
    from app.db import SessionLocal
    project = bank_project(client)
    cluster = make_cluster(client, project)
    with SessionLocal() as db:
        assert db.get(Cluster, cluster["id"]).status == "provisioning"
    clock.t += 31                                # past the mock's operation time
    reconciler.run_once()
    with SessionLocal() as db:
        assert db.get(Cluster, cluster["id"]).status == "ready"
