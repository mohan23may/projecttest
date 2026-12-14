# Sharon AI Console: Inference and LLMOps in one interface

Build specification, v1.0 draft, 8 December 2026.

**Read section 17 first.** It reconciles this specification with Rafay's published capabilities, Sharon AI's existing console and industry standards, and names one system of record for every object. Where an earlier section disagrees with section 17, section 17 wins. Sections 16.6 and 16.8 have been edited to match. Section 15 (organisations, projects, services and access) is new and takes precedence where it differs from sections 5, 6 and 9. Independent working draft, not a Sharon AI document.

This file is written to be handed to a coding agent or an engineering team. It specifies one web console and one API that cover the LLMOps stack (project document section 3.7) and the inference stack (section 3.6). The design canvas "Sharon AI Console: Inference and LLMOps in one interface" shows the two reference screens.

## 1. Goal

A customer can take a model from dataset to live endpoint without leaving one console:

1. Upload or point to a dataset.
2. Run a fine-tuning job.
3. Evaluate the result against a baseline.
4. Register the result as a model version.
5. Deploy that version to an endpoint.
6. See tokens, latency and cost, on one invoice.

Steps 1 to 3 are LLMOps. Steps 5 and 6 are inference. Step 4, the **model registry**, is the join. Every screen and every API call hangs off a model version.

## 2. Design principle: one record, two halves

| Rule | Meaning |
|---|---|
| The model version is the shared object | A fine-tuning job produces one. An endpoint serves one. Nothing is deployed that is not registered. |
| One identity | One tenant, project and user model for both halves (Keycloak). |
| One usage ledger | Training GPU-seconds and inference tokens are written as the same event type to one ledger. |
| Adapters, not direct calls | The API talks to MLflow, the job runner and the serving layer through interfaces. Each interface has a mock, so the console runs on a laptop. |
| Catalogue models are registry entries too | A hosted open model is a model with `source = catalogue`. The deploy flow is identical. |

## 3. Architecture

```
Browser (Next.js console)
        |
        v
Console API (FastAPI)  --->  PostgreSQL (tenants, projects, models, jobs, endpoints, usage)
        |
        +-- RegistryAdapter    -> MLflow Model Registry
        +-- TrainingAdapter    -> Kubernetes Job (Kubeflow Trainer or plain Job) running PEFT
        +-- EvalAdapter        -> Kubernetes Job running lm-evaluation-harness
        +-- ServingAdapter     -> Rafay Token Factory (default) | KServe + vLLM (fallback) | Mock
        +-- GatewayAdapter     -> Rafay Token Router (default) | LiteLLM (fallback) | Mock
        +-- StorageAdapter     -> S3-compatible bucket (VAST)
        +-- MeteringAdapter    -> usage ledger table; Prometheus for live metrics
        +-- IdentityAdapter    -> Keycloak (OIDC)
```

Customer inference traffic does **not** pass through the Console API. It goes to the gateway, which reads the endpoint and API-key records the Console API wrote.

## 4. Technology choices

| Layer | Choice | Notes |
|---|---|---|
| Frontend | Next.js (App Router), TypeScript, Tailwind | Server components for lists; client components for forms |
| API | FastAPI, Python 3.12, Pydantic v2, SQLAlchemy 2, Alembic | OpenAPI document is generated and is the contract |
| Database | PostgreSQL 16 | ClickHouse can replace the usage table later |
| Auth | Keycloak, OIDC, JWT with `tenant_id` and `project_id` claims | Mock issuer for local development |
| Registry | MLflow | One registered model per console model |
| Fine-tuning | Hugging Face Transformers and PEFT in a container | LoRA first |
| Evaluation | lm-evaluation-harness in a container | Custom task files per tenant later |
| Serving | vLLM, deployed through the ServingAdapter | LoRA adapters loaded on a shared base where possible |
| Jobs | Kubernetes Jobs; Kueue for queueing | |
| Local development | Docker Compose: Postgres, Keycloak, MLflow, MinIO, API, web | All adapters default to `mock` |

Rafay's Token Factory and Token Router APIs are not public. Implement `RafayServingAdapter` and `RafayGatewayAdapter` as stubs that raise `NotImplementedError`, and build against the mock and the KServe fallback until Rafay supplies its API reference.

## 5. Data model

All tables carry `id` (UUID), `tenant_id`, `project_id`, `created_at`, `created_by`. Every query filters on `tenant_id`.

| Table | Key fields |
|---|---|
| `projects` | `name` |
| `datasets` | `name`, `uri`, `format` (jsonl), `rows`, `size_bytes`, `status` |
| `models` | `name`, `source` (`catalogue` \| `fine_tuned` \| `uploaded`), `base_model`, `mlflow_name` |
| `model_versions` | `model_id`, `version` (int), `artifact_uri`, `kind` (`full` \| `lora`), `stage`, `job_id`, `eval_id` |
| `training_jobs` | `model_id`, `dataset_id`, `base_model`, `method` (`lora`), `hyperparams` (JSON), `gpu_type`, `gpu_count`, `status`, `started_at`, `finished_at`, `gpu_seconds` |
| `evaluations` | `model_version_id`, `baseline_version_id`, `suite`, `status`, `results` (JSON), `gate_passed` (bool) |
| `endpoints` | `name`, `type` (`serverless` \| `dedicated` \| `batch`), `gpu_type`, `min_replicas`, `max_replicas`, `status`, `url` |
| `endpoint_routes` | `endpoint_id`, `model_version_id`, `traffic_percent` |
| `api_keys` | `name`, `hash`, `last_four`, `scopes`, `revoked_at` |
| `usage_events` | `kind` (`tokens_in`, `tokens_cached`, `tokens_out`, `gpu_seconds_train`, `gpu_seconds_serve`), `quantity`, `resource_id`, `sku`, `ts` |

### Model version stages

```
candidate --(evaluation passes)--> approved --(deploy)--> canary --(promote)--> live --> archived
     \--(evaluation fails)--> rejected                         \--(rollback)--> approved
```

