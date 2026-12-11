# Fine-tuning

Managed fine-tuning in AI Cloud: what can be trained, on which base models, from which data. Also covers the
hyperparameter defaults, what runs where (mock or real), how results are deployed and evaluated, and how weights from
elsewhere are imported.

Code:

- API: `api/app/finetuning/` (methods, hyperparameters, sizing, cost, reward graders, trainer rendering, weights
  checks), `api/app/products/workloads/finetuning.py` and `finetune_routes.py`.
- Adapters: `api/app/adapters/training.py`, `training_k8s.py`, `evaluation.py`, `serving.py` and `weights.py`.
- Dataset validators: `api/app/services/datasets.py`.
- Console: `web/components/finetune/`, `web/app/p/[project]/fine-tune/[id]/page.tsx`.
- In-browser artifact: `web/artifact/api/finetuning.ts`.

## Objectives and methods

An **objective** is what the model learns. A **method** is which weights change. Every objective accepts every method
unless a rule below rules it out. `GET /v1/workloads/fine-tuning/methods` returns the matrix, each refusal with its
reason.

| Objective | API key | Trainer | Data (dataset kind) | What it is for |
|---|---|---|---|---|
| Supervised fine-tuning | `sft` | LLaMA-Factory `stage: sft` | `chat` | Teach a format, tone or task from example conversations |
| Preference tuning (DPO) | `dpo` | LLaMA-Factory `stage: dpo` | `preference` | Prefer one answer over another, from chosen and rejected pairs |
| Reinforcement fine-tuning (GRPO) | `rft` | TRL `GRPOTrainer` | `prompts` plus graders | Tasks with a checkable answer, scored by graders instead of written examples |
| Distillation | `distillation` | LLaMA-Factory `stage: sft` on teacher answers | `prompts` | A larger teacher answers your prompts; a smaller student learns from its answers |
| Continued pre-training | `pretrain` | LLaMA-Factory `stage: pt` | `text` | Absorb a domain's vocabulary and facts from raw text |
| Vision-language SFT | `vision_sft` | LLaMA-Factory `stage: sft` with a vision template | `multimodal` | Image and text conversations (documents, forms, screenshots) |

| Method | API key | Result | Deployed as |
|---|---|---|---|
| LoRA | `lora` | An adapter on the frozen bf16 base | Hot-loaded onto a running deployment of its base |
| QLoRA | `qlora` | An adapter trained on a 4-bit NF4 base, merged into full weights after training | A dedicated deployment |
| Full-parameter | `full` | All weights, with DeepSpeed ZeRO-3 across GPUs and nodes | A dedicated deployment |

Rules (`methods.support`):

- **Vision base models** (`qwen2.5-vl-7b-instruct`) take SFT and vision-language SFT only. Vision-language SFT needs
  a vision base.
- **Mixture-of-experts bases** (`gpt-oss-20b`) take LoRA only, and only SFT and DPO.
- **RFT**:
  - no QLoRA, because rollouts need bf16 weights
  - bases up to 72 B parameters
  - full-parameter only up to 34 B
- **Distillation**: the student has at most 15 B parameters. The teacher is any serverless chat model.

Supported bases (all in the catalogue). The **Objectives** column is with LoRA unless marked:

| Base | Architecture | Objectives |
|---|---|---|
| llama-3.1-8b-instruct | LlamaForCausalLM | sft, dpo, rft, distillation, pretrain |
| llama-3.3-70b-instruct | LlamaForCausalLM | sft, dpo, rft (LoRA), pretrain |
| qwen2.5-0.5b / 1.5b / 7b-instruct | Qwen2ForCausalLM | sft, dpo, rft, distillation, pretrain |
| mistral-7b-instruct-v0.3 | MistralForCausalLM | sft, dpo, rft, distillation, pretrain |
| gpt-oss-20b | GptOssForCausalLM (MoE) | sft, dpo (LoRA only) |
| qwen2.5-vl-7b-instruct | Qwen2_5_VLForConditionalGeneration | sft, vision_sft |

