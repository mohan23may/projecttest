# Fleet: GPU utilisation, token economics and DCIM

Package `api/app/products/fleet/`, adapters `api/app/adapters/telemetry.py` and `api/app/adapters/dcim.py`. Tests:
`api/tests/test_fleet_utilisation.py`, `test_fleet_economics.py`, `test_fleet_dcim.py` (helpers in `fleet_helpers.py`).

It answers three questions:

- **Customers:** how busy are the GPUs I pay for, and what does idle time cost me? (A1.23, F.6)
- **Operators:** how many tokens, and how much money, does a GPU-hour earn, and is it worth more serving tokens or
  rented out? (section 14.6, P2)
- **Facilities:** where is every server, how much power and cooling is left, and what needs attention? (B.1, with
  NetBox as the source of truth)

Nothing here changes usage or billing. GPU time held comes from the metering system (`MeteringAdapter` usage lines,
the same lines the ledger is built from), amounts come from the billing adapter's prices, and token counts come from
the gateway's per-request counts. Telemetry is read when a view is requested and is not stored per sample. Prompts
and outputs are never read.

## API

Customer routes are scoped to a project. You need `read` on at least one of the project's services. You see only
the resource kinds of the services you can read; `observability` lets you see every kind. Another tenant's project
returns `404`.

| Route | Returns |
|---|---|
| `GET /v1/utilisation?project_id=&days=7` | `totals`, `by_day`, `resources[]` (each with a `recommendation`) and `thresholds` |
| `GET /v1/utilisation/tokens?project_id=&days=7` | `items[]`: one row per dedicated or shared deployment and per serverless model |
| `GET /v1/utilisation/resources/{kind}/{id}?project_id=&days=7` | `resource`, `hosts`, `gpus[]` (per GPU, now) and `series[]` (hourly) |

`kind` is one of `bare_metal`, `instance`, `cluster`, `deployment`, `slurm`, `job` or `workspace`.

Operator routes need the `X-Operator-Key` header.

| Route | Returns |
|---|---|
| `GET /v1/internal/fleet/utilisation?days=&region=&gpu_type=` | Fleet allocation and utilisation: `by_pool`, `by_product` (with an `unallocated` row), `by_tenant`, `by_day` and `targets` |
| `GET /v1/internal/fleet/tenants/{organisation_id}/utilisation` | The customer view across all of one tenant's projects |
| `GET /v1/internal/fleet/token-economics?days=&tps=2500&price=0.60` | A1.23 rows per pool and per model, and the section 14.6 `scenarios` |
| `GET /v1/internal/dcim/sites` | Sites with rooms, rack, server and GPU counts, power capacity, IT and facility power, PUE, alert counts and the last sync |
| `GET /v1/internal/dcim/racks?site_id=` | Racks with power capacity, draw and utilisation, committed power, cooling, inlet and outlet temperatures, U used and free, and GPUs |
| `GET /v1/internal/dcim/racks/{id}` | Rack elevation: `rack`, `feeds` (per-phase currents and imbalance), `devices` (U position, host, lifecycle state, tenant, power, hottest GPU, Xid count, health), `units` (one per U, top down) and `alerts` |
| `GET /v1/internal/dcim/capacity?gpu_type=H200` | How many more 8-GPU servers fit, per rack and per site, and which limit applies (power, cooling or space). Also what the platform has committed in that region and the bare-metal host states |
| `GET /v1/internal/dcim/alerts?severity=` | Current alerts, their thresholds and the time |
| `POST /v1/internal/dcim/sync` | Pulls the layout from the DCIM system and records added, removed and changed items. Audited as `dcim.sync`. Returns `502 dcim_unavailable` if the system cannot be reached |
| `GET /v1/internal/dcim/sync-runs` | Earlier syncs |

`GET /v1/internal/bare-metal/hosts/{id}` now includes `location`: `site_id`, `site`, `room`, `row`, `rack_id`, `rack`,
`position`, `u_height` and `face`.

