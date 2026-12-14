import json
import os

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./console.db")
AUTH_MODE = os.getenv("AUTH_MODE", "mock")
# Where this process runs: dev | test | staging | production. AUTH_MODE=mock is refused in staging and production
# (app/security.py startup_guard).
ENVIRONMENT = os.getenv("ENVIRONMENT", "dev").strip().lower()
ORCHESTRATION_ADAPTER = os.getenv("ORCHESTRATION_ADAPTER", "mock")
# The shared operator key (X-Operator-Key) exists only with AUTH_MODE=mock. Outside mock mode, operators sign in to the
# Keycloak operator realm (OPERATOR_OIDC_*) and setting OPERATOR_KEY stops the API from starting.
DEFAULT_OPERATOR_KEY = "dev-operator-key"
OPERATOR_KEY_SET = "OPERATOR_KEY" in os.environ
OPERATOR_KEY = os.getenv("OPERATOR_KEY", DEFAULT_OPERATOR_KEY)
SEED_ON_START = os.getenv("SEED_ON_START", "1") == "1"
REGISTRY_ADAPTER = os.getenv("REGISTRY_ADAPTER", "mock")  # mock | mlflow
MLFLOW_TRACKING_URI = os.getenv("MLFLOW_TRACKING_URI", "http://localhost:5000")
SERVING_ADAPTER = os.getenv("SERVING_ADAPTER", "mock")  # mock | kserve | rafay
GATEWAY_ADAPTER = os.getenv("GATEWAY_ADAPTER", "mock")  # mock | litellm | rafay
# External inference clouds (app/adapters/providers.py): mock, or http to call the provider's OpenAI-compatible API.
PROVIDER_ADAPTER = os.getenv("PROVIDER_ADAPTER", "mock")  # mock | http
PROVIDER_TIMEOUT = float(os.getenv("PROVIDER_TIMEOUT", "60"))
# Guardrail checks (adapters/guardrails.py): mock, or nemo = the NeMo Guardrails server (deploy/components/nemo-guardrails).
GUARDRAILS_ADAPTER = os.getenv("GUARDRAILS_ADAPTER", "mock")  # mock | nemo
NEMO_GUARDRAILS_URL = os.getenv("NEMO_GUARDRAILS_URL", "http://nemo-guardrails.envoy-ai-gateway-system.svc:8000")
# The `model` field the checks API requires; the rails themselves call the safety NIMs named in config.yml.
NEMO_GUARDRAILS_MODEL = os.getenv("NEMO_GUARDRAILS_MODEL", "guardrails-check")
GATEWAY_URL = os.getenv("GATEWAY_URL", "http://localhost:4000/v1")  # OpenAI-compatible base URL customers call
STORAGE_ADAPTER = os.getenv("STORAGE_ADAPTER", "mock")    # mock | s3
DATASET_BUCKET = os.getenv("DATASET_BUCKET", "console-datasets")
ARTIFACT_BUCKET = os.getenv("ARTIFACT_BUCKET", "console-artifacts")
TRAINING_ADAPTER = os.getenv("TRAINING_ADAPTER", "mock")  # mock | k8s
MOCK_TRAINING_QUEUED_SECONDS = float(os.getenv("MOCK_TRAINING_QUEUED_SECONDS", "2"))
MOCK_TRAINING_RUNNING_SECONDS = float(os.getenv("MOCK_TRAINING_RUNNING_SECONDS", "8"))
RECONCILE_INTERVAL = float(os.getenv("RECONCILE_INTERVAL", "2"))  # seconds between reconciler passes; 0 turns the loop off
PUBLIC_API_URL = os.getenv("PUBLIC_API_URL", "http://localhost:8000")  # used for the mock storage's upload URLs
EVAL_ADAPTER = os.getenv("EVAL_ADAPTER", "mock")  # mock | k8s
MOCK_EVAL_QUEUED_SECONDS = float(os.getenv("MOCK_EVAL_QUEUED_SECONDS", "1"))
MOCK_EVAL_RUNNING_SECONDS = float(os.getenv("MOCK_EVAL_RUNNING_SECONDS", "4"))
METERING_ADAPTER = os.getenv("METERING_ADAPTER", "mock")  # mock | rafay
BILLING_ADAPTER = os.getenv("BILLING_ADAPTER", "mock")    # mock | solvimon | monetize360 | amdocs
# Seconds between usage collection and billing sync passes in the reconciler (phase 5a); 0 turns them off.
COLLECT_INTERVAL = float(os.getenv("COLLECT_INTERVAL", "300"))
# Runtimes (app/adapters/runtimes.py): kind=base URL, comma-separated. Kinds: vllm, llm-d, dynamo, triton, nim, nemo.
RUNTIME_URLS = os.getenv("RUNTIME_URLS", "")
# kind=NAME of an environment variable that holds that runtime's key (e.g. nim=NVIDIA_API_KEY). The key is not stored.
RUNTIME_KEY_ENVS = os.getenv("RUNTIME_KEY_ENVS", "")
# With GATEWAY_ADAPTER=openai, the runtime kind that answers console and playground chats (default vllm).
GATEWAY_RUNTIME = os.getenv("GATEWAY_RUNTIME", "vllm")
# Console origin(s) allowed to call the API from a browser (comma-separated, exact origins; "*" is refused outside
# AUTH_MODE=mock). Behind oauth2-proxy the console and the API share one origin and CORS is not used at all.
CORS_ORIGINS = [o.strip().rstrip("/") for o in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",") if o.strip()]

