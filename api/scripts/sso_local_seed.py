"""Local single sign-on only (docker compose --profile sso; docs/RUN-LOCALLY.md): the tenants the local Keycloak realm
(deploy/local/keycloak) points its users at, with fixed ids, in a database migrated with Alembic.

    cd api && DATABASE_URL=... python scripts/sso_local_seed.py

In a real deployment organisations are created by an operator (POST /v1/internal/organisations, operator realm token);
this script exists because the local stack has no operator yet when it starts. It refuses to run against a database
whose URL names a host other than the local compose services.
"""
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

TENANTS = {
    # id (the Keycloak users' organisation_id attribute) -> name, GPU quota, entitled services
    "harbour-bank-local": ("Harbour Bank", 32, ["k8s", "slurm", "gpu_instances", "jobs", "models", "inference",
                                                "serverless", "observability", "security"]),
    "other-co-local": ("Other Co", 8, ["inference", "serverless", "observability", "security"]),
}
GROUPS = {"harbour-bank-local": ["ML engineering", "Applications"]}
LOCAL_HOSTS = {"db", "localhost", "127.0.0.1", ""}


def main() -> int:
    url = os.environ.get("DATABASE_URL", "sqlite:///./console.db")
    if (urlparse(url).hostname or "") not in LOCAL_HOSTS:
        print(f"refusing: {urlparse(url).hostname} is not a local database", file=sys.stderr)
        return 2
    from app import migrations, models, seed
    migrations.metadata()
    engine = create_engine(url)
    migrations.require_head(engine)
    with Session(engine) as db:
        seed.seed_services(db)
        for org_id, (name, quota, services) in TENANTS.items():
            if db.get(models.Organisation, org_id) is not None:
                continue
            db.add(models.Organisation(id=org_id, name=name, gpu_quota_total=quota))
            db.flush()
            for key in services:
                db.add(models.Entitlement(organisation_id=org_id, service_key=key))
            for g in GROUPS.get(org_id, []):
                if db.scalar(select(models.Group).where(models.Group.organisation_id == org_id, models.Group.name == g)) is None:
                    db.add(models.Group(organisation_id=org_id, name=g))
            db.add(models.Cluster(organisation_id=org_id, name="shared-serve", type="kubernetes", gpu_type="H200",
                                  gpu_count=4, status="ready"))
        db.commit()
    print("local tenants:", ", ".join(TENANTS))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
