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