## Dataset formats

Every kind is JSON Lines. The validator keeps only counts, line numbers and reasons: contents are never stored in the
database. A dataset is created with `format`, which sets its kind.

| Format | Kind | Each line |
|---|---|---|
| `jsonl` (or `documents`) | `chat` | `messages` with at least one assistant turn; or `prompt` and `completion`; or `text` |
| `preference` | `preference` | `prompt` (or `messages`), plus `chosen` and `rejected` replies (strings or assistant messages) that differ |
| `prompts` | `prompts` | `prompt` (or `messages` ending in a user turn), with an optional `reference` (string or number) for graders |
| `text` | `text` | `text`, a non-empty string |
| `multimodal` | `multimodal` | `messages` whose content can be a list of `{"type":"text"}` and `{"type":"image","image":"s3://…"}` parts, with at least one image and one assistant turn |

Image URIs must be under the project's own prefix and end in .png, .jpg, .jpeg or .webp. Up to 200 of them are
checked to exist.

**Validation.** Choose one of:

- `validation_dataset_id`: a second ready dataset of the same kind
- `validation_split`: 0 to 0.3 of the training rows, held out
- nothing

Held-out loss is computed on the validation set at every checkpoint.

## Hyperparameters

`GET /v1/workloads/fine-tuning/hyperparameters?base_model_version_id=…&objective=…&method=…` returns two things:

- the fields that apply, with their ranges
- both presets, computed for that base

A request's `hyperparams` overrides the preset field by field. Unknown fields and values out of range are refused with
`invalid_hyperparameters` and a list of `{field, reason}`.

Size classes by parameter count: small is 3 B or less, medium is 15 B or less, large is anything bigger.

| Field | Range | Recommended default |
|---|---|---|
| epochs | 1–20 | 3; DPO 2; RFT and pre-training 1 |
| learning_rate | 1e-7–1e-2 | LoRA and QLoRA: SFT and distillation 2e-4, pre-training and vision 1e-4, DPO 5e-5, RFT 1e-4. Full: SFT 1e-5, pre-training 2e-5, DPO 5e-7, RFT 1e-6. Halved for large bases |
| batch_size (global) | 1–512 | 32 small, 16 medium and large; RFT 16 |
| max_seq_length | 128–131072 | 2048; pre-training 4096 |
| warmup_ratio | 0–0.5 | 0.1; RFT 0.03 |
| max_steps | 0–1,000,000 | 0 (all epochs) |
| checkpoint_every_steps | 10–100,000 | 100 |
| lora_rank, lora_alpha, lora_dropout | 1–256, 1–512, 0–0.5 | 16 (32 for large), 2 × rank, 0.05 |
| target_modules | `all` or named projections | `all` |
| beta, pref_loss (DPO) | 0.01–1, sigmoid/orpo/simpo | 0.1, sigmoid |
| num_generations, kl_coef, max_completion_length, temperature (RFT) | 2–64, 0–1, 16–16384, 0.1–2 | 8, 0.04, 1024, 1.0 |
| teacher_max_tokens, teacher_temperature (distillation) | 16–16384, 0–2 | 1024, 0.6 |

The `quick` preset is the recommended one with `epochs: 1, max_steps: 50, checkpoint_every_steps: 25`. Use it for a
smoke test.

## RFT reward graders

`reward: {"graders": [...]}` holds 1 to 8 graders. The reward is their weighted mean. Each grader has a `type`, an
optional `name` and a `weight` (more than 0, at most 10).

