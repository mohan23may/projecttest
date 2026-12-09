# Artifact build of the console

A static, self-contained build of the whole web console that runs inside a claude.ai artifact (a sandboxed iframe
with no server). The back end is simulated in the browser: every API route the console calls is answered by a
TypeScript copy of the API's MOCK-mode behaviour, so the data is sample data and nothing leaves the page.

```bash
cd web
npm install                 # esbuild is a devDependency
npm run build:artifact      # writes artifact/dist/{index.html, app.js, app.css}
cd artifact/dist && python3 -m http.server 8790    # then open http://127.0.0.1:8790/
```

`dist/` is not committed. Publishing it as an artifact means uploading its three files, with `index.html` as the entry.

## How it works

| Part | Where | What |
|---|---|---|
| Bundle | `build.mjs` | esbuild bundles `src/main.tsx` and every page under `web/app`, unchanged; Tailwind 4 builds `app/globals.css`. |
| Routes | `build.mjs` (`artifact:routes`), `src/routes.tsx` | The route table is generated from the files under `web/app` at build time: every `page.tsx` with the `layout.tsx` files of its folders (the root layout is left out). `[x]`, `[...x]` and `(group)` folders work as in Next.js. New screens need no edit here. |
| Next.js shims | `src/shims/` | `next/link` and `next/navigation` over an in-memory router that mirrors the path into the location hash (no `pushState`). Any other `next/*` import fails the build with a message. |
| Build-time rewrites | `build.mjs` `transform` | Product name ("AI Cloud console"), sample organisation (Harbour Bank), Web Storage (falls back to memory when the frame has none), `window.location.reload()` (remounts the screen), file downloads (shown in an in-page panel), and the "back end is simulated" note under the sign-in list and in the sidebar footer. A rewrite that no longer finds its text fails the build. |
| In-browser API | `api/` | `browser.ts` wraps `window.fetch`: a request to `https://api.cloud.example` is answered by `index.ts` with a real `Response` (JSON, text, or a stream for server-sent events). Other requests go to the network as usual. |

### The in-browser API (`api/`)

- `index.ts`: registers the routes in the API's order (core routers as in `app/main.py`, then the product packages by
  name, then the development routes), handles errors the way FastAPI does (`{"error": {"code", "message"}}`,
  422 `{"detail": [...]}`, 404 `{"detail": "Not Found"}`, 405), rolls the tables back when a request fails, and runs
  the reconciler's periodic work (training, evaluation, usage ledger, product passes) at most every 2 seconds.
- `core.ts`: request object, validation helpers in pydantic's 422 shape (`str`, `int`, `obj`, `list`, `opt`, `def`, …),
  router, ids, times, pagination. `state.ts`: all tables and mock systems in one object. `perm.ts`: sign-in
  (`Bearer dev:<email>`), operator key (`dev-operator-key`), roles and the audit log.
- `adapters.ts`: the mock systems behind the core adapters (registry, serving, gateway, storage, training, evaluation,
  orchestration, metering, billing), with the same timings. `services.ts`: lifecycle, training, evaluation, usage view
  and ledger. `routes_core.ts`: the core routers.
