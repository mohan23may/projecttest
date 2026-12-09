# Capacity forecast

Package `api/app/products/capacity/` (`models.py`, `rule.py`, `forecast.py`, `routes.py`; migration
`0004_capacity_demand`). Console: Capacity › Forecast (`web/components/screens/Forecast.tsx`) and Capacity › Pipeline
(`web/components/screens/Pipeline.tsx`). In-browser mirror: `web/artifact/api/capacity.ts`. Tests:
`api/tests/test_capacity_forecast.py`, the capacity steps of `web/artifact/contract/compare.mjs` and
`web/artifact/check/browser-walk.cjs`.

Projects say what GPU work they plan (the **pipeline**). The forecast adds it, weighted by how likely it is, to what
each project runs today (the **baseline**, from metering) and compares the result month by month with what the
organisation can hold (**supply**: reservations, quota and region pools). It names the first month a GPU type runs
short, the projects and items behind it, and what to do: reserve, raise the quota, move an item, release idle GPUs.
The forecast changes nothing. Its recommendations open the reservation form or the pipeline item as a draft; the
person commits with the page's own button.

## Pipeline

`capacity_demand`, one row per item, always filtered by `organisation_id`:

| Field | |
|---|---|
| `name`, `kind` | `training`, `fine_tuning`, `inference` or `batch` |
| `gpu_type`, `gpu_count` | H100, H200 or B200; 1 to 1024 |
| `start_month` | `YYYY-MM` |
| `duration_months` | 1 to 36 months, or none: **ongoing** |
| `every_months` | Repeats: the item runs for `duration_months` (default 1) every N months (2 to 12) |
| `stage`, `likelihood` | `idea` 0.2, `proposed` 0.5, `approved` 0.8, `committed` 1.0 by default; the likelihood can be set (0 to 1). Changing the stage resets it to the stage's default unless one is given |
| `region` | A catalogue region, default the catalogue's default region |
| `note` | Optional, up to 500 characters. The audit records only whether there is one |

Routes (`*` = organisation admin):

| Route | Who |
|---|---|
| `GET /v1/projects/{id}/capacity-demand` and `/{item_id}` | `read` on the project |
| `POST /v1/projects/{id}/capacity-demand` | `create` (developer or project admin) for `idea` and `proposed`; `approved` and `committed` * |
| `PATCH`, `DELETE /v1/projects/{id}/capacity-demand/{item_id}` | `create`; changing or deleting an approved or committed item, or approving or committing one, * |
| `GET /v1/capacity/demand[?stage=]` | * every project's items |
| `GET /v1/capacity/forecast` | * the organisation; anyone else names a `project_id` they can read and sees only its share |

Approving or committing records `decided_by` and `decided_at`. The audit log records `capacity_demand.create`,
`.update` (the fields that changed, before and after) and `.delete` with ids and fields only.

## The forecast

`GET /v1/capacity/forecast?horizon=6&scenario=likely&region=&gpu_type=&project_id=`

- `horizon`: 1 to 18 months, default 6. Month 1 is this month.
- `scenario`: which stages count. `committed` (committed only), `likely` (proposed, approved, committed; the default)
  or `all` (ideas too).
- `region`, `gpu_type`: filters. An unknown region is a 422.

### Demand

**Baseline.** The MeteringAdapter's compute usage over the last 90 days (GPU-seconds; bare-metal node-seconds count 8
GPUs), per resource. A resource's run rate is its GPU-hours in the last 30 days divided by the hours since it was
first metered (at most 720): a server that ran all week counts in full, a job that ran once three weeks ago counts for
little. Rates are summed per project, GPU type and region (the region of the resource's allocation; the default region
when none is known). With 89 or more days of history a trend is added: half the change between the newest and the
oldest 30-day bucket, per month; with 60 to 89 days, the change between the newest two. With less, the baseline is
held flat and `data_gaps` says so (`trend`).

**Ordered capacity.** A managed cluster still provisioning (the ClusterAdapter's status) and a bare-metal allocation
awaiting acceptance count in full in the run rate (nodes × GPUs per node) from the moment they are ordered, because they
are committed spend; their metered lines are left out until then so nothing counts twice. The forecast therefore does
not move when they start to be metered. The response lists them in `provisioning` (resource, kind, GPU type, GPUs,
region, status, project), an assumption names them, and the console shows "Includes N GPUs still provisioning" under
the callout, with the detail in a tooltip.

**Pipeline.** An item counts in month *k* when *k* is between its start and its end (ongoing items never end;
repeating items count for their duration every N months).

- **P50** = baseline + Σ likelihood × GPUs over the items the scenario includes.
- **P90** = baseline + approved and committed items in full + Σ likelihood × GPUs of the proposed and idea items +
  1.2816 × √Σ likelihood × (1 − likelihood) × GPUs² over those items, never above everything landing and never below
  P50. Each item lands in full or not at all, independently; the normal approximation gives the 90th percentile.
- **Committed** = baseline + committed items, whatever the scenario.

### Supply (organisation admins)

- **Reserved**: active reservations of the GPU type in the regions shown, on the 15th of the month (now, for this
  month). Reservations can start in a later month (`start_month` on `POST /v1/platform/reservations`).
- **On-demand headroom** = min(quota − every reservation of the GPU type, region pools − the reservations in them),
  never below 0. The quota is the per-type quota, or the organisation's total when the type has none (the response
  says so). Other tenants' holdings are not visible, so the pool can still be full.