Two routes are for development only. They are mounted only when `AUTH_MODE=mock` and `TELEMETRY_ADAPTER=mock`.
`PUT /v1/dev/fleet/telemetry/{resource_id}` pins the mock readings of one resource (`sm`, `mem`, `temp_add`, `xid`).
`PUT /v1/dev/fleet/racks/{rack_id}` pins a rack's `inlet_c` or `phase_skew`. `api/scripts/demo.py` uses both.

### Fields

**Utilisation resource:** `kind`, `id`, `name`, `project_id`, `gpu_type`, `region`, `gpus`, `live`,
`gpu_hours_allocated`, `gpu_hours_busy`, `utilisation_pct`, `sm_active_pct`, `gpu_util_pct`, `tensor_active_pct`,
`memory_used_pct`, `power_w_avg`, `temp_c_max`, `xid_errors`, `telemetry_coverage_pct`, `cost`, `idle_cost`,
`cost_basis`, `href_kind`, `runs_on`, `in_totals` and `recommendation`.

A `recommendation` has a `code`, `severity`, `message` and `link`. A `move_to_serverless` recommendation also has
`serverless_cost` and `dedicated_cost`.

**Totals:** `gpus_allocated`, `gpu_hours_allocated`, `gpu_hours_busy`, `utilisation_pct`, `sm_active_pct`,
`gpu_util_pct`, `memory_used_pct`, `power_kwh`, `cost` and `idle_cost`.

**Tokens row:** `name`, `kind`, `gpu_type`, `gpus`, `gpu_hours`, `requests`, `input_tokens`, `cached_tokens`,
`output_tokens`, `tokens_per_gpu_hour`, `output_tokens_per_sec_per_gpu`, `cost`, `cost_per_million_tokens`,
`serverless_cost_same_tokens`, `cheaper`, `comparable`, `min_output_tokens`, `id`, `href_kind`, `model` and
`serverless_model`. A row is `comparable` from `min_output_tokens` (100,000) output tokens in the window; below that,
`cheaper` is null and the console shows "Too little traffic to compare" with the token count, and the cost per million
tokens only in a tooltip (a dedicated GPU with almost no traffic has an alarming but meaningless figure).

**Token economics row** (per pool or per model): `gpu_hours_available`, `gpu_hours_serving`, `utilisation_pct`,
`input_tokens`, `cached_tokens`, `output_tokens`, `tokens`, `tokens_per_gpu_hour`, `tokens_per_sec_per_gpu`,
`token_revenue`, `revenue_basis`, `revenue_per_gpu_hour`, `rental_price_per_gpu_hour`, `rental_price_sku`,
`decision`, `gpu_cost_per_hour`, `cost_per_million_tokens` (`35%`, `50%`, `70%`) and `throughput_basis`.

Money fields are decimal strings. Amounts that can be fractions of a cent have six decimal places:
`serverless_cost_same_tokens`, a serverless row's `cost`, `token_revenue`, and `serverless_cost` in a
recommendation. Every other amount has two.

## Metric definitions

Names are those of dcgm-exporter 4.10.0, the pinned chart (`NVIDIA/dcgm-exporter@4.10.0 etc/default-counters.csv`,
line numbers below). Before 4.10 they had no unit suffix (`DCGM_METRIC_SCHEME=classic`).

| Metric | Definition | DCGM field (4.10.0) |
|---|---|---|
| Busy | The share of cycles in which a streaming multiprocessor had at least one warp resident, averaged over the GPU's SMs | `DCGM_FI_PROF_SM_UTIL_RATIO` (field 1002, formerly `DCGM_FI_PROF_SM_ACTIVE`; `:156`, commented out upstream and enabled in `deploy/components/dcgm-exporter/values.yaml`), or `DCGM_FI_PROF_GR_ENGINE_UTIL_RATIO` (`:155`) if SM active has no samples |
| GPU util (reported, not used for busy) | The share of time any kernel ran. One small kernel keeps it at 1.0 while most of the chip is idle | `DCGM_FI_DEV_GPU_UTIL_RATIO` (`:47`) |
| Tensor active | Share of cycles the tensor pipes were active | `DCGM_FI_PROF_TENSOR_UTIL_RATIO` (`:158`) |
| Memory used | used / (used + free), in bytes | `DCGM_FI_DEV_FB_USED_BYTES`, `DCGM_FI_DEV_FB_FREE_BYTES` (`:76-77`) |
| Power, temperature | Watts, degrees C | `DCGM_FI_DEV_BOARD_POWER_WATTS` (`:25`), `DCGM_FI_DEV_GPU_TEMP_CELSIUS` (`:17`) |
| Xid errors | `changes()` of the gauge, because it holds the value of the *last* Xid. Events that break-fix recorded for a bare-metal host (B.9) are counted too | `DCGM_FI_DEV_XID_ERROR` (`:53`) |

