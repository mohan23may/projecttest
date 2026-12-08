"""Waits for the console API on this computer, then makes sure a ready-to-use project exists (`my-lab`, with the
Models and Dedicated inference services, 8 GPUs of quota). Safe to run again. Used by run-local.ps1 and run-local.sh.

    python scripts/local_setup.py [--api http://localhost:8000]
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request


def call(api, method, path, user, body=None):
    req = urllib.request.Request(api + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer dev:{user}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read() or b"null")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--timeout", type=int, default=120)
    args = ap.parse_args()
    deadline = time.time() + args.timeout
    while True:
        try:
            urllib.request.urlopen(args.api + "/healthz", timeout=3)
            break
        except (urllib.error.URLError, OSError):
            if time.time() > deadline:
                sys.exit(f"The API did not start at {args.api}; see local-data/api.log")
            time.sleep(1)
    admin = "admin@harbourbank.test"
    if any(p["name"] == "my-lab" for p in call(args.api, "GET", "/v1/projects", admin)):
        print("Project my-lab is ready.")
        return
    groups = {g["name"]: g["id"] for g in call(args.api, "GET", "/v1/groups", admin)}
    cluster = call(args.api, "GET", "/v1/clusters", admin)[0]
    call(args.api, "POST", "/v1/projects", admin, {
        "name": "my-lab", "environment": "development", "cluster_id": cluster["id"], "gpu_quota": 8,
        "services": ["k8s", "models", "inference"],
        "grants": [{"principal_type": "group", "principal_id": groups["ML engineering"], "role": "developer"},
                   {"principal_type": "group", "principal_id": groups["Applications"], "role": "inference_user",
                    "services": ["inference"]}]})
    print("Created project my-lab.")


if __name__ == "__main__":
    main()
