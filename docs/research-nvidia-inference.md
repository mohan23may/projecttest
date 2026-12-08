# NVIDIA inference stack, llm-d, AI gateways, and tenancy tiers: research notes (as of 2026-12-08)

**How this was gathered.** This session's network blocked direct fetches of docs.nvidia.com, build.nvidia.com, catalog.ngc.nvidia.com, api.ngc.nvidia.com, integrate.api.nvidia.com and llm-d.ai. I could reach only raw.githubusercontent.com and github.com.
- **[SRC-GH]** marks facts read directly from source code or READMEs on GitHub. These are the most reliable.
- **[SRC-WS]** marks facts that come from web-search snippets of NVIDIA or vendor docs. They are probably right, but I did not open the page itself.
- **[UNVERIFIED]** marks facts from background knowledge, or points where the sources disagree.

---

## 1. The NVIDIA NIM / API catalogue

### 1.1 Surfaces
| Surface | What it is | URL |
|---|---|---|
| build.nvidia.com ("API Catalog" / "NVIDIA Build") | Try a model in the browser, call hosted endpoints (free developer tier), and get "Deploy" tabs with `docker run` snippets. Filter panel: **Publisher, Use Case, NIM Type**, plus labels and sort. Use-case pages exist, e.g. `build.nvidia.com/explore/safety-moderation`; label filters exist, e.g. `?label=LLM+Safety`. | https://build.nvidia.com/models [SRC-WS] |
| Hosted inference API | OpenAI-compatible. Base URL `https://integrate.api.nvidia.com/v1` (`/chat/completions`, `/completions`, `/embeddings`, `/models`). Bearer `nvapi-...` key. Some non-LLM models (e.g. retrieval, CV, safety) use `https://ai.api.nvidia.com/v1/...` paths; for example, the jailbreak detector is at `https://ai.api.nvidia.com/v1/security/nvidia/nemoguard-jailbreak-detect`. | [SRC-WS]; the ai.api path is [SRC-GH] (Guardrails `examples/configs/nemoguards/config.yml`) |
| NGC Catalog | Downloadable NIM containers and Helm charts. Container pages are at `catalog.ngc.nvidia.com/orgs/nim/<publisher>/containers/<model>`, e.g. `/orgs/nim/meta/containers/llama-3.3-70b-instruct/2.1.6`. Each page has tag list, layers, governing terms and licence. | [SRC-WS] |
| Registry | `nvcr.io/nim/<publisher>/<model>:<tag>`. Log in with username `$oauthtoken` and password = NGC API key. | [SRC-WS] |

**Use-case categories.** I could not read the live list of values (the page was blocked). From searches and URL slugs, the categories include: Reasoning/LLM, Vision (VLM), Retrieval (embedding, reranking, and document extraction such as page-elements, table-structure, OCR and parse), Speech (ASR, TTS, translation), Safety & Moderation, Biology/Healthcare, Simulation/Cosmos, and Visual/Image generation. **[UNVERIFIED: exact labels]**

### 1.2 Metadata on each NIM entry (useful for modelling a catalogue card)
- **Publisher / org and team**: `meta`, `nvidia`, `openai`, `mistralai`, `deepseek-ai`, `qwen`, `baidu`, and so on. This is the 2nd path segment of `nvcr.io/nim/<publisher>/...`.
- **Model / repo name**: e.g. `llama-3.3-70b-instruct`. The served model name is `<publisher>/<model>`, e.g. `meta/llama-3.3-70b-instruct` [SRC-WS].
- **Version tags**: semantic versions per container, e.g. llama-3.3-70b-instruct `2.1.6` (11/04/2026), `2.1.5`, `2.1.4`, `2.0.12`, …; gpt-oss-120b `2.1.7` (2026-11-17) [SRC-WS]. `:latest` also exists.
- **Licence / governing terms**: e.g. "NVIDIA Open Model Agreement" for Llama 3.3 70B; "NVIDIA Community Models License" plus NVIDIA AI Enterprise terms for NemoGuard [SRC-WS]. Production use needs an NVIDIA AI Enterprise entitlement **[UNVERIFIED for 2026 terms]**.
- **Model profiles** (the key concept): each profile is a combination of engine/backend, precision, parallelism, target GPU and LoRA on/off.
  - NIM LLM **2.x** profile names look like `vllm-fp8-tp8-pp1`, plus a `-lora` suffix for LoRA variants [SRC-WS].
  - NIM 1.x names looked like `tensorrt_llm-h100-fp8-tp2-pp1-throughput|latency` and `vllm-bf16-tp1` **[UNVERIFIED: 1.x format from memory]**.
  - Precisions in 2026 matrices: **BF16, FP8, NVFP4** [SRC-WS].
  - Example, Llama 3.3 70B: TP1, TP2, TP4 and TP8 across BF16, FP8 and NVFP4, with a LoRA Yes/No column.
  - Example, Llama 3.1 8B: TP1 only, BF16, FP8 and NVFP4, with and without LoRA. H100-80GB is a verified GPU [SRC-WS].
- **Backend (important change)**:
  - **NIM LLM 2.0 replaced the multi-backend 1.x design (TensorRT-LLM + vLLM + SGLang) with a "one container, one backend" model.** 2.0 shipped with **vLLM 0.17.1 as the only backend**.
  - Later releases tracked vLLM: 2.0.3 → vLLM 0.19.0 (request timeout raised to 14,400 s); 2.0.9 → 0.25.1 (expert-parallel and data-parallel controls); 2.0.10 → 0.26.0 (speculative decoding on by default per profile); 2.0.12 → 0.27.1, when the product was renamed "NIM for LLM and VLM" [SRC-WS].
  - Docs also mention SGLang images (they are excluded from Dynamo mode), so some 2.x/3.x NIMs ship an SGLang backend [SRC-WS].
  - The VLM 2.0 docs still talk about "optimized (TRT-LLM) vs generic (vLLM)" profiles, so **TRT-LLM profiles in 2.x are unconfirmed** [SRC-WS].
  - **NIM LLM 3.0.0** adds an opt-in **Dynamo mode**. You set `NIM_DYNAMO_SINGLE`, `NIM_DYNAMO_FRONTEND` or `NIM_DYNAMO_WORKER` per container. It supports the vLLM backend only and bypasses nginx [SRC-WS].
  - Current NIM LLM doc versions seen: 2.0.x up to 2.0.13, 2.1.4, 2.1.5 (plus `-pb7` production branch), and 3.0.0 [SRC-WS].
