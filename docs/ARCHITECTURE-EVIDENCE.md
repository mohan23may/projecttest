# Architecture evidence: AI Cloud platform

Audit of branch `claude/phase-5a-rating-sync` (head `68e8c3c`), 11 December 2026. Each area has the same five parts:
(a) components and calls, (b) workflow steps with repo `file:line`, (c) upstream backing, (d) build status, (e) gaps.

Conventions:

- Repo paths are relative to the repository root. `api/app/...` is the FastAPI console API; `web/...` is the Next.js
  console.
- Upstream references take the form `owner/repo@tag path:line`. Each was checked in a shallow sparse clone at that
  tag on 2026-12-11. "Spec" references cite the section by number. www.rfc-editor.org and openid.net could not be
  reached from this session (proxy 403), so spec sections are cited from the published documents and were not
  re-fetched. arXiv was reached, and the papers were checked there.
- Status words:
  - **built**: real code path, tested;
  - **real-adapter**: a real client exists but has only been run against stubs or recordings;
  - **mock**: only the mock runs;
  - **chart-only**: Helm or Kustomize values with no live install;
  - **docs-only**: described but not implemented.
- Files that another agent is editing at the time of writing: `api/app/products/deploy/`, `deploy/charts/vllm-endpoint/`,
  `perf/lm_eval/` and `api/app/products/optimiser/`. Line numbers there may move.

## Fix status (branch `claude/arch-fixes`, 11 December 2026)

The audit text below is kept as found. This table records which gaps have been fixed since, with the commit and the
test that shows the fix. "Open" means not fixed on this branch; the reason is given.

| Gap | Status | Commit | Test |
|---|---|---|---|
| 4(e)4, 6(e)1 Kueue cannot admit TrainJob | Fixed: Kueue 0.17.8 (TrainJob integration, `kueue@v0.17.8 pkg/controller/jobs/trainjob/trainjob_controller.go:56`, runtimePatches `:289-304`), Kubeflow Trainer 2.4.0 and KubeRay 1.6.2 as platform apps | `0073c34` | `api/tests/test_platform_manifests.py` |
| 4(e)5 RayJob not admitted, pytorchjob without operator | Fixed: `ray.io/rayjob`, `ray.io/raycluster` enabled, `kubeflow.org/pytorchjob` removed | `0073c34` | `test_platform_manifests.py::test_kueue_enables_trainjob_and_rayjob_integrations` |
| 4(e)3, Top 5 Kueue cohort inert | Fixed: tenant ClusterQueues in cohort `gpu-pool`, `borrowingLimit: 0`, `lendingLimit` = quota, `reclaimWithinCohort: Any`; one flavor set | `0073c34` | `test_workloads_jobs.py`, `test_platform_manifests.py` |
| 4(e)6 Kueue below v1beta2 | Kept below 0.21 on purpose: 0.17.8 serves v1beta1 and v1beta2 (storage v1beta2) | `0073c34` | — |
| 6(e)2 `podSpecOverrides` | Fixed: `runtimePatches` (`trainer@v2.4.0 pkg/apis/trainer/v1alpha1/trainjob_types.go:124`, `:329-347`) | `0073c34` | `test_workloads_jobs.py` |
| 6(e)3 TRL `torch_dtype` | Fixed: `dtype` (`trl@v1.20.0 trl/trainer/model_config.py:91`); TRL 1.20.0 and LLaMA-Factory 0.9.5 pinned (docs/FINE-TUNING.md) | `0073c34` | `test_finetuning_units.py::test_trainer_framework_pins_and_trl_dtype` |
| 5(e)1-3 dcgm-exporter 4.10.0 | Fixed: `config.metrics[0].fields` (no `-f`), `DCGM_METRIC_SCHEME=units`, `DCGM_FI_PROF_SM_UTIL_RATIO` on; names from `default-counters.csv` | `6cf0a6d` | `test_fleet_dcim.py::test_prometheus_telemetry_reads_dcgm_exporter_4_10_names_by_default`, `test_platform_manifests.py` |
| 1(e)2 Ephemeral signing key, no history | Fixed: the key file is required outside mock mode (startup guard and signer); retired keys in `BAREMETAL_SIGNING_PREVIOUS_KEYS_FILE`; verify returns `key_status` and `key_history`. No KMS adapter | `68bb0f8` | `test_contract.py` (rotation, unknown key), `test_security.py` (guard) |
| 1(e)1 (step-up part), 2(e)5, 3(e)5 API never checks `acr` | Fixed: contract accept, reservations and invoices need `acr` ≥ `ORG_ADMIN_MIN_LOA` in OIDC mode (401 `step_up_required`, RFC 9470 header) | `a7c9fb2` | `test_security.py::test_step_up_*` |
| 1(e)3, 4(e)2, Top 3 Two capacity ledgers | Fixed: one ledger (docs/CAPACITY-LEDGER.md); bare metal in tenant quota and pools; clusters, instances and enclaves in the project quota; contract `in_use` from the ledger | `33d1272` | `test_capacity_ledger.py` |
| 1(e)4 Project quota frozen | Fixed: `PATCH /v1/projects/{id}/quota` (org admin, bounded, audited) | `33d1272` | `test_capacity_ledger.py::test_project_quota_change_*` |
| 2(e)1 No separation of duties | Fixed: approve and reject need `manage`; the author cannot approve | `113c21c` | `test_roles_duties.py` |
| 2(e)2 Inference users cannot create keys | Fixed: scope `inference` needs `use` | `113c21c` | `test_roles_duties.py`, `test_endpoints.py` |
| 2(e)6 `/v1/prices` to anyone | Fixed: org admins and members with `create`; contract mode empty | `113c21c` | `test_roles_duties.py::test_prices_follow_the_role` |
| 2(e)7 Service-account principals | Documented as not supported (no model or credential); grants refuse them | `113c21c` | `test_roles_duties.py::test_service_account_principals_are_refused` |
| 2(e)3 UI hides the members form from project admins | Open: console change (`web/` out of scope for this branch) | — | — |
| 2(e)5 Break-glass | Procedure written: docs/BREAK-GLASS.md (not code) | `ddc375c` | — |
| 3(e)1 Keycloak version skew | Fixed: `image.tag: "26.8.2"` (chart keycloakx 7.4.0 defaults to 26.8.1) | `79d0a8a` | `scripts/check-chart-values.py` |
| 3(e)2 oauth2-proxy v7.7.1 | No doc claimed v7.7.1; every pin and doc says v7.15.6 | — | — |
| 4(e)1 No OS provisioner | Documented (docs/PROGRAMME-STATUS.md, Project B) with the unbuilt adapters | `ddc375c` | — |
| 4(e)7 Slurm QOS and account | Fixed in the adapter and mock: one account and GPU QOS (GrpTRES) per project, association per user, jobs carry `account` and `qos` (`SchedMD/slurm@slurm-25-05-9-1` data_parser v0.0.40) | `95a892e` | `test_workloads_slurm.py::test_each_project_gets_*`, `::test_rest_client_creates_qos_*` |

## Upstream versions verified

| Component | Platform pin (where) | Checked at | Result |
|---|---|---|---|
| Kueue | chart 0.12.2 (`deploy/argocd/platform-apps/values.yaml:121-123`) | `kubernetes-sigs/kueue@v0.12.2` | CRD fields OK; **no TrainJob or RayJob integration enabled** (see 4, 6) |
| Kubeflow Trainer | **not pinned, not deployed** | `kubeflow/trainer@v2.4.0` (latest), plus v2.0.0 to v2.3.0 | TrainJob fields OK; `podSpecOverrides` only exists at v2.0.0 |
| dcgm-exporter | chart 4.10.0 (`platform-apps/values.yaml:50-52`) | `NVIDIA/dcgm-exporter@4.10.0` | **Classic field names gone from the CSVs; `-f` flag rejected by the chart** (see 5) |
| vLLM | image v0.35.0 (`deploy/charts/vllm-endpoint/values.yaml:19`) | `vllm-project/vllm@v0.35.0` | All metric names used are present |
| oauth2-proxy | chart 10.7.4 = v7.15.6 (`platform-apps/values.yaml:104-109`, `docker-compose.yml:95`) | `oauth2-proxy/oauth2-proxy@v7.15.6`, also `@v7.7.1` | All config keys present in both. The repo pins **v7.15.6, not v7.7.1** |
| Keycloak | Helm `keycloakx` 7.4.0, whose default image is **26.8.1** (`platform-apps/values.yaml:101-103`); local compose **26.8.2** (`docker-compose.yml:53`); TF provider `keycloak/keycloak ~> 5.11` (`infra/modules/keycloak/main.tf:15-21`) | `keycloak/keycloak@26.8.2`, `codecentric/helm-charts@keycloakx-7.4.0` | Mapper IDs and attribute keys OK |
| Slinky slurm-operator | chart 0.3.0 (`platform-apps/values.yaml:124-128`) | `SlinkyProject/slurm-operator@v0.3.0` (Slurm 25.05 images), `SchedMD/slurm@slurm-25-05-9-1` | slurmrestd v0.0.40 data_parser still shipped in 25.05; fields OK |
| LLaMA-Factory | **not pinned** (trainer images not built) | `hiyouga/LLaMA-Factory@v0.9.5` (latest) | All rendered keys present |
| TRL | **not pinned** | `huggingface/trl@v1.20.0` (latest) | GRPOConfig keys OK; **`torch_dtype` is now `dtype`** |
| Papers | — | arXiv 2204.02311 (PaLM, App. B p.66), 2106.09685 (LoRA), 2305.14314 (QLoRA) | MFU formula and 46.2% figure confirmed |

