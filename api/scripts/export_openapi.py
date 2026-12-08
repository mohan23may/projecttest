"""Exports the public API's OpenAPI document to docs/api/openapi.json (programme work package C.10).

    cd api && python scripts/export_openapi.py            # writes ../docs/api/openapi.json
    cd api && python scripts/export_openapi.py --check    # exits 1 if the committed file is out of date

The document is built from the FastAPI app with AUTH_MODE=mock and a throwaway SQLite database, so nothing is
started and no adapter is called. Two things are adjusted on the way out, without changing the app:

- development-only routes (`/v1/dev/...`, present only with AUTH_MODE=mock) are left out;
- operations the routers did not tag get a tag from their path (`/v1/bare-metal/...` -> `bare-metal`,
  `/v1/internal/...` -> `operator`), so generated clients and the documentation portal can group them.

Operation ids are FastAPI's defaults (unique, checked here); they are stable as long as route function names are.
"""
import argparse
import json
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent.parent / "docs" / "api" / "openapi.json"
API_VERSION = "v1"

# Path prefix -> tag, first match wins. Prefixes are matched after /v1/.
TAGS = [
    ("internal/", "operator"),
    ("platform/clusters", "clusters"), ("platform/instances", "instances"), ("platform/billing", "billing"),
    ("platform/", "platform"),
    ("workloads/slurm", "slurm"), ("workloads/", "workloads"),
    ("bare-metal", "bare-metal"), ("api-keys", "api-keys"), ("endpoints", "endpoints"), ("projects", "projects"),
    ("models", "models"), ("model-versions", "models"), ("datasets", "datasets"), ("training-jobs", "training"),
    ("evaluations", "evaluations"), ("usage", "usage"), ("prices", "usage"), ("playground", "playground"),
    ("organisation", "organisation"), ("groups", "organisation"), ("clusters", "organisation"), ("me/", "organisation"),
]


def build() -> dict:
    os.environ["AUTH_MODE"] = "mock"
    os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "openapi.db"))
    os.environ["RECONCILE_INTERVAL"] = "0"
    sys.path.insert(0, str(HERE.parent))
    from app.main import app  # noqa: E402  (env must be set first)

    doc = app.openapi()
    doc["paths"] = {p: ops for p, ops in doc["paths"].items() if not p.startswith("/v1/dev/")}
    for path, ops in doc["paths"].items():
        rest = path.removeprefix(f"/{API_VERSION}/")
        tag = next((t for prefix, t in TAGS if rest.startswith(prefix)), "system")
        for op in ops.values():
            op.setdefault("tags", [tag])
    ids = Counter(op["operationId"] for ops in doc["paths"].values() for op in ops.values())
    dupes = [i for i, n in ids.items() if n > 1]
    if dupes:
        raise SystemExit(f"duplicate operation ids: {dupes}")
    doc["info"]["description"] = ("Public API, version 1. Every path starts with /v1. Errors are "
                                  '{"error": {"code", "message"}}. See docs/api/README.md for versioning and deprecation.')
    doc["servers"] = [{"url": "http://localhost:8000", "description": "local development"}]
    doc["components"].setdefault("securitySchemes", {})["bearer"] = {
        "type": "http", "scheme": "bearer",
        "description": "Console token (OIDC access token; `dev:<email>` only with AUTH_MODE=mock). "
                       "Data-plane routes under /v1/inference take a project API key instead."}
    doc["security"] = [{"bearer": []}]
    return doc


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--check", action="store_true", help="fail if the file on disk differs")
    args = ap.parse_args()
    text = json.dumps(build(), indent=2, sort_keys=True) + "\n"
    if args.check:
        same = args.out.exists() and args.out.read_text() == text
        print("up to date" if same else f"{args.out} is out of date; run scripts/export_openapi.py")
        raise SystemExit(0 if same else 1)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text)
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