- **Context length**: the model default can be overridden with `NIM_MAX_MODEL_LEN` [SRC-WS].
- **Min GPU and GPU count**: found in the per-version "Support Matrix" pages (docs.nvidia.com/nim/large-language-models/<ver>/reference/support-matrix.html) and in the Metadata API (below).

### 1.3 Machine-readable APIs
1. **NIM Metadata API** (public; per-tag profile and GPU metadata) [SRC-WS]
   - Base: `https://api.ngc.nvidia.com/v2`
   - `GET /v2/nim/metadata?resourceId=nim/meta/llama-3.1-8b-instruct&tag=2.0.12`
   - `GET /v2/nim/{team-name}/{repo-name}/{tag}/metadata` and `GET /v2/nim/{repo-name}/{tag}/metadata` (path forms; same response)
   - `resourceId` = `{org}/{repo}` or `{org}/{team}/{repo}`. Image `nvcr.io/nim/meta/llama-3.1-8b-instruct:2.0.12` maps to resourceId `nim/meta/llama-3.1-8b-instruct`, tag `2.0.12`.
   - Public NIMs work without credentials through the `/v2/repos/...` forms; gated or private NIMs use `/v2/org/...` paths with a key.
   - Response: a list of profiles. Only `profile_id` and `tested_gpu_devices` are always present; everything else is optional. `gpu_device` = PCI id `"pciDeviceId:pciVendorId"`, e.g. `2330:10de` (H100 SXM). Use it, not the `gpu` display name, as the join key. Profiles without `gpu`/`gpu_device` are GPU-agnostic ("any GPU with enough VRAM"). Other fields seen in profile metadata include `precision`, `tp`, `pp`, `llm_engine` and `feat_lora` (from NIM 1.7 startup logs) **[exact 2026 schema UNVERIFIED]**.
   - A missing tag returns 404. A missing parameter returns 400.
   - A related NGC endpoint maps PCI device id to GPU display name.
   - Docs: https://docs.nvidia.com/nim/metadata-api/reference/endpoints , …/reference/response-fields , …/guides/choose-a-profile
2. **Hosted model list**: `GET https://integrate.api.nvidia.com/v1/models` (Bearer key). It returns the OpenAI list shape: `{"object":"list","data":[{"id":"meta/llama-3.3-70b-instruct","object":"model","created":...,"owned_by":"meta"}, ...]}`. NVIDIA's own reference page for this shape was not reachable; I inferred it from OpenAI compatibility and NIM container docs [SRC-WS, shape partially UNVERIFIED]. One 2026 blog reports 189 models returned in April 2026.
3. **NGC catalog search**: catalog.ngc.nvidia.com search is a web UI (`/search?label=NIM`). I found **no documented public search endpoint**; `api.ngc.nvidia.com/v2/search/...` is undocumented and **UNVERIFIED**. The `ngc` CLI (`ngc registry image list nim/*`) needs a key **[UNVERIFIED syntax]**.
4. **On a running NIM container**: `GET /v1/models`, `/v1/metadata` (active profile, model info, licence), `/v1/manifest` (all profiles in the image), `/v1/version`, `/v1/license` [SRC-WS].

### 1.4 About 20 real NIM entries
The rows marked GH are image paths read verbatim from NVIDIA repos on GitHub (NVIDIA-AI-Blueprints/rag `deploy/compose/nims.yaml`; NeMo-Guardrails docs). The rest come from search results (WS). The "Min GPU" column is only what was documented in what I could see; "see matrix" means not confirmed.

