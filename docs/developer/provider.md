# OpenTofu / Terraform provider

`terraform-provider/`: a provider written in Go with `terraform-plugin-framework` (protocol 6), for OpenTofu 1.6+ or
Terraform 1.5+. Registry address `registry.opentofu.org/example/aicloud` (a placeholder until it is published).

## Build and use locally

    cd terraform-provider
    go build -o ~/.local/aicloud-provider/terraform-provider-aicloud .

Point OpenTofu at the build with a CLI configuration file (`TF_CLI_CONFIG_FILE`, or `~/.tofurc`):

    provider_installation {
      dev_overrides {
        "registry.opentofu.org/example/aicloud" = "/home/you/.local/aicloud-provider"
      }
      direct {}
    }

With dev_overrides, skip `tofu init` for this provider and run `tofu plan` / `tofu apply` directly.

## Provider configuration

```hcl
provider "aicloud" {
  # api_url = "https://api.example.test"   # default AICLOUD_API_URL, then http://localhost:8000
  # token   = var.token                     # default AICLOUD_TOKEN (preferred)
}
```

## Resources

| Resource | Arguments (in-place updates in bold) | Computed | Destroy |
|---|---|---|---|
| `aicloud_project` | `name`, `environment`, `gpu_quota`, `monthly_budget`, **`services`**, `cluster_id` | `id`, `status` | Removed from state with a warning: API v1 has no project deletion. `tofu import aicloud_project.x <id>` adopts it again |
| `aicloud_endpoint` | `project_id`, `name`, `type`, `gpu_type`, `gpus_per_replica`, `min_replicas`, `max_replicas`, `engine`, **`model_version_id`** (deploys with the replace strategy) | `id`, `status`, `url`, `model` | Deletes the endpoint |
| `aicloud_api_key` | `project_id`, `name`, `scopes` | `id`, `secret` (sensitive, returned once), `last_four`, `created_at` | Revokes the key |
| `aicloud_bare_metal_allocation` | `project_id`, `name`, `gpu_type`, `nodes`, `image_id`, `term`, `term_months` | `id`, `gpus`, `sku`, `status`, `acceptance` | Releases the servers (they are sanitised before reuse) |
| `aicloud_cluster` | `project_id`, `name`, `shape`, `region`, **`version`** (upgrade), **`nodes`** (scale), `wait_timeout_seconds` | `id`, `type`, `gpu_type`, `gpus`, `status` | Deletes the cluster |

Create, scale and upgrade of a cluster wait until it is `ready` (default 30 minutes). Arguments not in bold force a
replacement. A resource deleted outside OpenTofu (endpoint gone, key revoked, allocation released, cluster deleted)
is planned again. Import project-scoped resources with `<project_id>/<id>`; an imported API key has an empty `secret`.

Slurm jobs are not a resource: jobs are runs, not infrastructure. Submit them with the CLI or SDK.

## Data sources

| Data source | Arguments | Gives |
|---|---|---|
| `aicloud_catalogue_skus` | `product`, `region` (filters) | `version`, `checksum`, `currency`, `skus[]` (`id`, `product`, `service_key`, `gpu_type`, `unit`, `pricing`, `billing_sku`, `regions`, `list_price`, `status`) |
| `aicloud_model` | `project_id`, `name` | `id`, `source`, `license`, `latest_version_id`, `latest_version_stage` |
| `aicloud_organisation_cluster` | `name` | `id`, `type`, `gpu_type`, `gpu_count`, `status` (for `aicloud_project.cluster_id`) |

## Example

`terraform-provider/examples/full-deployment/main.tf` creates a project on the shared cluster, an endpoint serving a
catalogue model, an API key and a bare-metal server, and outputs the model name, URL and (sensitive) key. See
[examples.md](examples.md).

## Tests

    cd terraform-provider
    go vet ./... && go test ./...

- `internal/client`: the HTTP client against `httptest` servers (error envelope, validation errors, cursor pagination,
  polling).
- `internal/provider`: schema validation, and plan/apply/update/import/destroy through the real `tofu` binary
  (`terraform-plugin-testing`) against an `httptest` server that mimics the API, including error diagnostics. These
  are skipped when neither `tofu` nor `terraform` is on `PATH` (or in `TF_ACC_TERRAFORM_PATH`).
- `scripts/acceptance.sh`: builds the provider, starts the real API locally (`AUTH_MODE=mock`, seeded data, a scratch
  SQLite database), runs `tofu apply` on the full-deployment example, calls the deployed endpoint with the new key,
  checks a second plan is empty, runs `tofu destroy`, checks nothing is left, and stops the server:

      PYTHON=api/.venv/bin/python terraform-provider/scripts/acceptance.sh