---

## 1. Organisation

### (a) Components and calls

```
Operator (Keycloak operator realm or X-Operator-Key in mock)
  -> POST /v1/internal/platform/orders (platform/internal.py)
       -> OrchestrationAdapter.create_org (adapters/orchestration.py; mock | rafay=NotImplemented)
       -> PlatformMockBilling.create_account (platform/adapters.py)
       -> DB: organisations, users(is_org_admin), entitlements, platform_orders
Org admin (browser) -> oauth2-proxy -> console API
  -> GET /v1/platform/contract, POST /accept, POST /verify (platform/contract.py)
       -> placement.holdings / active_reservations (platform/placement.py)
       -> baremetal/signing.py (Ed25519)
  -> GET /v1/usage (routers/usage.py) -> services/usage.py <- usage_events, rated_usage <- services/ledger.py
       <- MeteringAdapter (adapters/metering.py; mock | rafay=NotImplemented)
       <- BillingAdapter (adapters/billing.py; mock | solvimon/monetize360/amdocs=NotImplemented)
  -> GET /v1/platform/billing/* (platform/routes.py:720-748) -> reconciliation.py
Console: web/components/screens/Contract.tsx (Capacity > Contract and capacity, admin tab, web/lib/nav.ts:91)
```

### (b) Workflow

| # | Step | Repo evidence |
|---|---|---|
| 1 | Tenancy rule: every table carries `organisation_id`, and every query filters on it | `CLAUDE.md` rule 4; `api/app/models.py:19-25` (Organisation), `:81-92` (Project.organisation_id) |
| 2 | Operator order creates the org (tenant id = org id), the Rafay org, the billing account, the first admin user and the entitlements. Idempotent on `order_ref` | `api/app/products/platform/internal.py:35-80`. Admin user `:66-67`; `orch.create_org` `:63`; billing `:64` |
| 3 | Committed capacity = `organisations.gpu_quota_total`, plus optional per-GPU-type `platform_tenant_quotas` set by the operator | `platform/contract.py:40-42`; `platform/internal.py:97-111` |
| 4 | Pool accounting per region and GPU type. A tenant holds `max(reserved, in_use)`; preemptible capacity runs on what nobody holds | `platform/placement.py:1-14`, `:88-96`, `:114-127`, `:147-180` |
| 5 | Reservations (org admin) are checked against tenant quota and the pool, and may preempt | `platform/routes.py:417-425` |
| 6 | Contract view returns committed, reserved, allocated to projects (sum of `projects.gpu_quota`), unallocated (committed − allocated), in use and held per project | `platform/contract.py:85-122` |
| 7 | Sign-off: the terms dict (order, services, SKUs, tenancy, sovereign, billing_mode, committed) is hashed with SHA-256 over canonical JSON. The platform Ed25519 key signs `{org, order, terms_sha256, signed_by, signed_at}`. Repeat calls are idempotent; changed terms give 409 | `platform/contract.py:45-55`, `:125-148`; `baremetal/signing.py:50-57` |
| 8 | Verify: checks the key id, the Ed25519 signature and that the hash still matches the current terms | `platform/contract.py:151-165`; `baremetal/signing.py:60-65` |
| 9 | Billing modes: `usage` or `contract`. In contract mode, billing starts at the acceptance of each bare-metal allocation | `models.py:25`; `baremetal/service.py:319-320`, `:339-358` |
| 10 | Metering: usage events copied from the MeteringAdapter, rated lines and prices from the BillingAdapter, into `usage_events`, `price_cache` and `rated_usage` | `services/ledger.py:1-12`; `adapters/metering.py:48-50`; `adapters/billing.py:61-65` |
| 11 | The org admin sees `/v1/organisation` (quota, free quota), the org-wide `/v1/usage` (no `project_id`), FOCUS export, `/platform/capacity`, invoices and reconciliation | `routers/projects.py:35-39`; `routers/usage.py:39-44`, `:54-63`; `platform/routes.py:454-472`, `:720-748` |
| 12 | Console: Contract tab (admin only), Accept → Confirm → Verify buttons, tiles for committed, reserved, allocated, unallocated and in use | `web/components/screens/Contract.tsx:29-68`; `web/lib/nav.ts:90-92` |

### (c) Upstream backing

| Step | Backing |
|---|---|
| 7-8 | Ed25519: RFC 8032 §5.1 (PureEdDSA over the message). Implementation: `pyca/cryptography` `Ed25519PrivateKey.sign`. Canonical JSON here is `json.dumps(sort_keys, separators)`, **not** RFC 8785 JCS (number and Unicode canonicalisation differ) |
| 7 | SHA-256: FIPS 180-4 |
| 10-11 | FinOps FOCUS 1.4 columns (SPEC.md 17.4; `services/usage.py:13` pins `FOCUS_VERSION="1.4"`). Not re-fetched |
| 2 | Rafay org and project APIs: no public reference (SPEC.md 17.7). `RafayOrchestration` raises `NotImplementedError` (`adapters/orchestration.py:108-110`) |

### (d) Status

- Tenancy scoping, orders, quota, placement, reservations and the contract sign-off and verify are **built**, with
  tests, on SQLite or Postgres.
- Rafay org, billing platform and metering are **mock**: `NotBuiltBilling` at `adapters/billing.py:124-126` and
  `NotBuiltMetering` at `adapters/metering.py:146-148`.

### (e) Gaps

1. **The sign-off is not a customer signature.** The platform's own key signs on the admin's behalf. There is no
   customer key, no WebAuthn or `acr` step-up check at the API at signing time, and no detached document (PDF) hash.
   Its evidential value rests on the audit log plus the platform key.
2. **The signing key is ephemeral by default.** With `BAREMETAL_SIGNING_KEY_FILE` unset, a new key is generated at
   every process start (`baremetal/signing.py:27-28`, `config.py:75`). After a restart, every stored sign-off fails
   verification (`signature_invalid`). The key is shared with the bare-metal reports. There is no KMS or HSM, no key
   rotation, and no published key history.
3. **Two capacity ledgers that do not meet.** The contract's `in_use` comes from `platform_allocations`, which only
   clusters, instances and enclaves write (`platform/routes.py:189, 249, 309, 366, 669`). Bare metal, training jobs
   and dedicated endpoints are counted in `services/lifecycle.py:27-38` against the project quota, not in the pools.
   As a result:
   - bare-metal orders never hit the tenant quota or the pool check (`routers/bare_metal.py:47-50`);
   - platform clusters never hit the project quota (`platform/routes.py:173-175`).
4. **Project quota is frozen after creation.** There is no API to change `projects.gpu_quota`. `PATCH /projects`
   only changes lifecycle settings (`routers/projects.py:133-148`).
5. **Rafay, metering and billing are mock only.** The contract has no amounts, no term dates and no SLA.
6. Canonical JSON is not RFC 8785, so a third-party verifier must reproduce Python's `json.dumps` exactly.

---

## 2. Roles and responsibilities

### (a) Components

`models.User.is_org_admin` (`models.py:51`) is set from the Keycloak `groups` claim (`auth.py:199`). Project roles
are held in `role_bindings` (`models.py:108-115`); a binding's principal is a group or a user (`schemas.py:6-10`).
`permissions.py` resolves the actions: `ROLE_ACTIONS` (`:8-13`), `allowed_actions` (`:47-54`, org admin = all),
`require` (`:57-69`, the SPEC 15.4 order: org match, then entitled, then enabled, then role) and `require_org_admin`
(`:72-74`). `/v1/me/access` feeds the console menu (`routers/projects.py:228-246`).

Action mapping:

| Role | Actions |
|---|---|
| project_admin | read, use, create, manage |
| developer | read, use, create |
| inference_user | read, use |
| viewer | read |

### (b) Permission matrix

Key: OA = org admin, PA = project_admin, Dev = developer, IU = inference_user, V = viewer.