- A version may be deployed only from `approved`. A project setting `require_eval_gate` (default true) controls this.
- Only one version per endpoint is `live` at 100%. A canary adds a second route at a lower percentage.

## 6. API

Base path `/v1`. JSON. Bearer token. Errors use `{ "error": { "code", "message" } }`. Lists are paged with `limit` and `cursor`.

| Method and path | Purpose |
|---|---|
| `GET /projects`, `POST /projects` | Projects |
| `GET /datasets`, `POST /datasets` | Register a dataset; returns a pre-signed upload URL |
| `GET /models`, `POST /models`, `GET /models/{id}` | Models |
| `GET /models/{id}/versions`, `GET /model-versions/{id}` | Versions with lineage (dataset, job, evaluation, endpoints) |
| `POST /training-jobs`, `GET /training-jobs/{id}`, `POST /training-jobs/{id}/cancel` | Fine-tuning |
| `GET /training-jobs/{id}/logs` | Server-sent events |
| `POST /evaluations`, `GET /evaluations/{id}` | Evaluation against a baseline |
| `POST /model-versions/{id}/approve`, `/reject`, `/archive` | Stage changes |
| `GET /endpoints`, `POST /endpoints`, `GET /endpoints/{id}`, `DELETE /endpoints/{id}` | Endpoints |
| `POST /endpoints/{id}/deploy` | Body: `model_version_id`, `strategy` (`canary` \| `replace`), `traffic_percent` |
| `POST /endpoints/{id}/promote`, `/rollback` | Finish or undo a canary |
| `GET /endpoints/{id}/metrics` | Tokens per second, time to first token, error rate, replicas |
| `GET /api-keys`, `POST /api-keys`, `DELETE /api-keys/{id}` | Keys; the secret is shown once |
| `GET /usage?group_by=sku&from=&to=` | Usage and estimated cost |
| `POST /playground/chat` | Proxies one request to an endpoint for the playground |

The inference API itself is OpenAI-compatible and served by the gateway at a separate host: `POST /v1/chat/completions`, `/v1/completions`, `/v1/embeddings`, `/v1/batches`.

## 7. Adapter interfaces

Define each as a Python `Protocol` in `api/adapters/`. Select the implementation with an environment variable.

```python
class TrainingAdapter(Protocol):
    def submit(self, job: TrainingJobSpec) -> str: ...        # returns external id
    def status(self, external_id: str) -> JobStatus: ...
    def cancel(self, external_id: str) -> None: ...
    def logs(self, external_id: str) -> Iterator[str]: ...

class RegistryAdapter(Protocol):
    def create_model(self, name: str) -> None: ...
    def register_version(self, name: str, artifact_uri: str, tags: dict) -> int: ...
    def set_stage(self, name: str, version: int, stage: str) -> None: ...

class ServingAdapter(Protocol):
    def create_endpoint(self, spec: EndpointSpec) -> str: ...
    def set_routes(self, external_id: str, routes: list[Route]) -> None: ...
    def status(self, external_id: str) -> EndpointStatus: ...
    def delete(self, external_id: str) -> None: ...

class GatewayAdapter(Protocol):
    def upsert_key(self, key_hash: str, tenant_id: str, scopes: list[str]) -> None: ...
    def revoke_key(self, key_hash: str) -> None: ...
    def publish_endpoint(self, endpoint_id: str, url: str, model_name: str) -> None: ...

class MeteringAdapter(Protocol):
    def record(self, event: UsageEvent) -> None: ...
    def endpoint_metrics(self, endpoint_id: str, window: str) -> Metrics: ...
```

| Variable | Values | Default |
|---|---|---|
| `TRAINING_ADAPTER` | `mock`, `k8s` | `mock` |
| `REGISTRY_ADAPTER` | `mock`, `mlflow` | `mlflow` |
| `SERVING_ADAPTER` | `mock`, `kserve`, `rafay` | `mock` |
| `GATEWAY_ADAPTER` | `mock`, `litellm`, `rafay` | `mock` |
| `IDENTITY_ISSUER` | Keycloak realm URL | local Keycloak |

The mock training adapter advances a job from `queued` to `running` to `succeeded` on a timer and writes a small placeholder artifact, so the whole flow can be demonstrated without GPUs.

## 8. The integration points between LLMOps and inference

These are the places where the two halves meet. Build and test them first.

| # | Event | What the API does |
|---|---|---|
| 1 | Training job succeeds | Registers a `model_version` (`candidate`) through the RegistryAdapter with the artifact location, job and dataset as lineage. Starts the default evaluation if the project has one. |
| 2 | Evaluation finishes | Stores results. Sets `gate_passed`. If passed and `auto_approve` is on, moves the version to `approved`. |
| 3 | Deploy is requested | Checks the stage. For a LoRA version, asks the ServingAdapter to load the adapter on a deployment of the base model. Writes `endpoint_routes`. Publishes the endpoint to the gateway. |
| 4 | Canary is promoted | Sets the new version's route to 100, removes the old route, moves stages (`live`, and the previous one to `approved`). |
| 5 | Requests are served | The gateway emits token counts per key and endpoint. The MeteringAdapter writes `usage_events` with the model version's SKU. |
| 6 | A training job runs | The TrainingAdapter reports GPU-seconds. The same ledger receives a `gpu_seconds_train` event. |
| 7 | Production data returns | Optional, later: sampled, consented request logs can be exported to a dataset to start the next fine-tuning job. Off by default; prompts are not retained unless the tenant turns this on. |

## 9. Console routes and screens

