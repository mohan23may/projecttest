import os

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./console.db")
AUTH_MODE = os.getenv("AUTH_MODE", "mock")
ORCHESTRATION_ADAPTER = os.getenv("ORCHESTRATION_ADAPTER", "mock")
OPERATOR_KEY = os.getenv("OPERATOR_KEY", "dev-operator-key")
SEED_ON_START = os.getenv("SEED_ON_START", "1") == "1"
REGISTRY_ADAPTER = os.getenv("REGISTRY_ADAPTER", "mock")  # mock | mlflow
MLFLOW_TRACKING_URI = os.getenv("MLFLOW_TRACKING_URI", "http://localhost:5000")