| Action | OA | PA | Dev | IU | V | Check (file:line) |
|---|---|---|---|---|---|---|
| Create project | Y | – | – | – | – | `require_org_admin`, `routers/projects.py:61` |
| Create group | Y | – | – | – | – | `routers/projects.py:182` |
| Invite member (grant or revoke a role binding) | Y | Y | – | – | – | `manage`, `routers/projects.py:205`, `:218`. The console shows the form only to OA (`web/components/screens/ProjectSettings.tsx:14`) |
| Enable services in project | Y | Y | – | – | – | `manage`, `routers/projects.py:153` |
| Project lifecycle settings (eval gate) | Y | Y | – | – | – | `manage`, `routers/projects.py:137` |
| Set the Kueue queue quota | Y | Y | – | – | – | `manage`, `products/workloads/jobs_routes.py:134` |
| Create or deploy an endpoint | Y | Y | Y | – | – | `create`: `routers/endpoints.py:73`, `:97`, `:127`, `:155`; `products/deploy/routes.py:255`, `:372` |
| Use the playground or call an endpoint in the console | Y | Y | Y | Y | – | `use`, `routers/playground.py:18` |
| Fine-tune (launch, cancel, resume) | Y | Y | Y | – | – | `create`: `products/workloads/models_routes.py:257`; `finetune_routes.py:245`, `:265` |
| Register or deploy a checkpoint | Y | Y | Y | – | – | `finetune_routes.py:174`, `:191-192` |
| Approve, reject or archive a model version | Y | Y | Y | – | – | `create`, `routers/models.py:117` |
| Create an API key | Y | Y | Y | – | – | `create`, `routers/api_keys.py:45` |
| Revoke another user's key | Y | Y | – | – | – | `routers/api_keys.py:28-29`, `:68-69` |
| Inference policies (project, per key) | Y | Y | – | – | – | `manage`, `products/inference/control.py:111`, `:125`, `:131` |
| View project usage and cost | Y | Y | Y | Y | Y | `read`, `routers/usage.py:41` |
| View org-wide usage and FOCUS export | Y | – | – | – | – | `routers/usage.py:43` |
| View price list | any signed-in user | | | | | `routers/usage.py:89` (no project check) |
| Invoices, shadow invoice, reconciliation | Y | – | – | – | – | `platform/routes.py:723`, `:732`, `:740`, `:748` |
| Reservations, capacity, marketplace purchase, orders, sovereignty | Y | – | – | – | – | `platform/routes.py:419`, `:446`, `:457`, `:485`, `:533`, `:573`, `:597`, `:626` |
| Sign or verify the contract | Y | – | – | – | – | `platform/contract.py:89`, `:129`, `:154` |
| Serverless signup | Y | – | – | – | – | `inference/control.py:231` |
| Clusters (create, scale, upgrade, delete) | Y | Y | Y | – | – | `create`, `platform/routes.py:162`, `:225`, `:320` |
| Bare metal: order, release, reboot, reimage, images | Y | Y | Y | – | – | `create`: `routers/bare_metal.py:47`, `:67`; `baremetal/routes.py:98`, `:114`, `:220`, `:233` |
| Bare metal: accept allocation (starts contract billing) | Y | Y | – | – | – | `manage`, `baremetal/routes.py:207` |
| Bare metal: fleet ops (inventory, lifecycle, break-fix) | operator only | | | | | `baremetal/routes.py:27` (`Depends(operator)`) |
| Fleet and DCIM operator views | operator only | | | | | `fleet/routes.py:22-23` |

Operator identity:

- `AUTH_MODE=mock`: `X-Operator-Key`, compared in constant time (`auth.py:370-380`).
- `oidc`: an operator-realm token carrying the `platform-operator` role and an optional `acr` (`auth.py:336-355`).
  Every state-changing operator request is written to `operator_audit_log` (`auth.py:358-367`).

### Settings screens

`/settings` has three tabs: Project and members, Marketplace, Confidential AI (`web/app/p/[project]/settings/page.tsx:8-10`,
`web/lib/nav.ts:97-101`). Tabs marked `admin` (Contract, Quotas, Invoices, Operator view) are hidden for non-admins
(`web/lib/nav.ts:3`, `:68`, `:83`, `:91-92`).

### Break-glass

**None.** No break-glass account, emergency-access role or procedure appears in code, Terraform or docs (search over
`*.py`, `*.ts(x)`, `*.tf`, `*.yaml` and `*.md`). The nearest equivalents:

- the Keycloak bootstrap admin from the secret store (`deploy/components/keycloak/values.yaml:21-26`);
- the dev-only operator key, which cannot start outside mock mode (`security.py:43-47`).

### Open review items D2–D11

**No review items labelled D2–D11 exist in the repo.**

- `docs/TEST-SCENARIO.md` uses D, D2, D3, D4, D5 and D6 as walkthrough section headings, not review items:
  - D2: platform, inference and AI-workload screens (`:122`)
  - D3: journeys (`:168`)
  - D4: assistant (`:203`)
  - D5: forecast (`:227`)
  - D6: walkthrough fixes (`:247`)
- D7 to D11 do not appear anywhere.

### (c) Upstream backing

| Item | Backing |
|---|---|
| Role model | SPEC.md 15.3 and 15.4. NIST RBAC (INCITS 359) as general reference |
| Group-to-role mapping | Keycloak group membership mapper (`keycloak/keycloak@26.8.2 services/src/main/java/org/keycloak/protocol/oidc/mappers/GroupMembershipMapper.java:59`) |
| SCIM group provisioning (SPEC 17.4) | RFC 7643 and 7644. **Not implemented** |

### (d) Status

The permission checks are **built**, with tests (acceptance tests 11-17 in SPEC 15.10). The Rafay role sync
(`orch.bind_group`) is **mock**.

### (e) Gaps

1. **No separation of duties on model promotion.** A developer can approve their own model version
   (`routers/models.py:114-117` uses `create`).
2. **Inference users cannot create API keys** (`api_keys.py:45` needs `create`), so outside the console playground
   they can call endpoints only with a key someone else made. SPEC 15.3 says "Call endpoints".
3. **UI and API disagree.** The API lets PA manage bindings; the UI says "Organisation admins manage members" and
   hides the form (`ProjectSettings.tsx:14`, `:42`).
4. **No invitation flow.** Users appear only by just-in-time sign-in, with no email invite or pending-member state.
   No SCIM. No user deprovisioning except through the IdP.
5. **No break-glass procedure**, and no time-bound elevation. The org-admin MFA is enforced only by the Keycloak flow;
   the API never checks `acr` or `amr` for org-admin actions such as contract sign-off.
6. **`/v1/prices` is visible to any user, including viewers**, regardless of billing mode.
7. **Service-account principals** are in the data model (`models.py:112`) but `GrantIn` refuses them (`schemas.py:7`).

---

## 3. Login (Keycloak)

### (a) Components and calls

```
Browser --TLS--> Envoy Gateway (platform-gateway/https)
  --> oauth2-proxy v7.15.6 (BFF; deploy/components/oauth2-proxy/values.yaml)
        --authorize (code+PKCE S256)--> Keycloak realm "platform", client "console" (confidential)
        <--code-- ; --token (code_verifier, client_secret)--> Keycloak
        session: encrypted __Host-console cookie (access/ID/refresh tokens), refresh every 4m
  --> /v1/*  with X-Forwarded-Access-Token: <access JWT>  --> console-api (FastAPI)
        auth.py: JWKSCache(discovery -> jwks_uri) -> RS256 verify -> iss/aud/exp/nbf/lifetime
        -> user_from_claims: email, tenant_id -> organisation, groups -> is_org_admin + group sync
        -> permissions.require(...)
  --> /      --> console-web (Next.js)
Keycloak brokers customer IdP (OIDC/SAML; infra/modules/keycloak/brokering.tf); operator realm separate (operator.tf)
```

### (b) Workflow

