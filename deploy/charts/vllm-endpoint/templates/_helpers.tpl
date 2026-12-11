{{- define "vllm.fullname" -}}
{{- default .Release.Name .Values.nameOverride | trunc 50 | trimSuffix "-" -}}
{{- end -}}

{{- define "vllm.selectorLabels" -}}
app.kubernetes.io/name: vllm
app.kubernetes.io/instance: {{ include "vllm.fullname" . }}
{{- end -}}

{{- define "vllm.labels" -}}
{{ include "vllm.selectorLabels" . }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
platform.example/tenant: {{ required "tenant is required (organisation id, F.7)" .Values.tenant | quote }}
platform.example/model: {{ include "vllm.servedName" . | quote }}
{{- end -}}

{{- define "vllm.servedName" -}}
{{- required "model.servedName is required" .Values.model.servedName -}}
{{- end -}}

{{- define "vllm.hostname" -}}
{{- default (printf "%s.inference.platform.example" (include "vllm.fullname" .)) .Values.gateway.hostname -}}
{{- end -}}

{{/* The serving engine: vllm (default) or sglang. */}}
{{- define "vllm.runtime" -}}
{{- $r := .Values.engine.runtime | default "vllm" -}}
{{- if not (has $r (list "vllm" "sglang")) }}{{ fail "engine.runtime must be vllm or sglang" }}{{ end -}}
{{- $r -}}
{{- end -}}

{{/* Prometheus metric names the autoscaler and the canary analysis read, per engine (vLLM v0.35.0
vllm/v1/metrics/loggers.py; SGLang v1.0.0 sglang/srt/observability/metrics_collector.py). Both carry model_name. */}}
{{- define "vllm.queueMetric" -}}
{{- if eq (include "vllm.runtime" .) "sglang" }}sglang:num_queue_reqs{{ else }}vllm:num_requests_waiting{{ end -}}
{{- end -}}
{{- define "vllm.ttftMetric" -}}
{{- if eq (include "vllm.runtime" .) "sglang" }}sglang:time_to_first_token_seconds_bucket{{ else }}vllm:time_to_first_token_seconds_bucket{{ end -}}
{{- end -}}

{{/* Settings that do not combine, checked once for every workload kind. */}}
{{- define "vllm.validate" -}}
{{- $e := .Values.engine -}}
{{- $d := .Values.disaggregation -}}
{{- if eq (include "vllm.runtime" .) "sglang" }}
{{- if or .Values.lora.enabled .Values.streamer.enabled .Values.multiNode.enabled $e.speculative.method $e.expertParallel.enabled $d.enabled .Values.tracing.enabled .Values.reasoning.parser .Values.tools.autoToolChoice .Values.tools.parser .Values.multimodal.limitMmPerPrompt $e.schedulingPolicy }}
{{- fail "engine.runtime sglang maps only the core engine settings: LoRA, the model streamer, multi-node, speculative decoding, expert parallel, P/D disaggregation, tracing, the reasoning and tool parsers, multimodal limits and the scheduling policy need engine.runtime vllm" }}
{{- end }}
{{- end }}
{{- if $e.speculative.method }}
{{- if not (has $e.speculative.method (list "ngram" "eagle3" "mtp")) }}
{{- fail "engine.speculative.method must be ngram, eagle3 or mtp" }}
{{- end }}
{{- if and (eq $e.speculative.method "eagle3") (not $e.speculative.draftModel) }}
{{- fail "engine.speculative.draftModel is required for eagle3" }}
{{- end }}
{{- end }}
{{- range .Values.tracing.detailedTraces }}
{{- if not (has . (list "model" "worker" "all")) }}{{ fail "tracing.detailedTraces takes model, worker or all" }}{{ end }}
{{- end }}
{{- if $d.enabled }}
{{- if not (has $d.role (list "prefill" "decode")) }}{{ fail "disaggregation.role must be prefill or decode" }}{{ end }}
{{- if ne $d.kvConnector "NixlConnector" }}{{ fail "disaggregation.kvConnector: only NixlConnector is supported" }}{{ end }}
{{- if not $d.rdma.enabled }}
{{- fail "disaggregation needs RDMA between prefill and decode nodes: set disaggregation.rdma.enabled on clusters with the network operator's RDMA device plugin" }}
{{- end }}
{{- if not (semverCompare ">=0.11.1" $d.lwsVersion) }}
{{- fail "disaggregation needs LeaderWorkerSet 0.11.1 or later on the cluster (disaggregation.lwsVersion)" }}
{{- end }}
{{- if .Values.rollout.enabled }}{{ fail "rollout.enabled does not apply to a P/D disaggregated endpoint" }}{{ end }}
{{- end }}
{{- end -}}

{{/* Arguments to the engine, one per line, shared by the Deployment, Rollout and both LeaderWorkerSet templates. */}}
{{- define "vllm.args" -}}
{{- if eq (include "vllm.runtime" .) "sglang" -}}
{{ include "vllm.sglangArgs" . }}
{{- else -}}
{{ include "vllm.vllmArgs" . }}
{{- end -}}
{{- end -}}

{{/* `vllm serve` (vLLM v0.35). Flags checked against vllm/engine/arg_utils.py, vllm/config/speculative.py,
vllm/config/kv_transfer.py, vllm/config/observability.py and vllm/entrypoints/common/cli_args.py of the pinned release. */}}
{{- define "vllm.vllmArgs" -}}
{{- $e := .Values.engine -}}
- {{ required "model.uri is required" .Values.model.uri | quote }}
- --served-model-name={{ include "vllm.servedName" . }}
- --host=0.0.0.0
- --port={{ $e.port }}
- --tensor-parallel-size={{ $e.tensorParallelSize }}
- --pipeline-parallel-size={{ $e.pipelineParallelSize }}
- --max-model-len={{ $e.maxModelLen }}
- --gpu-memory-utilization={{ $e.gpuMemoryUtilization }}
- --max-num-seqs={{ $e.maxNumSeqs }}
{{- if $e.maxNumBatchedTokens }}
- --max-num-batched-tokens={{ $e.maxNumBatchedTokens }}
{{- end }}
- --dtype={{ $e.dtype }}
- --kv-cache-dtype={{ $e.kvCacheDtype }}
{{- if $e.quantization }}
{{- /* vllm/model_executor/layers/quantization/__init__.py:15-55 at v0.35.0. A compressed-tensors checkpoint needs no flag: vLLM reads it from the checkpoint. */}}
{{- if not (has (toString $e.quantization) (list "awq" "auto_awq" "fp8" "w4afp8" "fbgemm_fp8" "modelopt" "modelopt_fp4" "modelopt_mxfp8" "modelopt_int8" "modelopt_mixed" "auto_gptq" "gptq" "gptq_marlin" "awq_marlin" "humming" "compressed-tensors" "experts_int8" "quark" "moe_wna16" "torchao" "inc" "mxfp4" "gpt_oss_mxfp4" "deepseek_v4_fp8" "inkling2" "online" "fp8_per_tensor" "fp8_per_block" "fp8_per_channel" "int8_per_channel_weight_only" "nvfp4_per_token" "nvfp4_weight_only" "mxfp8" "lut_b_moe" "mxfp4_hadamard32")) }}
{{- fail "engine.quantization is not a vLLM v0.35.0 --quantization method (a compressed-tensors checkpoint needs none: vLLM reads it from the checkpoint)" }}
{{- end }}
- --quantization={{ $e.quantization }}
{{- end }}
{{- if $e.prefixCaching }}
- --enable-prefix-caching
{{- else }}
- --no-enable-prefix-caching
{{- end }}
{{- /* Only ever turned on explicitly: v0.35.0 warns that disabling chunked prefill on a model that supports it is not
supported (arg_utils.py:3120-3129) and keeps the model's own default when the flag is absent. */}}
{{- if $e.chunkedPrefill }}
- --enable-chunked-prefill
{{- end }}
{{- if .Values.lora.enabled }}
{{- $r := .Values.lora.maxLoraRank }}
{{- if or (ne (toString $r) (toString (int $r))) (not (has (int $r) (list 1 8 16 32 64 128 256 320 512))) }}
{{- fail "lora.maxLoraRank must be one of vLLM's --max-lora-rank choices: 1, 8, 16, 32, 64, 128, 256, 320, 512" }}
{{- end }}
- --enable-lora
- --max-loras={{ .Values.lora.maxLoras }}
- --max-lora-rank={{ .Values.lora.maxLoraRank }}
- --max-cpu-loras={{ .Values.lora.maxCpuLoras }}
{{- range .Values.lora.adapters }}
- --lora-modules={{ .name }}={{ .uri }}
{{- end }}
{{- end }}
{{- if .Values.streamer.enabled }}
- --load-format=runai_streamer
- '--model-loader-extra-config={"concurrency":{{ .Values.streamer.concurrency }}}'
{{- end }}
{{- with $e.speculative }}
{{- if .method }}
{{- $sc := dict "method" .method "num_speculative_tokens" .numSpeculativeTokens }}
{{- if or (eq .method "eagle3") (and (eq .method "mtp") .draftModel) }}{{ $_ := set $sc "model" .draftModel }}{{ end }}
{{- if eq .method "ngram" }}{{ $_ := set $sc "prompt_lookup_min" .promptLookupMin }}{{ $_ := set $sc "prompt_lookup_max" .promptLookupMax }}{{ end }}
- {{ printf "--speculative-config=%s" (toJson $sc) | quote }}
{{- end }}
{{- end }}
{{- if $e.expertParallel.enabled }}
- --enable-expert-parallel
- --data-parallel-size={{ $e.expertParallel.dataParallelSize }}
{{- end }}
{{- if .Values.disaggregation.enabled }}
- {{ printf "--kv-transfer-config=%s" (toJson (dict "kv_connector" .Values.disaggregation.kvConnector "kv_role" (ternary "kv_producer" "kv_consumer" (eq .Values.disaggregation.role "prefill")))) | quote }}
{{- end }}
{{- if .Values.tracing.enabled }}
- --otlp-traces-endpoint={{ required "tracing.otlpEndpoint is required" .Values.tracing.otlpEndpoint }}
{{- with .Values.tracing.detailedTraces }}
- --collect-detailed-traces
{{- range . }}
- {{ . }}
{{- end }}
{{- end }}
{{- end }}
{{- with $e.schedulingPolicy }}
{{- if not (has (toString .) (list "fcfs" "priority")) }}{{ fail "engine.schedulingPolicy must be fcfs or priority (vllm/config/scheduler.py:20)" }}{{ end }}
- --scheduling-policy={{ . }}
{{- end }}
{{- with .Values.reasoning.parser }}
{{- /* vllm/reasoning/__init__.py:22-200 at v0.35.0 */}}
{{- if not (has (toString .) (list "deepseek_r1" "deepseek_v3" "deepseek_v4" "deepseek_v41" "poolside_v1" "cohere_command3" "cohere_command4" "ernie45" "gemma4" "glm45" "glm47" "ling3" "openai_gptoss" "granite" "granite_thinking_parser" "hf" "beam" "holo2" "hunyuan_a13b" "hy_v3" "hy_v4" "kimi_k2" "kimi_k3" "k2_horizon" "mimo" "minicpmv" "minimax_m2" "minimax_m2_append_think" "minimax_m3" "mistral" "nemotron_v3" "olmo3" "plamo3" "muse" "muse_glimmer" "musespark" "qwen3" "ripple" "seed_oss" "step3" "step3p5" "step5" "inkling" "zaya")) }}
{{- fail "reasoning.parser is not a vLLM v0.35.0 --reasoning-parser" }}
{{- end }}
- --reasoning-parser={{ . }}
{{- end }}
{{- if .Values.tools.autoToolChoice }}
{{- if not .Values.tools.parser }}{{ fail "tools.autoToolChoice needs tools.parser (--tool-call-parser)" }}{{ end }}
- --enable-auto-tool-choice
{{- end }}
{{- with .Values.tools.parser }}
{{- /* vllm/tool_parsers/__init__.py:24-274 at v0.35.0 */}}
{{- if not (has (toString .) (list "dots" "deepseek_v3" "deepseek_v31" "deepseek_v32" "deepseek_v4" "deepseek_v41" "cohere_command3" "cohere_command4" "ernie45" "glm45" "glm47" "ling3" "granite" "granite4" "granite_toolcall_parser" "hermes" "hf" "beam" "poolside_v1" "hunyuan_a13b" "hy_v3" "hy_v4" "internlm" "lfm2" "kimi_k2" "kimi_k3" "k2_horizon" "llama3_json" "llama4_json" "llama4_pythonic" "longcat" "mimo" "minimax_m2" "minimax_m3" "minicpm5" "mistral" "olmo3" "plamo3" "muse" "muse_glimmer" "musespark" "openai" "phi4_mini_json" "pythonic" "qwen3_coder" "qwen3_json" "qwen3_xml" "ripple" "seed_oss" "step3" "step3p5" "step5" "inkling" "xlam" "gigachat3" "functiongemma" "gemma4" "apertus" "zaya" "zaya_xml")) }}
{{- fail "tools.parser is not a vLLM v0.35.0 --tool-call-parser" }}
{{- end }}
- --tool-call-parser={{ . }}
{{- end }}
{{- with .Values.multimodal.limitMmPerPrompt }}
{{- range $k, $v := . }}
{{- if not (has $k (list "image" "video" "audio")) }}{{ fail "multimodal.limitMmPerPrompt takes image, video and audio" }}{{ end }}
{{- end }}
- {{ printf "--limit-mm-per-prompt=%s" (toJson .) | quote }}
{{- end }}
{{- /* argparse accepts abbreviations and underscores: --enable-log- already means --enable-log-requests. */}}
{{- range $e.extraArgs }}
{{- if hasPrefix "--enable-log-" (replace "_" "-" (first (splitList "=" (toString .)))) }}
{{- fail "engine.extraArgs must not turn on --enable-log-requests: prompts are never logged" }}
{{- end }}
{{- end }}
{{- range $e.extraArgs }}
- {{ . | quote }}
{{- end }}
{{- end -}}

{{/* `sglang serve` (SGLang v1.0.0, OpenAI-compatible server). Flags checked against sglang/srt/arg_groups/fields/
(parallel, schedule, memory, model, serving, observability) and arg_groups/choices.py of the pinned release.
--context-length, --mem-fraction-static and --max-running-requests are passed only when the SGLang-specific value
(sglang.contextLength, sglang.memFractionStatic, sglang.maxRunningRequests) is set; otherwise SGLang computes them.
engine.gpuMemoryUtilization is not mapped: SGLang's fraction covers weights and KV pool only. */}}
{{- define "vllm.sglangArgs" -}}
{{- $e := .Values.engine -}}
{{- $s := .Values.sglang -}}
{{- $kv := ternary "fp8_e4m3" (toString $e.kvCacheDtype) (eq (toString $e.kvCacheDtype) "fp8") -}}
{{- if not (has $kv (list "auto" "fp8_e5m2" "fp8_e4m3" "mxfp8" "bf16" "bfloat16" "nvfp4" "fp4_mx_block16")) }}
{{- fail "engine.kvCacheDtype is not an SGLang v1.0.0 --kv-cache-dtype choice" }}
{{- end -}}
- {{ printf "--model-path=%s" (required "model.uri is required" .Values.model.uri) | quote }}
- --served-model-name={{ include "vllm.servedName" . }}
- --host=0.0.0.0
- --port={{ $e.port }}
- --tp-size={{ $e.tensorParallelSize }}
- --pp-size={{ $e.pipelineParallelSize }}
{{- with $s.contextLength }}
- --context-length={{ . }}
{{- end }}
{{- with $s.memFractionStatic }}
- --mem-fraction-static={{ . }}
{{- end }}
{{- with $s.maxRunningRequests }}
- --max-running-requests={{ . }}
{{- end }}
- --dtype={{ $e.dtype }}
- --kv-cache-dtype={{ $kv }}
{{- if $e.quantization }}
{{- if not (has (toString $e.quantization) (list "awq" "fp8" "mxfp8" "gptq" "gptq_marlin" "awq_marlin" "bitsandbytes" "gguf" "modelopt" "modelopt_fp8" "modelopt_fp4" "nvfp4_online" "modelopt_mixed" "petit_nvfp4" "w8a8_int8" "w8a8_fp8" "moe_wna16" "w4afp8" "mxfp4" "auto-round" "auto-round-int8" "compressed-tensors" "modelslim" "mxfp_w4a8" "quark" "quark_int4fp8_moe" "quark_mxfp4" "mlx_q4" "mlx_q8" "unquant" "humming")) }}
{{- fail "engine.quantization is not an SGLang v1.0.0 --quantization choice" }}
{{- end }}
- --quantization={{ $e.quantization }}
{{- end }}
{{- if not $e.prefixCaching }}
- --disable-radix-cache
{{- end }}
{{- if not $e.chunkedPrefill }}
- --chunked-prefill-size=-1
{{- end }}
- --enable-metrics
{{- /* --log-requests logs inputs and outputs; argparse accepts any unambiguous abbreviation of it. */}}
{{- range $e.extraArgs }}
{{- $f := replace "_" "-" (first (splitList "=" (toString .))) }}
{{- if or (hasPrefix "--log-req" $f) (hasPrefix "--enable-log-req" $f) }}
{{- fail "engine.extraArgs must not turn on request logging: prompts are never logged" }}
{{- end }}
{{- end }}
{{- range $e.extraArgs }}
- {{ . | quote }}
{{- end }}
{{- end -}}

{{- define "vllm.command" -}}
{{- if eq (include "vllm.runtime" .) "sglang" }}[sglang, serve]{{ else }}[vllm, serve]{{ end -}}
{{- end -}}

{{- define "vllm.image" -}}
{{- if eq (include "vllm.runtime" .) "sglang" -}}
"{{ .Values.sglang.image.repository }}:{{ .Values.sglang.image.tag }}"
{{- else -}}
"{{ .Values.image.repository }}:{{ .Values.image.tag }}"
{{- end -}}
{{- end -}}

{{- define "vllm.env" -}}
- name: HF_HUB_OFFLINE
  value: "1"
{{- if eq (include "vllm.runtime" .) "vllm" }}
- name: VLLM_NO_USAGE_STATS
  value: "1"
{{- end }}
{{- if and .Values.lora.enabled .Values.lora.runtimeUpdates }}
- name: VLLM_ALLOW_RUNTIME_LORA_UPDATING
  value: "True"
{{- end }}
{{- if .Values.streamer.enabled }}
- name: AWS_ENDPOINT_URL
  value: {{ .Values.streamer.s3Endpoint | quote }}
- name: RUNAI_STREAMER_S3_USE_VIRTUAL_ADDRESSING
  value: "0"
- name: AWS_EC2_METADATA_DISABLED
  value: "true"
{{- end }}
{{- if .Values.tracing.enabled }}
# Spans go to the node-local OpenTelemetry Collector agent (hostPort 4317): timings and token counts, no text.
- name: HOST_IP
  valueFrom:
    fieldRef: {fieldPath: status.hostIP}
- name: OTEL_SERVICE_NAME
  value: {{ include "vllm.fullname" . | quote }}
- name: OTEL_EXPORTER_OTLP_TRACES_PROTOCOL
  value: grpc
{{- end }}
{{- if .Values.disaggregation.enabled }}
- name: VLLM_NIXL_SIDE_CHANNEL_HOST
  valueFrom:
    fieldRef: {fieldPath: status.podIP}
- name: VLLM_NIXL_SIDE_CHANNEL_PORT
  value: {{ .Values.disaggregation.sideChannelPort | quote }}
{{- end }}
{{- end -}}

{{- define "vllm.ports" -}}
ports:
  - {name: http, containerPort: {{ .Values.engine.port }}}
  {{- if .Values.disaggregation.enabled }}
  - {name: nixl, containerPort: {{ .Values.disaggregation.sideChannelPort }}}
  {{- end }}
{{- end -}}

{{- define "vllm.envFrom" -}}
{{- if .Values.streamer.enabled }}
envFrom:
  - secretRef:
      name: {{ .Values.streamer.credentialsSecret }}
{{- end }}
{{- end -}}

{{- define "vllm.resources" -}}
resources:
  limits:
    {{- toYaml .Values.resources.limits | nindent 4 }}
    nvidia.com/gpu: {{ .Values.gpu.count | quote }}
    {{- if .Values.disaggregation.enabled }}
    {{ .Values.disaggregation.rdma.resourceName }}: "1"
    {{- end }}
  requests:
    {{- toYaml .Values.resources.requests | nindent 4 }}
    nvidia.com/gpu: {{ .Values.gpu.count | quote }}
    {{- if .Values.disaggregation.enabled }}
    {{ .Values.disaggregation.rdma.resourceName }}: "1"
    {{- end }}
{{- end -}}

{{- define "vllm.securityContext" -}}
securityContext:
  allowPrivilegeEscalation: false
  capabilities:
    drop: [ALL]
    {{- if .Values.disaggregation.enabled }}
    # NIXL/UCX registers KV-cache memory with the RDMA NIC, which needs locked memory.
    add: [IPC_LOCK]
    {{- end }}
{{- end -}}

{{- define "vllm.volumeMounts" -}}
volumeMounts:
  - name: dshm
    mountPath: /dev/shm
{{- if .Values.storage.pvc }}
  - name: models
    mountPath: /models
    readOnly: true
{{- end }}
{{- end -}}

{{- define "vllm.volumes" -}}
volumes:
  - name: dshm
    emptyDir:
      medium: Memory
      sizeLimit: {{ .Values.shmSize }}
{{- if .Values.storage.pvc }}
  - name: models
    persistentVolumeClaim:
      claimName: {{ .Values.storage.pvc }}
      readOnly: true
{{- end }}
{{- end -}}

{{- define "vllm.scheduling" -}}
nodeSelector:
  nvidia.com/gpu.product: {{ .Values.gpu.product }}
  {{- with .Values.nodeSelector }}
  {{- toYaml . | nindent 2 }}
  {{- end }}
{{- with .Values.tolerations }}
tolerations:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- end -}}