- **Gap** = supply − P50; **short** when P50 is above supply, **at risk** when only P90 is. `binding` says whether the
  quota or the pool sets the supply. Reserved utilisation = min(P50, reserved) / reserved.

### Shortfalls

Per GPU type: the first short month, the last, how many, the peak month and gap, the GPUs needed at the peak (rounded
up), the region with the most demand, what binds, and the **contributors** in the first short month: each project's
run rate today and each pipeline item, with its stage and weighted GPUs, largest first.

### Recommendations

Organisation admins only, short GPU types first. Each has `why`, `numbers`, `assumptions`, `citations` (the sources,
as the assistant cites them), `cost` and, where a form can do it, a `draft`.

1. **Raise the quota** (recommended) when the quota binds: to the P50 peak, rounded up. A quota is a limit, not a
   charge.
2. **Reserve N x GPU from month X for M months.** N is what approved and committed items need above what is already
   reserved in the first month it reaches one GPU; the term runs while that need stays at N (at most 12 months).
   Recommended only on the **reservation rule shared with the assistant** (`rule.py`): *reserve when the use you expect
   would cost more on demand than the reservation commits you to.* Expected use = Σ over the term of min(N, P50 −
   reserved) × 730 h. Committed = N × 730 h × M at the reserved rate; on demand = the expected GPU-hours at the
   on-demand rate. Both rates come from the BillingAdapter's rate card for the catalogue's reserved and on-demand SKUs.
   No price (for example no reserved H100 SKU): not recommended, `cost.missing = "price"`, and a data gap. The draft
   fills the reservation form (region, GPU type, GPUs, months, start month).
3. **Move an item** (alternative): the largest uncommitted item active in the first short month, to another GPU type
   with headroom for all of it in every month it runs, or, when the pool binds, to another region with room. The draft
   opens the item in the pipeline with the new GPU type or region.
4. **Release** (alternative): reserved GPUs that P50 never reaches in any month (do not renew); and, when the type is
   short, idle resources the utilisation view flags `release` or `rightsize` (rightsizing keeps the GPUs it was busy
   on), with their idle cost over 7 days.

On contract billing no amounts are shown (`data_gaps: amounts`). A member's forecast (`project_id`, not an admin) has
no supply, quotas, totals or recommendations: only the project's run rate and items.

## Console

**Capacity › Forecast**: scenario (Committed, Likely, All ideas), horizon (3, 6, 12, 18 months) and GPU type. A red
callout per shortfall. The chart (one GPU type): P50 line with points, the P50-to-P90 band, the committed-only line
(dashed) and supply as a step line, short months shaded and their labels in red, end labels, a hover tooltip per
month, and **Show table** for the exact numbers. Then the contributors in the first short month, the recommendation
cards (**Use this** on the recommended reservation and on moves), the pipeline items per month, and the method,
assumptions, data gaps and sources.

**Capacity › Pipeline**: the items (admins can switch between this project and all projects), **Add demand**, Edit,
Delete, and for admins Approve and Commit. The add and edit sheet takes the assistant's or the forecast's draft.

**Quotas and reservations** gained a **Starts** field (now, or the first of one of the next 12 months).

## Assistant

Workflow `capacity-forecast` ("We need to plan GPUs for next quarter", "Will we have enough H200s for the projects in
the pipeline?"): review the pipeline, add or confirm items, run the forecast, choose an action (the forecast's
recommendations as options; the first recommended one is marked), commit the agreed items, review in a month. The
cost review mentions a forecast shortfall as an insight. See docs/ASSISTANT.md.

## Demo data

`api/scripts/demo.py` step 8 and the artifact seed: support-assistant's **approved** support-chat expansion, 8 x H200
from next month, ongoing; risk-models' **proposed** quarterly retraining, 16 x H200 for one month every quarter from
the month after, and an **idea** fraud detection model, 8 x H100 for 2 months; platform-lab's **committed** evaluation
cluster, 8 x H100 for 3 months from this month (added with platform-lab in the D2 set-up). Quotas: H200 32, H100 24.

With the seeded usage (risk-models 16 H200, platform-lab 8 once lab-k8s has run a few seconds, support-assistant about
2) the likely forecast shows H200 short from next month (P50 32.4 against 32) and most in the month of the retraining
(P50 40.4, P90 50: 9 more GPUs). Recommendations: raise the H200 quota to 41; reserve 8 x H200 from next month for 5
months (102,200.00 USD on demand against 81,760.00 USD committed; pays off from 23,360 of 29,200 GPU-hours); release
or rightsize the idle risk-batch cluster (6 GPUs) as the alternative; and an 8 x H100 reservation that is not
recommended because the rate card has no reserved H100 price. Exact baselines move a little with time, as metering does.

## What is simulated

Usage comes from the mock MeteringAdapter, prices from the mock BillingAdapter's rate card, pools from the catalogue.
Other tenants' holdings are never read. The trend needs 60 days of metering, so fresh demo data is held flat.
