# Examples

All examples assume `AICLOUD_API_URL` and `AICLOUD_TOKEN` are set ([getting-started.md](getting-started.md)) and that
the organisation is entitled to the services used.

## Full deployment, declaratively (OpenTofu)

`terraform-provider/examples/full-deployment/main.tf`:

    cd terraform-provider/examples/full-deployment
    tofu apply                      # project, endpoint serving llama-3.1-8b-instruct, API key, one H200 server
    tofu output -raw api_key        # the key, once you need it
    tofu destroy                    # endpoint deleted, key revoked, server released; the project is kept

## Full deployment, imperatively (Python)

```python
from aicloud import Client

c = Client()
cluster = next(x for x in c.projects.org_clusters() if x["name"] == "shared-serve")
p = c.projects.create("demo", services=["inference", "models", "bare_metal"], gpu_quota=16, cluster_id=cluster["id"])
ep = c.endpoints.create(p["id"], "chat", gpu_type="H200")
ep = c.endpoints.deploy(p["id"], ep["id"], c.models.find(p["id"], "llama-3.1-8b-instruct")["latest_version"]["id"])
key = c.api_keys.create(p["id"], "my-app")
server = c.bare_metal.order(p["id"], "trainer", "H200", nodes=1)
print(Client(api_key=key["secret"]).chat.completions.create(ep["model"], [{"role": "user", "content": "Hi"}]))
```

## Full deployment from a shell (CLI)

    aicloud endpoints create -p demo chat --gpu-type H200
    aicloud endpoints deploy -p demo chat --model llama-3.1-8b-instruct
    export AICLOUD_API_KEY=$(aicloud keys create -p demo my-app | jq -r .secret)
    aicloud chat --model demo/chat "Hello"
    aicloud bare-metal order -p demo trainer --gpu-type H200 --nodes 1

## Canary deploy

    aicloud endpoints deploy -p demo chat --version-id <new version> --strategy canary --traffic-percent 10
    # watch, then: c.endpoints.promote(project_id, endpoint_id) or c.endpoints.rollback(...)

## Batch inference

    cat > questions.jsonl <<EOF
    {"model": "llama-3.1-8b-instruct", "messages": [{"role": "user", "content": "Summarise record 1"}]}
    {"model": "llama-3.1-8b-instruct", "messages": [{"role": "user", "content": "Summarise record 2"}]}
    EOF
    aicloud batch submit questions.jsonl -o json          # note the id
    aicloud batch status <id>
    aicloud batch status <id> --results -o json

The project needs the serverless service and sign-up (`c.serverless.signup(project_id)`). Batches run on spare
capacity within the completion window and are billed at the batch rate.

## Slurm

    aicloud slurm submit -p demo --cluster hpc --name train --gpus-per-node 4 --script train.sbatch
    aicloud slurm list -p demo --cluster hpc

The Slurm cluster itself is created with `c.slurm.create_cluster(project_id, "hpc", host_cluster_id)` on a Kubernetes
cluster attached to the project. Scripts are sent to Slurm and not stored by the platform.

## Managed Kubernetes cluster

```hcl
resource "aicloud_cluster" "train" {
  project_id = aicloud_project.demo.id
  name       = "train"
  shape      = "k8s-h200-small"
  nodes      = 2            # change to scale in place
}
```
