# Platform build programme: what is built where

This file maps every work package of the platform build programme document (v5.0, 7 December 2026: shared foundation,
Project A inference and AI workloads, Project B bare metal as a service, Project C platform, delivery method, and the
inference performance track) to the code in this repository. SPEC.md section 18 points here.

## Rules every workstream follows

1. Every external system is reached through an adapter with a `mock` implementation, selected by an environment
   variable. A real implementation is added where it can be tested here against an open-source server or emulator
   (for example Redfish through sushy-tools, NetBox's REST API shape, Keycloak-issued JWTs, Kubernetes manifests
   against a kube-apiserver). Partner systems with no public API reference (Rafay, NICo, VAST, the billing platform)
   keep a `NotBuilt...` class that raises `NotImplementedError` naming the missing reference.
2. Every query filters by `organisation_id`, and every new resource has a tenant-isolation test.
3. Do not store secrets, prompts or model outputs. API keys keep only a prefix, the last four characters and the
   gateway id.
4. `AUTH_MODE=mock` development sign-in stays guarded; local adapters stay development-only.
5. Usage is reported by the metering system, not counted by routers. A product's mock system records what it ran, and
   the product registers a usage source with `adapters.metering.register_compute_source` or `register_token_source`.
6. Each product is a package under `api/app/products/<name>/`. It is found automatically
   (`app/products/__init__.py`): it exposes `router` or `routers`, optional `SERVICES`, `reset()` and
   `register_usage()`. Tables live in the package and subclass `app.db.Base`.
7. Tests sit in `api/tests/test_<product>_*.py` and name the programme test they prove (E1 to E14, P1 to P14) in
   their docstrings.

## Workstreams

| Workstream | Package or folder | Work packages |
|---|---|---|
| Project B: bare metal as a service | `api/app/products/baremetal/` | B.1 to B.10; tests E5, E12, E13 |
| Project C: platform | `api/app/products/platform/` | F.3, F.4, F.5, C.2 to C.13; tests E1, E3, E4, E8, E9, E10 |
| Project A1: inference | `api/app/products/inference/` | A1.3, A1.5 to A1.9, A1.14, A1.17 to A1.22; tests E6, E11, P10 |
| Project A2: AI workloads | `api/app/products/workloads/` | A2.1 to A2.8; tests E7, E14 |
| Delivery, infrastructure and performance | `deploy/`, `.github/workflows/`, `perf/` | F.2, F.6, F.7, F.8, C.1, A1.1, A1.2, A1.4, A1.10 to A1.16, A1.23, A1.24, section 11; tests P1 to P14 |
| Developer platform | `cli/`, `sdk/`, `terraform-provider/` | C.10 |
| Console | `web/` | C.5 screens for every product |

What needs real hardware or partner access (GPUs, DPUs, the Rafay, NICo, VAST and billing APIs, a second region) is
listed in `docs/PROGRAMME-STATUS.md` with the test that proves it once that access exists.