| Route | Screen | Main components |
|---|---|---|
| `/` | Home | Lifecycle strip (six stages), recent jobs, endpoints, usage tiles |
| `/models` | Models | Table with source, latest version, stage, serving status |
| `/models/[id]` | Model page | Lineage strip, versions table, evaluation comparison, deploy panel |
| `/datasets` | Datasets | Upload, validation result, row count |
| `/jobs`, `/jobs/new`, `/jobs/[id]` | Fine-tuning | Form (base model, dataset, method, GPUs), live log, loss chart |
| `/evaluations/[id]` | Evaluation | Scores against the baseline, gate result |
| `/endpoints`, `/endpoints/[id]` | Endpoints | Routes and traffic split, metrics, promote and rollback |
| `/playground` | Playground | Endpoint picker, chat, parameters, code sample |
| `/batch` | Batch | Submit a file, status, download |
| `/keys` | API keys | Create, copy once, revoke |
| `/usage` | Usage and billing | By SKU, by endpoint, by job; export |

Navigation groups, in this order: Home; Build (Models, Datasets, Fine-tuning jobs, Evaluations); Serve (Endpoints, Playground, Batch, API keys); Account (Usage and billing, Monitoring).

Visual tokens used in the canvas: ink `#0B2A3C`, teal `#0B5F5B`, ground `#F3F6F7`, card border `#D5DEE2`, body text `#14232B`, secondary text `#44545C`. Fonts: Space Grotesk for headings, Inter for body.

## 10. Repository layout

```
console/
  web/                 Next.js app
    app/               routes from section 9
    components/        LifecycleStrip, LineageStrip, VersionsTable, DeployPanel, UsageTiles
    lib/api.ts         typed client generated from openapi.json
  api/
    main.py
    routers/           one file per resource in section 6
    models/            SQLAlchemy models
    schemas/           Pydantic schemas
    services/          lifecycle.py holds the stage machine and the section 8 handlers
    adapters/          protocols plus mock, mlflow, k8s, kserve, litellm, rafay
    workers/           reconciler.py polls adapters and applies section 8 events
    migrations/
  jobs/
    finetune/          Dockerfile and train.py (Transformers and PEFT)
    evaluate/          Dockerfile and eval.py (lm-evaluation-harness)
  deploy/
    docker-compose.yml
    helm/
  tests/
```

## 11. Build order

| Phase | Deliver | Done when |
|---|---|---|
| 0 | Repository, Docker Compose, auth with mock issuer, projects | A signed-in user sees an empty home page |
| 1 | Models, versions, MLflow adapter, catalogue seed | A catalogue model appears on `/models` |
| 2 | Endpoints, deploy, API keys with mock serving and gateway | A catalogue model deploys and the playground returns a mock reply |
| 3 | Datasets and fine-tuning with the mock training adapter | A job finishes and a candidate version appears with lineage |
| 4 | Evaluation and the stage machine | A version cannot deploy until it passes; canary, promote and rollback work |
| 5 | Usage ledger and the usage page | Training and serving usage appear under one project total |
| 6 | Real adapters: `k8s` training, `kserve` serving, `litellm` gateway | The same flow runs on a cluster with one GPU node |
| 7 | Rafay adapters | Blocked until Rafay provides its API reference |

## 12. Acceptance tests

Write these as end-to-end tests against Docker Compose with mock adapters.

1. A user in tenant A cannot read any object in tenant B (every list and get route).
2. A training job that succeeds creates exactly one model version with `job_id` and `dataset_id` set.
3. A version in `candidate` cannot be deployed when `require_eval_gate` is true.
4. A canary deploy creates two routes whose percentages total 100.
5. Promote leaves one route at 100 and moves the previous version to `approved`.
6. Rollback restores the previous route at 100.
7. Deleting an endpoint revokes its gateway publication.
8. A revoked API key is rejected by the gateway mock.
9. Token usage and training GPU-seconds for one project appear in one `/usage` response.
10. The OpenAPI document matches the typed client used by the web app (generated in CI; a diff fails the build).

## 13. Non-functional requirements

- Tenant isolation is enforced in the data layer, not only in routes.
- Secrets are never returned after creation; API keys are stored hashed.
- Prompts and outputs are not stored by the console. The playground proxies and discards.
- Every state change writes an audit record: who, what, when, before and after.
- All services emit OpenTelemetry traces and Prometheus metrics.
- Pages meet WCAG 2.1 AA contrast and are usable by keyboard.

## 14. Open points to confirm before building against real systems

| Point | Who can answer |
|---|---|
| Rafay Token Factory and Token Router API surface, and whether they support loading LoRA adapters per tenant | Rafay |
| Whether Sharon AI's existing AI Studio already provides any of these screens | Sharon AI product team |
| Which billing platform consumes the usage ledger | Sharon AI finance and platform teams |
| Identity provider in production and the claim names for tenant and project | Platform team |
| Base models licensed for fine-tuning and serving to customers | Legal |
| GPU types and quotas available to training jobs against serving | Capacity planning |

## 15. Organisations, projects, services and access

This section defines where a project comes from and how services and access are assigned. It matches the canvas screens "Projects", "Admin: projects and access" and "Platform home".

### 15.1 Concepts

| Object | What it is | Who creates it |
|---|---|---|
| Organisation | One customer (the tenant). Holds the contract, users, groups and total quota | Sharon AI operations, at onboarding |
| Entitlement | A service switched on for an organisation, with its plan | Sharon AI operations, from the contract |
| Project | A workspace for one team or application. Clusters are attached to it; models, endpoints, API keys, usage and budget belong to it | Organisation admin |
| Project service | An entitled service enabled in one project | Organisation admin or project admin |
| Cluster | A Kubernetes or Slurm cluster managed through Rafay. Attached to one or more projects | Created from the console; provisioned by Rafay |
| Group | A set of users, normally mapped from the customer's identity provider | Synced from single sign-on, or created by an admin |
| Role binding | A group or service account given a role on a project | Organisation admin or project admin |
| Service account | A non-human identity that holds API keys | Project admin |

Project names in the canvas such as "clinical-ai-prod" are sample data. Nothing is predefined: an organisation starts with no projects, and the first sign-in by an organisation admin lands on the Projects screen with the "New project" form.

### 15.2 How a project is created

The "New project" form has four parts. The API runs them as one operation.

