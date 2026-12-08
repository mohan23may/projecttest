"""The `aicloud` CLI against the real API in-process (programme work package C.10). Mock adapters throughout."""
import json

LLAMA = "llama-3.1-8b-instruct"


def test_login_stores_url_and_env_name_but_no_secret(cli, tmp_path):
    code, out, err = cli("login", "--api-url", "http://testserver")
    assert code == 0, err
    assert "Harbour Bank" in out and "$AICLOUD_TOKEN" in err
    cfg = json.loads((tmp_path / "config.json").read_text())
    assert cfg == {"api_url": "http://testserver", "token_env": "AICLOUD_TOKEN"}       # no token on disk
    assert "dev:admin" not in (tmp_path / "config.json").read_text()

    code, _, err = cli("login", "--token-env", "MY_TOKEN", env={"AICLOUD_TOKEN": ""})
    assert code == 2 and err == "error: set MY_TOKEN to your token (or pass --token to store it)\n"


def test_login_with_explicit_token_is_stored_owner_only(cli, tmp_path):
    code, _, err = cli("login", "--token", "dev:dev@harbourbank.test", env={"AICLOUD_TOKEN": ""})
    assert code == 0 and "config file" in err, err
    path = tmp_path / "config.json"
    assert json.loads(path.read_text())["token"] == "dev:dev@harbourbank.test" and oct(path.stat().st_mode & 0o777) == "0o600"
    code, out, _ = cli("projects", "list", env={"AICLOUD_TOKEN": ""})                   # uses the stored token
    assert code == 0 and out.startswith("id")


def test_full_deployment_from_the_command_line(cli, project):
    """C.10 done-when, from a shell: endpoint, deploy, key, chat, then clean up."""
    assert [p["name"] for p in cli.json("projects", "list")] == ["cli-demo"]
    code, out, err = cli("projects", "list")
    assert code == 0 and out.splitlines()[0].split() == ["id", "name", "environment", "status", "gpu_quota", "services"]

    ep = cli.json("endpoints", "create", "-p", "cli-demo", "chat", "--gpu-type", "H200")
    assert ep["status"] in ("pending", "ready", "provisioning") and ep["name"] == "chat"
    ep = cli.json("endpoints", "deploy", "-p", "cli-demo", "chat", "--model", LLAMA)
    assert ep["status"] == "ready" and ep["routes"][0]["model_name"] == LLAMA
    code, out, _ = cli("endpoints", "list", "--project", "cli-demo")
    assert code == 0 and "chat" in out and ep["model"] in out

    code, out, err = cli("keys", "create", "-p", "cli-demo", "app")
    key = json.loads(out)
    assert code == 0 and key["secret"] and "shown once" in err

    code, out, err = cli("chat", "--model", ep["model"], "Hello there", env={"AICLOUD_API_KEY": key["secret"]})
    assert code == 0, err
    assert out.startswith("Mock reply")
    reply = cli.json("chat", "--model", ep["model"], "Hello there", env={"AICLOUD_API_KEY": key["secret"]})
    assert reply["object"] == "chat.completion"

    assert cli.json("keys", "revoke", "-p", "cli-demo", key["id"]) == {"id": key["id"], "revoked": True}
    code, _, err = cli("chat", "--model", ep["model"], "Hello", env={"AICLOUD_API_KEY": key["secret"]})
    assert code == 1 and err.startswith("error: ")
    assert cli.json("endpoints", "delete", "-p", "cli-demo", "chat")["deleted"] is True
    assert cli.json("endpoints", "list", "-p", "cli-demo") == []


def test_projects_create_with_cluster_by_name(cli, project):
    p = cli.json("projects", "create", "second", "--services", "inference,models", "--gpu-quota", "8",
                 "--cluster", "shared-serve")
    assert p["services"] == ["inference", "models"] and p["clusters"][0]["name"] == "shared-serve"
    code, _, err = cli("projects", "create", "second", "--services", "inference")
    assert code == 1 and err.startswith("error: already_exists:")


def test_bare_metal_order_list_release(cli, project):
    a = cli.json("bare-metal", "order", "-p", "cli-demo", "box", "--gpu-type", "H200")
    assert a["status"] == "allocated"
    code, out, _ = cli("bare-metal", "list", "-p", "cli-demo")
    assert code == 0 and a["id"] in out and "H200" in out
    assert cli.json("bare-metal", "release", "-p", "cli-demo", a["id"])["status"] in ("released", "releasing")


def test_clusters_create_scale_delete(cli, project):
    from app.products.platform import adapters as pa
    pa._clusters = pa.MockClusters(op_seconds=0)                      # the mock finishes operations at once
    c = cli.json("clusters", "create", "-p", "cli-demo", "k1", "--shape", "k8s-h200-small")
    assert c["name"] == "k1"
    assert cli.json("clusters", "scale", "-p", "cli-demo", "k1", "--nodes", "2")["nodes"] == 2
    assert cli.json("clusters", "delete", "-p", "cli-demo", "k1")["status"] == "deleted"


def test_slurm_submit_from_stdin_and_list(cli, http, project):
    r = http.post("/v1/workloads/slurm/clusters", params={"project_id": project["id"]},
                  json={"name": "hpc", "host_cluster_id": project["cluster_id"]},
                  headers={"Authorization": "Bearer dev:admin@harbourbank.test"})
    assert r.status_code == 201, r.text
    job = cli.json("slurm", "submit", "-p", "cli-demo", "--cluster", "hpc", "--name", "train", "--script", "-",
                   "--gpus-per-node", "2", stdin="#!/bin/bash\nsrun hostname\n")
    assert job["gpus"] == 2
    code, out, _ = cli("slurm", "list", "-p", "cli-demo", "--cluster", "hpc")
    assert code == 0 and job["id"] in out


def test_batch_submit_and_status(cli, http, project, tmp_path):
    from app.adapters import gateway as gw
    t = [1_800_000_000.0]
    gw.get_gateway().clock = lambda: t[0]
    http.post("/v1/inference/serverless/signup", params={"project_id": project["id"]}, json={"accept_terms": True},
              headers={"Authorization": "Bearer dev:admin@harbourbank.test"})
    key = cli.json("keys", "create", "-p", "cli-demo", "batch")
    env = {"AICLOUD_API_KEY": key["secret"]}
    f = tmp_path / "in.jsonl"
    f.write_text("\n".join(json.dumps({"model": LLAMA, "messages": [{"role": "user", "content": f"q{i}"}]}) for i in range(2)))
    b = cli.json("batch", "submit", str(f), env=env)
    assert b["status"] == "in_progress"
    t[0] += 600
    assert cli.json("batch", "status", b["id"], env=env)["status"] == "completed"
    results = cli.json("batch", "status", b["id"], "--results", env=env)
    assert [r["custom_id"] for r in results] == ["request-0", "request-1"]


def test_errors_and_isolation(cli, project):
    code, _, err = cli("endpoints", "list", "-p", "no-such-project")
    assert code == 1 and err == "error: not_found: Project no-such-project not found\n"
    code, _, err = cli("bare-metal", "order", "-p", "cli-demo", "big", "--gpu-type", "H200", "--nodes", "3")
    assert code == 1 and err.startswith("error: quota_exceeded:")
    code, _, err = cli("endpoints", "list", "-p", "cli-demo", env={"AICLOUD_TOKEN": "dev:admin@other.test"})
    assert code == 1 and "not_found" in err                           # another organisation cannot see the project
    code, _, err = cli("projects", "list", env={"AICLOUD_TOKEN": ""})
    assert code == 1 and "error:" in err
