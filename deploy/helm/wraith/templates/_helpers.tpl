{{- define "wraith.name" -}}wraith{{- end -}}
{{- define "wraith.fullname" -}}{{ include "wraith.name" . }}{{- end -}}
{{- define "wraith.image" -}}
{{- $root := index . 0 -}}{{- $repo := index . 1 -}}
{{- printf "%s/%s:%s" $root.Values.image.registry $repo $root.Values.image.tag -}}
{{- end -}}
{{- define "wraith.labels" -}}
app.kubernetes.io/name: {{ include "wraith.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}