# Local development runtimes (STORAGE_ADAPTER=local, TRAINING_ADAPTER=local, GATEWAY_ADAPTER=local): files, real
# fine-tuning with examples/qwen-finetune/train_lora.py, and real answers from the trained model, on this machine.
LOCAL_DATA_DIR = os.getenv("LOCAL_DATA_DIR", "local-data")
LOCAL_TRAINER = os.getenv("LOCAL_TRAINER", "")             # path to train_lora.py; empty: the copy in examples/
LOCAL_TRAIN_PYTHON = os.getenv("LOCAL_TRAIN_PYTHON", "")   # Python with torch, transformers, peft; empty: this one
LOCAL_DEVICE = os.getenv("LOCAL_DEVICE", "auto")           # auto | cuda | mps | cpu
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "500"))

# Bare metal as a service (app/products/baremetal, programme Project B). Credentials are read from the environment at
# call time and never stored.
BM_INVENTORY_ADAPTER = os.getenv("BM_INVENTORY_ADAPTER", "mock")      # mock | netbox
NETBOX_URL = os.getenv("NETBOX_URL", "http://localhost:8001")
NETBOX_TOKEN = os.getenv("NETBOX_TOKEN", "")                           # sent as "Authorization: Token ..."
NETBOX_DEVICE_ROLE = os.getenv("NETBOX_DEVICE_ROLE", "gpu-server")     # device role slug of tenant GPU servers
BM_LIFECYCLE_ADAPTER = os.getenv("BM_LIFECYCLE_ADAPTER", "mock")      # mock | redfish | nico | bcm
REDFISH_USERNAME = os.getenv("REDFISH_USERNAME", "")
REDFISH_PASSWORD = os.getenv("REDFISH_PASSWORD", "")
REDFISH_VERIFY_TLS = os.getenv("REDFISH_VERIFY_TLS", "1") == "1"
BM_NETWORK_ADAPTER = os.getenv("BM_NETWORK_ADAPTER", "mock")          # mock | bluefield | cisco | ufm
BM_VALIDATION_ADAPTER = os.getenv("BM_VALIDATION_ADAPTER", "mock")    # mock | nvidia
BM_ATTESTATION_ADAPTER = os.getenv("BM_ATTESTATION_ADAPTER", "mock")  # mock | tpm
# The mock inventory's fleet, as gpu_type:count pairs.
BAREMETAL_MOCK_FLEET = os.getenv("BAREMETAL_MOCK_FLEET", "H200:8,H100:8,B200:4")
# Ed25519 private key (PEM) that signs acceptance and sanitisation reports; created there if missing. Empty: a key made
# per process (development only: reports signed before a restart no longer verify).
# Ed25519 signing key for acceptance, sanitisation and contract sign-off (PKCS#8 PEM). Required outside AUTH_MODE=mock
# (app/security.py); in mock mode a missing key is generated. Retired public keys (for verifying old signatures after a
# rotation) go in BAREMETAL_SIGNING_PREVIOUS_KEYS_FILE (concatenated SubjectPublicKeyInfo PEM).
BAREMETAL_SIGNING_KEY_FILE = os.getenv("BAREMETAL_SIGNING_KEY_FILE", "")
BAREMETAL_SIGNING_PREVIOUS_KEYS_FILE = os.getenv("BAREMETAL_SIGNING_PREVIOUS_KEYS_FILE", "")
# AI workloads (app/products/workloads, programme document section 8, A2.1 to A2.8).
SLURM_ADAPTER = os.getenv("SLURM_ADAPTER", "mock")                 # mock | slurmrestd
SLURM_REST_URL = os.getenv("SLURM_REST_URL", "http://localhost:6820")
SLURM_REST_API_VERSION = os.getenv("SLURM_REST_API_VERSION", "v0.0.40")
SLURM_REST_USER = os.getenv("SLURM_REST_USER", "slurm")
SLURM_REST_TOKEN_ENV = os.getenv("SLURM_REST_TOKEN_ENV", "SLURM_JWT")   # NAME of the variable holding the JWT; not stored
MOCK_SLURM_QUEUED_SECONDS = float(os.getenv("MOCK_SLURM_QUEUED_SECONDS", "2"))
MOCK_SLURM_RUNNING_SECONDS = float(os.getenv("MOCK_SLURM_RUNNING_SECONDS", "30"))
SHARED_FS_ADAPTER = os.getenv("SHARED_FS_ADAPTER", "mock")         # mock | vast
WORKLOAD_JOB_ADAPTER = os.getenv("WORKLOAD_JOB_ADAPTER", "mock")   # mock | k8s
KUBE_API_URL = os.getenv("KUBE_API_URL", "https://kubernetes.default.svc")
KUBE_TOKEN_ENV = os.getenv("KUBE_TOKEN_ENV", "KUBE_TOKEN")         # NAME of the variable holding the bearer token
MOCK_WORKLOAD_RUNNING_SECONDS = float(os.getenv("MOCK_WORKLOAD_RUNNING_SECONDS", "30"))
WORKSPACE_ADAPTER = os.getenv("WORKSPACE_ADAPTER", "mock")         # mock | jupyterhub
JUPYTERHUB_URL = os.getenv("JUPYTERHUB_URL", "http://localhost:8081")
JUPYTERHUB_TOKEN_ENV = os.getenv("JUPYTERHUB_TOKEN_ENV", "JUPYTERHUB_API_TOKEN")
TRACKING_ADAPTER = os.getenv("TRACKING_ADAPTER", "mock")           # mock | mlflow (uses MLFLOW_TRACKING_URI)
EMBEDDING_ADAPTER = os.getenv("EMBEDDING_ADAPTER", "hashing")      # hashing (deterministic, local)
VECTOR_STORE = os.getenv("VECTOR_STORE", "sql")                    # sql (JSON vectors in the console DB) | pgvector | vast
# Identity (programme F.3): AUTH_MODE=oidc validates Keycloak-issued bearer JWTs (RS256) against the issuer's JWKS.
OIDC_ISSUER = os.getenv("OIDC_ISSUER", "").rstrip("/")           # e.g. https://keycloak.example/realms/console
OIDC_AUDIENCE = os.getenv("OIDC_AUDIENCE", "")                   # the console API's client id in Keycloak
# Optional: the discovery document's URL when OIDC_ISSUER is not reachable from the API (e.g. docker compose, where the
# browser uses localhost and the API uses the service name). The document must still name OIDC_ISSUER as issuer.
OIDC_DISCOVERY_URL = os.getenv("OIDC_DISCOVERY_URL", "")
OIDC_EMAIL_CLAIM = os.getenv("OIDC_EMAIL_CLAIM", "email")
OIDC_TENANT_CLAIM = os.getenv("OIDC_TENANT_CLAIM", "tenant_id")  # holds the organisation (tenant) id
OIDC_GROUPS_CLAIM = os.getenv("OIDC_GROUPS_CLAIM", "groups")
OIDC_ADMIN_GROUP = os.getenv("OIDC_ADMIN_GROUP", "org-admins")   # members are organisation admins
OIDC_JWKS_TTL = float(os.getenv("OIDC_JWKS_TTL", "300"))          # seconds the discovery document and keys are cached
OIDC_LEEWAY = float(os.getenv("OIDC_LEEWAY", "60"))               # clock skew allowed on exp and nbf, seconds
# Longest access-token lifetime (exp - iat) accepted, seconds. Keycloak issues 5-minute tokens (infra/modules/keycloak);
# a longer-lived token means a misconfigured client and is refused. 0 turns the check off.
OIDC_MAX_TOKEN_LIFETIME = float(os.getenv("OIDC_MAX_TOKEN_LIFETIME", "3600"))
# Behind oauth2-proxy (the console's backend-for-frontend) the browser holds only an HttpOnly session cookie; the proxy
# forwards the user's access token in this header (oauth2-proxy pass_access_token). Empty: only Authorization is read.
OIDC_FORWARDED_TOKEN_HEADER = os.getenv("OIDC_FORWARDED_TOKEN_HEADER", "X-Forwarded-Access-Token")
# Operator access outside mock mode: access tokens from the Keycloak operator realm carrying OPERATOR_ROLE (realm role).
OPERATOR_OIDC_ISSUER = os.getenv("OPERATOR_OIDC_ISSUER", "").rstrip("/")    # e.g. https://keycloak.example/realms/operators
OPERATOR_OIDC_DISCOVERY_URL = os.getenv("OPERATOR_OIDC_DISCOVERY_URL", "")
OPERATOR_OIDC_AUDIENCE = os.getenv("OPERATOR_OIDC_AUDIENCE", "operator-api")
OPERATOR_ROLE = os.getenv("OPERATOR_ROLE", "platform-operator")
# If set, the operator token's `acr` must be one of these (comma-separated), e.g. the level Keycloak gives after MFA.
OPERATOR_REQUIRED_ACR = [a.strip() for a in os.getenv("OPERATOR_REQUIRED_ACR", "").split(",") if a.strip()]
# Step-up for organisation-admin actions (contract accept, reservations, invoices) with AUTH_MODE=oidc: the access
# token's `acr` must reach ORG_ADMIN_MIN_LOA. Keycloak puts in `acr` the name that the realm's (or client's)
# `acr.loa.map` gives the achieved level of authentication, else the level number itself
# (keycloak/keycloak@26.8.2 AcrProtocolMapper.java:105-128; Constants.ACR_LOA_MAP "acr.loa.map" :206).
# ACR_LOA_MAP mirrors that map (JSON, name -> level) so a named acr is compared as its level. 0 turns the check off;
# the start-up guard refuses 0 in staging and production. Mock mode never checks (development sign-in has no acr).
ORG_ADMIN_MIN_LOA = int(os.getenv("ORG_ADMIN_MIN_LOA", "2"))
ACR_LOA_MAP = json.loads(os.getenv("ACR_LOA_MAP", '{"silver": 1, "gold": 2}'))
# Per-user and per-organisation request limits on console API routes (token buckets; app/ratelimit.py). In-process:
# with N API replicas the effective limit is up to N times these. 0 turns a limit off.
RATE_LIMIT_USER_PER_MINUTE = float(os.getenv("RATE_LIMIT_USER_PER_MINUTE", "600"))
RATE_LIMIT_USER_BURST = float(os.getenv("RATE_LIMIT_USER_BURST", "300"))
RATE_LIMIT_ORG_PER_MINUTE = float(os.getenv("RATE_LIMIT_ORG_PER_MINUTE", "3000"))
RATE_LIMIT_ORG_BURST = float(os.getenv("RATE_LIMIT_ORG_BURST", "1000"))
# Schema: AUTH_MODE=mock creates tables with create_all (development and tests). Everywhere else the schema comes from
# Alembic migrations (api/migrations, run by the pre-sync Job) and the API only checks it is at head. "1" forces
# create_all (never use outside development).
DB_CREATE_ALL = os.getenv("DB_CREATE_ALL", "1" if AUTH_MODE == "mock" else "0") == "1"

