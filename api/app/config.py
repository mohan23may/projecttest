import os

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./console.db")
AUTH_MODE = os.getenv("AUTH_MODE", "mock")
ORCHESTRATION_ADAPTER = os.getenv("ORCHESTRATION_ADAPTER", "mock")
OPERATOR_KEY = os.getenv("OPERATOR_KEY", "dev-operator-key")
SEED_ON_START = os.getenv("SEED_ON_START", "1") == "1"
REGISTRY_ADAPTER = os.getenv("REGISTRY_ADAPTER", "mock")  # mock | mlflow
MLFLOW_TRACKING_URI = os.getenv("MLFLOW_TRACKING_URI", "http://localhost:5000")
SERVING_ADAPTER = os.getenv("SERVING_ADAPTER", "mock")  # mock | kserve | rafay
GATEWAY_ADAPTER = os.getenv("GATEWAY_ADAPTER", "mock")  # mock | litellm | rafay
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
CORS_ORIGINS = [o for o in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",") if o]

# Local development runtimes (STORAGE_ADAPTER=local, TRAINING_ADAPTER=local, GATEWAY_ADAPTER=local): files, real
# fine-tuning with examples/qwen-finetune/train_lora.py, and real answers from the trained model, on this machine.
LOCAL_DATA_DIR = os.getenv("LOCAL_DATA_DIR", "local-data")
LOCAL_TRAINER = os.getenv("LOCAL_TRAINER", "")             # path to train_lora.py; empty: the copy in examples/
LOCAL_TRAIN_PYTHON = os.getenv("LOCAL_TRAIN_PYTHON", "")   # Python with torch, transformers, peft; empty: this one
LOCAL_DEVICE = os.getenv("LOCAL_DEVICE", "auto")           # auto | cuda | mps | cpu
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "500"))

# Identity (programme F.3): AUTH_MODE=oidc validates Keycloak-issued bearer JWTs (RS256) against the issuer's JWKS.
OIDC_ISSUER = os.getenv("OIDC_ISSUER", "").rstrip("/")           # e.g. https://keycloak.example/realms/console
OIDC_AUDIENCE = os.getenv("OIDC_AUDIENCE", "")                   # the console API's client id in Keycloak
OIDC_EMAIL_CLAIM = os.getenv("OIDC_EMAIL_CLAIM", "email")
OIDC_TENANT_CLAIM = os.getenv("OIDC_TENANT_CLAIM", "tenant_id")  # holds the organisation (tenant) id
OIDC_GROUPS_CLAIM = os.getenv("OIDC_GROUPS_CLAIM", "groups")
OIDC_ADMIN_GROUP = os.getenv("OIDC_ADMIN_GROUP", "org-admins")   # members are organisation admins
OIDC_JWKS_TTL = float(os.getenv("OIDC_JWKS_TTL", "300"))          # seconds the discovery document and keys are cached
OIDC_LEEWAY = float(os.getenv("OIDC_LEEWAY", "60"))               # clock skew allowed on exp and nbf, seconds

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