{{/* Probes: model load can take minutes, so the startup probe allows up to 30 minutes before liveness applies. */}}
{{- define "vllm.probes" -}}
startupProbe:
  httpGet: {path: /health, port: http}
  periodSeconds: 10
  failureThreshold: 180
readinessProbe:
  httpGet: {path: /health, port: http}
  periodSeconds: 5
livenessProbe:
  httpGet: {path: /health, port: http}
  periodSeconds: 15
  failureThreshold: 4
{{- end -}}

{{/* Pod template for single-node replicas (Deployment and Rollout). */}}
{{- define "vllm.podTemplate" -}}
metadata:
  labels:
    {{- include "vllm.labels" . | nindent 4 }}
    {{- with .Values.podLabels }}
    {{- toYaml . | nindent 4 }}
    {{- end }}
    {{- if .Values.disaggregation.enabled }}
    llm-d.ai/role: {{ .Values.disaggregation.role }}
    {{- end }}
  {{- with .Values.podAnnotations }}
  annotations:
    {{- toYaml . | nindent 4 }}
  {{- end }}
spec:
  {{- include "vllm.scheduling" . | nindent 2 }}
  terminationGracePeriodSeconds: 120
  containers:
    - name: {{ include "vllm.runtime" . }}
      image: {{ include "vllm.image" . }}
      imagePullPolicy: {{ .Values.image.pullPolicy }}
      command: {{ include "vllm.command" . }}
      args:
        {{- include "vllm.args" . | nindent 8 }}
      env:
        {{- include "vllm.env" . | nindent 8 }}
      {{- include "vllm.envFrom" . | nindent 6 }}
      {{- include "vllm.ports" . | nindent 6 }}
      {{- include "vllm.probes" . | nindent 6 }}
      {{- include "vllm.resources" . | nindent 6 }}
      {{- include "vllm.securityContext" . | nindent 6 }}
      {{- include "vllm.volumeMounts" . | nindent 6 }}
  {{- include "vllm.volumes" . | nindent 2 }}
{{- end -}}

{{/* What the autoscaler and HTTPRoute point at. */}}
{{- define "vllm.scaleTarget" -}}
{{- if .Values.multiNode.enabled -}}
apiVersion: leaderworkerset.x-k8s.io/v1
kind: LeaderWorkerSet
{{- else if .Values.rollout.enabled -}}
apiVersion: argoproj.io/v1alpha1
kind: Rollout
{{- else -}}
apiVersion: apps/v1
kind: Deployment
{{- end }}
name: {{ include "vllm.fullname" . }}
{{- end -}}