| # | Image | Task | Tag seen | Min GPU / notes | Src |
|---|---|---|---|---|---|
| 1 | `nvcr.io/nim/meta/llama-3.1-8b-instruct` | LLM chat | 2.0.12 | TP1 (1× GPU, e.g. H100-80GB verified); BF16/FP8/NVFP4 | WS |
| 2 | `nvcr.io/nim/meta/llama-3.3-70b-instruct` | LLM chat | 2.1.6 (2026-11-04) | TP1–TP8; TP1 only with FP8/NVFP4 on 80GB+ class **[UNVERIFIED]**; BF16 typically TP2+ / TP4 | WS |
| 3 | `nvcr.io/nim/openai/gpt-oss-120b` | LLM reasoning | 2.1.7 (2026-11-17) | see matrix; hosted free endpoint reportedly retired | WS |
| 4 | `nvcr.io/nim/openai/gpt-oss-20b` | LLM reasoning | – | see matrix **[path UNVERIFIED]** | WS |
| 5 | `nvcr.io/nim/nvidia/nemotron-3-super-120b-a12b` | LLM (hybrid MoE) | 2.0.9 (RAG blueprint) | see matrix | GH |
| 6 | `nvcr.io/nim/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | Omni/VLM reasoning | 1.7.0-variant | – | GH |
| 7 | `nvcr.io/nim/nvidia/nemotron-nano-12b-v2-vl` | VLM (captioning) | var | – | GH |
| 8 | `nvcr.io/nim/nvidia/llama-nemotron-embed-1b-v2` | Text embedding | 1.13.0 | 1 GPU | GH |
| 9 | `nvcr.io/nim/nvidia/llama-nemotron-embed-vl-1b-v2` | Multimodal embedding | 1.12.0 | 1 GPU | GH |
| 10 | `nvcr.io/nim/nvidia/llama-nemotron-rerank-1b-v2` | Reranking | 1.10.0 | 1 GPU | GH |
| 11 | `nvcr.io/nim/nvidia/llama-nemotron-rerank-vl-1b-v2` | Multimodal rerank | 1.11.0 | 1 GPU | GH |
| 12 | `nvcr.io/nim/nvidia/llama-3.2-nv-embedqa-1b-v2` | Text embedding (older name) | 1.14.0 | 1 GPU; port 8000, `/v1/embeddings` | WS |
| 13 | `nvcr.io/nim/nvidia/llama-3.2-nv-rerankqa-1b-v2` | Reranking (older name) | – | 1 GPU | WS |
| 14 | `nvcr.io/nim/nvidia/nemotron-page-elements-v3` | Doc layout detection | – | – | GH |
| 15 | `nvcr.io/nim/nvidia/nemotron-table-structure-v1` | Table structure | – | – | GH |
| 16 | `nvcr.io/nim/nvidia/nemotron-graphic-elements-v1` | Chart/graphic elements | – | – | GH |
| 17 | `nvcr.io/nim/nvidia/nemotron-ocr-v1` / `nvcr.io/nim/baidu/paddleocr` | OCR | – | – | GH |
| 18 | `nvcr.io/nim/nvidia/nemotron-parse` | Document parsing | – | – | GH |
| 19 | `nvcr.io/nim/nvidia/llama-3.1-nemoguard-8b-content-safety` | Safety (content) | latest | 1 GPU (8B) | WS |
| 20 | `nvcr.io/nim/nvidia/llama-3.1-nemotron-safety-guard-8b-v3` | Safety (23 categories, multilingual) | 1.14.0 | 1 GPU | WS |
| 21 | `nvcr.io/nim/nvidia/nemotron-3.5-content-safety` | Safety (newest; categories + reasoning) | latest | example uses `--shm-size=64GB` | GH |
| 22 | `nvcr.io/nim/nvidia/llama-3.1-nemoguard-8b-topic-control` | Topic control | 1.10.1 | 1 GPU | WS |
| 23 | `nvcr.io/nim/nvidia/nemoguard-jailbreak-detect` | Jailbreak classifier | 1.10.1 | small; non-chat API | WS |
| 24 | `nvidia/gliner-pii` (NGC: `orgs/nim/nvidia/containers/gliner-pii`) | PII detection | – | – | GH |
| 25 | `nvcr.io/nim/nvidia/parakeet-0-6b-ctc-en-us`, `parakeet-1-1b-ctc-en-us`, `parakeet-1-1b-rnnt-multilingual` | ASR (Speech NIM) | latest | HTTP 9000, gRPC 50051; profile via `NIM_TAGS_SELECTOR` | WS |
| 26 | `nvcr.io/nim/nvidia/magpie-tts-multilingual` | TTS | latest | zeroshot/flow variants gated | WS |
| 27 | `nvcr.io/nim/nvidia/riva-asr` | ASR (legacy Riva; deprecated from Speech NIM 26.02) | 1.3.0 | – | GH/WS |

---

## 2. NIM deployment details

### 2.1 Container
**Run command**: `docker run --gpus all --shm-size=16GB -e NGC_API_KEY -v ~/.cache/nim:/opt/nim/.cache -u $(id -u) -p 8000:8000 nvcr.io/nim/<pub>/<model>:<tag>` [SRC-WS]

**Ports**: **8000** for the HTTP/OpenAI API. Speech NIMs use 9000 HTTP and 50051 gRPC. Metrics are on the same port at `/v1/metrics` **[path UNVERIFIED in 2.x; 2.0.3 exposes vLLM `/health`, `/version`, `/metrics` through the NIM proxy]**.

**Key env vars** (NIM LLM 2.1.x) [SRC-WS]:

| Var | Meaning |
|---|---|
| `NGC_API_KEY` | Needed to download `ngc://` model artifacts. In 2.0.x, `NGC_CLI_API_KEY` wins if both are set. |
| `NIM_MODEL_PROFILE` | Profile id or name. The default is auto-selected from the detected GPUs (latency-optimised profiles are preferred over throughput ones). It can also name a locally built or cached engine. |
| `NIM_CACHE_PATH` | Default `/opt/nim/.cache`. |
| `NIM_SERVER_PORT` | External API port (container default 8000). |
| `NIM_SERVED_MODEL_NAME` | Overrides the name shown in `/v1/models`. |
| `NIM_MAX_MODEL_LEN` | Context-length override. |
| `NIM_PASSTHROUGH_ARGS` | Raw engine (vLLM) args. |
| `NIM_SPECDEC_ARGS` | Speculative-decoding args. |
| `NIM_TAGS_SELECTOR` | Speech NIMs: profile selection, e.g. `name=parakeet-0-6b-ctc-en-us,mode=ofl,bs=1`. |
| `NIM_DYNAMO_SINGLE\|FRONTEND\|WORKER` | 3.0 Dynamo mode. |

Environment variables override `runtime_params.json` [SRC-WS 1.15].

**Utility command**: `docker run --rm -e NGC_API_KEY=$NGC_API_KEY $NIM_IMAGE list-model-profiles` lists compatible and incompatible profiles for the local GPUs [SRC-WS]. A related `download-to-cache` command exists for pre-caching **[UNVERIFIED]**.

**Health endpoints** [SRC-WS]:

| Endpoint | Behaviour |
|---|---|
| `GET /v1/health/live` | 200 once the container is running. Served by nginx; the model does not need to be loaded. |
| `GET /v1/health/ready` | 200 when the model is loaded. In Dynamo mode, 503 until then. |

**Inference APIs**: `/v1/chat/completions`, `/v1/completions`, `/v1/embeddings` (embedding NIMs), `/v1/ranking` (rerank NIMs) **[UNVERIFIED for rerank path]**.

