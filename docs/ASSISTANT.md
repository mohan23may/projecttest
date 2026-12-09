# Platform assistant

Package `api/app/products/assistant/` (catalogue `catalogue.json`, `planner.py`, `tools.py`, `adapters.py`,
`routes.py`). Console: `web/components/Assistant.tsx`, `web/lib/assistant.ts`. In-browser mirror:
`web/artifact/api/assistant.ts` (catalogue copy in `web/artifact/api/data/assistant.json`). Tests:
`api/tests/test_assistant.py` (41 tests), the assistant steps of `web/artifact/contract/compare.mjs` and
`web/artifact/check/browser-walk.cjs`.

You type what you want to do ("I'm onboarding my risk data into the clusters"). The assistant answers with:

- **A plan.** Ordered steps across the console, each with its page, the action, prerequisites and a status (`done`,
  `next`, `todo` or `blocked` with the reason), worked out from the project's real state.
- **Guidance.** **Go to step** opens the page at the right tab, scrolls to the form and pre-fills it as a draft
  marked "Suggested by assistant".
- **Options.** At each decision, two to four options. Each has a recommended flag, why, trade-offs, cost, risk and
  the sources it was read from.
- **Explanations.** "Where am I?" (step 3 of 6), "Explain this page", "Which option?" and "What will it cost?".

**The person commits every step.** The assistant never calls a mutating API. The page's own button (Reserve,
Create cluster, Make project sovereign, Launch, Create deployment, Create key, Save) does the work, with the
page's own permission checks and audit. After the commit the console re-plans: the step shows as done and the
next one is proposed.

## Workflows

`GET /v1/assistant/workflows` lists them with their suggested prompts. The intent is matched to a workflow by
weighted keywords, then by the page you are on. The console can name a workflow directly (`workflow_id`) when it
re-plans after a commit.

| Workflow | Example intent | Steps (page) | Decisions and what grounds them |
|---|---|---|---|
| `onboard-data` | "I'm onboarding my risk data into the clusters" | region (Capacity › regions), capacity (Capacity › quotas), compute (Clusters), data (Data › datasets), first job (Workloads › queues), evidence (Capacity › regions) | Residency: regions, sovereignty policies, dataset classification. Capacity term: the quota and what is held, catalogue SKUs, prices from the BillingAdapter, 30-day usage from the MeteringAdapter. Scheduler: catalogue shapes, prices, existing clusters and their utilisation. Data source: datasets and their classification |
| `fine-tune-deploy` | "Deploy our fine-tuned support model cheaply" | data, launch (Fine-tune › new), evaluate, approve (Registry), deploy (Deployments › new), key (Gateway › keys) | Method: datasets, the launch estimate (rate card) and measures of earlier runs (MFU, cost per 1M tokens). Tier: the deployment planner's sizing and price, gateway traffic |
| `deploy-endpoint` | "Deploy a chat model with a 1 second first-token target" | pick (Model library), serve (Deployments › new), slo (Gateway › overview), guardrails, key, test (Playground) | Tier as above. Latency objective: measured TTFT and ITL p95 and goodput from the gateway |
| `sovereign-cluster` | "We need a sovereign training cluster for 3 months" | region, capacity, compute, evidence, review (Utilisation) | Residency, capacity term and scheduler as above; the 3 months and any GPU count or type in the intent are read as parameters |
| `gateway-setup` | "Set up API keys and a budget for our app" | key, budget (Gateway › keys, project policy), guardrails, slo, routes (Gateway › routing) | Budget: the last 30 days of tokens from the gateway, the current policy |
| `cost-review` | "Where are we wasting GPU money?" | usage (Usage), idle (Utilisation), capacity, training efficiency (Fine-tune › compare), goodput | Idle: utilisation recommendations (release, rightsize, scale to zero, move to serverless) with their idle cost. A capacity forecast shortfall shows as an insight (organisation admins) |
| `capacity-forecast` | "We need to plan GPUs for next quarter", "Will we have enough H200s for the projects in the pipeline?" | pipeline (Capacity › Pipeline), confirm items (Pipeline, add form), forecast (Capacity › Forecast), action (Capacity › Quotas, reservation form), commit the agreed items (Pipeline), review in a month (Forecast) | Action: the forecast's recommendations (docs/FORECAST.md): reserve on the shared reservation rule, raise the quota, move an item, release idle GPUs. A GPU type in the intent comes first; the first recommended one is marked. Shortfalls show as insights |