| # | Step | Repo evidence |
|---|---|---|
| 1 | The browser hits the console. oauth2-proxy has no session, so it redirects to Keycloak `/auth` with `response_type=code`, `scope=openid email profile`, `code_challenge_method=S256` | `deploy/components/oauth2-proxy/values.yaml:35-44` |
| 2 | Keycloak realm `platform` signs the user in, with OTP or WebAuthn conditional on the `org-admin` role, or brokers the customer's IdP | `infra/modules/keycloak/main.tf:28-94`; `mfa.tf:3-16`, `:18-100`; `brokering.tf:15-95` |
| 3 | Client `console`: confidential, standard flow only, no implicit, no direct grants, PKCE S256, `full_scope_allowed=false`, exact redirect `https://<host>/oauth2/callback` | `infra/modules/keycloak/main.tf:173-190`. Local export: `deploy/local/keycloak/platform-realm.json:47-62` |
| 4 | Mappers on `console`: audience `console-api` (access token only); user attribute `organisation_id` → `tenant_id`; group membership → `groups` (`full.path=false`) | `main.tf:204-224`, `:256-265`; `platform-realm.json:67-86` |
| 5 | Lifetimes: access 5 min, SSO idle 30 min, SSO max 10 h, refresh tokens single-use (`revoke_refresh_token`, max reuse 0), login code 30 min | `infra/modules/keycloak/variables.tf:42-54`; `main.tf:42-50`; `platform-realm.json:16-19` |
| 6 | oauth2-proxy redeems the code and stores the tokens in a split encrypted cookie (`__Host-`, Secure, HttpOnly, SameSite=Lax, 10 h, refresh 4 min, per-request CSRF cookie) | `oauth2-proxy/values.yaml:46-57` |
| 7 | oauth2-proxy forwards `/v1/` to the API with the access token (`pass_access_token`) and no user headers. `/v1/` is an API route (401, not redirect). Skip-auth: `/healthz`, `/plan`, `/_next/static/` | `oauth2-proxy/values.yaml:59-73` |
| 8 | The API takes the bearer, or the forwarded header from oauth2-proxy. State-changing requests that came through the cookie must send `X-Console-Request: 1` (CSRF) | `api/app/auth.py:216-226`, `:287-288`; `config.py:112` |
| 9 | JWKS: discovery document `.well-known/openid-configuration`; its `issuer` must equal `OIDC_ISSUER`; keys are filtered to RSA, `sig`, RS256, with a `kid`. Cached 300 s; an unknown `kid` triggers a refetch at most every 30 s | `auth.py:89-126`; `config.py:96-106` |
| 10 | Token check: `alg` must be RS256 (no `none` or HS*); RSA keys of at least 2048 bits; signature; `iss`; `aud` contains `console-api`; `exp` and `nbf` with 60 s leeway; `exp − iat ≤ 3600` | `auth.py:129-162`, `:54`, `:72-80`; `config.py:106`, `:109` |
| 11 | Org and role resolution: `email` required and `email_verified≠false`; `tenant_id` must name an existing organisation; just-in-time user creation; an existing user of another tenant gets 403 `tenant_mismatch`; `is_org_admin = 'org-admins' in groups`; IdP-sourced groups are synced | `auth.py:179-210` |
| 12 | Sign-in audit: the first request per Keycloak `sid` (hashed) writes `auth.sign_in` with `azp`, `acr`, `amr` and `idp` | `auth.py:254-275` |
| 13 | Sign-out: `/oauth2/sign_out` clears the cookie and calls the Keycloak end-session endpoint with `id_token_hint` | `oauth2-proxy/values.yaml:75-77` |
| 14 | Operators: a separate realm `operators`, MFA for all, role `platform-operator`, audience `operator-api`, its own oauth2-proxy release | `infra/modules/keycloak/operator.tf:8-180`; `auth.py:336-392`; `deploy/components/oauth2-proxy-operator/values.yaml` |
| 15 | `AUTH_MODE=mock`: `Authorization: Bearer dev:<email>` for an existing user (`auth.py:302-308`). Refused in staging and production (`security.py:41-42`). Bearer `dev:` is rejected in oidc mode (`auth.py:219`). `OPERATOR_KEY` is refused outside mock (`security.py:43-47`) | `config.py:4-13`; `security.py:34-57` |

### (c) Upstream backing per step

| # | Upstream |
|---|---|
| 1 | RFC 6749 §4.1.1 (authorisation request); RFC 7636 §4.3 (`code_challenge`, `code_challenge_method=S256`); OIDC Core 1.0 §3.1.2.1 (`scope=openid`). Option keys at `oauth2-proxy/oauth2-proxy@v7.15.6`: `pkg/apis/options/legacy_options.go:571` `code_challenge_method`, `:535` `provider`, `:539` `oidc_issuer_url`, `:540` `insecure_oidc_allow_unverified_email`. Same keys exist at `@v7.7.1`: `legacy_options.go:542`, `:514` |
| 2 | OIDC Core §3.1.2.3-3.1.2.5. Keycloak conditional-OTP flow (TF provider resources) |
| 3 | `keycloak/keycloak@26.8.2 server-spi-private/src/main/java/org/keycloak/protocol/oidc/OIDCConfigAttributes.java:64` `pkce.code.challenge.method`, `:93` `post.logout.redirect.uris`. RFC 6749 §3.1.2 (exact redirect URI); OAuth 2.0 Security BCP (RFC 9700) §2.1 (PKCE for confidential clients) |
| 4 | Keycloak@26.8.2: `services/.../oidc/mappers/AudienceProtocolMapper.java:41` `included.client.audience`, `:76` `oidc-audience-mapper`; `UserAttributeMapper.java:69` `oidc-usermodel-attribute-mapper`; `GroupMembershipMapper.java:49`, `:59` `full.path`, `oidc-group-membership-mapper`; `OIDCAttributeMapperHelper.java:55-70` `claim.name`, `jsonType.label`, `access.token.claim`, `id.token.claim`, `userinfo.token.claim`; `services/.../protocol/ProtocolMapperUtils.java:55` `user.attribute`. RFC 7519 §4.1.3 (`aud`) |
| 5 | Keycloak@26.8.2 `core/.../idm/RealmRepresentation.java:51-56` (`revokeRefreshToken`, `refreshTokenMaxReuse`, `accessTokenLifespan`, `ssoSessionIdleTimeout`, `ssoSessionMaxLifespan`). RFC 9700 §4.14.2 (refresh token rotation) |
| 6 | RFC 6749 §4.1.3 (token request); RFC 7636 §4.5 (`code_verifier`); RFC 6265bis `__Host-` prefix. oauth2-proxy@v7.15.6 `pkg/apis/options/cookie.go:17-26` (`cookie_domains`, `cookie_expire`, `cookie_refresh`, `cookie_samesite`, `cookie_csrf_per_request`, `cookie_csrf_expire`); `sessions.go:5` `session_store_type` |
| 7 | oauth2-proxy@v7.15.6 `options.go:56` `api_routes`, `:58` `skip_auth_routes`, `:59` `skip_jwt_bearer_tokens`; `legacy_options.go:199` `pass_access_token`, `:200` `pass_user_headers`, `:204` `set_xauthrequest`. RFC 6750 §2.1 (bearer header) |
| 8 | RFC 6750 §2.1; OWASP CSRF custom-header defence (not fetched) |
| 9 | OIDC Discovery 1.0 §3 and §4.3 (issuer must match); RFC 7517 §4.2 (`use`), §4.5 (`kid`) |
| 10 | OIDC Core §3.1.3.7 (ID-token-style validation applied to access tokens: `iss`, `aud`, `exp`); RFC 7519 §4.1.1-4.1.6; RFC 7518 §3.3 (RS256); RFC 8725 §3.1-3.2 (algorithm allow-list, no `none`) |
| 11 | OIDC Core §5.1 (`email`, `email_verified`); custom claims per §5.1.2 |
| 12 | OIDC Core §2 (`acr`, `amr`, `azp`); OIDC Front-Channel/Back-Channel `sid` |
| 13 | OIDC RP-Initiated Logout 1.0 §2 (`id_token_hint`). oauth2-proxy@v7.15.6 `legacy_options.go:564` `backend_logout_url`, `options.go:35` `whitelist_domains` |
| 14 | Same as above; RFC 7519 `aud`=`operator-api` |
| 15 | Repo-only (development mode) |

### (d) Status

- API JWT validation, claim mapping, the CSRF header and the mock guard are **built** and unit-tested.
- The Keycloak realms are **Terraform validated only** (`tofu validate`; no plan or apply, per
  `docs/PROGRAMME-STATUS.md:149`). The local realm runs under docker compose (`scripts/sso-local.sh`).
- oauth2-proxy is **chart-only** for production and runs locally.

### (e) Gaps

1. **Version skew.** Production Keycloak is 26.8.1 (chart default image; `deploy/components/keycloak/values.yaml`
   sets no tag) and local is 26.8.2. Pin `image.tag`.
2. **oauth2-proxy is v7.15.6, not v7.7.1.** If v7.7.1 is required, the keys used still exist there (verified), but
   the docs and pins say 7.15.6.
3. **Production Keycloak starts with `--http-enabled=true --hostname-strict=false`**
   (`deploy/components/keycloak/values.yaml:4-10`). This relies on TLS termination at the gateway. Hostname should be
   pinned.
4. **No token revocation or introspection.** A stolen access token is valid for up to 5 min plus 60 s leeway; the
   API never calls the introspection endpoint (RFC 7662) and keeps no `jti` deny-list.
5. **Org-admin MFA is not checked by the API.** The API does not require `acr` or `amr` for org-admin routes; only
   operators have `OPERATOR_REQUIRED_ACR` (`config.py:119`).
6. **SCIM is absent**, so group changes apply only at the next sign-in. Users are never deprovisioned in the console
   DB.
7. **`users.email` is globally unique** (`models.py:50`). The same email cannot exist in two tenants.
8. **Cookie session store only.** Large group lists could overflow it (noted at `oauth2-proxy/values.yaml:18-22`).
   There is no Redis option deployed.