### 2.2 Helm chart `nim-llm`
- **Location**: the chart moved out of GitHub (NVIDIA/nim-deploy `helm/` now holds only a README saying the local chart was removed). It lives on NGC at `catalog.ngc.nvidia.com/orgs/nim/helm-charts/nim-llm` [SRC-GH].
- **Fetch**: older docs used `helm fetch https://helm.ngc.nvidia.com/nim/charts/nim-llm-<ver>.tgz --username='$oauthtoken' --password=$NGC_API_KEY`. The 2.1.5 docs use a `helm.ngc.nvidia.com/nvidia/charts/` path with an explicit `HELM_CHART_VERSION` [SRC-WS].
- **Values used in the docs** [SRC-WS]:
  - `image.repository`, `image.tag`
  - `model.ngcAPISecret` (a generic secret with key `NGC_API_KEY`)
  - `imagePullSecrets` (`nvcrimagepullsecret`)
  - `persistence.enabled`, `persistence.size` (e.g. `220Gi`), `persistence.storageClass`, `persistence.accessMode`
  - `resources.limits."nvidia.com/gpu"`
  - `env` (NIM_* vars)
  - `service.openaiPort` (8000) **[UNVERIFIED key name]**
- Run `helm show values nim-llm/` for the full list.

### 2.3 NIM Operator (NVIDIA/k8s-nim-operator)
**Release**: latest is **v3.1.4 (2025-11-18 or 2026-11-18; the GitHub page showed no year, but 3.1.x in late 2026 is consistent)**. API group **`apps.nvidia.com/v1alpha1`**. Field names below are [SRC-GH] from `api/apps/v1alpha1/*_types.go`.

**CRDs**: `NIMCache`, `NIMService`, `NIMPipeline`, `NIMBuild`, `NemoCustomizer`, `NemoEvaluator`, `NemoGuardrail`, `NemoDatastore`, `NemoEntitystore`. NVIDIA docs say the NeMo-microservice CRDs are being deprecated in the next operator release (see §4.2). The v3.1 release notes mention experimental Dynamo CRD support [SRC-WS].

**`NIMCache.spec`**
- `source` is one of:
  - `ngc{authSecret, modelPuller, pullSecret, modelEndpoint, model{profiles[], precision, engine, tensorParallelism, qosProfile, gpus[{product, ids[]}], lora, buildable}}`
  - `hf{endpoint, namespace, modelName|datasetName, authSecret, modelPuller, pullSecret, revision}`
  - `dataStore{...same as hf}`
- `storage{pvc{...}, hostPath}`
- `resources{cpu, memory}`
- `tolerations`, `nodeSelector`, `userID`, `groupID`, `certConfig`, `env`, `runtimeClassName`, `proxy`, `initContainers`

**`NIMCache.status`**: `state`, `pvc`, `profiles[{name, model, release, config{}}]`, `conditions`.

**`NIMService.spec`**
- Image and runtime:
  - `image{repository, tag, pullPolicy, pullSecrets[]}`
  - `command`, `args`, `env`, `authSecret`
- Storage: `storage{nimCache{name, profile}, pvc, hostPath, emptyDir{sizeLimit}, readOnly, sharedMemorySizeLimit}`
- Scheduling and resources:
  - `labels`, `annotations`, `nodeSelector`, `tolerations`, `affinity`, `podAffinity`
  - `resources`, `draResources` (DRA GPU claims)
  - `replicas`, `schedulerName`, `priorityClassName`, `runtimeClassName`, `userID`, `groupID`, `proxy`
- Exposure: `expose`
  - `service{type, name, port, grpcPort, metricsPort, annotations, labels}`
  - `ingress` (deprecated)
  - `router{hostDomainName, annotations, ingress{ingressClass, tlsSecretName}, gateway{namespace, name, httpRoutesEnabled, grpcRoutesEnabled, backendRef}, eppConfig{containerSpec, ports, configMapRef, config(EndpointPickerConfig)}}`. **The operator natively wires Gateway API and an Inference-Extension EPP.**
- Probes: `livenessProbe`, `readinessProbe`, `startupProbe`
- Scaling: `scale{enabled, hpa{minReplicas, maxReplicas, metrics[], behavior}, annotations}`. Cannot be combined with `multiNode` or `replicas`.
- Metrics: `metrics{enabled, serviceMonitor{additionalLabels, interval, scrapeTimeout}}`
- Multi-node: `multiNode{backendType:"lws", parallelism{tensor, pipeline}, mpi{mpiStartTimeout}, ray{rayPort}, computeDomain}` (LeaderWorkerSet)
- Platform: `inferencePlatform: standalone|kserve`
- Extra containers: `initContainers`, `sidecarContainers`

**`NIMService.status`**: `state`, `availableReplicas`, `model{name, clusterEndpoint, externalEndpoint}`, `conditions`, `draResourceStatuses`, `computeDomainStatus`.

**`NIMPipeline.spec`**: `services[{name, enabled, spec(NIMServiceSpec), dependencies[{name, port, envName, envValue}]}]`. Status: `state`, `states{}`, `conditions`.

---

## 3. llm-d, Gateway API Inference Extension, Dynamo and plain vLLM

### 3.1 llm-d (github.com/llm-d/llm-d) [SRC-GH]
**Project**
- CNCF **sandbox** project founded by Red Hat, Google Cloud, IBM Research, CoreWeave and NVIDIA.
- Runs on top of vLLM and SGLang.
- Adopters: GKE (llm-d 1.0), Red Hat AI / OpenShift AI 3, DigitalOcean, IBM Research, Mistral.

**Releases**

| Release | Date | Highlights |
|---|---|---|
| **v1.1.0** (latest) | 2026-12-07 | Flow-control queue bounds plus `Retry-After`; alpha EPP `p2p-syncer` (active-active routers); multi-cluster routing; KEDA autoscaling. Component versions: vLLM v0.34.0, EPP `llm-d-router-endpoint-picker` v1.1.0, GAIE v1.6.2. |
| **v1.0.0** | 2026-10-20 | Multi-tenant QoS (priority- and fairness-aware flow control); router HA; `DisaggregatedSet` for lockstep P/D rollouts; router config API at **v1**; Responses API with `previous_response_id`; agent-aware serving. |
| **v0.10.0** | 2026-09-29 | `llm-d-cuda` image deprecated in favour of upstream vLLM images; kv-cache library moved into `llm-d-router`; the WVA project renamed `llm-d-autoscaling`. |

