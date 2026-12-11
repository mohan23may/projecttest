# One serving definition for vLLM

Every vLLM endpoint, whether an operator writes a values file in Git or a customer creates a deployment in the console,
is the `vllm-endpoint` Helm chart (`deploy/charts/vllm-endpoint`) at one pinned vLLM release. The console no longer
writes its own Kubernetes YAML for vLLM.

| Piece | Where | What |
|---|---|---|
| vLLM release | `api/app/config.py` `VLLM_VERSION` = `v0.35.0`; chart `values.yaml` `image.tag`, `Chart.yaml` `appVersion` | Set once in the API. `test_vllm_version_is_pinned_once` fails when the chart's tag, repository, app version or chart version (`VLLM_CHART_VERSION` = `0.3.0`) differ, or when any other API module hard-codes a `vllm-openai:` tag. |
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
| `--disable-log-requests` | Removed. Request logging is off unless `--enable-log-requests` (`AsyncEngineArgs.enable_log_requests = False`). | Dropped from the chart (and from the KServe baseline in `deploy/components/inference-reference`); `engine.disableLogRequests` removed. The chart refuses `--enable-log-requests` in `engine.extraArgs` in any spelling vLLM accepts (any `--enable-log-` prefix, underscores, `=value`), since prompts are never logged. |
| `--enable-prefix-caching` / `--no-enable-prefix-caching` | On by default for models that support it. | Still passed explicitly, so an upstream default change does not change us. |
| `--enable-chunked-prefill` | On by default for generative decoder models. | `chunkedPrefill: true` (the default) passes `--enable-chunked-prefill`; `false` passes nothing. The chart never renders `--no-enable-chunked-prefill`: the platform does not turn chunked prefill off (Sarathi-Serve, arXiv 2403.02310, is why it is on). |
| Multi-node (LeaderWorkerSet) | Native multiprocessing across nodes: `--nnodes`, `--node-rank`, `--master-addr`, workers `--headless` (docs/deployment/frameworks/lws.md, "Multiprocessing (default)"). Ray is not in the CUDA image's requirements, and the helper moved to `examples/ray_serving/`. | Leader and workers run `vllm serve` with the same engine flags plus `--nnodes=$(LWS_GROUP_SIZE) --node-rank=$(LWS_WORKER_INDEX) --master-addr=$(LWS_LEADER_ADDRESS)`; workers add `--headless`. `--distributed-executor-backend=ray` and the Ray script are gone. The chart refuses a shape where TP x PP is not GPUs per pod x pods. |
| `--max-num-seqs` | Default depends on the GPU: 1024 on GPUs with 70 GB or more (H100, H200, B200; not A100), 256 otherwise. | Still passed (`engine.maxNumSeqs`, 256; 128 for multi-node), so the KV-cache budget per sequence does not change with the upgrade. |
| `--gpu-memory-utilization` | Default `None`, resolved to 1.0 when the KV cache is extensible on CUDA and 0.92 otherwise (`vllm/config/cache.py:186,391,493-499`). | Still passed explicitly: 0.90, or 0.92 at TP >= 4 (`manifests.gpu_memory_utilization`). A headroom choice of the platform, not vLLM's value; the optimiser's KV maths uses the same fraction. |
| `--quantization` | One of the 35 methods in `QuantizationMethods` (`vllm/model_executor/layers/quantization/__init__.py`). | `engine.quantization` is validated against that list (`api/app/products/optimiser/facts/vllm.json`); the chart fails on anything else. A compressed-tensors checkpoint (llm-compressor output) needs no flag: vLLM reads the scheme from its config. |
| `--max-num-batched-tokens` | Default by GPU memory and entry point (8192 for the API server on 70 GiB+ GPUs, 16384 on 160 GiB+; `arg_utils.py:3006-3105`). | `engine.maxNumBatchedTokens` (null: not passed, vLLM decides). Set by the optimiser for batch workloads (`engine_settings`). |
| `--tensor-parallel-size`, `--pipeline-parallel-size`, `--max-model-len`, `--dtype`, `--kv-cache-dtype fp8`, `--served-model-name`, `--host`, `--port` | Present. | None. `--kv-cache-dtype` from `engine_settings` is validated against vLLM's choices. |
| `--enable-lora`, `--max-loras`, `--max-lora-rank` (one of 1, 8, 16, 32, 64, 128, 256, 320, 512), `--max-cpu-loras`, `--lora-modules name=path`, `VLLM_ALLOW_RUNTIME_LORA_UPDATING` | Present. | `lora.maxLoraRank` and `VLLM_MAX_LORA_RANK` are validated against the rank choices; the chart fails on another value instead of letting vLLM fail at start-up. |
| `--load-format runai_streamer`, `--model-loader-extra-config {"concurrency": n}` | Present; `runai-model-streamer[s3]` is in the image. | None. |
| Metrics | `vllm:num_requests_waiting`, `vllm:time_to_first_token_seconds`, `vllm:prefix_cache_hits` / `_queries`, `vllm:kv_cache_usage_perc`, `vllm:inter_token_latency_seconds`; `gpu_cache_usage_perc`, `gpu_prefix_cache_*` and `time_per_output_token_seconds` no longer exist. | The ScaledObject and AnalysisTemplate already used current names; the tenant dashboard (`deploy/components/platform-dashboards/manifests/tenant-overview.json`) moved to `prefix_cache_*`, `kv_cache_usage_perc` and `inter_token_latency_seconds`. |