# Project C platform (app/products/platform).
SKU_CATALOGUE_PATH = os.getenv("SKU_CATALOGUE_PATH", "")       # empty: the catalogue in the repository (F.4)
SKU_ADAPTER = os.getenv("SKU_ADAPTER", "mock")                 # mock | rafay (SKU Studio)
CLUSTER_ADAPTER = os.getenv("CLUSTER_ADAPTER", "mock")         # mock | rafay (cluster lifecycle, C.2)
INSTANCE_ADAPTER = os.getenv("INSTANCE_ADAPTER", "mock")       # mock | rafay (GPU instances and KubeVirt VMs, C.4, C.8)
ENCLAVE_ADAPTER = os.getenv("ENCLAVE_ADAPTER", "mock")         # mock | vast (confidential AI enclaves, C.13)
CONFIDENTIAL_AI_AVAILABLE = os.getenv("CONFIDENTIAL_AI_AVAILABLE", "0") == "1"   # off until the partner is generally available
MOCK_CLUSTER_OP_SECONDS = float(os.getenv("MOCK_CLUSTER_OP_SECONDS", "30"))       # mock create, scale and upgrade time
MOCK_NODE_REPAIR_SECONDS = float(os.getenv("MOCK_NODE_REPAIR_SECONDS", "300"))    # mock time to replace a failed node
RECONCILE_TOLERANCE_PCT = float(os.getenv("RECONCILE_TOLERANCE_PCT", "0.5"))      # billing reconciliation tolerance (C.6)
# Inference products (app/products/inference; programme document section 7 and 14.3).
BATCH_ADAPTER = os.getenv("BATCH_ADAPTER", "mock")                  # mock | rafay (A1.9 batch system)
MOCK_BATCH_START_SECONDS = float(os.getenv("MOCK_BATCH_START_SECONDS", "60"))   # mock: wait for spare capacity this long
ONBOARDING_ADAPTER = os.getenv("ONBOARDING_ADAPTER", "mock")        # mock | k8s (A1.22 quantise, benchmark, quality jobs)
# Licence ids a model must carry to be deployed or served (A1.6). Comma-separated; Legal owns the list.
INFERENCE_APPROVED_LICENCES = [s.strip() for s in os.getenv(
    "INFERENCE_APPROVED_LICENCES",
    "Apache-2.0,MIT,Llama 3.1 Community License,Llama 3.3 Community License").split(",") if s.strip()]