**Components**
- **llm-d Router** (formerly "inference scheduler") = proxy (Envoy) + **Endpoint Picker (EPP)**, integrated via Envoy `ext_proc` (`FULL_DUPLEX_STREAMED` only). Repo: llm-d/llm-d-router.
- The EPP runs a chain of filters, then weighted scorers, then a picker. Plugin types named in the router docs:
  - Scorers: `prefix-cache-scorer`, a KV-cache utilisation scorer, a queue scorer
  - Filters: `decode-filter`
  - Producers: `approx-prefix-cache-producer`, `precise-prefix-cache-producer`, `token-producer`, `inflight-load-producer`, `predicted-latency-producer`, `session-id-producer`, `utilization-detector`
- EPP configuration is a `plugins:` list plus `schedulingProfiles:` with weights, and supports hot reload.
- **Disaggregation sidecar** on decode pods coordinates **P/D** and **E/P/D** (encode/prefill/decode), with KV transfer over NIXL. There is also a standalone **Coordinator** (experimental).
- **Deployment modes**:
  - Standalone: Envoy runs as a sidecar of the EPP pod or as a separate Service (`router.proxy.mode=service`).
  - **Gateway mode** (production): `Gateway` → `HTTPRoute` → `InferencePool` → EPP.
- **Helm charts** (OCI): `oci://ghcr.io/llm-d/charts/llm-d-router-standalone` and `oci://ghcr.io/llm-d/charts/llm-d-router-gateway`. EPP image: `ghcr.io/llm-d/llm-d-router-endpoint-picker`. Model servers are deployed with Kustomize recipes (`guides/recipes/modelserver`). LeaderWorkerSet 1.0.0 is used for `DisaggregatedSet`.

**CRDs / APIs**
- **`InferencePool`** (group **`inference.networking.k8s.io/v1`**, short name `infpool`; hosted in kubernetes-sigs/gateway-api-inference-extension).
  - spec: `selector`, `targetPorts[{number}]`, `appProtocol`, `endpointPickerRef{group, kind, name, port, failureMode: FailOpen|FailClose}` (optional since GAIE v1.6)
  - status: `parents[{parentRef, conditions, controllerName}]`
- **`InferenceObjective`** (group now **`llm-d.ai`**, v1alpha2; formerly `inference.networking.x-k8s.io/v1alpha2`).
  - spec: `priority` (int32), `poolRef` / `poolRefs[]` / `poolSelector`
  - This **replaced the older `InferenceModel`** CRD (`modelName`, `criticality`, `targetModels` with weights). **InferenceModel is gone**; its model-name mapping moved to InferenceModelRewrite [InferenceModel history from memory, UNVERIFIED].
- **`InferenceModelRewrite`** (`llm-d.ai`, v1alpha2).
  - spec: `poolRef`, `rules[{matches[{model{type, value}}], targets[{modelRewrite, weight}]}]`
  - Used for LoRA and model A/B or canary splits.
- **GAIE** releases: v1.6.0 (Aug 2026) moved the full EPP, BBR (body-based router) and latency predictor, plus the InferenceObjective/InferenceModelRewrite/EndpointPickerConfig APIs, into llm-d. GAIE keeps only InferencePool, a lightweight conformance EPP (lwepp) and conformance tests. Latest is v1.6.2 (Sep 2026). Compatible gateways: Envoy Gateway, kgateway, Istio, agentgateway, GKE Gateway.

**Well-lit paths** (guides/README.md)

| Theme | Guides |
|---|---|
| Intelligent routing | **Optimized Baseline** (prefix-cache- and load-aware routing; the usual starting point); Predicted-Latency Routing (XGBoost) |
| KV cache | **Precise Prefix Cache Routing** (global index of vLLM KV events); **Tiered Prefix Cache** (CPU/disk offload); P2P KV sharing (exp.); Hyperconverged CephFS KV offload |
| Large models | **Prefill/Decode Disaggregation**; **Wide Expert-Parallelism** (DeepSeek-class MoE, multi-node DP/EP) |
| Multimodal | Multimodal serving (with E/PD), Omni serving |
| Stateful | Stateful Responses API (exp.) |
| Model recipes | DeepSeek-V4 on GB200 NVL72; GLM-5.2 on H200; Kimi-K3.1-Pro on GB300; Nemotron 3 Ultra; Qwen3.5-397B on TPU |
| Operations | Workload Autoscaling (SLO-aware, KEDA); Fast Model Actuation (vLLM sleep/wake); Pod Snapshots; ModelExpress P2P weight transfer; Rollouts (blue/green, LoRA via InferenceModelRewrite); **Flow Control** (multi-tenant queuing); Multiple InferencePools; Multi-Model Routing (Inference Payload Processor, base models + LoRA behind one endpoint); Batch Serving; RL; runtime AI inventory |

### 3.2 NVIDIA Dynamo (github.com/ai-dynamo/dynamo) [SRC-GH]
- **What it is**: an orchestration layer over SGLang, TensorRT-LLM and vLLM, written in Rust and Python. Dynamo 1.x; container tags `nvcr.io/nvidia/ai-dynamo/vllm-runtime:1.7.1` and `.../sglang-runtime:1.7.1`.
- **Concepts mapped to llm-d**:

  | Dynamo | llm-d equivalent |
  |---|---|
  | Frontend (OpenAI HTTP) + **KV-aware Router** | llm-d Router / EPP |
  | **Disaggregated prefill/decode** (NIXL KV transfer) | P/D well-lit path |
  | **Planner** (SLA-driven autoscaler) | Workload autoscaling |
  | **KVBM / multi-tier KV offload**, including S3/Azure | Tiered prefix cache |
  | **ModelExpress** (GPU-to-GPU weight streaming) | llm-d uses ModelExpress too |
  | **Grove** (topology-aware gang scheduling for NVL72) | LWS / DRA |
  | Fault tolerance (request migration) | Router HA |