---

## 4. Bare metal allocation and scheduling

### (a) Components and calls

```
Provisioning (no MAAS, Ironic or Metal3 anywhere in the repo):
  NetBox (InventoryAdapter: mock | netbox REST)        products/baremetal/adapters/inventory.py
  Redfish BMC (LifecycleAdapter: mock | redfish; nico, bcm = NotImplemented)  adapters/lifecycle.py
  Fabric (NetworkAdapter: mock; bluefield/cisco/ufm = NotImplemented)        adapters/network.py
  Validation/attestation/image scan (mock; nvidia/tpm = NotImplemented)      adapters/validation.py
  Reconciler worker -> service.reconcile_fleet -> onboard -> statemachine.transition
  Customer POST /v1/bare-metal -> service.provision -> OrchestrationAdapter.allocate_bare_metal (mock)
  DCIM: adapters/dcim.py (mock | netbox; readings mock | redfish)
Scheduling:
  Kueue v0.12.2 (deploy/components/kueue, platform-config/manifests/kueue.yaml; per-project CQ/LQ from
    products/workloads/kueue.py, applied by JobAdapter mock | k8s server-side apply)
  Slurm via Slinky slurm-operator 0.3.0 (Slurm 25.05) + slurmrestd v0.0.40 (products/workloads/adapters/slurm.py)
  Not present: Volcano, Run:ai.
```

### (b) Workflow

| # | Step | Repo evidence |
|---|---|---|
| 1 | Inventory sync from NetBox (devices with role `gpu-server`) into hosts | `baremetal/adapters/inventory.py:85-128`; `baremetal/service.py:62-93`; `config.py:60-63` |
| 2 | Host state machine: discovered → firmware_baseline → burn_in → tenant_ready → allocated → sanitising → tenant_ready, plus failed and maintenance. Tenant data forces sanitising with a passing report | `baremetal/statemachine.py:16-25`, `:38-52` |
| 3 | Onboarding over Redfish: discover (Systems, serial match), firmware baseline (UpdateService.SimpleUpdate), burn-in | `baremetal/service.py:105-146`; `adapters/lifecycle.py:89`, `:139`, `:15` (baseline) |
| 4 | Customer order: `create` on `bare_metal`, then project quota check (`gpus_in_use + nodes×8 ≤ project.gpu_quota`) | `routers/bare_metal.py:45-50`; `services/lifecycle.py:27-38` |
| 5 | Provision: pick tenant-ready hosts, check the image, assign each host (attach to the tenant VNI/pkey, boot the image, validate), register with orchestration, generate the acceptance report | `baremetal/service.py:283-321`, `:262-275`, `:169-180` |
| 6 | Acceptance: Ed25519-signed report. Billing starts at `accepted_at` (contract mode: customer PA or OA accepts; usage mode: automatic) | `baremetal/service.py:319-320`, `:339-358`; `baremetal/routes.py:204-214` |
| 7 | Host operations: reboot (`ComputerSystem.Reset`), reimage (boot override PXE plus reset), release → sanitise (`Bios.ResetBios`, `Drive.SecureErase`) → signed sanitisation report | `adapters/lifecycle.py:148`, `:153`, `:166`, `:177`, `:182-183`; `baremetal/service.py:361-425` |
| 8 | Metering: accepted allocations become node-hour usage lines | `baremetal/metering.py:20-41`; `baremetal/__init__.py:24-26` |
| 9 | Kueue cluster objects: ResourceFlavors `h100`, `h200`, `l40s` (node label `nvidia.com/gpu.product` plus GPU toleration); ClusterQueue `spare-capacity` (cohort `gpu-pool`, every nominalQuota 0, BestEffortFIFO, `withinClusterQueue: LowerPriority`, `reclaimWithinCohort: Never`) | `deploy/components/platform-config/manifests/kueue.yaml:4-66` |
| 10 | Kueue controller config: `managedJobsNamespaceSelector` `kueue.x-k8s.io/managed=true`, `waitForPodsReady` 10 m, fair sharing on. Integrations: `batch/job`, `kubeflow.org/pytorchjob`, `ray.io/raycluster`, `jobset.x-k8s.io/jobset`, `leaderworkerset.x-k8s.io/leaderworkerset`, `pod` | `deploy/components/kueue/values.yaml:9-40` |
| 11 | Per project: ResourceFlavor `gpu-<type>`; ClusterQueue `cq-<id>` with **no cohort** (no borrowing or lending), nominal quota = GPUs, 16 CPU per GPU and 160 Gi per GPU, preemption Never; LocalQueue `default`; WorkloadPriorityClasses low 100, normal 1000, high 10000 | `products/workloads/kueue.py:1-60`; applied in `jobs_routes.py:55-62`; quota change in `:131-145` (≤ project quota) |
| 12 | Jobs carry `kueue.x-k8s.io/queue-name` and `kueue.x-k8s.io/priority-class` labels and are created suspended | `products/workloads/templates.py:46`; `finetuning/trainer.py:181`, `:204` |
| 13 | Slurm: a Slinky cluster per project (lifecycle not built: Rafay blueprint). Jobs go through slurmrestd v0.0.40 (`partition`, `script`, `nodes`, `tres_per_node=gres/gpu:N`, `time_limit`, `current_working_directory`, `comment`). Accounting from slurmdbd becomes GPU-seconds | `products/workloads/adapters/slurm.py:1-13`, `:244-266`, `:283-296`; `slurm_routes.py:65-141` |
| 14 | GPU capacity flow: contract (`gpu_quota_total`, tenant quotas) → pools (placement) → project `gpu_quota` (≤ free org quota at create) → Kueue ClusterQueue `nominalQuota` (≤ project quota) → workload | `platform/contract.py:40-42`; `routers/projects.py:71-72`; `jobs_routes.py:135-136`; `kueue.py:46-50` |

### (c) Upstream backing

| Step | Backing |
|---|---|
| 3, 7 | DMTF Redfish DSP0266 (protocol) and DSP8010 schemas: `ComputerSystem.Reset` `ResetType`; `ComputerSystem.Boot.BootSourceOverrideTarget` and `BootSourceOverrideEnabled`; `UpdateService.SimpleUpdate` `ImageURI` and `Targets`; `Bios.ResetBios`; `Drive.SecureErase`. Not fetched (DMTF host not tried); the adapter is tested against sushy-tools recordings (`adapters/lifecycle.py:3-6`) |
| 1 | NetBox REST `/api/dcim/devices/` (not pinned) |
| 6 | RFC 8032 Ed25519 |
| 9-11 | `kubernetes-sigs/kueue@v0.12.2`, `apis/kueue/v1beta1/clusterqueue_types.go`: `resourceGroups` :65, `cohort` :79, `queueingStrategy` :94 (enum StrictFIFO or BestEffortFIFO :93), `namespaceSelector` :101, `preemption` :109, `coveredResources` :185, `flavors` :198, `nominalQuota` :232, `borrowingLimit` :244, `lendingLimit` :256, `reclaimWithinCohort` :454, `borrowWithinCohort` :457, `withinClusterQueue` :472 (enum Never, LowerPriority, Any :453). `localqueue_types.go:36` `clusterQueue`. `resourceflavor_types.go:60` `nodeLabels`, `:98` `tolerations`. `workloadpriorityclass_types.go:38` `value`, `:43` `description`. `apis/config/v1beta1/configuration_types.go`: `managedJobsNamespaceSelector` :66, `waitForPodsReady` :75 (`timeout` :234, `blockAdmission` :239), `integrations.frameworks` :377, `fairSharing` :96 and `preemptionStrategies` :482 (`LessThanOrEqualToFinalShare` and `LessThanInitialShare` :457-458). Labels: `pkg/controller/constants` `QueueLabel` :23, `WorkloadPriorityClassLabel` :44 |
| 10 | Framework names at v0.12.2: `batch/job` (`pkg/controller/jobs/job/job_controller.go:51`), `kubeflow.org/pytorchjob` (`kubeflow/jobs/pytorchjob/pytorchjob_controller.go:36`), `ray.io/raycluster` (`raycluster_controller.go:44`), `ray.io/rayjob` (`rayjob_controller.go:46`, **not enabled by the platform**), `jobset.x-k8s.io/jobset` (`jobset_controller.go:43`), `leaderworkerset.x-k8s.io/leaderworkerset` (`leaderworkerset_controller.go:36`), `pod` (`pod_controller.go:63`). **There is no `trainer.kubeflow.org/trainjob` integration in v0.12.2** (`pkg/controller/jobs/` lists appwrapper, deployment, job, jobset, kubeflow{jax,paddle,pytorch,tf,xgboost}, leaderworkerset, mpijob, pod, raycluster, rayjob, statefulset) |
| 13 | `SlinkyProject/slurm-operator@v0.3.0 helm/slurm/Chart.yaml:6` appVersion 25.05; images `*:25.05-ubuntu24.04` (`helm/slurm/values.yaml:183`, `:213`, `:482`, `:710`); partitions `helm/slurm/values.yaml:664-682`; `restapi` :872. `SchedMD/slurm@slurm-25-05-9-1` still ships `src/plugins/data_parser/v0.0.40`, whose `parsers.c` defines `script` :8305, `time_limit` :8317, `tres_per_node` :8322 ("TRES=# values"), `current_working_directory` :8330, `partition` and `account` :6662-6664, `qos` :6933 |
| 14 | SPEC.md 15.2 steps 3 and 7 |