| Type | Fields | Score |
|---|---|---|
| `exact_match` | `case_sensitive`, `strip` | 1 if the completion equals the row's `reference` |
| `regex` | `pattern` (compiled at submit) | 1 if the pattern matches |
| `json_schema` | `schema` (a JSON Schema object, under 20 kB) | 1 if the completion parses and validates |
| `numeric` | `tolerance`, `relative` | 1 if the number in the completion is within tolerance of `reference` |
| `llm_judge` | `model` (a serverless chat model), `rubric` (10–4000 characters) | The judge's 0–1 score, called through the AI gateway |
| `container` | `image` pinned by digest (`…@sha256:<64 hex>`), `timeout_seconds` 1–600 | The container's HTTP answer |

A container grader runs as a Deployment and Service next to the TrainJob. A NetworkPolicy allows ingress from the
trainer pods only and no egress. An invalid reward is refused at submit with `invalid_reward` and the grader's index.

## Sizing and cost

The GPU count is sized, not chosen (`sizing.py`). Parameters, method and precision give the memory needed:

- full: 16 bytes per parameter, plus 2 for DPO's reference model
- LoRA: 2 bytes per parameter
- QLoRA: 0.55 bytes per parameter
- RFT adds a colocated vLLM rollout copy
- activations come on top

Memory needed sets the GPU count:

- Up to 8 GPUs run on one node. More than that is whole nodes of 8 (`numNodes`), with DeepSpeed ZeRO-3.
- A 70 B full fine-tune on H200 is 2 nodes of 8.

`POST /v1/workloads/fine-tunes/estimate` takes the same body as launch and returns the sizing, steps, tokens and cost:

- **Price.** GPU-hours are priced at the organisation's `gpu.<type>.training` price from the BillingAdapter's rate
  card (the contract price if there is one). A distillation adds the teacher's input and output tokens at the
  `serverless.input_tokens` and `serverless.output_tokens` prices.
- **Per-million figure.** `per_million_training_tokens` is the GPU amount divided by the tokens the trainer processes.
  It lets the price be compared with per-token fine-tuning offers.
- **Actual usage.** GPU-seconds actually used are reported through the MeteringAdapter as `gpu.<type>.training`.
- **The console** only formats these figures; it never prices anything itself.

## Monitoring and actions

| Route (under `/v1/workloads`) | What it does |
|---|---|
| `GET fine-tunes/{id}` | Status, progress (step of total), latest metrics, spec, actual cost, evaluation summary |
| `GET fine-tunes/{id}/metrics` | Per-step numeric series: loss, eval_loss, learning_rate, grad_norm, tokens_per_second, step_time_s (and the timing points startup_s, checkpoint_save_s, restart_s that feed the measures), plus reward_margin and reward_accuracy (DPO) or reward_mean, reward_std and kl (RFT) |
| `GET fine-tunes/{id}/measures` | Training measures (docs/MEASUREMENTS.md): tokens/s in all and per GPU, step time, MFU with its formula and the GPU peak used (and whether that peak is verified), goodput with time lost to queueing, start-up, checkpoint saves and restarts, DCGM utilisation and memory, ETA, cost so far and per 1M training tokens, and rule-based insights, each with the measured value and threshold that triggered it |
| `GET fine-tuning/compare?project_id=&limit=` | The project's fine-tunes side by side on the same measures, plus held-out loss and judge win rate (the console's Compare runs tab) |
| `GET fine-tunes/{id}/checkpoints` | Step, held-out loss, size, URI, registered version |
| `POST fine-tunes/{id}/checkpoints/{cid}/register` | Registers that checkpoint as a model version |
| `POST fine-tunes/{id}/checkpoints/{cid}/deploy` | A LoRA checkpoint hot-loads onto `endpoint_id`, a running deployment of its base, and returns 409 `max_loras_reached` when it is full. Full and merged QLoRA weights go to `endpoint_id` or a `new_endpoint` |
| `POST fine-tunes/{id}/cancel`, `POST fine-tunes/{id}/resume` | Cancel a running job. Resume a failed or cancelled one from a checkpoint, as a new fine-tune |
| `GET fine-tunes/{id}/logs?tail=` | The trainer's log lines, streamed from the pods and never stored |
| `GET fine-tunes/{id}/manifest` | The rendered trainer config and TrainJob YAML |
| `POST fine-tunes/{id}/judge` | Runs the LLM judge again with another judge model |