Labels used: `gpu`, `UUID`, `Hostname` and `modelName`, plus `namespace`, `pod` and `container` from the exporter's
Kubernetes mapping. Federated series also carry a `cluster` label.

- **GPU-hours allocated:** GPUs held × hours held, from the metering usage lines. Bare metal is node-seconds × GPUs
  per node.
- **GPU-hours busy:** the sum over hours of GPUs held × SM active.
- **Utilisation:** busy ÷ allocated.
- **Idle cost:** cost × (1 − utilisation).
- **Telemetry coverage:** the share of held GPU-hours that had samples. Hours without samples count as not busy.

The mock adapter reports every hour.

Resources nested inside a cluster the project holds (Slurm clusters, Kueue jobs, notebook workspaces) are listed
with `runs_on` and `in_totals: false`. Their GPUs are already counted in the cluster, so they are left out of the
GPU-hour totals. Their cost still counts. A workspace's cost is a rate-card estimate (`cost_basis`).

## Recommendations

The rules are deterministic, and the first match wins. Thresholds are in `views.py`.

| Code | When |
|---|---|
| `health_check` (critical) | Any Xid error in the window. Links to `/v1/bare-metal/tickets` |
| `larger_gpu` | Memory used above 90% (not for deployments: vLLM reserves 90% of memory up front) |
| *(no further rule applies)* | Held for less than 6 hours, or no telemetry |
| `scale_out` | Busy above 85% |
| `move_to_serverless` | A deployment busy below 20%, where the same tokens on the serverless pool serving the same weights would cost less than the GPU time |
| `scale_to_zero` | Any other deployment busy below 20% |
| `release` | An instance, cluster or bare-metal allocation busy below 5% |
| `rightsize` | An instance, cluster or bare-metal allocation busy between 5% and 20% |

## Token economics (section 14.6, P2)

These are the same formulas as `perf/economics/gpu_hour_report.py` and `cost_per_mtok.py`. A test loads both
scripts and checks that the API returns identical numbers.

    tokens per GPU-hour      = tokens/s at full load × throughput multiplier × 3600 × utilisation
    revenue per GPU-hour     = tokens per GPU-hour ÷ 1,000,000 × price per million tokens
    cost per million tokens  = GPU cost per hour ÷ (tokens/s per GPU × 3600 × utilisation ÷ 1,000,000)

`scenarios` reproduces the section 14.6 table, using 2,500 tokens/s per GPU and US$0.60 per million tokens:

| Case | Tokens per GPU-hour | Revenue per GPU-hour |
|---|---|---|
| Baseline: self-managed, untuned (35%) | 3,150,000 | US$1.89 |
| Utilisation raised by shared pools, tiers and batch (70%) | 6,300,000 | US$3.78 |
| Plus engine tuning at the low end of the claim (70%, ×1.2) | 7,560,000 | US$4.54 |
| Plus engine tuning at the high end of the claim (70%, ×1.5) | 9,450,000 | US$5.67 |

- **Revenue:** serverless pools earn the billing adapter's per-token prices. Dedicated and shared deployments earn
  the GPU time they are billed for.
- **Decision:** `serve_tokens` when revenue per GPU-hour is at least the GPU's hourly rental price (SKU
  `gpu.<type>.instance`), otherwise `rent_gpus`.