### (d) Status

| Part | Status |
|---|---|
| State machine, provisioning flow, signing, sanitisation gate | **built** (mock adapters) |
| Redfish and NetBox | **real-adapter** (recorded fixtures and sushy-tools only) |
| NICo, BCM, BlueField, UFM, Cisco, NVIDIA validation, TPM | **NotImplemented** |
| Kueue | **chart-only** plus the console-rendered manifests. The `k8s` JobAdapter is tested against a recorded stub (`products/workloads/adapters/kube.py:1-8`) |
| Slurm | slurmrestd client is **real-adapter** (fixtures); Slinky cluster lifecycle is **mock** (Rafay) |

### (e) Gaps

1. **No bare-metal OS provisioner.** There is no MAAS, Ironic, Metal3 or Tinkerbell. "Boot the image" is a Redfish
   boot override plus PXE, with no PXE, iPXE or DHCP service, image server or cloud-init pipeline in the repo.
   `firmware_repo` is a placeholder URL (`adapters/lifecycle.py:74`).
2. **Bare metal bypasses the tenant quota and pools.** It checks the project quota only (`routers/bare_metal.py:49`)
   and writes no `platform_allocations` row, so the contract's `in_use` and pool accounting miss it (see 1(e)3).
3. **Kueue cohort design is inert.**
   - Per-project ClusterQueues have no cohort (`kueue.py:42-43`).
   - `spare-capacity` is in cohort `gpu-pool` with every nominal quota at 0 and no other ClusterQueue in that cohort,
     so it can never borrow anything: batch and Background workloads would never be admitted.
   - No `borrowingLimit` or `lendingLimit` is set anywhere.
   - Two flavor sets describe the same nodes (`h100` vs `gpu-h100`).
4. **Kueue v0.12.2 cannot admit TrainJobs.** Fine-tunes are submitted as `trainer.kubeflow.org/v1alpha1` TrainJobs,
   suspended, with a queue label. v0.12.2 has no TrainJob integration, and the platform does not enable one, so they
   would stay suspended forever.
5. **RayJob is not admitted either.** Templates render RayJob (`templates.py:79`), but `ray.io/rayjob` is not in the
   integrations list. KubeRay and Kubeflow Trainer are not deployed at all, and `kubeflow.org/pytorchjob` is enabled
   without the training-operator being installed.
6. **Kueue pinned below v1beta2.** From 0.21.0 the chart's CRDs serve v1beta2 only (`platform-apps/values.yaml:119-120`).
7. **Slurm has no QOS, account or association model.** No `account` or `qos` in the job body
   (`adapters/slurm.py:259-263`), no sacctmgr setup, no fairshare per tenant. `tres_per_node` uses `gres/gpu:8`
   while upstream documents `TRES=#`; check this on a live slurmrestd.
8. **No GPU partitioning.** No topology-aware placement (NVLink domain, rail, IB pkey reality), no gang scheduling
   beyond Kueue's `waitForPodsReady`, and no MIG profiles.

---

## 5. Projects and metrics

### (a) Components

```
Project (models.py:81-92) + project_services + project_clusters + role_bindings + QueueSettings
Metrics sources:
  DCGM exporter -> Prometheus -> TelemetryAdapter (adapters/telemetry.py; mock | prometheus; scheme classic|units)
  vLLM /metrics -> Prometheus -> TelemetryAdapter.token_latency / spec_decode
  Gateway per-request records (GatewayAdapter) -> gateway/analytics.summarise
  MeteringAdapter / BillingAdapter -> services/ledger -> usage view
  Trainer logs (trainer_log.jsonl via StorageAdapter) -> finetuning/measures.py
Routes: /v1/fleet utilisation (fleet/routes.py:41), tokens (:49); /v1/deployments/{id}/metrics (deploy/routes.py:332);
  /v1/gateway/analytics (gateway/routes.py:272); /v1/inference/cache-stats (inference/control.py:254);
  /v1/workloads/fine-tunes/{id}/measures (finetune_routes.py:85); /v1/usage (routers/usage.py:54)
```

### (b) Project workflow

| # | Step | Evidence |
|---|---|---|
| 1 | `POST /v1/projects` (OA). Steps: entitlement check; `gpu_quota ≤ free org quota`; row `provisioning`; Rafay project; attach or create cluster; services; `set_quota`; role bindings; `active`. Idempotent on retry | `routers/projects.py:58-111` |
| 2 | Members via role bindings | `routers/projects.py:202-225` |
| 3 | Resources: clusters, instances, endpoints, deployments, jobs, bare metal, all scoped by `organisation_id` and `project_id` | Respective routers |
| 4 | Menu from `/v1/me/access` | `routers/projects.py:228-246` |

### Metric to source table

| Metric (console) | Computation (file:line) | Source | Verified upstream name |
|---|---|---|---|
| GPU utilisation (reported, not "busy") | `adapters/telemetry.py:5-9`, `:253-262` | DCGM `DCGM_FI_DEV_GPU_UTIL` (classic) or `DCGM_FI_DEV_GPU_UTIL_RATIO` (units) | At dcgm-exporter@4.10.0 `etc/default-counters.csv:47` has **only `DCGM_FI_DEV_GPU_UTIL_RATIO`** |
| SM active ("busy", fleet utilisation) | `telemetry.py:5`; `docs/MEASUREMENTS.md:43` | `DCGM_FI_PROF_SM_ACTIVE` or `DCGM_FI_PROF_SM_UTIL_RATIO` | 4.10.0 `default-counters.csv:156`: `DCGM_FI_PROF_SM_UTIL_RATIO` **commented out**. Fallback `DCGM_FI_PROF_GR_ENGINE_UTIL_RATIO` is on (:155) |
| Tensor active | `telemetry.py:10` | `DCGM_FI_PROF_PIPE_TENSOR_ACTIVE` or `..._TENSOR_UTIL_RATIO` | 4.10.0 :158 `DCGM_FI_PROF_TENSOR_UTIL_RATIO` |
| GPU memory | `telemetry.py:10` | `DCGM_FI_DEV_FB_USED` / `FB_FREE` (MiB) or `*_BYTES` | 4.10.0 :76-77 `DCGM_FI_DEV_FB_FREE_BYTES`, `DCGM_FI_DEV_FB_USED_BYTES` |
| Power, temperature | `telemetry.py:11` | `DCGM_FI_DEV_POWER_USAGE`, `DCGM_FI_DEV_GPU_TEMP` | 4.10.0 :25 `DCGM_FI_DEV_BOARD_POWER_WATTS`, :17 `DCGM_FI_DEV_GPU_TEMP_CELSIUS` |
| Xid errors | `telemetry.py:11-12` (`changes()` of the last-Xid gauge) | `DCGM_FI_DEV_XID_ERRORS` or `DCGM_FI_DEV_XID_ERROR` | 4.10.0 :53 `DCGM_FI_DEV_XID_ERROR` |
| Idle cost | `fleet/views.py:66-131`; `docs/MEASUREMENTS.md:44` | (held − busy GPU-h) × BillingAdapter GPU-hour price | — |
| Tokens per GPU-hour | `products/deploy/routes.py:348-352` (output tokens ÷ (max_replicas × GPUs × window h)); `fleet/views.py:223-282`; `fleet/economics.py:23-37` | Gateway records plus allocation | — |
| Cost and cost per 1M tokens | `fleet/views.py:50-60`; `services/usage.py` | BillingAdapter rate card (mock prices `adapters/billing.py:14-27`) | — |
| TTFT p50/p95 | `gateway/analytics.py:83-…`; `docs/MEASUREMENTS.md:138` | Gateway records; engine `vllm:time_to_first_token_seconds` | vllm@v0.35.0 `vllm/v1/metrics/loggers.py:945` |
| ITL / TPOT | `products/deploy/routes.py:353-359`; `telemetry.py:115` | `vllm:inter_token_latency_seconds`, `vllm:request_time_per_output_token_seconds` | loggers.py:955, :965 |
| E2E latency | `docs/MEASUREMENTS.md:141` | `vllm:e2e_request_latency_seconds` | loggers.py:975 |
| Queue depth, running | `docs/MEASUREMENTS.md`; optimiser facts | `vllm:num_requests_waiting`, `vllm:num_requests_running` | loggers.py:552, :542 |
| KV cache usage | optimiser facts | `vllm:kv_cache_usage_perc` | loggers.py:634 (`gpu_cache_usage_perc` removed) |
| Goodput (inference) | `gateway/analytics.py:77-81` (`meets`) | Gateway records against the SLO | Programme definition |
| Cache hit rate | `gateway/analytics.py:63-72` (cached ÷ (input + cached)); `inference/control.py:254-259` | Gateway `cache_read_input_tokens`; engine `vllm:prefix_cache_hits`/`_queries` | loggers.py:687, :676 |
| Spec-decode acceptance | `telemetry.py:119-128` | `vllm:spec_decode_num_accepted_tokens_total`, `_draft_tokens_total`, `_drafts_total` | `vllm/v1/spec_decode/metrics.py:12-16` (counters; `_total` added by prometheus_client) |
| Training MFU | `finetuning/measures.py:13-18`, `:41-43`, `:195-199` | Trainer logs plus GPU peak table (`docs/MEASUREMENTS.md:119-124`) | PaLM App. B (see 6) |
| Training goodput, ETA, cost so far | `finetuning/measures.py:19-24` | Trainer logs, job timestamps, BillingAdapter | — |
| Usage (meters) | `services/usage.py`; `adapters/billing.py:53` (`meter_of`) | Meters `serverless.input_tokens`, `serverless.cache_read_input_tokens`, `serverless.output_tokens`, `dedicated.*`, `gpu.<type>.*`, `node.<type>.bare_metal` | FOCUS 1.4 (SPEC 17.4) |

