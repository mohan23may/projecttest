# One capacity ledger

Before this change, the platform had two ledgers that did not meet (ARCHITECTURE-EVIDENCE.md 1(e)3 and 7(e)2):

- Pool accounting (`platform_allocations`) was written only by clusters, instances and enclaves.
- The project quota check (`services/lifecycle.py`) counted endpoints, training jobs and bare metal, but not clusters.

As a result, bare metal skipped the tenant quota and the regional pools, and platform clusters skipped the project quota.

## The model

| Level | Limit | What is counted | Code |
|---|---|---|---|
| Regional pool | `regions[].pools` in the catalogue | Every tenant's `max(reserved, in use)` from `platform_allocations` and reservations | `products/platform/placement.py` `check`, `holdings` |
| Tenant | `platform_tenant_quotas`, or else `organisations.gpu_quota_total` | The same rows, for one tenant across regions | `placement.tenant_held` |
| Project | `projects.gpu_quota` | The project ledger below | `services/capacity.py` |
| Kueue queue | `wl_queue_settings.gpu_quota` (≤ project quota) | Admitted workloads | `products/workloads/kueue.py` |

## The project ledger

For each project:

    in_use = max(cluster, workloads) + direct

- **cluster**: GPUs of the project's platform clusters (`platform_allocations` of kind `cluster`). The nodes are held whether anything runs on them or not.
- **workloads**: dedicated and batch endpoints (`max_replicas × gpus_per_replica`) and queued or running training jobs.
  - They run on the project's clusters, so they add nothing until they need more than the clusters have.
  - Workloads on a cluster attached from outside the platform have no allocation row, so they count in full.
- **direct**: resources that hold GPUs by themselves.
  - Instances and enclaves come from `platform_allocations`.
  - Bare-metal nodes come from `bare_metal_allocations` with status `allocated`. That table is the source for bare metal because it also covers manual and migrated allocations. The matching `platform_allocations` row of kind `bare_metal` exists for pool accounting only, so it is not counted a second time.

Every path that adds GPUs checks `capacity.fits(project, gpus, kind)`:

| Path | Kind |
|---|---|
| Endpoint create, deployment scale | workload |
| Training job | workload |
| Workspace start | workload |
| Platform cluster create and scale | cluster |
| Instance launch, enclave create | direct |
| Bare-metal order | direct |

## Bare metal in the pools

A bare-metal order now does the following:

1. Checks the project ledger.
2. Places the order in a region: `region` in the request, or else the catalogue default. Sovereignty rules apply as for other products.
3. Runs `placement.check`, which checks the tenant quota and then the regional pool, and preempts preemptible instances if needed.
4. Provisions the hosts.
5. Writes a `platform_allocations` row: kind `bare_metal`, `gpus = nodes × 8`, `billing_sku node.<type>.bare_metal`.

Release ends the row (`baremetal/service.py` `release`).

Bare metal is billed on node-seconds from acceptance, not on metered GPU-seconds. For that reason, the reconciliation check "ledger against inventory" skips `bare_metal` rows.

The catalogue has no B200 pool, so B200 bare-metal orders are refused with `capacity_unavailable` until the operator adds one (`skus.yaml`, then regenerate `skus.lock`).

## The contract

`GET /v1/platform/contract` returns:

- `in_use.gpus`: the sum of the project ledgers in the tenant.
- `in_use.projects`: one row per project, with `cluster_gpus`, `workload_gpus`, `direct_gpus` and `in_use`.
- `in_use.pools`: the regional pool view, kept for the capacity screens.

A dedicated endpoint on an 8-GPU cluster counts 8, not 16.

## Changing a project's quota

`PATCH /v1/projects/{id}/quota` with `{"gpu_quota": n}`:

- Only organisation admins may call it. Another tenant's project returns 404.
- `n` must be no more than the organisation's unallocated quota plus the project's current quota (`quota_exceeded`).
- `n` must be no less than the project ledger's `in_use` (`quota_below_use`, 409) and no less than the Kueue queue quota (`quota_below_queue`, 409).
- The change is sent to the OrchestrationAdapter (`set_quota`) and written to the audit log as `project.quota`, with the before and after values and the GPUs held.

Tests: `api/tests/test_capacity_ledger.py`.
