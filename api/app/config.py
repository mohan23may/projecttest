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
BAREMETAL_SIGNING_KEY_FILE = os.getenv("BAREMETAL_SIGNING_KEY_FILE", "")