1. **Name and environment.** `name` (unique in the organisation), `environment` (`production` | `development` | `sandbox`).
2. **Compute.** One of: attach an existing cluster, create a new Kubernetes cluster, create a new Slurm cluster, or none (serverless only). Plus `gpu_quota` and `monthly_budget`.
3. **Services.** A subset of the organisation's entitlements.
4. **Access.** One or more `(group, role)` pairs.

`POST /v1/projects` then does the following, in order. Each step is idempotent and recorded, so a failed create can be retried.

| Step | Console API | OrchestrationAdapter (Rafay) |
|---|---|---|
| 1 | Check the caller is an organisation admin | |
| 2 | Check every requested service is entitled | |
| 3 | Check `gpu_quota` fits the organisation's free quota | |
| 4 | Insert `projects` row with status `provisioning` | `create_project(org, name)` |
| 5 | Attach or create the cluster | `attach_cluster` or `create_cluster(type, gpu_type, nodes)` |
| 6 | Insert `project_services` rows | `publish_skus(project, services)` |
| 7 | Apply quota | `set_quota(project, gpu_quota)` |
| 8 | Insert `role_bindings` rows | `bind_group(project, group, rafay_role)` |
| 9 | Set status `active`; write audit record | |

A project with no cluster skips step 5. It can call serverless endpoints and use the playground only.

### 15.3 Roles

| Role | Can do |
|---|---|
| Organisation admin | Everything in the organisation: projects, entitlement requests, groups, single sign-on, billing |
| Project admin | Members, quota within the project's allocation, API keys, services in the project |
| Developer | Create and change clusters' workloads, jobs, models, endpoints; create API keys for themselves |
| Inference user | Call endpoints and use the playground; no create or deploy |
| Viewer | Read only |

A role binding may carry an optional `services` list that narrows it to some of the project's services.

### 15.4 Permission check

Every API request is checked in this order. The first failure returns 403 with a reason code.

1. The token's organisation matches the resource's organisation.
2. The service the route belongs to is entitled for the organisation (`service_not_in_plan`).
3. The service is enabled in the project (`service_not_enabled`).
4. The caller, through a group or service account, has a role on the project that allows the action (`role_not_allowed`).
5. For create actions, the project has quota and budget left (`quota_exceeded`, `budget_exceeded`).

The console calls `GET /v1/me/access?project_id=` once per project switch. The response lists the services and actions allowed, and the menu is built from it: an allowed service is shown, an entitled but not enabled service is shown with "Enable in project", and a service not in the plan is shown with "Request access".

### 15.5 Data model additions

| Table | Key fields |
|---|---|
| `organisations` | `name`, `rafay_org_id`, `gpu_quota_total`, `sso_config` |
| `services` | `key` (`k8s`, `slurm`, `gpu_instances`, `jobs`, `workspaces`, `models`, `inference`, `serverless`, `bare_metal`, `observability`, `security`), `layer`, `screens` (`rafay_white_label` \| `sharon_built`) |
| `entitlements` | `organisation_id`, `service_key`, `plan`, `status`, `starts_at`, `ends_at` |
| `projects` | `organisation_id`, `name`, `environment`, `status`, `gpu_quota`, `monthly_budget`, `rafay_project_id` |
| `project_services` | `project_id`, `service_key` |
| `clusters` | `organisation_id`, `name`, `type` (`kubernetes` \| `slurm`), `gpu_type`, `gpu_count`, `status`, `rafay_cluster_id` |
| `project_clusters` | `project_id`, `cluster_id`, `namespace` |
| `groups` | `organisation_id`, `name`, `external_id` (from the identity provider) |
| `service_accounts` | `project_id`, `name` |
| `role_bindings` | `project_id`, `principal_type` (`group` \| `service_account` \| `user`), `principal_id`, `role`, `services` (optional list) |
| `access_requests` | `organisation_id`, `service_key` or `quota`, `requested_by`, `status` |

All resource tables in section 5 keep `project_id`; `tenant_id` there means `organisation_id`.

### 15.6 API additions

| Method and path | Purpose |
|---|---|
| `GET /organisation`, `GET /organisation/entitlements` | Organisation, its services and plans |
| `GET /projects`, `POST /projects`, `GET /projects/{id}`, `PATCH /projects/{id}`, `DELETE /projects/{id}` | Projects; `POST` runs the sequence in 15.2 |
| `PUT /projects/{id}/services` | Enable or disable services in a project |
| `GET /clusters`, `POST /clusters`, `POST /projects/{id}/clusters` | List, create, attach |
| `GET /groups`, `POST /groups` | Groups |
| `GET /projects/{id}/role-bindings`, `POST`, `DELETE` | Grant and revoke access |
| `POST /projects/{id}/service-accounts` | Service accounts |
| `GET /me/access?project_id=` | What the caller may see and do |
| `POST /access-requests` | Ask for a service not in the plan, or for more quota |
| `POST /internal/organisations`, `PUT /internal/organisations/{id}/entitlements` | Sharon AI operations only: onboard a customer and set its services |

### 15.7 Adapter addition

```python
class OrchestrationAdapter(Protocol):
    def create_org(self, name: str) -> str: ...
    def create_project(self, org_id: str, name: str) -> str: ...
    def create_cluster(self, org_id: str, spec: ClusterSpec) -> str: ...
    def attach_cluster(self, project_id: str, cluster_id: str, namespace: str) -> None: ...
    def publish_skus(self, project_id: str, service_keys: list[str]) -> None: ...
    def set_quota(self, project_id: str, gpus: int) -> None: ...
    def bind_group(self, project_id: str, group: str, role: str) -> None: ...
    def cluster_status(self, cluster_id: str) -> ClusterStatus: ...
```

`ORCHESTRATION_ADAPTER` takes `mock` (default) or `rafay`. The Rafay implementation waits on Rafay's API reference, as in section 4. The mock creates records and moves a cluster from `provisioning` to `ready` on a timer.

### 15.8 Screens and routes

