"""Catalogue models: hosted open models offered to every organisation (SPEC.md section 2).

Sample list. Which base models Sharon AI may serve and fine-tune for customers is an open point for Legal
(SPEC.md section 14), so treat these entries as placeholders until that is confirmed.
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .adapters.registry import RegistryAdapter

# (name, Hugging Face id, licence, description)
CATALOGUE = [
    ("llama-3.1-8b-instruct", "meta-llama/Llama-3.1-8B-Instruct", "Llama 3.1 Community License", "General chat, 8B parameters"),
    ("llama-3.3-70b-instruct", "meta-llama/Llama-3.3-70B-Instruct", "Llama 3.3 Community License", "General chat, 70B parameters"),
    ("qwen2.5-0.5b-instruct", "Qwen/Qwen2.5-0.5B-Instruct", "Apache-2.0", "Small chat model, 0.5B parameters: fine-tunes on a laptop CPU"),
    ("qwen2.5-1.5b-instruct", "Qwen/Qwen2.5-1.5B-Instruct", "Apache-2.0", "Chat, 1.5B parameters: a GPU with 8 GB or more is advised"),
    ("qwen2.5-7b-instruct", "Qwen/Qwen2.5-7B-Instruct", "Apache-2.0", "General chat and code, 7B parameters"),
    ("mistral-7b-instruct-v0.3", "mistralai/Mistral-7B-Instruct-v0.3", "Apache-2.0", "General chat, 7B parameters"),
    ("gpt-oss-20b", "openai/gpt-oss-20b", "Apache-2.0", "Reasoning, 21B parameters (mixture of experts)"),
    ("qwen2.5-vl-7b-instruct", "Qwen/Qwen2.5-VL-7B-Instruct", "Apache-2.0", "Image and text chat, 8B parameters: the base for vision-language fine-tuning"),
]


def seed_catalogue(db: Session, registry: RegistryAdapter) -> None:
    """Idempotent: adds missing catalogue models, each with one approved version registered in the registry."""
    for name, hf_id, licence, description in CATALOGUE:
        mlflow_name = f"catalogue.{name}"
        if db.scalar(select(models.Model).where(models.Model.mlflow_name == mlflow_name)) is not None:
            continue
        uri = f"hf://{hf_id}"
        registry.create_model(mlflow_name)
        number = registry.register_version(mlflow_name, uri, {"source": "catalogue", "base_model": hf_id})
        registry.set_stage(mlflow_name, number, "approved")
        model = models.Model(name=name, source="catalogue", base_model=hf_id, description=description, license=licence,
                             mlflow_name=mlflow_name, created_by="system")
        db.add(model)
        db.flush()
        db.add(models.ModelVersion(model_id=model.id, version=1, registry_version=number, artifact_uri=uri, kind="full", stage="approved",
                                   created_by="system"))
    db.commit()
