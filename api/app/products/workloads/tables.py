"""Tables for AI workloads (programme document section 8, A2.1 to A2.8).

New tables only, prefixed `wl_`, so an existing database keeps working. Every row carries `organisation_id` and
`project_id`, and every query in this package filters on both. Nothing here holds a secret, a prompt or a model
output: Slurm batch scripts are sent to Slurm and only their hash and size are kept; search queries are never stored.
"""
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ...db import Base
from ...models import _id, _now


class SlurmCluster(Base):
    """A2.1: a Slurm cluster run by Slinky on one of the project's Kubernetes clusters (`host_cluster_id`)."""
    __tablename__ = "wl_slurm_clusters"
    __table_args__ = (UniqueConstraint("organisation_id", "project_id", "name"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    host_cluster_id: Mapped[str] = mapped_column(ForeignKey("clusters.id"))
    name: Mapped[str] = mapped_column(String)
    gpu_type: Mapped[str] = mapped_column(String)
    partitions: Mapped[list] = mapped_column(JSON)          # [{name, nodes, gpus_per_node, max_time_minutes}]
    status: Mapped[str] = mapped_column(String, default="provisioning")   # provisioning | ready | deleted
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    login_host: Mapped[str | None] = mapped_column(String, nullable=True)
    login_port: Mapped[int] = mapped_column(Integer, default=22)
    shared_fs: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {volume_id, export, mount_path, size_gb}
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created_by: Mapped[str] = mapped_column(String)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SlurmJob(Base):
    """A2.1: a batch job submitted through the console. The script itself is not stored."""
    __tablename__ = "wl_slurm_jobs"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    cluster_id: Mapped[str] = mapped_column(ForeignKey("wl_slurm_clusters.id"), index=True)
    name: Mapped[str] = mapped_column(String)
    partition: Mapped[str] = mapped_column(String)
    nodes: Mapped[int] = mapped_column(Integer)
    gpus_per_node: Mapped[int] = mapped_column(Integer)
    time_limit_minutes: Mapped[int] = mapped_column(Integer)
    script_sha256: Mapped[str] = mapped_column(String)
    script_bytes: Mapped[int] = mapped_column(Integer)
    slurm_job_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    state: Mapped[str] = mapped_column(String, default="PENDING")   # Slurm job states: PENDING RUNNING COMPLETED ...
    elapsed_seconds: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created_by: Mapped[str] = mapped_column(String)


class QueueSettings(Base):
    """A2.4: the project's Kueue ClusterQueue and LocalQueue. Borrowing is off (no cohort)."""
    __tablename__ = "wl_queue_settings"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    namespace: Mapped[str] = mapped_column(String)
    gpu_type: Mapped[str] = mapped_column(String)
    gpu_quota: Mapped[int] = mapped_column(Integer)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkloadJob(Base):
    """A2.2 and A2.4: a distributed training job rendered from a template and queued through Kueue."""
    __tablename__ = "wl_jobs"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String)
    template: Mapped[str] = mapped_column(String)
    params: Mapped[dict] = mapped_column(JSON)          # template parameters (image, command, sizes); no env values
    kind: Mapped[str] = mapped_column(String)           # TrainJob | RayJob
    priority_class: Mapped[str] = mapped_column(String)
    gpu_type: Mapped[str] = mapped_column(String)
    gpus: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String, default="queued")   # queued | running | succeeded | failed | cancelled
    message: Mapped[str | None] = mapped_column(String, nullable=True)
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    admitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created_by: Mapped[str] = mapped_column(String)


class Workspace(Base):
    """A2.3: one named JupyterHub server for one user in one project."""
    __tablename__ = "wl_workspaces"
    __table_args__ = (UniqueConstraint("organisation_id", "project_id", "name"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String)
    owner: Mapped[str] = mapped_column(String)          # console user email
    hub_user: Mapped[str] = mapped_column(String)
    profile: Mapped[str] = mapped_column(String)
    image: Mapped[str] = mapped_column(String)
    gpus: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String, default="starting")   # starting | running | stopped
    url: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkspaceSettings(Base):
    """A2.3: idle culling for the project's workspaces (what jupyterhub-idle-culler's --timeout does)."""
    __tablename__ = "wl_workspace_settings"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    idle_cull_minutes: Mapped[int] = mapped_column(Integer, default=60)   # 0 turns culling off


class Experiment(Base):
    """A2.5: an MLflow experiment owned by one project. Runs are only read through experiments listed here."""
    __tablename__ = "wl_experiments"
    __table_args__ = (UniqueConstraint("organisation_id", "project_id", "name"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String)
    mlflow_name: Mapped[str] = mapped_column(String, unique=True)    # prefixed with the organisation and project ids
    mlflow_experiment_id: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created_by: Mapped[str] = mapped_column(String)


class FineTune(Base):
    """A2.6 and A2.7: one managed fine-tune, tying a training job to its evaluation and its promotion."""
    __tablename__ = "wl_fine_tunes"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    training_job_id: Mapped[str] = mapped_column(ForeignKey("training_jobs.id"), unique=True)
    method: Mapped[str] = mapped_column(String)          # lora | full
    eval_suite: Mapped[str] = mapped_column(String)
    max_regression: Mapped[float | None] = mapped_column(nullable=True)
    evaluation_id: Mapped[str | None] = mapped_column(ForeignKey("evaluations.id"), nullable=True)
    endpoint_id: Mapped[str | None] = mapped_column(ForeignKey("endpoints.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created_by: Mapped[str] = mapped_column(String)


class Collection(Base):
    """A2.8: a set of documents embedded for similarity search, in one project."""
    __tablename__ = "wl_collections"
    __table_args__ = (UniqueConstraint("organisation_id", "project_id", "name"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String)
    embedder: Mapped[str] = mapped_column(String)
    dims: Mapped[int] = mapped_column(Integer)
    chunk_words: Mapped[int] = mapped_column(Integer, default=120)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created_by: Mapped[str] = mapped_column(String)


class CollectionDocument(Base):
    __tablename__ = "wl_documents"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    collection_id: Mapped[str] = mapped_column(ForeignKey("wl_collections.id"), index=True)
    filename: Mapped[str] = mapped_column(String)
    size_bytes: Mapped[int] = mapped_column(Integer)
    chunks: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created_by: Mapped[str] = mapped_column(String)


class Chunk(Base):
    """A2.8: one chunk of a customer document and, with VECTOR_STORE=sql, its vector as JSON (development store)."""
    __tablename__ = "wl_chunks"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    collection_id: Mapped[str] = mapped_column(ForeignKey("wl_collections.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("wl_documents.id"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    vector: Mapped[list | None] = mapped_column(JSON, nullable=True)
