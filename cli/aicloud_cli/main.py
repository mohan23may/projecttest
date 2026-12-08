"""`aicloud`: the command-line interface to the public API v1 (programme work package C.10), built on the Python SDK.

    export AICLOUD_TOKEN=...                  # console token; never written to disk unless you pass --token to login
    aicloud login --api-url https://api.example.test
    aicloud projects list
    aicloud endpoints create --project demo chat --gpu-type H200
    aicloud endpoints deploy --project demo chat --model llama-3.1-8b-instruct
    AICLOUD_API_KEY=... aicloud chat --model demo/chat "Hello"

Every command takes `-o table` (the default) or `-o json`. `keys create` always prints JSON so the one-time secret is kept.
Exit codes: 0 success, 1 API error (printed as `error: <code>: <message>`), 2 usage error.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Optional, TextIO

import httpx

from aicloud import Client, NotFound
from aicloud.errors import AICloudError, ApiError

DEFAULT_URL = "http://localhost:8000"


class CliError(Exception):
    """A usage problem found after parsing (exit code 2)."""

# Columns shown by `-o table` for each kind of object.
COLUMNS = {
    "project": ["id", "name", "environment", "status", "gpu_quota", "services"],
    "endpoint": ["id", "name", "type", "status", "model", "url"],
    "key": ["id", "name", "last_four", "scopes", "created_by", "revoked_at"],
    "bare_metal": ["id", "name", "gpu_type", "nodes", "status", "acceptance", "term"],
    "cluster": ["id", "name", "shape", "nodes", "status", "version", "region"],
    "slurm_job": ["id", "name", "state", "partition", "nodes", "gpus", "slurm_job_id"],
    "batch": ["id", "status", "request_counts", "output_file_id", "error_file_id"],
    "organisation": ["id", "name", "billing_mode", "gpu_quota_total", "gpu_quota_free"],
}


# ------------------------------------------------------------------ configuration (no secrets unless passed)

def config_path(env: dict[str, str]) -> Path:
    if env.get("AICLOUD_CONFIG"):
        return Path(env["AICLOUD_CONFIG"])
    base = Path(env.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "aicloud" / "config.json"


def load_config(env: dict[str, str]) -> dict[str, Any]:
    p = config_path(env)
    return json.loads(p.read_text()) if p.exists() else {}


def save_config(env: dict[str, str], cfg: dict[str, Any]) -> Path:
    p = config_path(env)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, indent=2) + "\n")
    if "token" in cfg:
        p.chmod(0o600)          # holds a secret only because the user passed --token
    return p


def resolve_token(cfg: dict[str, Any], env: dict[str, str]) -> Optional[str]:
    """The token comes from the environment variable named in the config (default AICLOUD_TOKEN), or from the
    config file only if the user stored it there with `login --token`."""
    return env.get(cfg.get("token_env", "AICLOUD_TOKEN")) or cfg.get("token")


# ------------------------------------------------------------------ output

def _cell(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, (list, tuple)):
        return ",".join(_cell(x) for x in v)
    if isinstance(v, dict):
        return ",".join(f"{k}={_cell(x)}" for k, x in v.items())
    return str(v)


def render(data: Any, kind: Optional[str], fmt: str, out: TextIO) -> None:
    if fmt == "json" or kind is None:
        out.write(json.dumps(data, indent=2, sort_keys=True) + "\n")
        return
    rows = data if isinstance(data, list) else [data]
    cols = COLUMNS[kind]
    table = [cols] + [[_cell(r.get(c)) for c in cols] for r in rows]
    widths = [max(len(row[i]) for row in table) for i in range(len(cols))]
    for row in table:
        out.write("  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip() + "\n")


# ------------------------------------------------------------------ helpers

def _project(c: Client, ref: Optional[str]) -> str:
    if not ref:
        raise CliError("--project (or AICLOUD_PROJECT) is required")
    return c.projects.find(ref)["id"]


def _endpoint(c: Client, project_id: str, ref: str) -> dict[str, Any]:
    for e in c.endpoints.list(project_id):
        if ref in (e["id"], e["name"]):
            return e
    raise NotFound(404, "not_found", f"Endpoint {ref} not found")


def _cluster(c: Client, project_id: str, ref: str) -> dict[str, Any]:
    for x in c.clusters.list(project_id):
        if ref in (x["id"], x["name"]):
            return x
    raise NotFound(404, "not_found", f"Cluster {ref} not found")


def _slurm_cluster(c: Client, project_id: str, ref: str) -> dict[str, Any]:
    for x in c.slurm.list_clusters(project_id):
        if ref in (x["id"], x["name"]):
            return x
    raise NotFound(404, "not_found", f"Slurm cluster {ref} not found")


def _read(path: str, stdin: TextIO) -> str:
    return stdin.read() if path == "-" else Path(path).read_text()


# ------------------------------------------------------------------ commands: each returns (data, kind)

def cmd_login(a, c: Client, ctx) -> tuple[Any, str]:
    cfg = {"api_url": a.api_url or ctx["cfg"].get("api_url") or DEFAULT_URL, "token_env": a.token_env}
    if a.token:
        cfg["token"] = a.token        # stored only because the user passed it explicitly
    c.base_url = cfg["api_url"].rstrip("/")
    c.token = a.token or ctx["env"].get(a.token_env)
    if not c.token:
        raise CliError(f"set {a.token_env} to your token (or pass --token to store it)")
    org = c.organisation()                       # proves the token works before saving
    path = save_config(ctx["env"], cfg)
    ctx["err"].write(f"Signed in to {cfg['api_url']}; settings in {path} (token from "
                     f"{'the config file' if a.token else '$' + a.token_env})\n")
    return org, "organisation"


def cmd_projects_list(a, c, ctx):
    return c.projects.list(), "project"


def cmd_projects_create(a, c, ctx):
    cluster_id = None
    if a.cluster:
        match = [x for x in c.projects.org_clusters() if a.cluster in (x["id"], x["name"])]
        if not match:
            raise NotFound(404, "not_found", f"Cluster {a.cluster} not found")
        cluster_id = match[0]["id"]
    services = [s for s in (a.services or "").split(",") if s]
    return c.projects.create(a.name, environment=a.environment, gpu_quota=a.gpu_quota, services=services,
                             cluster_id=cluster_id), "project"


def cmd_endpoints_list(a, c, ctx):
    return c.endpoints.list(_project(c, a.project)), "endpoint"


def cmd_endpoints_create(a, c, ctx):
    pid = _project(c, a.project)
    return c.endpoints.create(pid, a.name, type=a.type, gpu_type=a.gpu_type, gpus_per_replica=a.gpus_per_replica,
                              min_replicas=a.min_replicas, max_replicas=a.max_replicas, engine=a.engine), "endpoint"


def cmd_endpoints_deploy(a, c, ctx):
    pid = _project(c, a.project)
    ep = _endpoint(c, pid, a.endpoint)
    version = a.version_id
    if not version:
        if not a.model:
            raise CliError("give --model NAME or --version-id ID")
        latest = c.models.find(pid, a.model).get("latest_version")
        if not latest:
            raise NotFound(404, "not_found", f"Model {a.model} has no version")
        version = latest["id"]
    return c.endpoints.deploy(pid, ep["id"], version, strategy=a.strategy, traffic_percent=a.traffic_percent), "endpoint"


def cmd_endpoints_delete(a, c, ctx):
    pid = _project(c, a.project)
    ep = _endpoint(c, pid, a.endpoint)
    c.endpoints.delete(pid, ep["id"])
    return {"id": ep["id"], "deleted": True}, None


def cmd_keys_list(a, c, ctx):
    return c.api_keys.list(_project(c, a.project)), "key"


def cmd_keys_create(a, c, ctx):
    key = c.api_keys.create(_project(c, a.project), a.name, a.scope or ["inference"])
    ctx["err"].write("The secret is shown once. Store it in a secret manager; the platform does not keep it.\n")
    return key, None       # always JSON, so the secret is not lost in a table


def cmd_keys_revoke(a, c, ctx):
    c.api_keys.revoke(_project(c, a.project), a.key_id)
    return {"id": a.key_id, "revoked": True}, None


def cmd_bm_order(a, c, ctx):
    return c.bare_metal.order(_project(c, a.project), a.name, a.gpu_type, a.nodes, image_id=a.image_id, term=a.term,
                              term_months=a.term_months), "bare_metal"


def cmd_bm_list(a, c, ctx):
    return c.bare_metal.list(_project(c, a.project)), "bare_metal"


def cmd_bm_release(a, c, ctx):
    return c.bare_metal.release(_project(c, a.project), a.allocation_id), "bare_metal"


def cmd_clusters_list(a, c, ctx):
    return c.clusters.list(_project(c, a.project)), "cluster"


def cmd_clusters_create(a, c, ctx):
    return c.clusters.create(_project(c, a.project), a.name, a.shape, region=a.region, version=a.version,
                             nodes=a.nodes), "cluster"


def cmd_clusters_scale(a, c, ctx):
    pid = _project(c, a.project)
    return c.clusters.scale(pid, _cluster(c, pid, a.cluster)["id"], a.nodes), "cluster"


def cmd_clusters_delete(a, c, ctx):
    pid = _project(c, a.project)
    return c.clusters.delete(pid, _cluster(c, pid, a.cluster)["id"]), "cluster"


def cmd_slurm_submit(a, c, ctx):
    pid = _project(c, a.project)
    cid = _slurm_cluster(c, pid, a.cluster)["id"]
    return c.slurm.submit(pid, cid, a.name, _read(a.script, ctx["in"]), partition=a.partition, nodes=a.nodes,
                          gpus_per_node=a.gpus_per_node, time_limit_minutes=a.time_limit), "slurm_job"


def cmd_slurm_list(a, c, ctx):
    pid = _project(c, a.project)
    return c.slurm.list_jobs(pid, _slurm_cluster(c, pid, a.cluster)["id"]), "slurm_job"


def cmd_batch_submit(a, c, ctx):
    lines = [json.loads(line) for line in _read(a.file, ctx["in"]).splitlines() if line.strip()]
    return c.batches.submit(lines, completion_window=a.completion_window), "batch"


def cmd_batch_status(a, c, ctx):
    if a.results:
        return c.batches.results(a.batch_id, errors_file=a.errors), None
    return c.batches.get(a.batch_id), "batch"


def cmd_chat(a, c, ctx):
    messages = ([{"role": "system", "content": a.system}] if a.system else []) + [{"role": "user", "content": a.message}]
    reply = c.chat.completions.create(a.model, messages, max_tokens=a.max_tokens)
    if a.output == "json":
        return reply, None
    ctx["out"].write(reply["choices"][0]["message"]["content"] + "\n")
    return None, None


# ------------------------------------------------------------------ parser

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-o", "--output", choices=["table", "json"], default=argparse.SUPPRESS,
                        help="output format (default table)")
    common.add_argument("--api-url", default=argparse.SUPPRESS, help="API base URL (or AICLOUD_API_URL)")
    proj = argparse.ArgumentParser(add_help=False)
    proj.add_argument("-p", "--project", default=argparse.SUPPRESS, help="project name or id (or AICLOUD_PROJECT)")

    ap = argparse.ArgumentParser(prog="aicloud", parents=[common], description="Command-line interface to the API v1.")
    sub = ap.add_subparsers(dest="group", required=True)

    def group(name, help_):
        g = sub.add_parser(name, help=help_, parents=[common])
        return g.add_subparsers(dest="cmd", required=True)

    def cmd(parent, name, fn, help_, with_project=True):
        p = parent.add_parser(name, help=help_, parents=[common] + ([proj] if with_project else []))
        p.set_defaults(fn=fn)
        return p

    p = sub.add_parser("login", help="check a token and save the API URL", parents=[common])
    p.add_argument("--token-env", default="AICLOUD_TOKEN", help="environment variable that holds the token")
    p.add_argument("--token", help="store this token in the config file (not recommended; prefer the env variable)")
    p.set_defaults(fn=cmd_login)

    g = group("projects", "projects")
    cmd(g, "list", cmd_projects_list, "list projects", with_project=False)
    p = cmd(g, "create", cmd_projects_create, "create a project (organisation admins)", with_project=False)
    p.add_argument("name")
    p.add_argument("--services", help="comma-separated service keys, e.g. inference,models")
    p.add_argument("--gpu-quota", type=int, default=0)
    p.add_argument("--environment", default="development", choices=["production", "development", "sandbox"])
    p.add_argument("--cluster", help="organisation cluster (name or id) to attach")

    g = group("endpoints", "inference endpoints")
    cmd(g, "list", cmd_endpoints_list, "list endpoints")
    p = cmd(g, "create", cmd_endpoints_create, "create an endpoint")
    p.add_argument("name")
    p.add_argument("--type", default="dedicated", choices=["dedicated", "serverless", "batch"])
    p.add_argument("--gpu-type")
    p.add_argument("--gpus-per-replica", type=int, default=1)
    p.add_argument("--min-replicas", type=int, default=1)
    p.add_argument("--max-replicas", type=int, default=1)
    p.add_argument("--engine", default="vllm", choices=["vllm", "nim"])
    p = cmd(g, "deploy", cmd_endpoints_deploy, "deploy a model version to an endpoint")
    p.add_argument("endpoint", help="endpoint name or id")
    p.add_argument("--model", help="model name (deploys its latest version)")
    p.add_argument("--version-id")
    p.add_argument("--strategy", default="replace", choices=["replace", "canary"])
    p.add_argument("--traffic-percent", type=int)
    p = cmd(g, "delete", cmd_endpoints_delete, "delete an endpoint")
    p.add_argument("endpoint")

    g = group("keys", "project API keys")
    cmd(g, "list", cmd_keys_list, "list keys")
    p = cmd(g, "create", cmd_keys_create, "create a key (its secret is printed once)")
    p.add_argument("name")
    p.add_argument("--scope", action="append")
    p = cmd(g, "revoke", cmd_keys_revoke, "revoke a key")
    p.add_argument("key_id")

    g = group("bare-metal", "bare-metal servers")
    p = cmd(g, "order", cmd_bm_order, "order whole GPU servers")
    p.add_argument("name")
    p.add_argument("--gpu-type", required=True, choices=["H200", "H100", "B200"])
    p.add_argument("--nodes", type=int, default=1)
    p.add_argument("--image-id")
    p.add_argument("--term", default="on_demand", choices=["on_demand", "reserved", "committed"])
    p.add_argument("--term-months", type=int, default=0)
    cmd(g, "list", cmd_bm_list, "list allocations")
    p = cmd(g, "release", cmd_bm_release, "release an allocation")
    p.add_argument("allocation_id")

    g = group("clusters", "managed Kubernetes and Slurm clusters")
    cmd(g, "list", cmd_clusters_list, "list clusters")
    p = cmd(g, "create", cmd_clusters_create, "create a cluster from a catalogue shape")
    p.add_argument("name")
    p.add_argument("--shape", required=True)
    p.add_argument("--region")
    p.add_argument("--version")
    p.add_argument("--nodes", type=int)
    p = cmd(g, "scale", cmd_clusters_scale, "change the node count")
    p.add_argument("cluster")
    p.add_argument("--nodes", type=int, required=True)
    p = cmd(g, "delete", cmd_clusters_delete, "delete a cluster")
    p.add_argument("cluster")

    g = group("slurm", "Slurm jobs")
    p = cmd(g, "submit", cmd_slurm_submit, "submit a batch script")
    p.add_argument("--cluster", required=True, help="Slurm cluster name or id")
    p.add_argument("--name", required=True)
    p.add_argument("--script", required=True, help="path to the script, or - for stdin")
    p.add_argument("--partition")
    p.add_argument("--nodes", type=int, default=1)
    p.add_argument("--gpus-per-node", type=int, default=1)
    p.add_argument("--time-limit", type=int, default=60, help="minutes")
    p = cmd(g, "list", cmd_slurm_list, "list jobs")
    p.add_argument("--cluster", required=True)

    g = group("batch", "batch inference (uses AICLOUD_API_KEY)")
    p = cmd(g, "submit", cmd_batch_submit, "submit a JSONL file of requests", with_project=False)
    p.add_argument("file", help="JSONL: OpenAI batch lines or plain chat bodies; - for stdin")
    p.add_argument("--completion-window", default="24h")
    p = cmd(g, "status", cmd_batch_status, "show a batch, or its results", with_project=False)
    p.add_argument("batch_id")
    p.add_argument("--results", action="store_true", help="print the output lines")
    p.add_argument("--errors", action="store_true", help="with --results: the error lines")

    p = sub.add_parser("chat", help="one chat completion (uses AICLOUD_API_KEY)", parents=[common])
    p.add_argument("message")
    p.add_argument("--model", required=True)
    p.add_argument("--system")
    p.add_argument("--max-tokens", type=int, default=256)
    p.set_defaults(fn=cmd_chat)
    return ap


def main(argv: Optional[list[str]] = None, *, http_client: Optional[httpx.Client] = None,
         env: Optional[dict[str, str]] = None, stdout: Optional[TextIO] = None, stderr: Optional[TextIO] = None,
         stdin: Optional[TextIO] = None) -> int:
    env = dict(os.environ) if env is None else env
    out, err = stdout or sys.stdout, stderr or sys.stderr
    args = build_parser().parse_args(argv)
    args.output = getattr(args, "output", "table")
    args.api_url = getattr(args, "api_url", None)
    args.project = getattr(args, "project", None) or env.get("AICLOUD_PROJECT")
    cfg = load_config(env)
    client = Client(args.api_url or env.get("AICLOUD_API_URL") or cfg.get("api_url") or DEFAULT_URL,
                    token=resolve_token(cfg, env) or "", api_key=env.get("AICLOUD_API_KEY") or "",
                    http_client=http_client)
    ctx = {"env": env, "cfg": cfg, "out": out, "err": err, "in": stdin or sys.stdin}
    fn: Callable = args.fn
    try:
        data, kind = fn(args, client, ctx)
    except CliError as e:
        err.write(f"error: {e}\n")
        return 2
    except ApiError as e:
        err.write(f"error: {e.code}: {e.message}\n")
        return 1
    except AICloudError as e:
        err.write(f"error: {e}\n")
        return 1
    except httpx.HTTPError as e:
        err.write(f"error: cannot reach {client.base_url}: {e}\n")
        return 1
    finally:
        client.close()
    if data is not None:
        render(data, kind, args.output, out)
    return 0


def run() -> None:
    sys.exit(main())


if __name__ == "__main__":
    run()