- **P2 throughput:** the measured rate while serving is output tokens ÷ (busy GPU-hours × 3600). It is used only
  once the window has at least 100,000 output tokens. Below that it is noise, so the planning figure from
  `deploy.planner` is used instead, and `throughput_basis` says which one was used.
- **GPU cost per hour:** `FLEET_GPU_COST_PER_HOUR`. These are planning figures, not prices.

## DCIM

**Layout.** NetBox is the source of truth. `POST /sync` copies sites, racks, devices and power feeds into the
`dcim_*` tables and records what changed. Devices are linked to bare-metal hosts by serial number, or by name if
there is no serial match. The tables have no `organisation_id`, because the facility belongs to the platform and only
operators can see it. A device's tenant comes from the host's allocation.

**Mock layout.** One site per catalogue region (au-syd-1 is `syd1`), with two halls:

- **Hall 1:** rear-door cooled racks.
- **Hall 2:** liquid-cooled racks.

Racks are 48U with A and B three-phase feeds of 415 V, rated at 100 A (rear-door) or 250 A (liquid), each at 80%
maximum utilisation. The A and B feeds each carry the whole rack (2N). There is a 1U management switch at U47 and a
1U leaf switch at U48. Servers are placed from U1 upwards, while the rack's space, feed power and cooling all allow
another one. Each server is counted at its maximum system power. Inventory racks are kept, and each site also gets
two empty reserved racks.

**Server power envelopes** (maximum system power, used for planning):

| Server | Power | Size |
|---|---|---|
| HGX H100 or H200, 8 GPUs | 10.2 kW | 8U |
| HGX B200, 8 GPUs | 14.3 kW | 10U |
| 8× L40S PCIe | about 3.8 kW (estimate) | 4U |

The H100 and H200 figures come from the DGX H100/H200 user guides and data sheets ("~10.2 kW max"). The B200 figure
comes from the DGX B200 data sheet ("~14.3 kW max"). The L40S figure is an estimate: 8 × 350 W plus the host; vendor
data sheets list 3 to 4 kW.

**Feed available power** is calculated the way NetBox does: V × A × max_utilization ÷ 100, × 1.732 for three-phase.
For example, a 415 V 100 A three-phase feed at 80% gives 57.5 kW.

**Live readings:**

- Server power and GPU temperatures come from the GPU telemetry (per-GPU board power plus a non-GPU share), or from
  Redfish when `DCIM_READINGS_ADAPTER=redfish`. Redfish readings use `Chassis/{id}/Power`
  (`PowerControl[].PowerConsumedWatts`), `Thermal` (`Temperatures[]` with `PhysicalContext: Intake`) and the newer
  `EnvironmentMetrics` (`PowerWatts.Reading`).
- Rack inlet temperature and the PDU phase split are mock values until the PDUs and the building management system
  are scraped.

**PUE** = facility power ÷ IT power. In the mock, facility power is IT power × (1 + cooling overhead + 6%
distribution loss) + 20 kW of fixed site load. The cooling overhead is 0.12 for liquid, 0.30 for rear-door and 0.40
for air.

**Capacity** is calculated per rack:

    fits = min(⌊(feed capacity − committed) ÷ server power⌋,
               ⌊(cooling − committed) ÷ server power⌋,
               free U runs ÷ server height)

`committed` is the sum of the maximum draws of the devices already in the rack. `binding_constraint` names the limit
that applies.

**Alerts:**

| Code | Severity |
|---|---|
| `rack_power_high` | Warning above 80% of feed capacity, critical above 95% |
| `inlet_temperature` | Warning outside the ASHRAE recommended range of 18–27 °C. Critical outside the A1 allowable range of 15–32 °C |
| `pdu_phase_imbalance` | Warning above 15%. Imbalance is the largest deviation from the mean phase current (NEMA MG-1) |
| `gpu_temperature` | Warning above 85 °C, critical at 90 °C or above |
| `xid_errors` | Critical |
| `host_failed` | Critical |

## Adapters and configuration

