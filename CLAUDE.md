# Instructions for the coding agent

1. `SPEC.md` is the source of truth. Read section 17 first; it overrides earlier sections where they differ.
2. Build one phase at a time, in the order of SPEC.md section 11 with the insertions in 15.9 and 16.9. Phases 0, 0a, 0b, 1, 2, 3, 4, 5 and 5a are done, and the web console in `web/` covers them.
3. Every external system is reached through an adapter in `api/app/adapters/` with a mock implementation. Never call Rafay, MLflow, a billing platform or Kubernetes directly from a router.
4. Every query filters by `organisation_id`. Add a tenant-isolation test for every new resource.
5. Run `pytest` in `api/` before finishing a phase. Add the acceptance tests the phase names in the spec.
6. Development sign-in (`Bearer dev:<email>`) exists only when `AUTH_MODE=mock`. Do not weaken that guard. Real sign-in is OIDC through Keycloak in a later phase.
7. Do not store secrets, prompts or model outputs.
8. Next: phases 5b and 5c (read SPEC.md 16.6, 16.9 and 17.2). `local` adapters (docs/RUN-LOCALLY.md) are for development only; keep them behind `AUTH_MODE=mock`. Usage stays read through the MeteringAdapter and amounts through the BillingAdapter; the console does not count tokens or invent prices.
9. After a change to the web console, run `npm run build` in `web/` and walk the steps in `docs/TEST-SCENARIO.md` that it touches.