- One module per product package: `baremetal.ts`, `deploy.ts` (NIM catalogue snapshot, sizing planner, manifests,
  `/v1/deployments`, per-deployment metrics and autoscaling; the vllm-endpoint chart values, Argo CD Application and
  chart objects come from `servingchart.ts`, the copy of `products/deploy/chart.py`, held to the API by
  `check/serving-parity.mjs`, docs/SERVING.md), `gateway.ts` (guardrail switches, test and `config.yml`,
  analytics and overview; the rails themselves are `guardrails.ts`, the mock of `adapters/guardrails.py`, and run in
  the gateway data plane in `inference.ts`; `analytics.ts` is `products/gateway/analytics.py`, over the data plane's
  per-request records and refusals with the mock's timings),
  `fleet.ts` (`products/fleet`: GPU utilisation of a project's resources and its token economics, the operator's fleet
  utilisation and token economics, and the DCIM: sites, racks and their elevation, power feeds, capacity, alerts and
  sync runs, with the mock DCGM telemetry and mock DCIM of the API),
  `assistant.ts` (`products/assistant`: the workflow catalogue in `data/assistant.json`, a copy of
  `catalogue.json`, the read-only tools calling the in-browser routes with the caller's headers, the planner and the
  mock adapter; `GET /v1/assistant/workflows`, `POST /v1/assistant/plan` and `/ask`, docs/ASSISTANT.md),
  `guide.ts` (journey states), `inference.ts` (+ `infcatalogue.ts`), `platform.ts` (catalogue in `data/skus.json`,
  made from `api/app/products/platform/skus.yaml`), `workloads.ts`.
- `seed.ts`: sample data (see below).

**Adding a route.** Write it next to its siblings, for example (from `gateway.ts`)

```ts
R.get("/v1/gateway/config", (r) => {
  const user = P.currentUser(r); const pid = r.q("project_id"); r.check();   // dependencies, then query and body validation
  const [project] = P.requireAny(user, pid, "read", SERVICES);
  const row = rowOf(user, project);
  return { config_yml: renderConfig(Rails.merged(row ? row.config : {})) };   // JSON 200; deny(code, message, status) for errors
});
```

Bodies are validated with `r.body(obj({...}))`; return `json(body, status)`, `noContent()`, `plain(text, type)` or
`{ status, stream }` for other replies. A new product module exports `register(R)` and optionally `init()` (usage
sources, prices) and `reconcile()`; add it to `PRODUCTS` in `index.ts`. Then add the calls to
`contract/compare.mjs` so the shapes are checked against the real API.

### Sample data

`seed.ts` loads, in order:

1. what the API seeds itself (services, catalogue models, users), with the organisation **Harbour Bank**:
   `admin@harbourbank.test` (organisation admin), `dev@harbourbank.test` (developer), `app@harbourbank.test`
   (inference user) and `admin@other.test` (another organisation);
2. `api/scripts/demo.py` replayed through the API's own routes: project `support-assistant` with a week of traffic,
   a fine-tune on banking support chats, its evaluation and a 10% canary, an API key, and Northwind Labs
   (`admin@northwind.test`, billed on contract), and the fleet step: project `risk-models` with an 8-GPU H200 server
   (`risk-train`, busy, with an Xid error on `h200-01`), a Kubernetes cluster (`risk-batch`, 14% busy: rightsize) and an
   idle half-H100 notebook (`analyst-notebook`: release), the DCIM synced and rack `syd1-h200-r1` at a 28.5 °C inlet,
   and a confidential dataset `risk-features-2026q3` for the assistant's risk-data plan;
3. the setup of `docs/TEST-SCENARIO.md` D2 (every service entitled, `platform-lab` with 24 GPUs, the fleet read) and a
   `my-lab` project with 8 GPUs. Harbour Bank has 72 GPUs so all four projects fit with 12 to spare for the New
   project form.

State lives in memory: reloading the page starts again from the sample data.

## Checks

- **Contract** (`contract/compare.mjs`): runs one request sequence (D2 setup and every screen's calls, including the
  journeys, NIM catalogue, deployment planner and tiers, guardrails and the rails in the data plane, gateway analytics
  and overview, deployment metrics and autoscaling, project services, GPU utilisation, fleet and DCIM, the assistant's
  workflows, plans and asks; 368 requests) against the real API in MOCK mode and against the
  in-browser API in Node, and compares status codes and JSON shapes (keys, recursively; ids, timestamps and values
  ignored). Steps can also check a value on both sides (`expect`, such as `timing` on chat replies) or require the
  same values from both (`same`, such as the analytics totals and the scaled plan).

  ```bash
  cd api && AUTH_MODE=mock SEED_ON_START=1 DATABASE_URL=sqlite:////tmp/art-contract.db .venv/bin/python -m uvicorn app.main:app --port 8102
  cd web && node artifact/contract/compare.mjs --real http://127.0.0.1:8102     # start the API with a fresh database each time
  ```

- **Browser** (`check/browser-walk.cjs`, Playwright with Chromium): signs in and opens every screen of two projects
  (each nav entry and tab from `lib/nav.ts`, the old routes, the five journeys), then loads the page in an iframe with
  `sandbox="allow-scripts allow-forms"` and does the key flows there: Home journeys, the model library (search,
  sources, Try into the playground), a playground key and a streamed chat with TTFT, Compare, the gateway overview
  counting that traffic, the deployment wizard (plan and create), the deployment detail (autoscaling save) and
  guardrails (save and test). Each project's deployments are also opened at `/deployments/[id]`. On the top-level page
  it also opens GPU utilisation of `risk-models` and a resource's detail, token economics, the operator's Fleet, Weekly
  report and Data centre views (rack elevation, sync, capacity, alerts), the assistant (plan the risk-data intent,
  explain the page, Go to step with a pre-filled draft, commit with the page's button, the step shown done, the
  shortcut), and creates a project with six services in
  the New project form. Fails on page errors,
  console errors, requests to other hosts and red error boxes.

  ```bash
  cd web/artifact/dist && python3 -m http.server 8790
  node web/artifact/check/browser-walk.cjs --base http://127.0.0.1:8790 [--shots /tmp/shots] [--only top|iframe]
  ```

## Differences from the API

- Embedding vectors from the inference gateway use a SHA-256 expansion instead of SHAKE-256: same shape, other values.
- Decimal amounts are JavaScript numbers rounded to 6 places.
- JSON-schema checking of structured output is not done (the mock reply is built from the schema).
- PDF, Word and zip documents cannot be read in the browser; text, Markdown, HTML, CSV, TSV, JSON and JSONL can.
- Streamed chat replies are paced at about 25 ms a chunk so the playground shows them arriving; the API sends them at once.
- Mock timings follow the wall clock; `PUT /v1/dev/clock` moves the mock systems back as in the API.
