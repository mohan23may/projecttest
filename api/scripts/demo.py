"""Loads a demo scenario into a running console API with mock adapters. Development only.

    cd api && uvicorn app.main:app            # in one terminal
    python scripts/demo.py                    # in another; then open the web console

What it creates (organisation "Harbour Bank", signed in as admin@harbourbank.test):
  - project "support-assistant" with the shared H200 cluster, the models, inference and serverless services, and access
    for the "ML engineering" (developer) and "Applications" (inference user) groups
  - a dedicated endpoint "support-chat" (Llama 3.1 8B) and a serverless endpoint "faq" (Qwen2.5 7B), serving for 7 days
    with requests every day
  - a dataset, a LoRA fine-tuning job five days ago, its automatic evaluation, approval, and a 10% canary on
    "support-chat" that is left for you to promote or roll back
  - an API key
  - a second organisation, "Northwind Labs", billed on contract, so its usage shows without amounts
  - project "risk-models" (bare metal, Kubernetes, Slurm, GPU instances, jobs, models): a confidential dataset not
    uploaded yet (the assistant's risk-data plan, docs/ASSISTANT.md), an 8-GPU H200 server training for six days, a
    Kubernetes cluster for four, and a half-H100 notebook instance left idle for two; the DCIM layout synced, an Xid
    error on the server, and a warm rack inlet, so GPU utilisation, token economics and DCIM (docs/FLEET.md) have data
  - the capacity pipeline (docs/FORECAST.md): support-assistant's approved 8 x H200 expansion from next month, ongoing;
    risk-models' proposed quarterly retraining (16 x H200 for a month every quarter) and an idea for a fraud model
    (8 x H100); platform-lab's committed evaluation cluster (8 x H100 for 3 months) when platform-lab exists

The mock systems' clock is moved back with the development-only `PUT /v1/dev/clock` to create the history.
"""
import argparse
import json
import sys
import time

import httpx