| Route | Screen | Notes |
|---|---|---|
| `/projects` | Projects | List and "New project" form. Landing page when the user has no project selected |
| `/p/[project]` | Platform home | Two entry paths, service cards, clusters |
| `/p/[project]/...` | All routes in section 9 | Section 9 routes move under the project prefix |
| `/admin/access` | Projects and access | Projects table, organisation services, grant form, sign-in and groups |
| `/admin/requests` | Access requests | Service and quota requests |

The project switcher in the menu changes the `[project]` segment and refetches `/me/access`. Screens for services tagged `rafay_white_label` open the white-labelled Rafay portal with single sign-on, in the same project; screens tagged `sharon_built` are built in this repository.

### 15.9 Build order changes

Insert before phase 1 in section 11:

| Phase | Deliver | Done when |
|---|---|---|
| 0a | Organisations, entitlements, internal onboarding routes | An operator can create an organisation with three services |
| 0b | Projects, clusters (mock), project services, groups, role bindings, `/me/access` | An organisation admin creates a project with a cluster, two services and two groups, and a user in each group sees a different menu |

### 15.10 Acceptance tests to add

11. A project cannot enable a service the organisation is not entitled to.
12. Project GPU quotas cannot total more than the organisation quota.
13. An inference user can call an endpoint and cannot create one.
14. A user with no role on a project receives 403 on every route under it and does not see it in the switcher.
15. Removing a service from a project hides its menu item and returns `service_not_enabled` from its routes, without deleting its resources.
16. A failed project create (adapter error at step 5) leaves the project in `provisioning` and a retry completes it without duplicates.
17. Deleting a role binding removes the matching binding through the OrchestrationAdapter.

## 16. One control plane: service packages, telemetry, metering and cost

### 16.1 Planes

| Plane | What it holds | Built from |
|---|---|---|
| Customer entry | Console, API, CLI | This repository |
| Control plane | Identity, entitlements, projects and quota, lifecycle services, metering and rating, audit | This repository (section 15), Keycloak, PostgreSQL |
| Service planes | Bare metal, AI platform, AI workloads, AI inference | Rafay, NVIDIA and open-source components, reached through adapters |
| Telemetry plane | Metrics, logs, traces, usage events, dashboards | DCGM exporter, Prometheus, Loki, OpenTelemetry Collector, Grafana, ClickHouse |
| Infrastructure | GPU servers, network, storage, facility | Existing |

There is exactly one control plane. A service plane never stores users, entitlements, quota or prices of its own; it receives them from the control plane through its adapter.

### 16.2 Service packages

A customer buys one or more packages. A package is a set of `services.key` values (section 15.5) that operations switch on as entitlements.

| Package | Service keys | What the customer gets | Billed in |
|---|---|---|---|
| Bare metal | `bare_metal` | Whole GPU servers, full control of the operating system | Node-hours |
| AI platform | `k8s`, `slurm`, `gpu_instances` | Managed Kubernetes, managed Slurm, GPU instances | GPU-hours |
| AI workloads | `jobs`, `workspaces`, `models` | Training and batch jobs, notebooks, fine-tuning, evaluation, registry | GPU-seconds per job |
| AI inference | `inference`, `serverless` | Dedicated endpoints, serverless tokens, batch | Tokens; GPU-seconds for dedicated |

`observability` and `security` are included with every package. Packages stack: AI workloads and AI inference both need compute, which comes either from the customer's own AI platform clusters or from Sharon AI-run shared pools (serverless).

### 16.3 Inference serving topology

| Case | Stack |
|---|---|
| One replica on one node | Gateway, then vLLM |
| Several replicas, or a model spread over several nodes | Gateway, then NVIDIA Dynamo (router), then vLLM on each node |
| Vendor-supported container needed | NIM in place of vLLM in either case |

Dynamo is a routing and coordination layer, not an engine: it always has an engine such as vLLM beneath it. `endpoints` gains `engine` (`vllm` | `nim`) and `routing` (`direct` | `dynamo`). The ServingAdapter sets `routing = dynamo` automatically when `max_replicas > 1` or the model needs more than one node, unless the caller overrides it.

### 16.4 Telemetry pipeline

| Signal | Source | Collected by | Stored in | Used for |
|---|---|---|---|---|
| GPU utilisation, memory, temperature, power, errors | DCGM exporter on every GPU node | Prometheus | Prometheus (long-term store later) | Health, utilisation, capacity |
| Tokens in, cached and out; time to first token; queue depth | vLLM and Dynamo metrics endpoints | Prometheus | Prometheus | Endpoint dashboards, autoscaling |
| Requests, tokens per API key, errors | Gateway | OpenTelemetry Collector | ClickHouse (usage events) | Billing, per-tenant usage |
| Job start, stop, GPUs allocated | Kueue, Slurm accounting | Reconciler worker | ClickHouse (usage events) | Billing for jobs |
| Cluster and instance lifecycle | OrchestrationAdapter events | Reconciler worker | ClickHouse (usage events) | Billing for platform and bare metal |
| Logs | Pods, nodes | OpenTelemetry Collector | Loki | Troubleshooting |
| Traces | Console API, gateway | OpenTelemetry Collector | Tempo | Latency analysis |

Rules:

- Every metric and event carries `organisation_id`, `project_id`, `service_key` and `resource_id` as labels. The gateway and the adapters add them; customers cannot set them.
- **Billing never reads Prometheus.** Prometheus is sampled and can lose data. Invoices are built only from usage events, which are written once, with an idempotency key.
- **Bare metal is the exception for GPU metrics.** The customer controls the operating system, so DCGM runs only if they install the agent. By default the control plane sees out-of-band data only: power state, hardware health from the management controller, and network counters from the switch or DPU. Bare metal is billed on allocation time, not on utilisation.

### 16.5 Grafana

| Audience | Dashboards | Access |
|---|---|---|
| Sharon AI operations | Fleet: GPU health, utilisation by pool, tokens and revenue per GPU-hour, queue wait, errors | Internal Grafana organisation |
| Customer | Per project: GPU utilisation, endpoint latency and tokens, job history, spend against budget | Embedded panels in the console's Monitoring page, filtered by `project_id` from the user's token |