Step status comes from the same reads: a sovereignty policy for the project, active reservations, a ready cluster
(a provisioning one is reported as such), datasets and their state, jobs, evidence records, keys and policies,
objectives, versions and deployments. A step is `blocked` when its prerequisites are not done, the caller lacks the
role the page needs (organisation admin for regions, quotas and evidence), or the service is not enabled for the
project. The reason names which. Each step lists the sources its status was read from (`citations`; the project
state when nothing else was needed).

A step that is done offers no options, with one exception: the scheduler. When the compute step is done with a
ready cluster, its options stay visible for review: **Reuse \<cluster\>** first, recommended and marked "already in
place: \<cluster\>", then the new-cluster shapes (not recommended, still with **Use this**). The step stays done, it
gets no draft, and the plan's open decision is never a done step.

**Capacity: reserve or stay on demand.** The rule (`api/app/products/capacity/rule.py`, shared with the capacity
forecast so both recommend a reservation on the same test) is stated in the recommended option's why: *reserve when the use
you expect would cost more on demand than the reservation commits you to; otherwise stay on demand.* The expected
use is the last 30 days (720 h) of metered GPU-hours projected over the term (months x 730 h). The reservation's
committed cost is its GPUs x 730 h x months at the reserved rate; the on-demand spend is the expected GPU-hours (up
to what the reservation would hold) at the on-demand rate. The why gives those two amounts, the GPU-hours the
reservation holds and the break-even point ("pays off from 14,016 of them, 80% of the term"), and says when the GPU
count (default 8) or term (default 3 months) is assumed. A reservation that does not fit the quota is never
recommended. On demand, the GPU asked for meets the need; the other GPU type is recommended only when the intent asks
for low cost and names no GPU type, and it is cheaper. The on-demand cards are priced for the expected use ("for 3
months at your use"), with the cost of every GPU for the whole term in the basis. Seeded risk-models used 792
GPU-hours in 30 days, about 2,409 over 3 months: 8,431.50 USD on demand against 49,056.00 USD committed, so on-demand
H200 is recommended, and Go to step suggests no values on the reservation form.

**Data source.** When a dataset in the project is registered and waiting for its file (`awaiting_upload`), the first
option, recommended, is **Finish the upload of \<dataset\>**: put the JSONL file at the dataset's location and check
it (`POST /v1/datasets/{id}/complete`), keeping its name and classification. **Register a new dataset** from the
project's VAST S3 prefix comes second and a console upload third. With nothing waiting, registering from VAST S3 is
recommended for sensitive data and the onboarding workflow.

**Numbers are never invented.** Every amount, quota, count and latency is read from a tool. When a tool has no data
or refuses, the option says so (`cost.missing`, for example "no price for this SKU on the rate card") and the plan
lists it under `data_gaps`. When the organisation is billed on contract, amounts are hidden as on every other page.
Assumptions are said: "The GPU count (8) and term (3 months) are assumed: say them in your request to change." Counts
agree with their nouns and verbs ("1 of 6 steps is done", "1 GPU").

## API

All routes need sign-in and `read` on the project. Another organisation's project is `404`. Rate limits are those
of every console route.

| Route | Body | Returns |
|---|---|---|
| `GET /v1/assistant/workflows` | | `version`, `workflows[]` (id, title, description, examples, steps with title and page), `suggested_prompts[]` |
| `POST /v1/assistant/plan` | `project_id`, `intent` (1–2000 characters), `page`, optional `parameters` (`months`, `gpus`, `gpu_type`, `prefer_cost`, `sovereign`, `scheduler`), optional `workflow_id` | `workflow_id`, `title`, `steps[]` (id, n, title, page, action, prerequisites, status, reason, citations, decision, options, draft, href), `current_step`, `position` ("You are on step 1 of 6: ..."), `decision`, `options[]`, `insights[]`, `citations[]`, `data_gaps[]`, `summary`, `planner` (`mock` or `gateway`), `matched_by`, `fallback` |
| `POST /v1/assistant/ask` | `project_id`, `question`, `page`, optional `workflow_id`, `step_id`, `parameters` | `kind` (`page`, `choose`, `cost` or `progress`, read from the question), `answer`, `step_id`, `options[]`, `citations[]` |

An option is `{id, title, recommended, why, tradeoffs[], cost: {amount, currency, unit, basis, sku, missing}, risk:
{level, text}, citations[], in_place, draft}`; `in_place` is null except on a done step's option that is already in
use ("already in place: risk-batch"). A citation is `{id, label, resource, page}`: the API resource the number came
from and the console page that shows it. Labels hold no comma ("GPU utilisation over the last 7 days"), and the
console parts sources with a middle dot, so each reads as one link.

**Answers** are plain sentences. "Which option?" says "For step 2, hold the GPU capacity, I suggest On-demand H200 (8
GPUs), at 8,431.50 USD for 3 months at your use." with the option's why and the alternatives; on a done step, "Step 3,
choose the cluster and scheduler, is already done (already in place: risk-batch). I suggest keeping it ...". "What will
it cost?" says "Here is what each option for step 2, hold the GPU capacity, costs." and lists each option's amount,
or one sentence when no option has a price. "Explain this page" starts "This is Clusters." and names the step and its
status. Amounts read as on the cards (49,056.00 USD). An answer's `citations` are only those it uses: the sources of
the options it names, or of the steps whose status it reports (the project state for the position). The console shows
them under the answer.