### (c) Upstream backing

- `NVIDIA/dcgm-exporter@4.10.0`:
  - `etc/default-counters.csv` (lines above);
  - `etc/README.md` (`dcp-metrics-included.csv` deprecated, identical copy);
  - `deployment/values.yaml:34`, `:45-48` (metrics file `/etc/dcgm-exporter/chart/metrics/default-counters.csv`);
  - `deployment/templates/_helpers.tpl:499-540` (`rejectSettingOverrides` fails on `-f` and `--collectors`).
- `vllm-project/vllm@v0.35.0 vllm/v1/metrics/loggers.py` (lines above).
- OpenTelemetry GenAI conventions (SPEC 17.4; not re-fetched).

### (d) Status

Project CRUD and metric computation are **built**. Telemetry defaults to **mock**. Prometheus reading is
**real-adapter**, tested against recorded JSON.

### (e) Gaps

1. **The dcgm-exporter values do not render with chart 4.10.0.** `arguments: ["-f", "/etc/dcgm-exporter/dcp-metrics-included.csv"]`
   (`deploy/components/dcgm-exporter/values.yaml:3`) is refused by the chart's `rejectSettingOverrides` (`-f` maps
   to `config.metrics[].file`). Fix: set `config.metrics[0].file` or `customMetrics`.
2. **The default `DCGM_METRIC_SCHEME=classic` (`config.py:155`) returns no series with dcgm-exporter 4.10.0**, whose
   CSVs carry only the `_RATIO`, `_BYTES`, `_WATTS` and `_CELSIUS` names. The default must become `units`.
3. **SM active ("busy") is not collected by default.** `DCGM_FI_PROF_SM_UTIL_RATIO` is commented out at 4.10.0, so
   fleet utilisation silently falls back to the GR engine. The custom counters list must enable it.
4. **Tokens per GPU-hour assumes the deployment ran at `max_replicas` for the whole window**
   (`products/deploy/routes.py:349`). It should use actual replica-hours from metering.
5. **No per-project DCGM attribution test on real pods.** This depends on dcgm-exporter pod mapping and
   `honorLabels` (`values.yaml:17-18`).
6. **No metrics for training MFU from DCGM.** Hardware FLOPs are not cross-checked against model FLOPs.

---

## 6. Training

### (a) Components and calls

```
Dataset upload (routers/datasets.py; StorageAdapter mock|s3|local) -> validators (services/datasets.py)
POST /v1/workloads/fine-tunes (models_routes.py:250) -> workloads/finetuning.launch
  -> finetuning/{methods,hyperparams,sizing,cost}.py checks + BillingAdapter estimate
  -> TrainingAdapter (adapters/training.py mock | local | training_k8s.KubeTraining)
       -> StorageAdapter writes config bundle (finetuning/trainer.bundle: LLaMA-Factory or TRL GRPO config)
       -> kube-apiserver SSA: TrainJob trainer.kubeflow.org/v1alpha1 (suspend, queue label) [+ grader Deployment]
       -> Kueue admits -> JobSet pods run image `aicloud-train` (NOT BUILT)
  <- trainer_log.jsonl / checkpoints.jsonl (StorageAdapter) -> measures, checkpoints
Checkpoint register -> RegistryAdapter (mock | mlflow) -> model version
Evaluation -> EvalAdapter (mock; k8s NotImplemented) lm-evaluation-harness job / judge
Approve (eval gate) -> services/lifecycle.approve
Deploy: LoRA hot-load via ServingAdapter (VllmLoraAdmin) or dedicated endpoint/deployment
```

### (b) Workflow

| # | Step | Evidence |
|---|---|---|
| 1 | Dataset: JSONL per kind (`chat`, `preference`, `prompts`, `text`, `multimodal`), validated; contents never stored | `docs/FINE-TUNING.md:61-80`; `routers/datasets.py:80-127` |
| 2 | Plan: objective × method support, hyperparameter ranges, sizing, estimate priced via BillingAdapter | `workloads/finetuning.py:82-160`; `finetune_routes.py:47-66` |
| 3 | Launch: `create` permission, then `fts.launch` | `models_routes.py:250-258`; `workloads/finetuning.py:199-242` |
| 4 | Render: LLaMA-Factory for sft, dpo, pt, distillation and vision_sft (`stage`, `finetuning_type`, `lora_*`, `quantization_bit=4`, `quantization_method=bnb`, `quantization_type=nf4`, `double_quantization`, `pref_beta`, `pref_loss`, `template`, `cutoff_len`, `val_size`, DeepSpeed ZeRO-3 when GPUs > 1). TRL GRPO for rft (`num_generations`, `beta`, `max_completion_length`, `use_vllm`, `vllm_mode=colocate`, `use_peft`, `lora_r`, `lora_target_modules`, `torch_dtype`) | `finetuning/trainer.py:53-96`, `:112-142`, `:145-160` |
| 5 | TrainJob: `runtimeRef` ClusterTrainingRuntime `torch-distributed`; `trainer.image`, `command`, `numNodes`, `resourcesPerNode` (≤ 8 GPU per node), `env` with `secretKeyRef`; `suspend: true`; Kueue labels | `finetuning/trainer.py:184-246`; `adapters/training_k8s.py:1-17`, `:69-80`; `docs/FINE-TUNING.md:236-247` |
| 6 | Status from TrainJob conditions `Suspended`, `Complete`, `Failed` (reason `Resumed` = admitted) | `adapters/training_k8s.py:6-9`, `:120-130` |
| 7 | Checkpoints → register as a model version | `finetune_routes.py:131-181`; `adapters/registry.py:43` (`MlflowRegistry`) |
| 8 | Evaluation: lm-eval suite or LLM judge | `adapters/evaluation.py:1-20`, `:63-75`; `finetune_routes.py:309-314`; `routers/evaluations.py:27-30` |
| 9 | Eval gate and approve | `services/lifecycle.py:239`; `routers/models.py:131-135` |
| 10 | Deploy: LoRA hot-load (vLLM `/v1/load_lora_adapter`) or dedicated | `finetune_routes.py:183-238`; `adapters/serving.py:53` (`VllmLoraAdmin`); `inference/control.py:435-475` |
| 11 | Measures: MFU = k·N·tokens/s ÷ (GPUs × peak dense BF16), k = 6 full, 4 LoRA/QLoRA, +2 for DPO; attention FLOPs excluded | `finetuning/measures.py:8-24`, `:41-43`, `:190-230` |
| 12 | Workload templates (non-fine-tune): TrainJob with `podSpecOverrides`, RayJob | `products/workloads/templates.py:54-90` |

### (c) Upstream backing