Metrics and checkpoint records are numbers only. Prompts, completions and dataset rows are never stored.

## Evaluation and promotion

Promotion needs the gate. A fine-tune becomes `ready_to_promote` only when both of these hold:

- **Benchmark gate.** The lm-evaluation-harness suite (`general`, `reasoning` or `truthfulness`) on the tuned model
  and its base, where no task regresses past `max_regression`.
- **Judge, when `min_win_rate` is set.** The judge's win rate reaches that minimum.

Before then the fine-tune is `evaluating`, and a failed gate makes it `rejected`.

Two more signals are reported but do not gate promotion:

- **Held-out loss**, from the validation set.
- **LLM-as-judge win rate.** The judge model compares the tuned model's and the base's answers on 200 held-out prompts
  in both orders, so position bias cancels. Win rate = (wins + ties / 2) / n. Only counts are stored.

## Weights import

`POST /v1/workloads/weights-imports` imports from one of two sources:

- Project storage (`source: s3`, under the project's own prefix; `weights-imports/uploads` returns upload URLs).
- A Hugging Face repository pinned to a 40-character commit (`source: hf`, `hf://owner/repo`, `revision`).

Every import is checked (`finetuning/weights.py`). A refused import is recorded with its failed checks, and nothing is
registered.

1. **File types.** Safetensors only. Pickle-based files (`.bin`, `.pt`, `.pth`, `.pkl`, `.ckpt` and others) are
   refused by name, and pickle or PyTorch-zip content is refused whatever the name.
2. **sha256.** Every file is hashed. Each hash is compared with the pin in the request and, for Hugging Face, with the
   Hub's LFS hash. Weights without a pin are refused.
3. **Safetensors header.** The length, the JSON header and the tensor offsets must fit the file and match each
   tensor's dtype and shape.
4. **Architecture.**
   - Full weights: `config.json` `architectures[0]` must be supported.
   - An adapter: `adapter_config.json` must be a PEFT LoRA on a catalogue base, with a rank no larger than the serving
     engine's `--max-lora-rank`.
5. **Licence.** Required; it is recorded as the model's provenance.

## Real and mock

| Piece | Default (mock) | Real |
|---|---|---|
| Training | `MockTraining`: timed phases, deterministic curves and checkpoints | `TRAINING_ADAPTER=k8s`: `KubeTraining`, Kubeflow Trainer v2 TrainJobs through `KUBE_API_URL` (server-side apply, status from conditions, logs from the JobSet's pods, delete on cancel). Tested against `httpx.MockTransport` only; not run on a cluster |
| Benchmark evaluation | `MockEval` | `EVAL_ADAPTER=k8s` is still `NotBuiltEval` (lm-evaluation-harness Job not built) |
| LLM judge | `MockEval.judge_*`: deterministic counts | Not built: it would call the AI gateway from a Job |
| Serving (LoRA hot-load) | `MockServing`: enforces `VLLM_MAX_LORAS` | vLLM runtime LoRA (`/v1/load_lora_adapter`, `/v1/unload_lora_adapter`, with `VLLM_ALLOW_RUNTIME_LORA_UPDATING=True`). Not built here; the chart has `--enable-lora` |
| Hub source | `MockHub` | `WEIGHTS_SOURCE_ADAPTER=hf`: `HubSource` over the Hub HTTP API (`/api/models/{repo}/tree/{rev}`, `/resolve/{rev}/{path}`). Tested with `MockTransport` only |
| Billing and metering | Existing mock adapters | Existing real adapters |

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `TRAINING_ADAPTER` | `mock` | `mock`, `local` (development) or `k8s` |
| `KUBE_API_URL`, `KUBE_TOKEN_ENV` | | The kube-apiserver, and the name of the variable holding its bearer token |
| `TRAINING_NAMESPACE` | empty | Empty means the project's namespace on its cluster |
| `TRAINING_RUNTIME` | `torch-distributed` | The ClusterTrainingRuntime the TrainJobs reference |
| `TRAINING_IMAGE_LLAMAFACTORY`, `TRAINING_IMAGE_TRL` | registry.aicloud.example/trainers/llamafactory:0.9.5, …/trl-grpo:1.20.0 | The trainer images, entrypoint `aicloud-train`, tagged with the framework version they must be built from (see Pinned versions). **The images are not built in this repository** |
| `TRAINING_S3_SECRET`, `TRAINING_HF_SECRET`, `TRAINING_GATEWAY_SECRET` | `training-s3`, `hf-token`, `aicloud-gateway-key` | **Names** of Kubernetes Secrets, referenced with `secretKeyRef`. Their values never pass through the console |
| `S3_ENDPOINT_URL` | empty | The object-storage endpoint for the trainer |
| `VLLM_MAX_LORAS`, `VLLM_MAX_LORA_RANK` | 8, 64 | Adapters per base deployment, and the largest rank |
| `WEIGHTS_SOURCE_ADAPTER`, `HF_API_URL`, `HF_TOKEN_ENV` | `mock`, https://huggingface.co, `HF_TOKEN` | The Hub source and the name of the variable holding a token |
| `EVAL_ADAPTER` | `mock` | `k8s` is not built |

### What the TrainJob looks like

The fixtures in `api/tests/fixtures/finetuning/manifests/` are golden renders. Each TrainJob:

- is `trainer.kubeflow.org/v1alpha1`, created with `suspend: true`
- carries the `kueue.x-k8s.io/queue-name` label for the project's LocalQueue
- sets `runtimeRef` to the ClusterTrainingRuntime
- sets `trainer` with `image`, `command`, `numNodes` and `resourcesPerNode` (`nvidia.com/gpu`, up to 8)
- has `env` entries that are either plain values or `secretKeyRef`s

The config bundle (URIs and numbers, no data and no secrets) is written to the run folder in object storage and passed
with `--config-uri`.

## Pinned versions

| Component | Pin | Where | Checked at |
|---|---|---|---|
| LLaMA-Factory | v0.9.5 | `TRAINING_IMAGE_LLAMAFACTORY` tag (`api/app/config.py`), `LLAMAFACTORY_VERSION` (`api/app/finetuning/trainer.py`) | `hiyouga/LLaMA-Factory@v0.9.5 src/llamafactory/extras/env.py:22`; rendered keys in `hparams/finetuning_args.py`, `model_args.py`, `data_args.py`; DeepSpeed config `examples/deepspeed/ds_z3_config.json` |
| TRL | v1.20.0 | `TRAINING_IMAGE_TRL` tag, `TRL_VERSION` | `huggingface/trl@v1.20.0 VERSION`; `trl/trainer/model_config.py:91` `dtype` (the GRPO config writes `dtype`; `torch_dtype` is gone); `grpo_config.py` keys |
| Kubeflow Trainer | v2.4.0 | `deploy/argocd/platform-apps/values.yaml` (`kubeflow-trainer`), `deploy/components/kubeflow-trainer/values.yaml` | `kubeflow/trainer@v2.4.0 pkg/apis/trainer/v1alpha1/trainjob_types.go` (`runtimePatches` :124; `podSpecOverrides` existed only at v2.0.0) |
| Kueue | 0.17.8 | `platform-apps/values.yaml` (`kueue`) | `kubernetes-sigs/kueue@v0.17.8 pkg/controller/jobs/trainjob/trainjob_controller.go:56` (`trainer.kubeflow.org/trainjob`), writes `runtimePatches` (:84, :289-304) |
| KubeRay | v1.6.2 | `platform-apps/values.yaml` (`kuberay-operator`) | `ray-project/kuberay@v1.6.2 helm-chart/kuberay-operator/Chart.yaml:7`; the version Kueue 0.17.8 builds against |

The trainer image build (not in this repository) must install exactly these LLaMA-Factory and TRL versions; the tag
of each image is the version, so a rebuild with another version needs a new tag and a change here.

## Open-source components and licences

| Component | Used for | Licence | Checked? |
|---|---|---|---|
| Kubeflow Trainer v2.4.0 | TrainJob CRD and runtimes | Apache-2.0 | Fields checked at the v2.4.0 tag (Pinned versions) |
| Kueue 0.17.8 | Admission and quota | Apache-2.0 | TrainJob integration checked at the v0.17.8 tag |
| LLaMA-Factory | SFT, DPO, pre-training, LoRA, QLoRA, full, vision | Apache-2.0 | Verified on the web |
| TRL (Hugging Face) v1.20.0 | GRPOTrainer for RFT | Apache-2.0 | Config keys checked at the v1.20.0 tag; licence from memory |
| DeepSpeed | ZeRO-3 | Apache-2.0 | From memory |
| PEFT, bitsandbytes | LoRA and QLoRA | Apache-2.0, MIT | From memory |
| vLLM | Serving, runtime LoRA, GRPO rollouts | Apache-2.0 | From memory |
| lm-evaluation-harness | Benchmark gate | MIT | From memory |
| safetensors | Weights format | Apache-2.0 | From memory |
| Qwen2.5-VL-7B-Instruct (catalogue base) | Vision-language SFT | Apache-2.0 | **Unverified** (from memory) |

## What was verified, and what is from memory

**Verified on the web while building:**

- The Kubeflow Trainer v2 TrainJob fields: `runtimeRef`, `trainer.numNodes`, `resourcesPerNode`, `image`, `command`,
  `env`, `suspend`, and the `Complete`, `Failed` and `Suspended` conditions.
- vLLM's runtime LoRA endpoints, the `VLLM_ALLOW_RUNTIME_LORA_UPDATING` switch, and the `--max-loras` and
  `--max-lora-rank` flags.
- LLaMA-Factory's training config keys: `stage`, `finetuning_type`, `lora_rank`, `lora_target`, `pref_beta`,
  `pref_loss`, `template`, `cutoff_len`, `val_size`.
- TRL `GRPOConfig` fields: `num_generations`, `beta`, `max_completion_length`, `use_vllm`, `vllm_mode`.
- LLaMA-Factory's Apache-2.0 licence.

**From memory, to check before the first real run:**

- QLoRA's `quantization_bit: 4`, `quantization_type: nf4` and `double_quantization` keys.
- The DeepSpeed ZeRO-3 config path inside the images.
- LLaMA-Factory's `dataset_info.json` format for sharegpt and preference data.
- How TRL's `use_peft` is wired.
- The licences marked "from memory" or "unverified" above.
- The memory model in `sizing.py`. It is an estimate; calibrate it on real runs.

Nothing here has run on GPUs.

## Console and artifact

The console's **Fine-tune** entry has these tabs:

- **Fine-tunes**: the list.
- **New fine-tune**: objective cards, base and method (with the reasons a method is unavailable), data and
  validation, reward graders or teacher, preset and advanced fields, judge, a live estimate, and launch.
- **Import weights**: files hashed in the browser before upload, or a pinned Hugging Face commit, then the checks.

A fine-tune's page has:

- status, progress, cost so far against the estimate
- one chart per measure
- checkpoints with register, deploy and resume
- evaluation: held-out loss, the benchmark gate with its tasks, the judge's wins, ties and losses
- configuration, logs and the TrainJob YAML

The in-browser artifact implements every route above. Its demo data is in project support-assistant
(`web/artifact/api/seed.ts`, `seedFineTuning`):

- a finished DPO LoRA with its judge
- a GRPO run still training
- a finished QLoRA SFT of the 70 B base
- an adapter imported from a pinned Hub commit
- an upload refused for its pickle file

`npm run check:artifact-contract` compares the artifact with the real API route by route.
