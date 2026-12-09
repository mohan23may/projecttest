# One serving definition for vLLM

Every vLLM endpoint, whether an operator writes a values file in Git or a customer creates a deployment in the console,
is the `vllm-endpoint` Helm chart (`deploy/charts/vllm-endpoint`) at one pinned vLLM release. The console no longer
writes its own Kubernetes YAML for vLLM.

| Piece | Where | What |
|---|---|---|
| vLLM release | `api/app/config.py` `VLLM_VERSION` = `v0.35.0`; chart `values.yaml` `image.tag`, `Chart.yaml` `appVersion` | Set once in the API. `test_vllm_version_is_pinned_once` fails when the chart's tag, repository, app version or chart version (`VLLM_CHART_VERSION` = `0.2.0`) differ, or when any other API module hard-codes a `vllm-openai:` tag. |
| Chart | `deploy/charts/vllm-endpoint` | Deployment, LeaderWorkerSet (multi-node) or Argo Rollouts canary; Service; HTTPRoute to a Service or an llm-d `InferencePool`; PodMonitor; KEDA ScaledObject with scale to zero; LoRA; Run:ai Model Streamer. |
| Chart values per deployment | `api/app/products/deploy/manifests.py` `endpoint_values` | Only the keys that differ from the chart's `values.yaml`: tenant, model, GPU product and count, pod size, engine (TP, PP, max model length, quantization, KV cache dtype), LoRA, streamer, multi-node, autoscaling from the deployment's bounds, gateway backend. |
| What production applies | `manifests.argocd_application` | An Argo CD `Application` in project `tenant-endpoints-<env>` (`deploy/argocd/platform-apps/templates/appproject-endpoints.yaml`) that installs chart `vllm-endpoint` at `VLLM_CHART_VERSION` from `harbor.platform.example/charts` with `helm.valuesObject` = those values, into the project's namespace on its cluster. The deploy workflow pushes each new chart version to Harbor (`.github/workflows/deploy.yml`). |
| Console preview | `api/app/products/deploy/chart.py` (`web/artifact/api/servingchart.ts` in the in-browser API) | A Python reproduction of the chart templates: the same objects `helm template` renders, without Helm. |

Tiers: **dedicated** and **shared (llm-d pool)** with a vLLM source (a registered model version or a Hugging Face
repository) use the chart. The shared tier sets `gateway.backend: inferencePool`, the pool name and the pod label the
`InferencePool` selects; the pool's own `InferencePool`, `InferenceObjective` and router install are listed next to it.
NIM sources keep the NIM Operator objects (`NIMCache`, `NIMService`), which agree with the chart where they overlap:
port 8000, the `nvidia.com/gpu.product` node selector and GPU toleration, the tenant label and the pool label. Bare
metal keeps the plain Deployment the customer applies, with the same pinned release (`docker.io/vllm/vllm-openai`).
Serverless is unchanged.

`POST /v1/deployments/plan` and `GET /v1/deployments/{id}` return `serving` (chart, chart version and repository, vLLM
version, image, release, namespace, pool, values) and `manifests`, each with a `role`: `gitops` (the Application and the
values file), `chart` (the preview objects), `pool` (llm-d pool objects) or `apply` (other tiers). The console shows
them on the wizard's review step and on the deployment page.

## Multi-node serving

The planner (`planner.py`) sizes a replica by memory: weights x 1.25 + 4 GB against 90 % of GPU memory. A dedicated
vLLM deployment that does not fit one 8-GPU node at the chosen GPU and precision becomes a multi-node replica: tensor
parallel 8 inside each node, pipeline parallel = nodes, a LeaderWorkerSet group of `nodes` pods, up to `MAX_NODES` = 4
(32 GPUs per replica). If the chosen GPU needs more than 4 nodes, the planner tries FP8 on H200 then B200 (single node,
then multi-node); beyond that it refuses with "needs more than 4 nodes of 8 GPUs per replica". The shared and bare-metal
tiers and NIM sources stay single-node and point to the dedicated tier. Pricing is unchanged: GPU-hours from the
billing adapter's rate card x all GPUs of all replicas.

Llama 3.1 405B at BF16 on H100 plans 2 nodes (TP 8, PP 2, 16 GPUs) and gives the same `gpu`, `resources`, `shmSize`,
`engine`, `streamer` and `multiNode` values as `values/llama-3.1-405b-instruct-h100-multinode.yaml`
(`test_multinode_plan_matches_the_chart_template`).

## vLLM v0.35.0 and the flags the chart uses

Chosen: **v0.35.0**, the latest stable release on 2026-12-09 (PyPI upload 2026-12-08). llm-d v1.1.0 ships vLLM
v0.34.0 in its own images; our pool runs our own vLLM pods (this chart) behind the `InferencePool`, and the endpoint
picker only reads the `vllm:` queue and KV-cache metrics, which have the same names in both releases.