| Step | Backing |
|---|---|
| Frameworks pinned | **None.** No version of LLaMA-Factory, TRL, PEFT, DeepSpeed or Kubeflow Trainer is pinned. Images `TRAINING_IMAGE_*` are placeholders and not built (`docs/FINE-TUNING.md:230`). No Trainer, KubeRay or training-operator component exists in `deploy/components/`. Checked at the latest tags instead |
| 4 (LLaMA-Factory) | `hiyouga/LLaMA-Factory@v0.9.5 src/llamafactory/hparams/finetuning_args.py`: `lora_alpha` :69, `lora_dropout` :73, `lora_rank` :77, `lora_target` :81, `pref_beta` :171, `pref_loss` :183, `stage` :460, `finetuning_type` :464, `freeze_vision_tower` :527. `model_args.py`: `trust_remote_code` :201, `quantization_method` :279 (enum `bnb` in `extras/constants.py:154`), `quantization_bit` :283, `quantization_type` :287 (fp4 or nf4), `double_quantization` :291, `image_max_pixels` :305. `data_args.py`: `template` :26, `eval_dataset` :34, `dataset_dir` :38, `cutoff_len` :46, `val_size` :100. All present |
| 4 (TRL) | `huggingface/trl@v1.20.0 trl/trainer/grpo_config.py`: `num_generations` :497, `max_completion_length` :511, `temperature` :558, `use_vllm` :613, `vllm_mode` :620, `beta` :707, `reward_weights` :796. `model_config.py`: `model_name_or_path` :83, `dtype` :91, `use_peft` :107, `lora_r` :111, `lora_alpha` :115, `lora_dropout` :119, `lora_target_modules` :123. **`torch_dtype` is absent** (renamed `dtype`) |
| 5-6 (Trainer) | `kubeflow/trainer@v2.4.0 pkg/apis/trainer/v1alpha1/trainjob_types.go`: `runtimeRef` :106, `trainer` :116, `suspend` :129, `runtimeRef.name`/`apiGroup`/`kind` :163-177, `image` :251, `command` :258, `env` :273, `numNodes` :279, `resourcesPerNode` :284; conditions `Suspended`, `Complete`, `Failed`, reason `Resumed` :57-74. `podSpecOverrides` exists only at v2.0.0; v2.1.0 renamed it `podTemplateOverrides`; v2.2.0 onward has `runtimePatches` (:118-124 at v2.4.0) |
| 5 (Kueue) | No `trainer.kubeflow.org/trainjob` integration at `kubernetes-sigs/kueue@v0.12.2` (see 4(c)) |
| 11 (MFU) | **PaLM, arXiv 2204.02311, Appendix B "Compute Usage and Environmental Impact", p. 66** (checked on arxiv.org): "Excluding self-attention, an N-parameter decoder-only model requires 6N matmul FLOPs per token seen (2N for forward and 4N for backward) … (Kaplan et al., 2020)". Attention adds 6LH(2QT) per token; R = P / (6N + 12LHQT); PaLM 540B MFU 45.7% without attention, **46.2% with it** (this confirms the figure `docs/MEASUREMENTS.md:37` marks "unverified"). The platform's k = 4 for LoRA and +2N for DPO are its own derivations, not from PaLM |
| LoRA / QLoRA | arXiv 2106.09685 (Hu et al. 2021): "freezes the pre-trained model weights and injects trainable rank decomposition matrices into each layer" and "reduce the number of trainable parameters by 10,000 times and the GPU memory requirement by 3 times". arXiv 2305.14314 (Dettmers et al. 2023): 4-bit NormalFloat (NF4), double quantisation "by quantizing the quantization constants", paged optimisers. Matches `quantization_type=nf4`, `double_quantization=True` |

### (d) Status

| Part | Status |
|---|---|
| Rendering, checks, sizing, measures | **built** (golden manifests under `api/tests/fixtures/finetuning/manifests/`) |
| `KubeTraining` | **real-adapter** (httpx MockTransport only; never run on a cluster) |
| Trainer images | **docs-only** |
| Evaluation (k8s) | **NotImplemented** (`adapters/evaluation.py:142-144`) |
| MLflow registry | **real-adapter** (docker compose `mlflow==3.18.0`, chart 1.11.7) |
| Everything else | Runs on GPUs: **nothing** (`docs/FINE-TUNING.md:285`) |

### (e) Gaps

1. **Nothing schedules TrainJobs.** Kubeflow Trainer is not deployed and not pinned, and Kueue v0.12.2 cannot manage
   TrainJob (see 4(e)4).
2. **Workload templates use `podSpecOverrides`** (`templates.py:66`), which exists only in Trainer v2.0.0. On v2.1+
   it is dropped or refused. Pin the Trainer version and move to `runtimePatches`.
3. **TRL config uses `torch_dtype`** (`finetuning/trainer.py:123`). Current TRL `ModelConfig` uses `dtype`, so
   `trl grpo --config` would reject or ignore it. Pin TRL.
4. **The trainer images (`aicloud-train`) and the ClusterTrainingRuntime `torch-distributed` are not built or
   shipped.** No DeepSpeed config is shipped inside the images (`/opt/trl/deepspeed/zero3.json` is assumed).
5. **The Kubernetes evaluation adapter is missing.** The eval gate only works with mock evaluation.
6. **MFU omits attention FLOPs** (12·L·H·Q·T). For long sequences on small models this under-reports MFU noticeably;
   PaLM includes the term. The GPU peak table has unverified entries (B200, L40S).
7. **No checkpoint retention or quota policy, no dataset lineage signing, no data residency check** (outside the
   sovereignty flag).

---

## 7. Inference (summary)

The optimiser fact files cover engine flags, metrics, KV formulas, quantisation and speculative methods, pinned at
vLLM v0.35.0, SGLang and TRT-LLM, with source lines: `api/app/products/optimiser/facts/{vllm,vllm_surface,sglang,trtllm,gateway,models,quantization,evaluation,papers}.json`.
They are being edited by another agent. Workflows:

| Workflow | Entry point (file:line) | Status |
|---|---|---|
| Deployment tiers: serverless, dedicated, shared, bare_metal (plan, then deploy) | `products/deploy/routes.py:91` (tier enum), `:220` (plan), `:251` (create), `:303-375` (list, get, delete, metrics, patch) | built; rendering to the `vllm-endpoint` chart; serving mock |
| Serverless models and signup | `products/inference/control.py:217`, `:227` | built (mock gateway) |
| Dedicated endpoints (canary, promote, rollback) | `routers/endpoints.py:70-160`; `services/lifecycle.py:45`, `:130`, `:196`, `:202` | built; `SERVING_ADAPTER` mock, kserve/rafay not built |
| OpenAI and Anthropic-compatible data plane (chat, responses, messages, embeddings, rerank, models) | `products/inference/dataplane.py:68-128` | built (mock or `openai` gateway) |
| Batch (files, batches) | `products/inference/dataplane.py:169-307`; `inference/batch.py` | built (mock; Rafay batch not built) |
| Gateway: guardrails, SLO, analytics, overview, config | `products/gateway/routes.py:69-295` | built; NeMo Guardrails adapter real-adapter |
| Routes (model routing) | `products/inference/control.py:365-400` | built |
| Service tiers: standard, priority 1.5×, background 0.25× | `products/inference/catalogue.py:68`; `inference/formats.py:16-17` | built (price multipliers; scheduling only via the inert spare-capacity queue, see 4(e)3) |
| Reserved throughput | `products/inference/control.py:307-336` | built |
| LoRA adapters (hot-load) | `products/inference/control.py:425-490` | built (mock; `VllmLoraAdmin` real-adapter) |
| Onboarding (quantise, benchmark, quality) | `products/inference/control.py:515-548` | mock (`ONBOARDING_ADAPTER`) |
| Policies (rate limits per project and key) | `products/inference/control.py:82-131` | built |
| Cache stats | `products/inference/control.py:254` | built (gateway records) |

Top inference gaps:

- No live GPU run.
- Tokens per GPU-hour is approximated (5(e)4).
- Background and batch tiers depend on a Kueue cohort that cannot borrow (4(e)3).
- KServe and Rafay serving adapters are not built (`config.py:17`).

---

## Top gaps across areas (priority order)

1. Kueue 0.12.2 cannot admit TrainJob or RayJob, and Kubeflow Trainer and KubeRay are not deployed. No training or
   Ray work can be scheduled.
2. The dcgm-exporter values fail to render on chart 4.10.0 (`-f` refused), and the default metric scheme `classic`
   matches no 4.10.0 series. SM active is off by default.
3. Two unconnected capacity ledgers: bare metal skips the tenant quota and pools; clusters skip the project quota.
4. The contract signature uses an ephemeral platform key by default, is not a customer signature, and has no
   step-up check.
5. The Kueue cohort and borrowing design is inert (spare-capacity at 0 quota with no lenders).
6. No bare-metal OS provisioner (MAAS, Ironic, Metal3); NICo, BCM and the fabric adapters are not built.
7. Rafay, metering and billing adapters are all `NotImplemented`. Every production number comes from mocks.
8. Version hygiene: Keycloak 26.8.1 (production) vs 26.8.2 (local); oauth2-proxy is 7.15.6, not 7.7.1; Trainer,
   TRL and LLaMA-Factory are unpinned; TRL `torch_dtype` is stale; template `podSpecOverrides` is stale.
9. Roles: no separation of duties on model approval; inference users cannot get keys; no break-glass; no SCIM; the
   API never checks `acr` for org admins.
10. No Slurm QOS, account or fairshare model per tenant.