- **Two routing topologies**: Dynamo-native (`client → Frontend → Router → workers`) or **Gateway API with GAIE** (`client → Gateway → Dynamo EPP plugin → Frontend sidecar (--router-mode direct) → workers`).
- **CRDs** (`nvidia.com`):
  - `DynamoGraphDeployment` (spec: `services{name: DynamoComponentDeploymentSharedSpec}`, `backendFramework`, `envs`, `pvcs`, `topologyConstraint`, `restart`)
  - `DynamoGraphDeploymentRequest` (v1beta1, "zero-config": `model`, `backend`, `sla{ttft, itl}`, `autoApply`)
  - `DynamoComponentDeployment`
- NIM LLM 3.0 "Dynamo mode" packages this inside NIM containers.

### 3.3 Plain vLLM single-tenant deployment [SRC-GH vllm docs and source]
- `vllm serve <model> --tensor-parallel-size N [--pipeline-parallel-size M] [--data-parallel-size D --enable-expert-parallel] --max-model-len L --gpu-memory-utilization 0.9`
- **Multi-LoRA**:
  - `--enable-lora --lora-modules name=path` (or JSON `{"name","path","base_model_name"}`)
  - `--max-loras` (**default 1**; adapters active per batch)
  - `--max-lora-rank` (**default 16**)
  - `--max-cpu-loras` (CPU LRU cache)
  - `--fully-sharded-loras`
  - Dynamic loading: `VLLM_ALLOW_RUNTIME_LORA_UPDATING=True`, then `POST /v1/load_lora_adapter` and `/v1/unload_lora_adapter`. LoRA resolver plugins are also available.
  - Each adapter appears as its own `model` id in `/v1/models`.
- **Comparison**: a single `vllm serve` behind a Service is one tenant and one model, with round-robin load balancing across replicas: no KV-aware routing, no P/D, no fair queuing. llm-d adds a shared InferencePool with prefix-cache-aware routing, priority/fairness flow control between tenants (InferenceObjective), LoRA-affinity routing, P/D and wide-EP, and SLO autoscaling. In short, vLLM is the engine and llm-d is the fleet scheduler.
- **KServe** `LLMInferenceService` is the CRD Red Hat AI uses to deploy llm-d **[UNVERIFIED this session]**.

---

## 4. AI gateway layer with NVIDIA NeMo

### 4.1 NeMo Guardrails (github.com/NVIDIA-NeMo/Guardrails; pip `nemoguardrails`) [SRC-GH]
**Release and engines**
- Latest is **0.25.0 (2026-11-18)**. It deprecates `LLMRails` in favour of `Guardrails`; the new **IORails** engine adds about 13 ms p50.
- Apache-2.0, Python 3.11–3.13.

**Modes**
- **Check mode**: `POST /v1/checks` on the server or `check_async()`; the app calls the LLM itself.
- **Proxy mode**: `POST /v1/chat/completions` (and `/v1/responses` on the gateway server); the library forwards to the LLM.
- Also available: a hooks server for coding agents, and **tool-call / tool-result rails**.

**Rail types**: `input`, `output`, `retrieval`, `dialog`, `tool_call`, `tool_result`. Output streaming is controlled by `rails.output.streaming.stream_first`.

**Catalogue of checks**: content safety, topic control, jailbreak detection (heuristics: `length_per_perplexity_threshold`, `prefix_suffix_perplexity_threshold`; or the `jailbreak detection model` NIM), injection detection (code/SQL/template/XSS), PII detection and masking (**GLiNER-PII NIM** by default; Presidio-based `sensitive_data_detection` also exists **[UNVERIFIED for 0.25]**), fact-checking and hallucination, tool safety, regex and CEL rules, LLM self-check, language detection, and third-party services.

**Safety models**: Nemotron 3.5 Content Safety; Nemotron Content Safety Reasoning 4B; Llama 3.1 Nemotron Safety Guard 8B v3; the older Llama 3.1 NemoGuard 8B content-safety and topic-control models; NemoGuard jailbreak-detect.

**`config.yml` structure** (verbatim from `examples/configs/nemoguards/config.yml`):
```yaml
models:
  - type: main
    engine: nim
    model: meta/llama-3.3-70b-instruct
  - type: content_safety
    engine: nim
    model: nvidia/llama-3.1-nemoguard-8b-content-safety
  - type: topic_control
    engine: nim
    model: nvidia/llama-3.1-nemoguard-8b-topic-control
rails:
  input:
    flows:
      - content safety check input $model=content_safety
      - topic safety check input $model=topic_control
      - jailbreak detection model
  output:
    flows:
      - content safety check output $model=content_safety
  config:
    jailbreak_detection:
      nim_base_url: "https://ai.api.nvidia.com"
      nim_server_endpoint: "/v1/security/nvidia/nemoguard-jailbreak-detect"
      api_key_env_var: NVIDIA_API_KEY
```
- For self-hosted NIMs, add `parameters: {base_url: http://host:8000/v1}` to a model.
- PII flows: `gliner detect pii on input|output` and `gliner mask pii on input|output`, with `rails.config.gliner.{model, input.entities[], output.entities[]}`. Masking turns `Hi John` into `Hi [FIRST_NAME]`.
- A config directory can also hold `prompts.yml` and Colang `.co` files (dialog rails).