Sources (2026-12-09):
- PyPI `https://pypi.org/pypi/vllm/json`: latest `0.35.0`, uploaded 2026-12-08; the source distribution
  `vllm-0.35.0.tar.gz` (sha256 `758a8282ddf63ef398bed8a94f4721f7030c97b87a9224ff3fae7039d83a538a`, checked against
  PyPI's digest) was read for `vllm/engine/arg_utils.py`, `vllm/entrypoints/common/cli_args.py`, `vllm/envs.py`,
  `vllm/config/cache.py`, `vllm/config/lora.py`, `vllm/model_executor/model_loader/runai_streamer_loader.py`,
  `vllm/v1/metrics/loggers.py`, `docker/Dockerfile`, `requirements/cuda.txt`, `docs/deployment/frameworks/lws.md` and
  `examples/ray_serving/multi-node-serving.sh`.
- Docker Hub `https://hub.docker.com/v2/repositories/vllm/vllm-openai/tags/v0.35.0`: tag `v0.35.0`, pushed
  2026-12-08, digest `sha256:d1fdd7c61c747b95f00d537e5209733025e207e32b6af81ab3028ccf424cbef0`, amd64 and arm64.
- The GitHub releases page and docs.vllm.ai were not reachable from the build environment (proxy policy), so the
  release source and its bundled docs above stand in for them.

| Chart setting | v0.35.0 | Change |
|---|---|---|
| `--disable-log-requests` | Removed. Request logging is off unless `--enable-log-requests` (`AsyncEngineArgs.enable_log_requests = False`). | Dropped from the chart (and from the KServe baseline in `deploy/components/inference-reference`); `engine.disableLogRequests` removed. The chart refuses `--enable-log-requests` in `engine.extraArgs`, since prompts are never logged. |
| `--enable-prefix-caching` / `--no-enable-prefix-caching` | On by default for models that support it. | Still passed explicitly, so an upstream default change does not change us. |
| `--enable-chunked-prefill` | On by default for models that support it. | `chunkedPrefill: false` now passes `--no-enable-chunked-prefill`; before, it passed nothing and so left it on. |
| Multi-node (LeaderWorkerSet) | Native multiprocessing across nodes: `--nnodes`, `--node-rank`, `--master-addr`, workers `--headless` (docs/deployment/frameworks/lws.md, "Multiprocessing (default)"). Ray is not in the CUDA image's requirements, and the helper moved to `examples/ray_serving/`. | Leader and workers run `vllm serve` with the same engine flags plus `--nnodes=$(LWS_GROUP_SIZE) --node-rank=$(LWS_WORKER_INDEX) --master-addr=$(LWS_LEADER_ADDRESS)`; workers add `--headless`. `--distributed-executor-backend=ray` and the Ray script are gone. The chart refuses a shape where TP x PP is not GPUs per pod x pods. |
| `--max-num-seqs` | Default depends on the GPU: 1024 on GPUs with 70 GB or more (H100, H200, B200; not A100), 256 otherwise. | Still passed (`engine.maxNumSeqs`, 256; 128 for multi-node), so the KV-cache budget per sequence does not change with the upgrade. |
| `--tensor-parallel-size`, `--pipeline-parallel-size`, `--max-model-len`, `--gpu-memory-utilization`, `--dtype`, `--quantization fp8`, `--kv-cache-dtype fp8`, `--served-model-name`, `--host`, `--port` | Present. | None. |
| `--enable-lora`, `--max-loras`, `--max-lora-rank` (one of 1, 8, 16, 32, 64, 128, 256, 320, 512), `--max-cpu-loras`, `--lora-modules name=path`, `VLLM_ALLOW_RUNTIME_LORA_UPDATING` | Present. | None. |
| `--load-format runai_streamer`, `--model-loader-extra-config {"concurrency": n}` | Present; `runai-model-streamer[s3]` is in the image. | None. |
| Metrics | `vllm:num_requests_waiting`, `vllm:time_to_first_token_seconds`, `vllm:prefix_cache_hits` / `_queries`, `vllm:kv_cache_usage_perc`, `vllm:inter_token_latency_seconds`; `gpu_cache_usage_perc`, `gpu_prefix_cache_*` and `time_per_output_token_seconds` no longer exist. | The ScaledObject and AnalysisTemplate already used current names; the tenant dashboard (`deploy/components/platform-dashboards/manifests/tenant-overview.json`) moved to `prefix_cache_*`, `kv_cache_usage_perc` and `inter_token_latency_seconds`. |

## Parity between the chart and the console

`scripts/check-serving-parity.sh` (needs Helm; part of `scripts/validate-deploy.sh`):
1. runs the wizard's planner for six representative plans in `api/tests/serving_scenarios.py` (8B on one H100; 70B at
   FP8 with tensor parallel 2; 405B multi-node; a LoRA version with several adapters; an llm-d pool; scale to zero),
   renders the chart with `helm template` and compares values and objects with the golden files in
   `api/tests/fixtures/serving/` (`--update` rewrites them);
2. compares the Python renderer with `helm template` for those six and for every per-model template in
   `deploy/charts/vllm-endpoint/values/`;
3. when Node is there, compares the in-browser copy (`web/artifact/check/serving-parity.mjs`) with the API.

`api/tests/test_serving_chart.py` runs the Python side against the committed golden files without Helm. Objects are
compared as parsed data, keyed by kind and name, so formatting and order do not matter. The renderer prints numbers the
way Helm does (values are float64: `3.0` prints `3`, `1000000` prints `1e+06`).

`scripts/check-chart-values.py` (no argument) checks that every per-model values file and every golden values file sets
only keys the chart's `values.yaml` defines.

Changing the chart: edit the templates, mirror the change in `chart.py` and `servingchart.ts`, bump `Chart.yaml`
`version` and `VLLM_CHART_VERSION`, then `scripts/check-serving-parity.sh --update`. Upgrading vLLM: change
`VLLM_VERSION`, the chart's `image.tag` and `appVersion`, check the flags above against the new release, regenerate.