## Serving modes in chart 0.3.0

All of these are off by default; a values file or the console turns them on. Each flag was checked against the vLLM
v0.35.0 source distribution above (`vllm/engine/arg_utils.py`, `vllm/config/speculative.py`, `vllm/config/kv_transfer.py`,
`vllm/distributed/kv_transfer/kv_connector/v1/nixl_connector.py`, `vllm/envs.py`, `vllm/tracing.py`,
`vllm/v1/engine/output_processor.py`). `api/tests/test_serving_modes.py` covers the rendering and the refusals.

| Mode | Values | Renders | Status |
|---|---|---|---|
| Speculative decoding | `engine.speculative.method` `ngram` / `eagle3` / `mtp`, `numSpeculativeTokens`, `draftModel` (required for `eagle3`), `promptLookupMin/Max` (ngram; 2 and 5) | `--speculative-config` as one JSON object (keys sorted, as Go's `toJson`): `{"method": ..., "num_speculative_tokens": n, "model": draft?, "prompt_lookup_min/max"?}` | Planner and wizard: dedicated tier, vLLM sources only (`POST /v1/deployments/plan` `speculative`; 422 elsewhere). Golden scenario `8b-eagle3`. N-gram uses `prompt_lookup_min` 2 and `prompt_lookup_max` 5: vLLM's documented example and the value it fills in when only one bound is given (`docs/features/speculative_decoding/README.md:221-229`, `vllm/config/speculative.py:546-551`); 4, the earlier chart value, had no source. Acceptance is reported per deployment (docs/MEASUREMENTS.md). |
| Tracing | `tracing.enabled`, `tracing.otlpEndpoint` (default `http://$(HOST_IP):4317`, the node's collector agent), `tracing.detailedTraces` (`model`, `worker`, `all`) | `--otlp-traces-endpoint`, `--collect-detailed-traces`; `HOST_IP` from the downward API | See "Prompt-safe tracing" below. |
| SGLang | `engine.runtime: sglang`; image `sglang.image` (`harbor.platform.example/inference/sglang:v1.0.0`, mirrored from `docker.io/lmsysorg/sglang:v1.0.0`, pinned once in `api/app/config.py` `SGLANG_VERSION`) | `sglang serve --model-path` with `--tp-size`, `--pp-size`, `--dtype`, `--quantization` (validated against SGLang's choices), `--kv-cache-dtype` (`fp8` maps to `fp8_e4m3`; validated), `--context-length`, `--mem-fraction-static` and `--max-running-requests` only when `sglang.contextLength`, `sglang.memFractionStatic`, `sglang.maxRunningRequests` are set (otherwise SGLang computes them; vLLM's `gpuMemoryUtilization` is a different quantity and is not mapped), `--disable-radix-cache` (prefix cache off), `--chunked-prefill-size -1` (chunked prefill off), `--enable-metrics`; KEDA and the dashboard read `sglang:num_queue_reqs` / `sglang:time_to_first_token_seconds` | Values file `values/sglang-llama-3.1-8b-instruct-h100.yaml`. The chart refuses `--log-req*` in `extraArgs` (request logging), and LoRA, the streamer, multi-node, speculative, expert parallel, P/D and tracing with SGLang (they map to different SGLang flags and are not verified here). Not offered in the console wizard. vLLM-Omni is not added. |
| P/D disaggregation | `disaggregation.enabled`, `role` (`prefill` / `decode`), `kvConnector: NixlConnector`, `sideChannelPort`, `lwsVersion`, `rdma.enabled`, `rdma.resourceName` | `--kv-transfer-config {"kv_connector":"NixlConnector","kv_role":"kv_producer"/"kv_consumer"}`, `VLLM_NIXL_SIDE_CHANNEL_HOST` (pod IP) and `_PORT`, an RDMA resource request, `IPC_LOCK`, the `llm-d.ai/role` pod label | **Untested on hardware.** Refused without `rdma.enabled`, with an LWS version below 0.11.1, or with a canary rollout. Values files `values/pd-prefill-…` and `values/pd-decode-…`; the decode-side routing sidecar comes with the llm-d Router install. |
| Expert parallel | `engine.expertParallel.enabled`, `dataParallelSize` | `--enable-expert-parallel --data-parallel-size n` | **Untested on hardware.** TP x PP x DP must equal the replica's GPUs. Values file `values/ep-qwen3-30b-a3b-instruct-h200.yaml`. |

## Prompt-safe tracing

Pipeline: vLLM (`--otlp-traces-endpoint`) and the Envoy AI Gateway external processor send OTLP to the OpenTelemetry
Collector agent on each node (`deploy/components/opentelemetry-collector`, Service `opentelemetry-collector` with
`internalTrafficPolicy: Local`); the collector's `traces` pipeline exports to Jaeger (`deploy/components/jaeger`, chart
4.21.0, Jaeger v2.23.0, in-memory store, Service `jaeger.monitoring.svc:4317`).

What keeps prompts and outputs out of traces:
- vLLM's `llm_request` span carries timings, token counts, sampling parameters and the request id, never prompt or
  output text. `--enable-log-requests` stays refused.
- The AI Gateway (`deploy/components/ai-gateway/values.yaml`, `extProc.extraEnvVars`) sets
  `AI_GATEWAY_TRACING_SEMCONV=gen_ai`, `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=false`,
  `OPENINFERENCE_HIDE_INPUTS=true`, `OPENINFERENCE_HIDE_OUTPUTS=true`, `OPENINFERENCE_HIDE_EMBEDDINGS_TEXT=true`, and
  `extProc.enableRedaction: true`.
- The collector's `attributes/no-prompts` processor deletes the content attributes of both conventions
  (`gen_ai.prompt`, `gen_ai.completion`, `gen_ai.input.messages`, `gen_ai.output.messages`,
  `gen_ai.system_instructions`, `llm.prompts`, `input.value`, `output.value`, `llm.input_messages.*`,
  `llm.output_messages.*`) before any exporter, as a second line if a sender is misconfigured.
- NeMo Guardrails never runs with `--verbose` (it logs prompts).

`api/tests/test_tracing_prompt_safety.py` fails if any of these changes, if anything but the collector exports to
Jaeger, or if any file under `deploy/` opts into message capture.

## NeMo Guardrails

`deploy/components/nemo-guardrails` runs the NeMo Guardrails server (pip `nemoguardrails[server]==0.25.0`, image built
from `image/Dockerfile` in CI and pushed to `harbor.platform.example/inference/nemo-guardrails:0.25.0` by the deploy
workflow) in `envoy-ai-gateway-system`: a Deployment, a Service on 8000 and the ConfigMap `nemo-guardrails-configs`,
which is the API's `render_config` output for the standard rails under the id `config_id(cfg)`
(`"rails-" + sha256(config.yml)[:16]`, also returned by `GET /v1/gateway/config`). Usage statistics and the chat UI are
off.

The API's guardrails adapter (`api/app/adapters/guardrails.py`) is chosen by `GUARDRAILS_ADAPTER`: `mock` (default,
the in-process checks) or `nemo`, which posts `{"model", "messages", "guardrails": {"config_id", "rail_types"}}` to
`NEMO_GUARDRAILS_URL/v1/checks` for each active stage and maps `blocked` to a refusal. It fails closed: an error or
timeout from the server blocks the request. Only the verdict and rail name are stored, never the text.
`api/tests/test_nemo_guardrails.py` runs it against a fake HTTP server.