DAY = 86400
ADMIN = {"Authorization": "Bearer dev:admin@harbourbank.test"}
OPERATOR = {"X-Operator-Key": "dev-operator-key"}
QUESTIONS = ["How do I reset my password?", "What are your branch opening hours?", "How do I order a replacement card?",
             "How long does a transfer take?", "How do I update my address?"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--operator-key", default="dev-operator-key")
    args = ap.parse_args()
    OPERATOR["X-Operator-Key"] = args.operator_key
    c = httpx.Client(base_url=args.api, timeout=30)

    def call(method, path, headers=ADMIN, ok=(200, 201, 204), **kw):
        r = c.request(method, path, headers=headers, **kw)
        if r.status_code not in ok:
            sys.exit(f"{method} {path} -> {r.status_code} {r.text}")
        return r.json() if r.content and r.headers.get("content-type", "").startswith("application/json") else None

    def clock(days_ago: float) -> None:
        call("PUT", "/v1/dev/clock", json={"offset_seconds": days_ago * DAY})

    if c.get("/healthz").status_code != 200:
        sys.exit(f"No API at {args.api}")
    existing = [p for p in call("GET", "/v1/projects") if p["name"] == "support-assistant"]
    if existing:
        sys.exit("The demo is already loaded (project support-assistant exists). Delete console.db and restart the API to reload.")

    print("1. Project support-assistant")
    groups = {g["name"]: g["id"] for g in call("GET", "/v1/groups")}
    cluster = next(x for x in call("GET", "/v1/clusters") if x["name"] == "shared-serve")
    project = call("POST", "/v1/projects", json={
        "name": "support-assistant", "environment": "production", "cluster_id": cluster["id"], "gpu_quota": 8,
        "monthly_budget": 2000, "services": ["models", "inference", "serverless"],
        "grants": [{"principal_type": "group", "principal_id": groups["ML engineering"], "role": "developer"},
                   {"principal_type": "group", "principal_id": groups["Applications"], "role": "inference_user",
                    "services": ["inference", "serverless"]}]})
    pid = project["id"]
    q = {"project_id": pid}
    call("PATCH", f"/v1/projects/{pid}", json={"default_eval_suite": "general"})
    catalogue = {m["name"]: m["latest_version"]["id"] for m in
                 call("GET", "/v1/models", params={**q, "source": "catalogue", "limit": 100})["items"]}

    print("2. Endpoints, serving for 7 days")
    clock(7)
    chat = call("POST", "/v1/endpoints", params=q, json={"name": "support-chat", "type": "dedicated", "gpu_type": "H200"})
    call("POST", f"/v1/endpoints/{chat['id']}/deploy", params=q, json={"model_version_id": catalogue["llama-3.1-8b-instruct"]})
    faq = call("POST", "/v1/endpoints", params=q, json={"name": "faq", "type": "serverless"})
    call("POST", f"/v1/endpoints/{faq['id']}/deploy", params=q, json={"model_version_id": catalogue["qwen2.5-7b-instruct"]})
    for day in range(7, -1, -1):
        for hour in range(0, 20, 4):
            if day - hour / 24 < 0:
                break                      # today: no requests in the future
            clock(day - hour / 24)
            for i in range(3 + (7 - day)):
                text = QUESTIONS[(day + i) % len(QUESTIONS)] + (" Please answer in detail." * (i % 3))
                for ep in (chat, faq):
                    call("POST", "/v1/playground/chat", params=q,
                         json={"endpoint_id": ep["id"], "messages": [{"role": "user", "content": text}]})

    print("3. Dataset and fine-tuning job (5 days ago)")
    clock(5)
    ds = call("POST", "/v1/datasets", params=q, json={"name": "support-transcripts"})
    rows = [{"messages": [{"role": "user", "content": qn}, {"role": "assistant", "content": "Here is how: ..."}]} for qn in QUESTIONS]
    put = httpx.put(ds["upload"]["url"], content="\n".join(json.dumps(r) for r in rows * 40).encode(), timeout=30)
    if put.status_code != 200:
        sys.exit(f"upload failed: {put.status_code} {put.text}")
    call("POST", f"/v1/datasets/{ds['id']}/complete", params=q)
    job = call("POST", "/v1/training-jobs", params=q, json={
        "base_model_version_id": catalogue["llama-3.1-8b-instruct"], "dataset_id": ds["id"],
        "output_model_name": "support-assistant-lora", "gpu_type": "H200", "gpu_count": 2,
        "hyperparams": {"epochs": 3, "lora_rank": 16}})
    clock(0)

    print("4. Waiting for the job, its version and the automatic evaluation")
    version_id = evaluation = None
    for _ in range(60):
        version_id = call("GET", f"/v1/training-jobs/{job['id']}", params=q)["model_version_id"]
        if version_id:
            evals = call("GET", "/v1/evaluations", params={**q, "model_version_id": version_id})["items"]
            if evals:
                evaluation = call("GET", f"/v1/evaluations/{evals[0]['id']}", params=q)
                if evaluation["status"] in ("succeeded", "failed"):
                    break
        time.sleep(1)
    if not evaluation or not evaluation["gate_passed"]:
        sys.exit(f"The evaluation did not pass: {evaluation}")

    print("5. Approve, then a 10% canary on support-chat")
    call("POST", f"/v1/model-versions/{version_id}/approve", params=q)
    call("POST", f"/v1/endpoints/{chat['id']}/deploy", params=q,
         json={"model_version_id": version_id, "strategy": "canary", "traffic_percent": 10})
    key = call("POST", "/v1/api-keys", params=q, json={"name": "support-web-app"})

    print("6. Northwind Labs, billed on contract")
    org = call("POST", "/v1/internal/organisations", headers=OPERATOR, ok=(201, 409),
               json={"name": "Northwind Labs", "gpu_quota_total": 16, "billing_mode": "contract", "admin_email": "admin@northwind.test"})
    if org and "id" in org:
        call("PUT", f"/v1/internal/organisations/{org['id']}/entitlements", headers=OPERATOR,
             json={"services": ["k8s", "models", "inference"]})
        nw = {"Authorization": "Bearer dev:admin@northwind.test"}
        np_ = call("POST", "/v1/projects", headers=nw, json={
            "name": "research", "gpu_quota": 8, "services": ["models", "inference"],
            "new_cluster": {"name": "nw-h100", "type": "kubernetes", "gpu_type": "H100", "gpu_count": 8}})
        clock(3)
        call("POST", "/v1/endpoints", headers=nw, params={"project_id": np_["id"]},
             json={"name": "assistant", "type": "dedicated", "gpu_type": "H100", "gpus_per_replica": 2})
        clock(0)

    print("7. Fleet: bare metal, a Kubernetes cluster and a GPU instance; DCIM and telemetry")
    org_id = call("GET", "/v1/organisation")["id"]
    entitled = {e["key"] for e in call("GET", "/v1/organisation/entitlements") if e["entitled"]}
    call("PUT", f"/v1/internal/organisations/{org_id}/entitlements", headers=OPERATOR,
         json={"services": sorted(entitled | {"bare_metal", "k8s", "gpu_instances"})})
    call("PUT", f"/v1/internal/platform/organisations/{org_id}/quotas", headers=OPERATOR,
         json={"quotas": {"H200": 32, "H100": 24}})
    risk = call("POST", "/v1/projects", json={
        "name": "risk-models", "environment": "production", "gpu_quota": 20,
        "services": ["bare_metal", "k8s", "slurm", "gpu_instances", "jobs", "models"],
        "grants": [{"principal_type": "group", "principal_id": groups["ML engineering"], "role": "developer"}]})
    rq = {"project_id": risk["id"]}
    # A confidential dataset registered but not uploaded yet: the assistant's "onboard my risk data" plan starts here.
    call("POST", "/v1/datasets", params=rq, json={"name": "risk-features-2026q3", "classification": "confidential"})
    clock(6)
    server = call("POST", "/v1/bare-metal", params=rq, json={"name": "risk-train", "gpu_type": "H200", "nodes": 1})
    clock(4)
    k8s = call("POST", "/v1/platform/clusters", params=rq, json={"name": "risk-batch", "shape": "k8s-h200-small"})
    clock(2)
    vm = call("POST", "/v1/platform/instances", params=rq, json={"name": "analyst-notebook", "sku_id": "vm-h100-half"})
    clock(0)
    # Mock telemetry (development routes): the training server busy, the notebook forgotten, the cluster running hot.
    pins = [(server["id"], {"sm": 0.78}), (vm["id"], {"sm": 0.03}), (k8s["id"], {"temp_add": 14})]
    for rid, body in pins:
        call("PUT", f"/v1/dev/fleet/telemetry/{rid}", json=body, ok=(200, 404))
    call("POST", "/v1/internal/dcim/sync", headers=OPERATOR)
    host = call("GET", f"/v1/bare-metal/{server['id']}", params=rq)["hosts"][0]
    call("POST", "/v1/internal/bare-metal/health-events", headers=OPERATOR,
         json={"events": [{"serial": host["serial"], "code": "XID_13", "gpu_index": 5}]})
    where = call("GET", f"/v1/internal/bare-metal/hosts/{host['id']}", headers=OPERATOR).get("location") or {}
    if where.get("rack_id"):
        call("PUT", f"/v1/dev/fleet/racks/{where['rack_id']}", json={"inlet_c": 28.5}, ok=(200, 404))
        print(f"   {host['name']} sits in {where['site']}, {where['room']}, rack {where['rack']}, U{where['position']}")

    print("8. Capacity pipeline (docs/FORECAST.md)")
    seed_pipeline(call, pid, risk["id"])

    print("9. Collect usage and sync prices from the billing platform (phase 5a)")
    call("POST", "/v1/internal/usage/collect", headers=OPERATOR, json={})

    print(f"""
Done. Project id: {pid}
API key (shown once): {key['secret']}

Sign in to the web console as admin@harbourbank.test and open support-assistant.
Then follow docs/TEST-SCENARIO.md. GPU utilisation: GET /v1/utilisation?project_id={risk['id']};
fleet and DCIM views for operators: docs/FLEET.md.""")


def month(offset: int) -> str:
    """YYYY-MM, `offset` months from this one (month 1 of the forecast is this month)."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    i = now.year * 12 + now.month - 1 + offset
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def seed_pipeline(call, support_id: str, risk_id: str, lab_id: str | None = None) -> None:
    """Harbour Bank's planned GPU work. With the H200 quota of 32 the forecast shows an H200 shortfall when the
    quarterly retraining lands on top of the approved support expansion. platform-lab's evaluation cluster is added by
    the D2 set-up (docs/TEST-SCENARIO.md, D5), or here when platform-lab already exists."""
    items = [
        (support_id, {"name": "support-chat expansion", "kind": "inference", "gpu_type": "H200", "gpu_count": 8, "start_month": month(1),
                      "stage": "approved", "note": "Second dedicated replica set for the mobile app launch"}),
        (risk_id, {"name": "Quarterly model retraining", "kind": "training", "gpu_type": "H200", "gpu_count": 16, "start_month": month(2),
                   "duration_months": 1, "every_months": 3, "stage": "proposed"}),
        (risk_id, {"name": "Fraud detection model", "kind": "fine_tuning", "gpu_type": "H100", "gpu_count": 8, "start_month": month(3),
                   "duration_months": 2, "stage": "idea"}),
    ]
    if lab_id is None:
        lab_id = next((p["id"] for p in call("GET", "/v1/projects") if p["name"] == "platform-lab"), None)
    if lab_id:
        items.append((lab_id, LAB_ITEM))
    for project_id, body in items:
        call("POST", f"/v1/projects/{project_id}/capacity-demand", json=body)


LAB_ITEM = {"name": "Evaluation cluster", "kind": "batch", "gpu_type": "H100", "gpu_count": 8, "start_month": month(0),
            "duration_months": 3, "stage": "committed"}


if __name__ == "__main__":
    main()