| Variable | Default | Meaning |
|---|---|---|
| `TELEMETRY_ADAPTER` | `mock` | `prometheus` reads DCGM exporter series through `/api/v1/query` and `/api/v1/query_range` |
| `PROMETHEUS_URL` | `http://localhost:9090` | Prometheus, Thanos or Mimir query endpoint |
| `PROMETHEUS_TOKEN_ENV` | `PROMETHEUS_TOKEN` | The *name* of the variable that holds a bearer token. The token is read when the call is made and is not stored |
| `DCGM_METRIC_SCHEME` | `units` | `units` reads dcgm-exporter 4.10.0's names (`DCGM_FI_DEV_GPU_UTIL_RATIO`, `DCGM_FI_PROF_SM_UTIL_RATIO`, `DCGM_FI_DEV_FB_USED_BYTES`, `DCGM_FI_DEV_BOARD_POWER_WATTS`, `DCGM_FI_DEV_GPU_TEMP_CELSIUS`, `DCGM_FI_DEV_XID_ERROR`, ...). `classic` reads the older names (`DCGM_FI_DEV_GPU_UTIL`, ...) and matches no series at 4.10.0 |
| `DCIM_ADAPTER` | `mock` | `netbox` reuses `NETBOX_URL`, `NETBOX_TOKEN` and the inventory client's paging |
| `DCIM_READINGS_ADAPTER` | `mock` | `redfish` reads host power and inlet temperature from the BMC (`REDFISH_USERNAME`, `REDFISH_PASSWORD`, `REDFISH_VERIFY_TLS`) |
| `FLEET_TARGET_ALLOCATION_PCT`, `FLEET_TARGET_UTILISATION_PCT` | `85`, `70` | Fleet targets shown in the operator view |
| `FLEET_GPU_COST_PER_HOUR` | `H100=2.10,H200=2.60,B200=3.90,L40S=0.90` | GPU cost per hour used for P2 |

**Mock telemetry** is deterministic and follows what the platform saw:

- **Deployments and serverless pools:** load comes from the gateway's token counts against the planner's throughput
  for the model and GPU.
- **Training jobs and Slurm:** run at 86–92%.
- **Workspaces:** run at 6–14%.
- **Clusters, instances and bare metal:** run at a stable level of 8–88% that varies by resource, with a daily cycle.

The other readings follow from the load:

- **GPU util:** about 1.3 × SM active.
- **Memory:** vLLM reserves about 87%.
- **Power:** rises from idle to the board limit.
- **Temperature:** rises with power.

**Prometheus with dcgm-exporter 4.10.0:** SM active (`DCGM_FI_PROF_SM_UTIL_RATIO`) is commented out in the default
counters. `deploy/components/dcgm-exporter/values.yaml` lists the metrics in `config.metrics[0].fields` (the chart's
supported way; `-f` in `arguments` fails the render at `deployment/templates/_helpers.tpl:509`): every default counter
plus SM active. Without it the adapter falls back to `DCGM_FI_PROF_GR_ENGINE_UTIL_RATIO`.

**NetBox custom fields:**

- **Racks:** `cooling` (`air`, `rdhx` or `liquid`), `cooling_kw` and `row`.
- **Sites:** `catalogue_region`. If it is missing, the site's region slug is used.
- **Devices:** `gpu_type` and `gpu_count`.

A device's power is the sum of its power ports' `allocated_draw`, or `maximum_draw` if that is not set. Feeds of type
`redundant` are the B leg.

## Not built (waits for partner access)

- Live runs against a real Prometheus with dcgm-exporter, a real NetBox and real BMCs. The clients are tested here
  against recorded response shapes through `httpx.MockTransport`.
- Scraping PDU metrics for per-phase currents and outlet power.
- Rack inlet and outlet temperatures from the building management system.
- The mock layout's PUE model, which is a placeholder.
- Storing time series. Telemetry is read when a view is requested. The operator Grafana dashboard
  (`deploy/components/platform-dashboards/manifests/fleet-operator.json`) reads Prometheus directly.