## Deployment profiles

`deploy/argocd/platform-apps/values.yaml` `profile` (default `shared`) adds
`deploy/environments/profiles/<profile>/values/<component>.yaml` to each component's value files, after the base and
before the environment, and labels each Application `platform.example/profile`.

| Profile | What changes |
|---|---|
| `shared` | Nothing: the catalogue as it is. Tenants share clusters; isolation is namespaces, quotas and network policies. |
| `dedicated` | `profile.yaml` sends tenant workloads to clusters labelled `platform.example/tenancy: dedicated`. A tenant gets either its own cluster or a virtual cluster: vCluster `0.38.0` (component `vcluster`, values with resource quota, limit range, network policy, telemetry off). Kamaji (hosted control planes) is documented as the alternative but not pinned: its open-source project publishes edge builds only. |
| `airgapped` | Every chart from `harbor.platform.example/chart-mirror`, every image from `harbor.platform.example/...`, Git from the internal Git server. `airgapped/zarf.yaml` (Zarf v1.1.0 package schema) lists the 30 charts and 13 images to carry across; `zarf package mirror-resources --no-img-checksum` pushes them to Harbor. |

`scripts/check-airgapped.py` fails when the airgapped profile, the merged component values, the path manifests, the
`vllm-endpoint` values or a rendered Application set refer to a public registry or chart repository, or when
`zarf.yaml` misses an image or chart; `--write` regenerates the generated parts. `scripts/validate-deploy.sh` renders
the three profiles and runs it on the airgapped render.