## Adapters

`ASSISTANT_ADAPTER` selects the `AssistantAdapter`:

- `mock` (default): deterministic and offline. Keyword classification, the plan from `planner.build`, fixed wording.
- `gateway`: a model behind the platform's own OpenAI-compatible gateway (`ASSISTANT_GATEWAY_URL`, `ASSISTANT_MODEL`,
  key in the variable named by `ASSISTANT_GATEWAY_KEY_ENV`, `ASSISTANT_TIMEOUT_S`, `ASSISTANT_MAX_TOOL_ROUNDS`)
  chooses the workflow and words the summary or the answer. It may call these read-only tools: `list_quotas`,
  `get_capacity`, `get_prices`, `get_usage`, `list_datasets`, `list_clusters`, `get_measures`, `get_slo`. Its reply
  must match a JSON schema and name a known workflow, and every number in its wording must appear in what the tools
  returned. Otherwise it falls back to the mock and says why in `fallback`: `invented_number`, `schema`,
  `unknown_workflow`, `not_json`, `http_<status>`, `unknown_tool`, `too_many_rounds` or `no_key`. Steps, options and
  numbers always come from the planner, never from the model.

The in-browser artifact runs the mock only.

## Safety

- **Read only.** Each tool calls an existing GET route's function with the caller's own user, so the route's
  permission check and organisation filter apply unchanged. The tools run inside `readonly(db)`: `commit` becomes
  `flush` and everything is rolled back at the end of the request. A test dumps every table before and after a plan
  and an ask and finds them equal.
- **Tenant isolation.** Another organisation's project is `404`. A rival project's datasets, clusters and prices
  never appear in a plan (test).
- **Permissions.** A caller who is not an organisation admin gets the same plan with the admin steps `blocked`
  ("Needs an organisation admin. Ask one to do this step.") and no **Go to step** for them. A route the caller cannot read leaves a data gap instead of a number.