Customers never query Prometheus directly. The Console API proxies Grafana with a fixed `organisation_id` and `project_id` filter injected server-side.

### 16.6 Metering and rating

Usage event (extends `usage_events` in section 5):

| Field | Meaning |
|---|---|
| `event_id` | Idempotency key |
| `organisation_id`, `project_id`, `service_key`, `resource_id` | Who and what |
| `meter` | `node_seconds`, `gpu_seconds`, `input_tokens`, `cache_read_input_tokens`, `output_tokens`, `storage_gb_hours` (token names follow the OpenTelemetry GenAI conventions, section 17.4) |
| `quantity`, `sku`, `ts_start`, `ts_end` | How much, of which priced item, when |

| Table | Key fields |
|---|---|
| `price_cache` | Read-only copy of SKU prices from the billing platform and Rafay: `sku`, `meter`, `unit_price`, `currency`, `valid_from`, `valid_to`, optional `organisation_id` |
| `rated_usage` | Read-only copy of rated lines from the billing platform: `event_id`, `amount`, `sku` |
| `budgets` | `project_id`, `monthly_cap`, `alert_thresholds` |

The console does not rate usage. The billing platform applies prices and produces invoices (section 17.2). A sync worker copies prices and rated lines into the two tables above so `GET /v1/usage` can show amounts. With `BILLING_ADAPTER=mock`, the mock computes `amount = quantity x unit_price` so the flow can be demonstrated locally. Budget alerts fire at the thresholds; at 100% new create actions return `budget_exceeded` (section 15.4) while running resources continue.

### 16.7 Cost and unit economics (internal)

These are operator views, not shown to customers.

| Measure | Formula | Source |
|---|---|---|
| Allocated utilisation | GPU-hours sold / GPU-hours available | Usage events, inventory |
| Actual utilisation | Mean DCGM GPU utilisation over allocated GPUs | Prometheus |
| Tokens per GPU-hour | Tokens out / GPU-hours serving, per model and GPU type | Usage events |
| Revenue per GPU-hour | Rated amount / GPU-hours, per service | `rated_usage` |
| Cost per GPU-hour | (Depreciation + power + facility + licences + support) / GPU-hours available | `gpu_cost_model` table, maintained by Finance |
| Margin per service | Revenue per GPU-hour less cost per GPU-hour | Derived |
| Cost per million tokens | Cost per GPU-hour / (tokens per GPU-hour / 1,000,000) | Derived |

`gpu_cost_model` holds one row per GPU type and site with the cost inputs. Finance owns the values; none are set in this specification.

The placement decision follows from these: a pool serves whichever use earns more per GPU-hour, and unsold capacity is offered to serverless, batch and background tiers.

### 16.8 API additions

| Method and path | Purpose |
|---|---|
| `GET /projects/{id}/metrics?panel=` | Proxied Grafana panel data for the Monitoring page |
| `GET /usage`, `GET /usage/export` | Rated usage by project, service, SKU and day |
| `GET /projects/{id}/budget`, `PUT /projects/{id}/budget` | Budget cap and alerts |
| `GET /internal/unit-economics?group_by=service|pool|model` | Operator view of 16.7 |
| `PUT /internal/gpu-cost-model` | Cost inputs. Prices are set in the billing platform, not here |

### 16.9 Build order and tests

Add after phase 5 in section 11:

| Phase | Deliver | Done when |
|---|---|---|
| 5a | Usage event ingestion from gateway, jobs and orchestration mocks; rating worker; rate cards | One project shows node, GPU and token usage with amounts |
| 5b | DCGM exporter and Prometheus in the compose file (a mock exporter locally); embedded Grafana panels | The Monitoring page shows GPU utilisation for one project only |
| 5c | Unit-economics view | Operators see tokens and revenue per GPU-hour by pool |

Acceptance tests to add:

18. Replaying the same usage event twice produces one `rated_usage` row.
19. A user cannot obtain another project's metrics by changing a query parameter.
20. An endpoint with `max_replicas > 1` is created with `routing = dynamo`; with one replica, `direct`.
21. A bare-metal allocation produces `node_seconds` events with no dependency on DCGM data.
22. A contract price for one organisation, synced from the billing platform, is shown for that organisation only.
23. At 100% of budget, creating an endpoint returns `budget_exceeded` and existing endpoints keep serving.

## 17. Reconciliation: one version

Sources compared on 8 December 2026: Rafay's public documentation and product pages, Sharon AI's public product pages and filings, the FinOps FOCUS specification, and the OpenTelemetry GenAI semantic conventions. Rafay's exact API routes and Sharon AI's internal billing system were not available, so items marked "confirm" must be checked with those teams.

### 17.1 What already exists

| Source | What it already provides |
|---|---|
| Rafay platform | Orgs as tenants; projects and workspaces; role-based access; SKU Studio (PaaS Studio) to define compute and service profiles with rate cards and publish them to a customer org; a self-service Developer Hub with notebooks, inference endpoints and AI/ML jobs; an operations console; white-label or API-embedded use |
| Rafay usage metering | Usage Metering and Billing Metrics APIs that return usage by org, SKU, instance and duration; SKU-based and dimension-based pricing; aggregation can lag by up to an hour |
| Rafay Token Factory and Token Router | Model endpoints, API keys, token counting at the gateway, pricing, quotas, per-tenant, per-team and per-key budgets, usage dashboards |
| Billing platforms integrated with Rafay | Monetize360, Solvimon and Amdocs. In the Solvimon pattern the billing platform owns rate cards and invoices and pushes rate cards back into Rafay so entitlements and spend caps stay in step |
| Sharon AI today | Sharon AI Cloud (self-provisioned GPU compute, launched February 2025), AI Studio (notebooks, tuned frameworks, open models), a public API, per GPU-hour list prices, and large contracts that bill when the customer accepts each cluster |

