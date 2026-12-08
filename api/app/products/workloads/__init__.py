"""Project A, part 2: AI workloads (programme document section 8, work packages A2.1 to A2.8; tests E7 and E14).

| Work package | Module | Service key |
|---|---|---|
| A2.1 Managed Slurm (Slinky, login node, shared filesystem, accounting) | slurm_routes.py, adapters/slurm.py | slurm |
| A2.2 Training templates (Kubeflow Trainer TrainJob, KubeRay RayJob) | templates.py, jobs_routes.py, adapters/kube.py | jobs |
| A2.3 Workspaces (JupyterHub) | workspace_routes.py, adapters/jupyterhub.py | workspaces |
| A2.4 Batch queues (Kueue) | kueue.py, jobs_routes.py | jobs |
| A2.5 Experiment tracking and registry (MLflow) | models_routes.py, adapters/tracking.py | models |
| A2.6, A2.7 Managed fine-tuning and evaluation | models_routes.py (over services/training, evaluation, lifecycle) | models |
| Fine-tuning methods, monitoring, judge, weights import (docs/FINE-TUNING.md) | finetune_routes.py, finetuning.py (over app/finetuning) | models |
| A2.8 Data and retrieval | retrieval_routes.py, adapters/retrieval.py | retrieval |

Usage (E7) is reported through `register_usage`, never counted by a router.
"""
from ...adapters.metering import register_compute_source
from . import adapters, tables  # noqa: F401  (tables register with app.db.Base)
from .finetune_routes import router as finetune_router
from .jobs_routes import router as jobs_router
from .models_routes import router as models_router
from .retrieval_routes import router as retrieval_router
from .slurm_routes import router as slurm_router
from .usage import jobs_usage, slurm_usage
from .workspace_routes import internal_router as workspace_internal_router, router as workspace_router

routers = [slurm_router, jobs_router, workspace_router, workspace_internal_router, models_router, finetune_router, retrieval_router]

# A new service key for A2.8, in the AI workloads package (SPEC.md 16.2). The others (slurm, jobs, workspaces,
# models) already exist in seed.SERVICES.
RESOURCE_NAMES = [(tables.SlurmJob, "slurm_job"), (tables.WorkloadJob, "job"), (tables.Workspace, "workspace")]

SERVICES = [("retrieval", "Data and retrieval", "AI workloads", "ai_workloads", "sharon_built")]


def reset() -> None:
    from ...adapters import weights
    adapters.reset()
    weights.reset()


def reconcile(db) -> None:
    """Moves active fine-tunes forward: status, numeric metrics and checkpoints, evaluation and LLM judge."""
    from sqlalchemy import select
    from ... import models
    from ...adapters.evaluation import get_eval
    from ...adapters.registry import get_registry
    from ...adapters.training import get_training
    from .models_routes import advance
    from .tables import FineTune, FineTuneSpec
    rows = db.execute(select(FineTune).join(models.TrainingJob, models.TrainingJob.id == FineTune.training_job_id)
                      .join(FineTuneSpec, FineTuneSpec.fine_tune_id == FineTune.id)
                      .where((models.TrainingJob.status.in_(("queued", "running"))) | (FineTuneSpec.metrics_synced.is_(False))))
    for (ft,) in list(rows):
        advance(db, ft, get_training(), get_registry(), get_eval())


def register_usage() -> None:
    register_compute_source(slurm_usage)
    register_compute_source(jobs_usage)
