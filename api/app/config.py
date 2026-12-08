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
CORS_ORIGINS = [o for o in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",") if o]