### 17.2 System of record

One owner per object. The console never keeps a second master copy.

| Object | System of record | Console's role | Change to this specification |
|---|---|---|---|
| Customer organisation | Rafay org | Mirror with `rafay_org_id`; create through the OrchestrationAdapter | None |
| Project | Rafay project | Create, list, switch | None |
| Service catalogue and SKUs | Rafay SKU Studio | Read and group SKUs into the four packages | `services` becomes a mapping from Rafay SKUs to console service keys |
| Entitlement | A SKU published to an org in Rafay | Read; request changes | `entitlements` becomes a cache refreshed from Rafay; the internal write route calls Rafay |
| Users, groups, single sign-on | Identity provider through Keycloak, synced to Rafay roles | Grant screen writes both | Confirm whether Rafay or Keycloak is the first hop for sign-in |
| GPU quota | Rafay project quota | Set through the adapter; display | None |
| API keys | Rafay Token Factory | Create and revoke through the GatewayAdapter | `api_keys` holds only name, last four and Rafay id |
| Token usage | Rafay Token Factory | Read through the MeteringAdapter | The console does not count tokens itself |
| Compute usage (GPU, node, instance hours) | Rafay Usage Metering API | Read through the MeteringAdapter | The console does not derive usage from job or cluster events |
| Prices and rate cards | Billing platform, pushed to Rafay | Read-only display | Rating worker and rate-card write route removed (done in 16.6 and 16.8) |
| Budgets and spend caps | Token Router budgets for tokens; billing platform for the account | Set through adapters; display | `budgets` holds the requested value and the external ids |
| Rating, invoices, payments, tax | Billing platform | Link out; show rated lines | New `BillingAdapter` |
| Model registry, fine-tuning jobs, evaluations, version stages | This console (MLflow underneath) | Owns | None. Confirm first whether Rafay service SKUs for fine-tuning are to be used instead |
| Endpoint rollout (canary, promote, rollback) | This console, executed through Token Factory | Owns the workflow | Confirm Token Factory supports weighted routes |
| GPU and endpoint metrics | Prometheus (DCGM, vLLM, Dynamo) | Embed Grafana panels | None |
| Cost inputs and unit economics | This console, values from Finance | Owns | None |
| Bare metal lifecycle | Rafay bare-metal workflows or NVIDIA tooling (Project B decision) | Order, show status | Confirm which |

### 17.3 What the console still builds

After reconciliation the build is smaller. The console is:

1. One menu and one sign-in over Rafay's white-labelled screens and Sharon AI's own screens.
2. The four packages as a grouping of Rafay SKUs.
3. The projects and access screens, writing through to Rafay.
4. The model lifecycle: datasets, fine-tuning, evaluation, registry, deploy, canary.
5. A single usage and cost view that reads Rafay and the billing platform.
6. Embedded monitoring.
7. The internal unit-economics view.

It does not build: tenant isolation, SKU management, token counting, usage aggregation, rating, invoicing or key management.

### 17.4 Standards adopted

| Area | Standard | How it is applied |
|---|---|---|
| Usage and cost export | FinOps FOCUS (version 1.4 was ratified in June 2026) | `GET /v1/usage/export?format=focus` returns FOCUS columns: `BillingAccountId` = organisation, `SubAccountId` = project, `ServiceCategory` = "AI and Machine Learning" or "Compute", `SkuId`, `ConsumedQuantity`, `ConsumedUnit` (for example tokens or GPU-hours), `PricingQuantity`, `PricingUnit`, `ListCost`, `BilledCost`, `ChargePeriodStart`, `ChargePeriodEnd`. Pin the version in the response metadata |
| Token and inference telemetry names | OpenTelemetry GenAI semantic conventions | Attributes `gen_ai.usage.input_tokens`, `gen_ai.usage.cache_read.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.request.model`; metrics `gen_ai.server.time_to_first_token`, `gen_ai.server.request.duration`. These conventions are still at Development status, so pin the version and expect renames |
| Inference API | OpenAI-compatible request and `usage` object | Unchanged |
| GPU metrics | NVIDIA DCGM exporter metric names | Unchanged |
| Hierarchy | Organisation, project, resource | As in section 15; matches Together AI and Nebius |
| Identity | OIDC and SAML single sign-on; SCIM for group provisioning | Through Keycloak |
| Infrastructure as code | A Terraform provider generated from the OpenAPI document | Later phase |

### 17.5 Two billing modes

Sharon AI's large customers are billed on contract from the date each cluster is accepted, not on metered use. Self-service customers are billed on use. `organisations` gains `billing_mode`:

| Mode | Usage screens show | Invoice comes from |
|---|---|---|
| `contract` | Usage and utilisation for information; no amounts unless the contract has overage | Contract schedule in the billing platform, started by an acceptance record |
| `usage` | Usage with amounts, budget and alerts | Rated usage in the billing platform |

Add table `acceptances`: `organisation_id`, `cluster_id`, `accepted_at`, `accepted_by`, `document_uri`. An acceptance starts contract billing for that cluster.

### 17.6 Adapter changes

```python
class MeteringAdapter(Protocol):          # replaces the version in section 7
    def compute_usage(self, org_id: str, start: datetime, end: datetime) -> list[UsageLine]: ...   # Rafay Usage Metering
    def token_usage(self, org_id: str, start: datetime, end: datetime) -> list[UsageLine]: ...     # Rafay Token Factory
    def endpoint_metrics(self, endpoint_id: str, window: str) -> Metrics: ...                      # Prometheus

class BillingAdapter(Protocol):
    def prices(self, org_id: str | None) -> list[Price]: ...
    def rated_lines(self, org_id: str, start: datetime, end: datetime) -> list[RatedLine]: ...
    def invoices(self, org_id: str) -> list[InvoiceRef]: ...
    def set_budget(self, org_id: str, project_id: str, amount: Decimal) -> None: ...
```

`BILLING_ADAPTER` takes `mock` (default), then one of `solvimon`, `monetize360`, `amdocs` once Sharon AI names its platform. `METERING_ADAPTER` takes `mock` or `rafay`.

