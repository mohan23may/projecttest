{{/* Fails the render when the blueprint enables a component the catalogue does not know. */}}
{{- define "platform-apps.components" -}}
{{- $out := list -}}
{{- range $name := .Values.enabled -}}
{{- $c := index $.Values.components $name | default dict -}}
{{- if not $c -}}{{- fail (printf "blueprint enables unknown component %q" $name) -}}{{- end -}}
{{- if and $c.chart $c.path -}}{{- fail (printf "component %q sets both chart and path" $name) -}}{{- end -}}
{{- $el := dict "component" $name "namespace" $c.namespace -}}
{{- if $c.chart -}}
{{- $_ := set $el "chartRepo" $c.chart.repoURL -}}
{{- $_ := set $el "chart" $c.chart.name -}}
{{- $_ := set $el "version" (toString $c.chart.version) -}}
{{- $_ := set $el "path" "" -}}
{{- else -}}
{{- $_ := set $el "chart" "" -}}
{{- $_ := set $el "path" $c.path -}}
{{- end -}}
{{- $_ := set $el "valueFiles" ($c.valueFiles | default list) -}}
{{- $out = append $out $el -}}
{{- end -}}
{{- toYaml $out -}}
{{- end -}}