- **No prompts or outputs kept.** The intent, the question and the model's wording are not stored, not audited and
  not logged. The log line has the workflow id, step ids, the planner used and the latency. A test sends a marker
  intent and searches the database and the captured logs for it.
- **Audit.** `assistant.plan` with `{workflow_id, step_count}` only, written in its own session after the read-only
  session is rolled back.
- **Drafts stay in the browser.** A draft is the form name and its suggested fields, base64url JSON in the link
  (`?draft=`). It never holds the intent. The console keeps the intent and the plan in memory only (gone on reload).
  Nothing about drafts or plans is stored on the server. The one schema change is `datasets.classification`
  (public, internal, confidential or restricted; default internal), which the plans read: Alembic migration
  `0003_dataset_classification`.

## Console

- **Open it** with the **Assistant** button in the top bar, next to **Guide**, or **Alt+Shift+A**. The assistant
  and the guide share the side panel. When closed, the button shows progress ("2/6").
- **From the Projects page**, the first page after sign-in: the **Ask the assistant** card takes a project and what you
  want to do (or one of the example prompts) and opens that project with the panel open and the request planned. With
  no project picked, a project the request names (for example "risk" for risk-models) is used, else the first. The
  request is handed over in this tab's memory, never in the address.
- **The panel** has suggested prompts, the plan's position, a stepper (each step expands to its action, reason and
  **Go to step**), option cards (Recommended chip, an "Already in place" chip on a done step's option in use, cost,
  risk, trade-offs, sources, **Use this**), the ask buttons with the answer and its sources, insights, data gaps and
  sources. Insights have their own icon and colour by severity: info (blue), warning (amber triangle), critical (red
  octagon, "Critical:", for example an Xid error).
- **Layout.** From 1280 px wide the page makes room for the 400 px panel, so it never covers form buttons. Side sheets
  (Add dataset, Create cluster, ...) stop at the panel's edge too (`--side-panel`, set by the project layout), so the
  form and the panel can both be used. Below that the panel overlays the page and **Go to step** minimises it.
- **Pre-filled forms** (with a "Suggested by assistant" outline on each field it filled and a banner to dismiss the
  draft):
  - regions and sovereignty;
  - reservations;
  - clusters;
  - datasets (finish the upload of a dataset already registered, register from VAST S3, or upload, with the
    classification);
  - fine-tune launch;
  - the deployment wizard;
  - gateway keys and the project policy (token budget);
  - service-level objectives.
- **After a commit** the banner says "Committed", the panel re-plans and shows "Step 1, decide where the data may
  live, is done. Next: step 2, ...". The console announces every successful non-GET call (`console:mutated`). The
  assistant's own calls are not announced.

Everything is keyboard reachable: the stepper buttons carry `aria-expanded`, the option cards are labelled, answers
are in a live region, and Escape (outside the text box) or Alt+Shift+A closes the panel.

## Demo data

The capacity pipeline (docs/FORECAST.md) makes "Will we have enough H200s for the projects in the pipeline?" plan the
`capacity-forecast` workflow with H200 short in the forecast. For an organisation admin the pipeline step counts
every project's items, because the forecast it runs does ("4 demand items across 3 projects (1 in this project; …)");
a developer's counts the project's own; the action step offers raising the H200 quota and
reserving 8 x H200 (both recommended by the forecast; the first is marked) and releasing idle H200. Its **Use this**
opens the reservation form with region, GPU type, GPUs, months and start month filled in.

`api/scripts/demo.py` and the artifact seed give **risk-models** the services bare metal, Kubernetes, Slurm, GPU
instances, jobs and models, and a confidential dataset `risk-features-2026q3`. "I'm onboarding my risk data into the
clusters" there plans six steps, with step 1 (residency) next and its options citing the dataset's classification.
Step 3 (compute) is done with `risk-batch`, so its options show reuse first, already in place. Step 4 (data)
recommends finishing the upload of `risk-features-2026q3`. On Home the dataset reads "Dataset risk-features-2026q3
registered" next to its "awaiting upload" badge: the activity is the registration.
