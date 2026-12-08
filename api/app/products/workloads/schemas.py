"""Request bodies for AI workloads (A2.1 to A2.8)."""
from pydantic import BaseModel, Field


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
    """A fine-tune (docs/FINE-TUNING.md). `hyperparams` override the preset's values and are checked against the
    ranges of app/finetuning/hyperparams.py; `gpu_count` defaults to the sizing's minimum."""
    model_config = {"extra": "forbid"}
    base_model_version_id: str
    dataset_id: str
    output_model_name: str = Field(min_length=2, max_length=64, pattern="^[a-z0-9][a-z0-9._-]*$")
    objective: str = Field(default="sft", pattern="^(sft|dpo|rft|distillation|pretrain|vision_sft)$")
    method: str = Field(default="lora", pattern="^(lora|qlora|full)$")
    preset: str = Field(default="recommended", pattern="^(recommended|quick)$")
    hyperparams: dict = Field(default_factory=dict, max_length=40)
    gpu_type: str = Field(default="H200", pattern="^(H100|H200|B200)$")
    gpu_count: int | None = Field(default=None, ge=1, le=64)
    validation_dataset_id: str | None = None
    validation_split: float = Field(default=0.0, ge=0, le=0.3)
    reward: dict | None = None                  # RFT: {"graders": [...]}, see app/finetuning/reward.py
    teacher_model: str | None = Field(default=None, max_length=100)    # distillation: a serverless chat model
    judge_model: str | None = Field(default=None, max_length=100)      # LLM-as-judge after training
    min_win_rate: float | None = Field(default=None, ge=0, le=1)       # judge gate for promotion (optional)
    eval_suite: str = Field(default="general", pattern="^(general|reasoning|truthfulness)$")
    max_regression: float | None = Field(default=None, ge=0, le=0.5)


class EstimateIn(FineTuneIn):
    output_model_name: str = Field(default="estimate", min_length=2, max_length=64, pattern="^[a-z0-9][a-z0-9._-]*$")


class ResumeIn(BaseModel):
    checkpoint_id: str
    gpu_count: int | None = Field(default=None, ge=1, le=64)


class JudgeIn(BaseModel):
    judge_model: str = Field(min_length=2, max_length=100)


class CheckpointDeployIn(BaseModel):
    endpoint_id: str | None = None                 # LoRA: a running deployment of the base; full: replaces what it serves
    adapter_name: str | None = Field(default=None, min_length=2, max_length=40, pattern="^[a-z0-9][a-z0-9-]*$")
    new_endpoint: "NewEndpointIn | None" = None   # full weights: a new dedicated deployment


class WeightsFileIn(BaseModel):
    path: str = Field(min_length=1, max_length=300, pattern="^[A-Za-z0-9][A-Za-z0-9._/-]*$")
    sha256: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")


class WeightsUploadIn(BaseModel):
    name: str = Field(min_length=2, max_length=64, pattern="^[a-z0-9][a-z0-9._-]*$")
    files: list[str] = Field(min_length=1, max_length=200)


class WeightsImportIn(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = Field(min_length=2, max_length=64, pattern="^[a-z0-9][a-z0-9._-]*$")
    source: str = Field(pattern="^(s3|hf)$")
    uri: str = Field(min_length=6, max_length=500)       # s3://<the project's prefix>/... or hf://<owner>/<repo>
    revision: str | None = Field(default=None, pattern="^[0-9a-f]{40}$")   # Hugging Face: a commit, so the files are pinned
    kind: str = Field(default="full", pattern="^(full|lora)$")
    licence_id: str = Field(min_length=1, max_length=100)                  # required: every model's licence is recorded
    files: list[WeightsFileIn] = Field(default_factory=list, max_length=200)
    description: str | None = Field(default=None, max_length=300)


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


CheckpointDeployIn.model_rebuild()
