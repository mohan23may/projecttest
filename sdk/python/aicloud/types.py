"""Shapes of the main API objects, as TypedDicts (the SDK returns the JSON the API sends, typed for editors and
mypy). Fields the API may add later are allowed: these are `total=False` where the API leaves fields out."""
from __future__ import annotations

from typing import Any, Optional, TypedDict


class ProjectCluster(TypedDict):
    id: str
    name: str
    namespace: str


class Project(TypedDict):
    id: str
    name: str
    environment: str
    status: str
    gpu_quota: int
    monthly_budget: Optional[int]
    services: list[str]
    clusters: list[ProjectCluster]


class Route(TypedDict, total=False):
    model_version_id: str
    model_id: str
    model_name: str
    version: int
    kind: str
    traffic_percent: int
    role: str


class Endpoint(TypedDict, total=False):
    id: str
    project_id: str
    name: str
    type: str
    gpu_type: Optional[str]
    gpus_per_replica: int
    min_replicas: int
    max_replicas: int
    engine: str
    routing: Optional[str]
    status: str
    url: Optional[str]
    model: Optional[str]
    routes: list[Route]
    canary: Optional[dict[str, Any]]
    created_at: str
    created_by: str


class ApiKey(TypedDict, total=False):
    id: str
    name: str
    last_four: str
    scopes: list[str]
    created_at: str
    created_by: str
    revoked_at: Optional[str]
    secret: str            # only in the response to create; shown once, never stored by the platform


class BareMetalAllocation(TypedDict, total=False):
    id: str
    name: str
    gpu_type: str
    nodes: int
    gpus: int
    sku: str
    status: str
    image_id: str
    term: str
    term_months: int
    provisioning: str
    acceptance: str
    accepted_at: Optional[str]
    created_at: str
    created_by: str
    released_at: Optional[str]
    hosts: list[dict[str, Any]]


class Cluster(TypedDict, total=False):
    id: str
    name: str
    type: str
    shape: str
    sku_id: str
    gpu_type: str
    nodes: int
    gpus: int
    status: str
    version: str
    previous_version: Optional[str]
    region: str
    control_plane_region: str
    project_id: str
    created_by: str
    created_at: str
    deleted_at: Optional[str]


class Instance(TypedDict, total=False):
    id: str
    name: str
    sku_id: str
    kind: str
    pricing: str
    gpu_type: str
    gpus: float
    region: str
    status: str
    created_by: str
    launched_at: Optional[str]
    released_at: Optional[str]


class Sku(TypedDict, total=False):
    id: str
    product: str
    service_key: Optional[str]
    gpu_type: Optional[str]
    unit: str
    pricing: str
    billing_sku: str
    regions: list[str]
    list_price: str
    status: str


class Catalogue(TypedDict, total=False):
    version: str
    checksum: str
    currency: str
    skus: list[Sku]
    cluster_shapes: list[dict[str, Any]]
    kubernetes_versions: dict[str, Any]


class Model(TypedDict, total=False):
    id: str
    name: str
    source: str
    base_model: Optional[str]
    license: Optional[str]
    latest_version: Optional[dict[str, Any]]


class SlurmCluster(TypedDict, total=False):
    id: str
    name: str
    status: str
    gpu_type: str
    partitions: list[dict[str, Any]]
    login: dict[str, Any]


class SlurmJob(TypedDict, total=False):
    id: str
    name: str
    state: str
    partition: str
    nodes: int
    gpus_per_node: int


class Batch(TypedDict, total=False):
    id: str
    object: str
    status: str
    input_file_id: str
    output_file_id: Optional[str]
    error_file_id: Optional[str]
    request_counts: dict[str, int]
    created_at: int
    completed_at: Optional[int]
    expires_at: int


class ChatCompletion(TypedDict, total=False):
    id: str
    object: str
    created: int
    model: str
    choices: list[dict[str, Any]]
    usage: dict[str, int]