### 4.2 NeMo microservices, now "NeMo Platform" [SRC-WS]
**Status**
- NVIDIA's developer page and NGC say **"NeMo microservices has been sunset as of October 1, 2026"**.
- The NIM Operator docs say the microservices are **transitioning into the NeMo Platform**, and that operator support for the NeMo CRDs will be deprecated.
- NeMo Platform docs: docs.nvidia.com/nemo/microservices/latest ("NeMo Platform", 26.3.x) and docs.nvidia.com/nemo-platform (also seen as "nemo-helix" v0.6–v0.11; v0.6.0 dated 2026-09-23).
- **The exact successor relationship is not stated explicitly. Treat it as a moving target.**

**Components**

| Component | Role |
|---|---|
| **Customizer** | Fine-tuning (LoRA, full SFT, DPO, and so on). SDK: `client.customization.automodel.jobs.create(spec=..., workspace=..., name=...)`. |
| **Evaluator** | Benchmarks, LLM-as-judge, RAG and agent evals. Has evaluation jobs. |
| **Guardrails** | Hosted service. |
| **Data Store** | HF-compatible file and dataset store. Also a NIMCache source in the operator. |
| **Entity Store** | Namespaces, projects, datasets and model entities. |
| **NIM Proxy** / **Inference Gateway** | A single OpenAI endpoint across deployed NIMs, including an OpenAI-proxy `list models`. |
| **Auditor** | Red-teaming with garak. |
| **Data Designer** | Synthetic data. |
| **Safe Synthesizer** | Privacy-safe synthetic data. |

Platform features: RBAC (a permissions reference per resource) and workspaces.

**APIs**

| Generation | Endpoints |
|---|---|
| Legacy 25.x | `/v1/customization/jobs`, `/v1/customization/configs`, `/v1/evaluation/jobs`, `/v1/evaluation/targets\|configs`, `/v1/guardrail/configs`, `/v1/guardrail/chat/completions`, `/v1/namespaces`, `/v1/models`, `/v1/datasets` (Entity Store) **[from memory, UNVERIFIED]** |
| New Platform (v2, workspace-scoped) | `POST /apis/guardrails/v2/workspaces/{workspace}/checks`, `POST /apis/guardrails/v2/workspaces/{workspace}/completions`, guardrail config CRUD [SRC-WS]. I did not find the v2 HTTP paths for customization or evaluation. |

### 4.3 Generic AI-gateway features (what is "standard")
- **Envoy AI Gateway**, renamed **"Agent Router"** (Agentic AI Foundation project; repo theagentrouter/agent-router; CRDs unchanged) [SRC-GH]:
  - CRDs `AIGatewayRoute`, `AIServiceBackend`, `BackendSecurityPolicy` (group `aigateway.envoyproxy.io`); CLI `aigw`.
  - **Two-tier pattern**: Tier 1 handles auth, top-level routing and global rate limits. Tier 2 sits in front of the self-hosted cluster and uses an EPP / InferencePool.
  - **Token-based cost capture** via `llmRequestCosts[{type: InputToken|OutputToken|TotalToken|CachedInputToken|CacheCreationInputToken|CEL}]`, which feeds token rate limits. Global defaults are set in `GatewayConfig.spec.globalLLMRequestCosts`.
  - Backend `priority` for failover; provider credential injection; MCP routing.
- **Kong AI Gateway** [SRC-WS]:
  - `ai-proxy`, `ai-proxy-advanced` (load balancing: round-robin, priority, lowest-usage, semantic routing; fallback)
  - `ai-rate-limiting-advanced` (token- and cost-based limits; local, cluster or redis)
  - `ai-semantic-cache`
  - `ai-prompt-guard`, `ai-semantic-prompt-guard`
  - `ai-sanitizer` (PII)
  - Also prompt templates/decorators and request/response transformers **[UNVERIFIED this session]**.
- **LiteLLM proxy** [SRC-GH]: virtual keys (per key, user, team or project), spend tracking and budgets, router with retries/fallbacks/load balancing, guardrail hooks, caching, admin UI, auto-router. Backed by Postgres and Redis.
- **Common feature set for the console**:
  - Unified OpenAI-compatible endpoint plus model catalogue and aliases
  - API keys (scoped to project or team, with expiry) and per-key usage (requests, input/output/cached tokens, cost)
  - Rate limits (RPM, TPM) and token or budget quotas per key, team or model
  - Routing (by model name, header or weight; A/B and canary)
  - Fallback/failover chains, plus retries and timeouts
  - Load balancing across backends or providers
  - Exact or semantic caching (and provider prompt-cache passthrough)
  - Guardrails (input/output rails, PII masking, jailbreak/prompt-injection)
  - Observability: traces (OTel GenAI semconv), logs and request payload capture (opt-in)
  - Provider credential vaulting
  - Priority classes (maps to llm-d InferenceObjective priority)

---

## 5. Inference tenancy tiers a GPU cloud offers

| Tier | Billing | Isolation | Infra underneath | Typical user |
|---|---|---|---|---|
| **Serverless / shared API ("token factory")** | Per million input/output tokens, often with a cached-input discount; rate limits by tier | Multi-tenant shared model replicas; no configuration | Provider-run fleet (e.g. llm-d/Dynamo + NIM/vLLM) behind an AI gateway | Prototyping, bursty or low volume |
| **Multi-tenant shared fleet with QoS** (provisioned throughput / priority lanes) | Per token with committed throughput, or reserved TPM; priority classes | Shared InferencePool; tenants separated by flow control (llm-d v1.0 priority/fairness), InferenceObjective priority, per-key quotas | llm-d router + InferencePool, multi-LoRA on a shared base | Production apps needing SLOs without a whole GPU; fine-tuned LoRA adapters on a shared base |
| **Dedicated single-tenant endpoint** | Per GPU-hour, minute or second (e.g. Fireworks "On Demand" bills per GPU-second, Together per minute); autoscaling min/max replicas; scale to zero optional | Customer's own replicas of a NIM or vLLM model; private networking optional | NIMService / vLLM deployment (+ EPP for replicas >1) | Steady high volume, custom or fine-tuned full weights, latency SLAs, compliance |
| **Bare metal / GPU cluster (self-managed)** | Per GPU-hour on-demand, or reserved terms (cheaper with longer commitment) | Full node or cluster; customer runs their own stack (Kubernetes, Slurm, NIM Operator, llm-d, Dynamo) | Raw H100/H200/B200/GB200 nodes and InfiniBand | Training plus inference, custom engines, maximum cost efficiency at scale |