Orders (`POST /internal/platform/orders`) take `tenancy` (`shared` | `dedicated`) and `connectivity` (`connected` |
`airgapped`) and record the resulting `deployment_profile` in the order detail (no new columns);
`test_order_records_the_deployment_profile_per_tenant` checks it per organisation.

## Time per output token in the console

The deployment page shows "Time per output token" (p50, with p95) next to TTFT. It is the engine's own
`vllm:inter_token_latency_seconds` histogram read through the telemetry adapter (`token_latency`, mock values by
default; Prometheus `histogram_quantile` over the deployment's namespace and served model name). The console counts no
tokens and prices nothing from it. NIM and serverless deployments show "–".

## Pin upgrades (2026-12-09)

Each was checked against its upstream tag (chart `values.yaml` and CRDs fetched; images checked on Docker Hub or GHCR).

| Component | Before | Now | Source |
|---|---|---|---|
| Envoy Gateway | v1.6.0 | v1.10.0 | Docker Hub `envoyproxy/gateway:v1.10.0` |
| Envoy AI Gateway (+ CRDs) | v0.4.0 | v1.3.0 | Docker Hub `envoyproxy/ai-gateway-controller` / `-extproc:v1.3.0` |
| OpenTelemetry Collector chart | 0.125.0 | 0.184.3 (collector-k8s 0.166.0; new component names) | chart tag, Docker Hub |
| Loki | grafana/helm-charts 6.30.1 | grafana-community/helm-charts `loki-21.6.6` (Loki 3.7.11) | chart tag, Docker Hub |
| kube-prometheus-stack, DCGM exporter, network operator, KEDA, LWS, KServe, keycloakx, MLflow | 72.6.2, 4.1.3, 25.4.0, 2.17.1, 0.6.2, v0.15.2, 7.0.1, 1.3.0 | 94.6.0, 4.10.0, 26.10.0, 2.21.1, v1.1.0, v0.21.0 (chart `kserve-resources`), 7.4.0, 1.11.7 | `deploy/tests/upstream-chart-sources.txt`, `crd-sources.txt` |
| Jaeger | new | chart 4.21.0, Jaeger 2.23.0 | Docker Hub `jaegertracing/jaeger:2.23.0` |
| vCluster | new | 0.38.0 | Go module tag, `ghcr.io/loft-sh/vcluster-oss:0.38.0`; the chart repository was not reachable, so the chart version is unverified |

Left as they were, because the migration could not be verified:
- **GPU operator** v25.3.0: the v26.7.3 tag's `Chart.yaml` reads `v1.0.0-devel` and NGC was not reachable.
- **Kueue** 0.12.2: 0.21.0 serves only `v1beta2`; our objects are `v1beta1`.
- **Slinky slurm-operator** 0.3.0: 1.3.0 needs Slurm 25.11 and our adapter speaks slurmrestd v0.0.40.
- **llm-d Router** `llm-d-inference-scheduler:v0.3.0`: v1.1.0 changes the EPP config API version and scorer
  parameters, and the scorers we use are not documented for it.

## Deploying an open model

An open model (`source.kind` `hf`) whose repository is in the model library deploys from the library's approved
registry version: the plan and the deployment carry `library_model` and `model_version_id`, and the audit record names
the version. Only a repository outside the library is refused with `register_first`, and the console says so at the
wizard's first step ("Not in the model library", with **Register this model**), before the rest of the wizard is
filled in.

## Parity between the chart and the console

`scripts/check-serving-parity.sh` (needs Helm; part of `scripts/validate-deploy.sh`):
1. runs the wizard's planner for seven representative plans in `api/tests/serving_scenarios.py` (8B on one H100; 70B
   at FP8 with tensor parallel 2; 405B multi-node; a LoRA version with several adapters; an llm-d pool; scale to zero;
   8B with EAGLE-3 speculative decoding),
   renders the chart with `helm template` and compares values and objects with the golden files in
   `api/tests/fixtures/serving/` (`--update` rewrites them);
2. compares the Python renderer with `helm template` for those seven and for every per-model template in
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