# Fleet: GPU utilisation, token economics and DCIM (app/products/fleet; programme A1.23, F.6, B.1, section 14.6, P2).
TELEMETRY_ADAPTER = os.getenv("TELEMETRY_ADAPTER", "mock")            # mock | prometheus (DCGM exporter metrics)
PROMETHEUS_URL = os.getenv("PROMETHEUS_URL", "http://localhost:9090")
PROMETHEUS_TOKEN_ENV = os.getenv("PROMETHEUS_TOKEN_ENV", "PROMETHEUS_TOKEN")   # NAME of the variable holding a bearer token
# DCGM exporter metric names: units (dcgm-exporter 4.10.0, the pinned chart: DCGM_FI_DEV_GPU_UTIL_RATIO,
# DCGM_FI_DEV_FB_USED_BYTES, DCGM_FI_PROF_SM_UTIL_RATIO, ...) or classic (older exporters: DCGM_FI_DEV_GPU_UTIL,
# DCGM_FI_DEV_FB_USED, ...; matches nothing at 4.10.0).
DCGM_METRIC_SCHEME = os.getenv("DCGM_METRIC_SCHEME", "units")
DCIM_ADAPTER = os.getenv("DCIM_ADAPTER", "mock")                      # mock | netbox (uses NETBOX_URL and NETBOX_TOKEN)
DCIM_READINGS_ADAPTER = os.getenv("DCIM_READINGS_ADAPTER", "mock")    # mock | redfish (Chassis Power and Thermal per host)
# Operator targets for the fleet utilisation view (programme 14.6: 70% utilisation is the planning case).
FLEET_TARGET_ALLOCATION_PCT = float(os.getenv("FLEET_TARGET_ALLOCATION_PCT", "85"))
FLEET_TARGET_UTILISATION_PCT = float(os.getenv("FLEET_TARGET_UTILISATION_PCT", "70"))
# What one GPU-hour costs the platform (P2 input; placeholders until finance supplies real figures), as type=price pairs.
FLEET_GPU_COST_PER_HOUR = os.getenv("FLEET_GPU_COST_PER_HOUR", "H100=2.10,H200=2.60,B200=3.90,L40S=0.90")
# Fine-tuning (docs/FINE-TUNING.md). TRAINING_ADAPTER=k8s submits Kubeflow Trainer v2 TrainJobs through KUBE_API_URL.
TRAINING_NAMESPACE = os.getenv("TRAINING_NAMESPACE", "")             # empty: the project's namespace on its cluster
TRAINING_RUNTIME = os.getenv("TRAINING_RUNTIME", "torch-distributed")   # ClusterTrainingRuntime the TrainJobs use
# Trainer images: the tag is the framework version they are built from (LLaMA-Factory v0.9.5, TRL v1.20.0; the
# rendered configs are checked against those tags, app/finetuning/trainer.py). The images are not built here.
TRAINING_IMAGE_LLAMAFACTORY = os.getenv("TRAINING_IMAGE_LLAMAFACTORY", "registry.aicloud.example/trainers/llamafactory:0.9.5")
TRAINING_IMAGE_TRL = os.getenv("TRAINING_IMAGE_TRL", "registry.aicloud.example/trainers/trl-grpo:1.20.0")
# NAMES of Kubernetes Secrets in the training namespace; their values never pass through the console.
TRAINING_S3_SECRET = os.getenv("TRAINING_S3_SECRET", "training-s3")           # keys AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY
TRAINING_HF_SECRET = os.getenv("TRAINING_HF_SECRET", "hf-token")              # key HF_TOKEN (optional)
TRAINING_GATEWAY_SECRET = os.getenv("TRAINING_GATEWAY_SECRET", "aicloud-gateway-key")   # key API_KEY: judges and teachers
S3_ENDPOINT_URL = os.getenv("S3_ENDPOINT_URL", "")
# The one vLLM release every vLLM-served deployment uses (docs/SERVING.md lists the sources it was checked against).
# deploy/charts/vllm-endpoint pins the same image tag and chart version; api/tests/test_serving_chart.py fails when the
# chart and these differ. Not environment settings: a version change is a reviewed change to code and chart together.
VLLM_VERSION = "v0.35.0"
VLLM_IMAGE_REPOSITORY = "harbor.platform.example/inference/vllm-openai"   # Harbor mirror of docker.io/vllm/vllm-openai
VLLM_IMAGE = f"{VLLM_IMAGE_REPOSITORY}:{VLLM_VERSION}"
VLLM_PUBLIC_IMAGE = f"docker.io/vllm/vllm-openai:{VLLM_VERSION}"           # bare metal: the customer's servers pull it
VLLM_CHART_VERSION = "0.3.0"                                               # deploy/charts/vllm-endpoint/Chart.yaml version
VLLM_CHART_REPOSITORY = "harbor.platform.example/charts"                   # OCI repository the deploy workflow pushes it to
# SGLang, the chart's second engine (engine.runtime: sglang): the release the chart's sglang.image pins (Docker Hub
# lmsysorg/sglang:v1.0.0, mirrored into Harbor). Checked by the same test as the vLLM pin.
SGLANG_VERSION = "v1.0.0"
SGLANG_IMAGE_REPOSITORY = "harbor.platform.example/inference/sglang"
# The Argo CD that installs tenant endpoints: its namespace and the AppProject deploy/argocd/platform-apps makes for them.
ARGOCD_NAMESPACE = os.getenv("ARGOCD_NAMESPACE", "argocd")
ARGOCD_ENDPOINT_PROJECT = os.getenv("ARGOCD_ENDPOINT_PROJECT", "tenant-endpoints-dev")
# vLLM runtime LoRA: adapters loaded at once on one base deployment (--max-loras) and the largest rank (--max-lora-rank).
VLLM_MAX_LORAS = int(os.getenv("VLLM_MAX_LORAS", "8"))
VLLM_MAX_LORA_RANK = int(os.getenv("VLLM_MAX_LORA_RANK", "64"))
WEIGHTS_SOURCE_ADAPTER = os.getenv("WEIGHTS_SOURCE_ADAPTER", "mock")     # mock | hf (Hugging Face Hub HTTP API)
HF_API_URL = os.getenv("HF_API_URL", "https://huggingface.co")
HF_TOKEN_ENV = os.getenv("HF_TOKEN_ENV", "HF_TOKEN")                     # NAME of the variable holding a Hub token
# Platform assistant (docs/ASSISTANT.md). mock: deterministic, rule-based and offline. gateway: an LLM behind the
# platform's own OpenAI-compatible gateway classifies the intent and words the summary; the plan, options and numbers
# still come from the read-only tools. Prompts and replies are never stored or logged.
ASSISTANT_ADAPTER = os.getenv("ASSISTANT_ADAPTER", "mock")                 # mock | gateway
ASSISTANT_GATEWAY_URL = os.getenv("ASSISTANT_GATEWAY_URL", GATEWAY_URL)    # OpenAI-compatible base URL (.../v1)
ASSISTANT_MODEL = os.getenv("ASSISTANT_MODEL", "llama-3.3-70b-instruct")
ASSISTANT_GATEWAY_KEY_ENV = os.getenv("ASSISTANT_GATEWAY_KEY_ENV", "ASSISTANT_GATEWAY_KEY")   # NAME of the key variable
ASSISTANT_TIMEOUT_S = float(os.getenv("ASSISTANT_TIMEOUT_S", "20"))
ASSISTANT_MAX_TOOL_ROUNDS = int(os.getenv("ASSISTANT_MAX_TOOL_ROUNDS", "4"))