**Sources for the tier pattern** [SRC-WS]:
- Together AI: "most teams start with serverless inference and move to dedicated endpoints at scale". Its three products are Serverless (per-token), Dedicated Endpoints (per-minute GPU billing, on-demand or reserved) and GPU Clusters (on-demand or reserved ladder).
- Fireworks: per-token Serverless vs per-GPU-second "On Demand" deployments.
- Nebius Token Factory: "scale from shared access to dedicated endpoints with 99.9% SLA", with "shared or single-tenant endpoints".
- Third-party analyses put the serverless→dedicated break-even at sustained high utilisation; one Spheron estimate puts it at about 50–60M tokens/day for a 70B-class model. Price points vary widely by source; do not rely on them.

**Typical upgrade path**:
1. **Serverless per-token**: try models in a playground or catalogue with an API key.
2. **Fine-tune** (LoRA via a Customizer-style job), then **serve the adapter**: either multi-LoRA on the shared or serverless base (per-token, sometimes with a premium) or on a dedicated endpoint.
3. **Dedicated endpoint** once volume is sustained, latency or SLA matters, or there are custom weights or isolation and compliance needs. Pick a GPU type and count (profile: TP size and precision), plus min/max replicas.
4. **Reserved capacity / provisioned throughput** for a discount; optionally a multi-tenant llm-d pool shared across the customer's own teams with priority classes.
5. **Bare-metal or managed Kubernetes cluster**: the customer runs NIM Operator, llm-d or Dynamo themselves (often alongside training), keeping the provider's AI gateway optionally in front.

Teams also move down the path: from bare metal to managed endpoints to cut operations work. The console should let a model move between tiers while keeping the same OpenAI-compatible model id behind the gateway.

---

## Source URLs
- **llm-d**: https://github.com/llm-d/llm-d ; https://github.com/llm-d/llm-d/releases ; https://github.com/llm-d/llm-d/blob/main/guides/README.md ; https://github.com/llm-d/llm-d-router (README, docs/architecture.md, apix/v1alpha2/*.go)
- **GAIE**: https://github.com/kubernetes-sigs/gateway-api-inference-extension (README, api/v1/inferencepool_types.go, releases)
- **NIM Operator**: https://github.com/NVIDIA/k8s-nim-operator (api/apps/v1alpha1/nimservice_types.go, nimcache_types.go, nimpipeline_types.go, common_types.go; releases)
- **nim-deploy**: https://github.com/NVIDIA/nim-deploy/tree/main/helm
- **Dynamo**: https://github.com/ai-dynamo/dynamo (README; deploy/operator/api/v1alpha1/dynamographdeployment_types.go)
- **vLLM**: https://github.com/vllm-project/vllm/blob/main/docs/features/lora.md ; docs/serving/parallelism_scaling.md ; vllm/config/lora.py
- **NeMo Guardrails**: https://github.com/NVIDIA-NeMo/Guardrails (README, CHANGELOG, examples/configs/nemoguards, nemotron-3.5-content-safety, content_safety_local; docs/configure-rails/guardrail-catalog/pii-detection.mdx, jailbreak-protection.mdx)
- **RAG blueprint (NIM image list)**: https://github.com/NVIDIA-AI-Blueprints/rag/blob/main/deploy/compose/nims.yaml
- **Envoy AI Gateway / Agent Router**: https://github.com/envoyproxy/ai-gateway (README, api/v1alpha1/ai_gateway_route.go)
- **LiteLLM**: https://github.com/BerriAI/litellm
- **NIM docs (search snippets only)**: https://docs.nvidia.com/nim/large-language-models/2.1.4/reference/environment-variables.html ; …/2.0.12/about-nim-llm/release-notes.html ; …/2.1.5/reference/support-matrix.html ; …/2.0.12/reference/api-reference.html ; …/3.0.0/reference/dynamo-mode-migration-guide.html ; …/2.1.5/deployment/kubernetes-deployment/helm-k8s.html
- **NIM Metadata API**: https://docs.nvidia.com/nim/metadata-api/reference/endpoints ; …/reference/response-fields ; …/guides/choose-a-profile
- **NGC containers**: https://catalog.ngc.nvidia.com/orgs/nim/meta/containers/llama-3.3-70b-instruct/2.1.6 ; https://catalog.ngc.nvidia.com/orgs/nim/openai/containers/gpt-oss-120b/-
- **build.nvidia.com**: https://build.nvidia.com/models ; https://build.nvidia.com/explore/safety-moderation ; https://build.nvidia.com/nvidia/llama-3_2-nv-embedqa-1b-v2/deploy ; https://build.nvidia.com/nvidia/nemoguard-jailbreak-detect/deploy
- **Speech NIM**: https://docs.nvidia.com/nim/speech/latest/about/release-notes.html
- **NeMo Platform / microservices**: https://developer.nvidia.com/nemo-microservices ; https://docs.nvidia.com/nemo/microservices/latest/index.html ; https://docs.nvidia.com/nim-operator/latest/deploy-nemo-microservices.html ; https://docs.nvidia.com/nemo-platform/documentation/reference/api-reference/guardrails/check-apis-guardrails-v-2-workspaces-workspace-checks-post
- **Kong**: https://developer.konghq.com/ai-gateway/ ; https://developer.konghq.com/plugins/ai-rate-limiting-advanced/
- **Tiers**: https://www.together.ai/pricing-capacity ; https://docs.together.ai/docs/dedicated-endpoints/pricing.md ; https://fireworks.ai/pricing ; https://nebius.com/services/token-factory/enterprise-grade-inference