Because Rafay usage can lag by up to an hour, usage screens show a "data as of" time. Spend caps that must act immediately are enforced by Token Router budgets, not by the console.

### 17.7 Questions that decide the final version

| Question | Who answers | Effect |
|---|---|---|
| White-label Rafay's Developer Hub, or embed through its API? | Sharon AI product and Rafay | Sets how many infrastructure screens are built |
| Which billing platform does Sharon AI use or plan to use? | Finance | Selects the BillingAdapter |
| Does the existing Sharon AI Cloud console stay, merge or retire? | Sharon AI product | Decides whether this console extends it or replaces it |
| Does AI Studio already provide notebooks, model access or tuning that overlap sections 9 and 15? | Sharon AI product | May remove screens |
| Does Token Factory support weighted routes, LoRA adapters per tenant and cached-token counts? | Rafay | Confirms the canary flow and the cached-token meter |
| Rafay API reference for orgs, projects, SKUs, usage and Token Factory | Rafay | Unblocks every `rafay` adapter |
| Is FOCUS export required by customers now? | Sales | Sets the phase for 17.4 |

### 17.8 Tests to add

24. With `METERING_ADAPTER=mock`, token and compute usage for one project appear in one `/usage` response without any console-side counting.
25. `/usage/export?format=focus` returns the required FOCUS columns and one row per SKU, project and day.
26. An organisation in `contract` mode shows no amounts and has no budget enforcement.
27. Recording an acceptance for a cluster makes it appear as billable from that time.
28. Creating an API key in the console creates it in the gateway mock and stores no secret locally.

### 17.9 Commercial profiles and Rafay screens

The commercial team sets each customer's commercial profile on the operator console's Commercial view: the offer (self-serve, growth, enterprise or sovereign), the usage tiers the customer's keys may call (batch, background, standard, priority; standard is always included) and the monthly token commitment, with a reference to the plan in the billing platform. Prices and discounts stay in the billing platform.

- One person proposes a profile and a different person approves it (409 `same_person` otherwise). Until approval the last approved profile stays in force; a rejected change is dropped.
- The inference data plane enforces only the approved profile: a request on a tier outside it gets 403 `tier_not_in_plan`, and a batch is refused at creation. An organisation with no approved profile keeps every tier open; the Commercial view lists it as "Not set", and every account is set before go-live.
- Customers read their own approved profile (`GET /v1/commercial/profile?project_id=`); Service tiers marks tiers outside the plan.
- Usage on the Commercial view is month-to-date tokens from the MeteringAdapter.
- Table `platform_commercial_profiles` (migration 0006). Tests: `api/tests/test_commercial_profiles.py`.
- With the Rafay adapter, the approved tiers must also be pushed to Token Factory as key policy (confirm with Rafay).

Screens that Rafay provides carry a "Rafay" label (nav tab field `rafay`): Kubernetes, Slurm and GPU instances; queues and workspaces; keys and policies (Token Factory); usage (Usage Metering and Token Factory meters); catalogue and SKUs (SKU Studio). A nav entry whose tabs are all Rafay's shows the label in the sidebar.

### 17.10 External inference clouds

The operator can connect an external inference cloud through its OpenAI-compatible API and offer its models to approved customers: Baseten (`https://inference.baseten.co/v1`), Fireworks AI (`https://api.fireworks.ai/inference/v1`), Together AI (`https://api.together.xyz/v1`), or any other OpenAI-compatible endpoint (another neocloud, or a private or VPC deployment such as a provider's self-hosted or bring-your-own-cloud offer), on the operator console's "Inference clouds" view.

- `ProviderAdapter` (`api/app/adapters/providers.py`): `PROVIDER_ADAPTER=mock` (default, no network call) or `http` (POST `<base>/chat/completions`, GET `<base>/models` to check a connection). A known provider's base URL is fixed; a custom one must be https with no credentials, query or fragment. Redirects are not followed, the provider's error text is not relayed, and `PROVIDER_TIMEOUT` (default 60 s) bounds a call.
- The provider's API key is never stored or entered in the console: a connection names an environment variable `PROVIDER_KEY_<NAME>` (no other name is accepted) that the deployment fills from its secret store.
- A connection lists the models customers may call, each under an alias. Customers call `ext/<connection>/<alias>` with their usual key through `/v1/inference` (Chat Completions, Responses and Anthropic Messages); the gateway's key scope, guardrails and the approved commercial profile still apply. Only the standard tier, n = 1, no logprobs and no images; embeddings, rerank and batch are refused.
- Access is per customer: one person requests a grant, a different person approves it (409 `same_person`), and it can be revoked at any time. Without an approved grant a call gets 403 `provider_not_approved`; a switched-off connection gets 503. Customers see their approved external models, the provider and the region note on AI gateway → Connect (`GET /v1/providers/models`) and in `GET /v1/inference/models`, with a notice that requests leave the operator's GPUs.
- Metering: token counts as the provider reports them in `usage`, on their own SKUs `external.<kind>.<meter>` and service `external_inference`, priced in the billing platform. Prompts and replies are not stored.
- Tables `platform_provider_connections` and `platform_provider_grants` (migration 0007). Tests: `api/tests/test_provider_connections.py` (including tenant isolation and the HTTP client against a fake transport). Streaming to external models, per-key rate limits for them and live calls in the browser demo are not built.

## 18. Platform build programme

The platform build programme document (v5.0) widens this console into the full platform: bare metal as a service,
managed Kubernetes and GPU instances, serverless and batch inference, managed Slurm and the other AI workloads, the
delivery pipeline and the developer platform. `docs/PROGRAMME-BUILD.md` maps each of its work packages to a
package or folder in this repository, and `docs/PROGRAMME-STATUS.md` records what is built, how it is tested, and what
waits for hardware or partner access. Section 17's system-of-record rules still hold: Rafay stays the orchestration
layer, and usage is read from the metering system.
