from datetime import datetime

from pydantic import BaseModel, Field


class GrantIn(BaseModel):
    principal_type: str = Field(pattern="^(group|user)$")
    principal_id: str
    role: str = Field(pattern="^(project_admin|developer|inference_user|viewer)$")
    services: list[str] | None = None


class NewCluster(BaseModel):
    name: str
    type: str = Field(pattern="^(kubernetes|slurm)$")
    gpu_type: str
    gpu_count: int = Field(gt=0)


class ProjectIn(BaseModel):
    name: str = Field(min_length=2, max_length=40, pattern="^[a-z0-9][a-z0-9-]*$")
    environment: str = Field(default="development", pattern="^(production|development|sandbox)$")
    cluster_id: str | None = None
    new_cluster: NewCluster | None = None
    gpu_quota: int = Field(default=0, ge=0)
    monthly_budget: int | None = Field(default=None, ge=0)
    services: list[str] = []
    grants: list[GrantIn] = []


class ServicesIn(BaseModel):
    services: list[str]


class GroupIn(BaseModel):
    name: str
    member_emails: list[str] = []


class OrgIn(BaseModel):
    name: str
    gpu_quota_total: int = Field(ge=0)
    billing_mode: str = Field(default="usage", pattern="^(usage|contract)$")
    admin_email: str


class EntitlementsIn(BaseModel):
    services: list[str]


class ModelIn(BaseModel):
    name: str = Field(min_length=2, max_length=64, pattern="^[a-z0-9][a-z0-9._-]*$")
    source: str = Field(default="uploaded", pattern="^(uploaded|fine_tuned)$")  # catalogue entries come from the seed only
    base_model: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=500)


class ModelVersionIn(BaseModel):
    artifact_uri: str = Field(min_length=3, max_length=500, pattern="^(s3://|hf://|mlflow-artifacts:/|runs:/|models:/)")
    kind: str = Field(default="full", pattern="^(full|lora)$")


class EndpointIn(BaseModel):
    name: str = Field(min_length=2, max_length=40, pattern="^[a-z0-9][a-z0-9-]*$")
    type: str = Field(default="dedicated", pattern="^(serverless|dedicated|batch)$")
    gpu_type: str | None = None
    gpus_per_replica: int = Field(default=1, ge=1, le=16)
    min_replicas: int = Field(default=1, ge=0, le=64)
    max_replicas: int = Field(default=1, ge=1, le=64)
    engine: str = Field(default="vllm", pattern="^(vllm|nim)$")
    routing: str | None = Field(default=None, pattern="^(direct|dynamo)$")  # chosen automatically when left out


class DeployIn(BaseModel):
    model_version_id: str
    strategy: str = Field(default="replace", pattern="^(replace|canary)$")
    traffic_percent: int | None = Field(default=None, ge=1, le=100)   # canary share; replace is always 100


class ApiKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    scopes: list[str] = Field(default=["inference"])


class ChatIn(BaseModel):
    endpoint_id: str
    messages: list[dict] = Field(min_length=1, max_length=50)
    max_tokens: int = Field(default=256, ge=1, le=4096)
    temperature: float = Field(default=0.7, ge=0, le=2)


class DatasetIn(BaseModel):
    name: str = Field(min_length=2, max_length=60, pattern="^[a-z0-9][a-z0-9._-]*$")
    # jsonl: chat SFT data; preference (DPO), prompts (RFT, distillation), text (continued pre-training) and
    # multimodal (vision-language SFT) are JSON Lines too, validated by app/services/datasets.py.
    format: str = Field(default="jsonl", pattern="^(jsonl|documents|preference|prompts|text|multimodal)$")
    # For `documents`: the uploaded file's name (.pdf, .docx, .txt, .md, .html, .csv, .json, .jsonl, or .zip of a
    # folder). It is converted to training text when the upload completes.
    filename: str | None = Field(default=None, max_length=255)
    # Leave out to get a pre-signed upload URL. To point to data already uploaded, give a URI under the project's own
    # prefix in the dataset bucket; other locations are refused so one tenant cannot read another's files.
    uri: str | None = Field(default=None, max_length=500)
    # The owner's classification of the data; read by the assistant when it suggests a region (docs/ASSISTANT.md).
    classification: str = Field(default="internal", pattern="^(public|internal|confidential|restricted)$")


class Hyperparams(BaseModel):
    model_config = {"extra": "forbid"}
    epochs: int = Field(default=3, ge=1, le=20)
    learning_rate: float = Field(default=2e-4, gt=0, le=1e-2)
    batch_size: int = Field(default=8, ge=1, le=256)
    lora_rank: int = Field(default=16, ge=1, le=256)
    lora_alpha: int = Field(default=32, ge=1, le=512)
    max_seq_length: int = Field(default=2048, ge=128, le=32768)
    max_steps: int = Field(default=0, ge=0, le=1_000_000)   # stop early (0: run all epochs); handy for a first try


class TrainingJobIn(BaseModel):
    base_model_version_id: str
    dataset_id: str
    output_model_name: str = Field(min_length=2, max_length=64, pattern="^[a-z0-9][a-z0-9._-]*$")
    method: str = Field(default="lora", pattern="^lora$")
    hyperparams: Hyperparams = Hyperparams()
    gpu_type: str
    gpu_count: int = Field(default=1, ge=1, le=64)


class EvaluationIn(BaseModel):
    model_version_id: str
    baseline_version_id: str | None = None   # defaults to the base the version was fine-tuned from, else the live version
    suite: str = Field(default="general", pattern="^(general|reasoning|truthfulness)$")
    max_regression: float | None = Field(default=None, ge=0, le=0.5)


class ProjectPatch(BaseModel):
    """Lifecycle settings (SPEC.md 5 and 8). Other project fields are changed through their own routes."""
    model_config = {"extra": "forbid"}
    require_eval_gate: bool | None = None
    auto_approve: bool | None = None
    default_eval_suite: str | None = Field(default=None, pattern="^(general|reasoning|truthfulness|none)$")
    max_regression: float | None = Field(default=None, ge=0, le=0.5)


class ProjectQuotaIn(BaseModel):
    model_config = {"extra": "forbid"}
    gpu_quota: int = Field(ge=0, le=100000)


class CollectIn(BaseModel):
    organisation_ids: list[str] | None = None
    start: datetime | None = Field(default=None, alias="from")
    end: datetime | None = Field(default=None, alias="to")


class BareMetalIn(BaseModel):
    name: str = Field(min_length=2, max_length=63, pattern="^[a-z0-9][a-z0-9-]*$")
    gpu_type: str = Field(pattern="^(H200|H100|B200)$")
    nodes: int = Field(ge=1, le=64)
    image_id: str | None = None                  # default: the platform's hardened Ubuntu image (programme B.4)
    term: str = Field(default="on_demand", pattern="^(on_demand|reserved|committed)$")   # B.8
    term_months: int = Field(default=0, ge=0, le=60)
    region: str | None = Field(default=None, max_length=32)   # a catalogue region; default the catalogue's default
