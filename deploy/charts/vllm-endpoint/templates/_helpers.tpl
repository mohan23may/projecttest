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

{{/* Arguments to `vllm serve` (vLLM v0.35), one per line, shared by the Deployment, Rollout and both LeaderWorkerSet
templates. Flags checked against vllm/engine/arg_utils.py and vllm/entrypoints/common/cli_args.py of the pinned release. */}}
{{- define "vllm.args" -}}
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
- --dtype={{ $e.dtype }}
- --kv-cache-dtype={{ $e.kvCacheDtype }}
{{- if $e.quantization }}
- --quantization={{ $e.quantization }}
{{- end }}
{{- if $e.prefixCaching }}
- --enable-prefix-caching
{{- else }}
- --no-enable-prefix-caching
{{- end }}
{{- if $e.chunkedPrefill }}
- --enable-chunked-prefill
{{- else }}
- --no-enable-chunked-prefill
{{- end }}
{{- if .Values.lora.enabled }}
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
{{- if has "--enable-log-requests" $e.extraArgs }}
{{- fail "engine.extraArgs must not turn on --enable-log-requests: prompts are never logged" }}
{{- end }}
{{- range $e.extraArgs }}
- {{ . | quote }}
{{- end }}
{{- end -}}

{{- define "vllm.env" -}}
- name: VLLM_NO_USAGE_STATS
  value: "1"
- name: HF_HUB_OFFLINE
  value: "1"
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
  requests:
    {{- toYaml .Values.resources.requests | nindent 4 }}
    nvidia.com/gpu: {{ .Values.gpu.count | quote }}
{{- end -}}

{{- define "vllm.securityContext" -}}
securityContext:
  allowPrivilegeEscalation: false
  capabilities:
    drop: [ALL]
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
  {{- with .Values.podAnnotations }}
  annotations:
    {{- toYaml . | nindent 4 }}
  {{- end }}
spec:
  {{- include "vllm.scheduling" . | nindent 2 }}
  terminationGracePeriodSeconds: 120
  containers:
    - name: vllm
      image: "{{ .Values.image.repository }}:{{ .Values.image.tag }}"
      imagePullPolicy: {{ .Values.image.pullPolicy }}
      command: [vllm, serve]
      args:
        {{- include "vllm.args" . | nindent 8 }}
      env:
        {{- include "vllm.env" . | nindent 8 }}
      {{- include "vllm.envFrom" . | nindent 6 }}
      ports:
        - {name: http, containerPort: {{ .Values.engine.port }}}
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
