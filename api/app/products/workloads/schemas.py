"""Request bodies for AI workloads (A2.1 to A2.8)."""
from pydantic import BaseModel, Field

from ...schemas import Hyperparams

NAME = "^[a-z0-9][a-z0-9-]*$"


class PartitionIn(BaseModel):
    name: str = Field(min_length=1, max_length=30, pattern=NAME)
    nodes: int = Field(ge=1, le=256)
    gpus_per_node: int = Field(ge=0, le=8)
    max_time_minutes: int = Field(default=24 * 60, ge=1, le=14 * 24 * 60)


class SlurmClusterIn(BaseModel):
    name: str = Field(min_length=2, max_length=30, pattern=NAME)
    host_cluster_id: str                                   # a Kubernetes cluster attached to the project
    partitions: list[PartitionIn] | None = None            # default: one `gpu` partition using the whole host cluster
    shared_fs_gb: int = Field(default=1024, ge=10, le=1_000_000)


class SlurmJobIn(BaseModel):
    name: str = Field(min_length=1, max_length=60, pattern="^[A-Za-z0-9][A-Za-z0-9._-]*$")
    script: str = Field(min_length=3, max_length=64_000)    # batch script; sent to Slurm, not stored
    partition: str | None = None
    nodes: int = Field(default=1, ge=1, le=256)
    gpus_per_node: int = Field(default=1, ge=0, le=8)
    time_limit_minutes: int = Field(default=60, ge=1, le=14 * 24 * 60)


class TemplateParams(BaseModel):
    model_config = {"extra": "forbid"}
    image: str | None = Field(default=None, max_length=300)
    command: list[str] | None = Field(default=None, max_length=50)
    nodes: int | None = Field(default=None, ge=1, le=64)
    gpus_per_node: int | None = Field(default=None, ge=1, le=8)


class WorkloadJobIn(BaseModel):
    name: str = Field(min_length=2, max_length=40, pattern=NAME)
    template: str
    params: TemplateParams = TemplateParams()
    priority_class: str = Field(default="normal", pattern="^(low|normal|high)$")


class RenderIn(BaseModel):
    name: str = Field(default="example", min_length=2, max_length=40, pattern=NAME)
    params: TemplateParams = TemplateParams()
    priority_class: str = Field(default="normal", pattern="^(low|normal|high)$")


class QueueIn(BaseModel):
    gpu_quota: int = Field(ge=0, le=4096)


class WorkspaceIn(BaseModel):
    name: str = Field(min_length=2, max_length=30, pattern=NAME)
    profile: str = Field(default="cpu", pattern="^(cpu|gpu-1|gpu-2|gpu-4)$")
    image: str = Field(default="pytorch", pattern="^(pytorch|tensorflow|datascience|ray)$")


class WorkspaceSettingsIn(BaseModel):
    idle_cull_minutes: int = Field(ge=0, le=7 * 24 * 60)


class ExperimentIn(BaseModel):
    name: str = Field(min_length=2, max_length=60, pattern="^[a-z0-9][a-z0-9._-]*$")


class RunIn(BaseModel):
    run_name: str = Field(min_length=1, max_length=100)
    params: dict[str, str | int | float] = Field(default_factory=dict, max_length=100)
    metrics: dict[str, float] = Field(default_factory=dict, max_length=100)


class FineTuneIn(BaseModel):
    base_model_version_id: str
    dataset_id: str
    output_model_name: str = Field(min_length=2, max_length=64, pattern="^[a-z0-9][a-z0-9._-]*$")
    method: str = Field(default="lora", pattern="^(lora|full)$")
    hyperparams: Hyperparams = Hyperparams()
    gpu_type: str
    gpu_count: int = Field(default=1, ge=1, le=64)
    eval_suite: str = Field(default="general", pattern="^(general|reasoning|truthfulness)$")
    max_regression: float | None = Field(default=None, ge=0, le=0.5)


class NewEndpointIn(BaseModel):
    name: str = Field(min_length=2, max_length=40, pattern=NAME)
    gpu_type: str
    gpus_per_replica: int = Field(default=1, ge=1, le=16)
    min_replicas: int = Field(default=1, ge=0, le=64)
    max_replicas: int = Field(default=1, ge=1, le=64)
    type: str = "dedicated"
    engine: str = "vllm"
    routing: str | None = None


class PromoteIn(BaseModel):
    endpoint_id: str | None = None           # deploy to this endpoint (replaces what it serves) ...
    new_endpoint: NewEndpointIn | None = None  # ... or create a dedicated endpoint for it


class CollectionIn(BaseModel):
    name: str = Field(min_length=2, max_length=60, pattern="^[a-z0-9][a-z0-9._-]*$")
    chunk_words: int = Field(default=120, ge=20, le=1000)


class DocumentIn(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_base64: str


class SearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=4000)        # embedded in memory, never stored
    top_k: int = Field(default=5, ge=1, le=50)
