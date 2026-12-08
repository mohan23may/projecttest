// appset-render expands the platform ApplicationSets into the Applications Argo CD would create, so they can be
// schema-checked and dry-run without an Argo CD controller (F.2 validation, scripts/validate-deploy.sh).
//
// It implements the subset of the ApplicationSet controller the platform uses: a matrix of a `clusters` generator
// (matchLabels) and a `list` generator, goTemplate with Sprig functions and missingkey=error, and templatePatch
// merged into the rendered template (maps merge, lists are replaced, as for Application objects in Argo CD).
//
// Usage: appset-render -clusters clusters.yaml < applicationsets.yaml > applications.yaml
package main

import (
	"bytes"
	"flag"
	"fmt"
	"io"
	"os"
	"sort"
	"strings"
	"text/template"

	"github.com/Masterminds/sprig/v3"
	"sigs.k8s.io/yaml"
)

type cluster struct {
	Name   string            `json:"name"`
	Server string            `json:"server"`
	Labels map[string]string `json:"labels"`
}

func main() {
	clustersPath := flag.String("clusters", "", "YAML list of {name, server, labels} standing in for Argo CD cluster secrets")
	flag.Parse()
	var clusters []cluster
	raw, err := os.ReadFile(*clustersPath)
	check(err)
	check(yaml.Unmarshal(raw, &clusters))

	in, err := io.ReadAll(os.Stdin)
	check(err)
	count := 0
	for _, doc := range strings.Split(string(in), "\n---") {
		var obj map[string]any
		check(yaml.Unmarshal([]byte(doc), &obj))
		if obj == nil || obj["kind"] != "ApplicationSet" {
			continue
		}
		for _, app := range expand(obj, clusters) {
			out, err := yaml.Marshal(app)
			check(err)
			fmt.Printf("---\n%s", out)
			count++
		}
	}
	fmt.Fprintf(os.Stderr, "appset-render: %d Applications\n", count)
}

func expand(appset map[string]any, clusters []cluster) []map[string]any {
	spec := appset["spec"].(map[string]any)
	if spec["goTemplate"] != true {
		fail("only goTemplate ApplicationSets are supported")
	}
	gens := spec["generators"].([]any)
	if len(gens) != 1 {
		fail("expected one matrix generator")
	}
	matrix := gens[0].(map[string]any)["matrix"].(map[string]any)["generators"].([]any)
	selector := dig(matrix[0], "clusters", "selector", "matchLabels").(map[string]any)
	elements := dig(matrix[1], "list", "elements").([]any)

	var apps []map[string]any
	for _, c := range clusters {
		if !matches(c.Labels, selector) {
			continue
		}
		for _, el := range elements {
			params := map[string]any{"name": c.Name, "server": c.Server, "nameNormalized": c.Name,
				"metadata": map[string]any{"labels": toAny(c.Labels)}}
			for k, v := range el.(map[string]any) {
				params[k] = v
			}
			tmpl := deepCopy(spec["template"]).(map[string]any)
			rendered := renderTree(tmpl, params).(map[string]any)
			if patch, ok := spec["templatePatch"].(string); ok {
				var p map[string]any
				check(yaml.Unmarshal([]byte(renderString(patch, params)), &p))
				rendered = merge(rendered, p).(map[string]any)
			}
			meta := rendered["metadata"].(map[string]any)
			meta["namespace"] = dig(appset, "metadata", "namespace")
			app := map[string]any{"apiVersion": "argoproj.io/v1alpha1", "kind": "Application",
				"metadata": meta, "spec": rendered["spec"]}
			apps = append(apps, app)
		}
	}
	sort.Slice(apps, func(i, j int) bool {
		return dig(apps[i], "metadata", "name").(string) < dig(apps[j], "metadata", "name").(string)
	})
	return apps
}

func renderString(text string, params map[string]any) string {
	t, err := template.New("t").Option("missingkey=error").Funcs(funcs()).Parse(text)
	check(err)
	var buf bytes.Buffer
	check(t.Execute(&buf, params))
	return buf.String()
}

// funcs is Sprig minus the functions the ApplicationSet controller removes.
func funcs() template.FuncMap {
	f := sprig.TxtFuncMap()
	for _, name := range []string{"env", "expandenv", "getHostByName"} {
		delete(f, name)
	}
	return f
}

func renderTree(v any, params map[string]any) any {
	switch t := v.(type) {
	case string:
		return renderString(t, params)
	case map[string]any:
		out := map[string]any{}
		for k, val := range t {
			out[renderString(k, params)] = renderTree(val, params)
		}
		return out
	case []any:
		out := make([]any, len(t))
		for i, val := range t {
			out[i] = renderTree(val, params)
		}
		return out
	default:
		return v
	}
}

// merge applies patch onto base: maps are merged key by key, everything else (lists included) is replaced.
func merge(base, patch any) any {
	bm, ok1 := base.(map[string]any)
	pm, ok2 := patch.(map[string]any)
	if !ok1 || !ok2 {
		return patch
	}
	for k, v := range pm {
		if existing, ok := bm[k]; ok {
			bm[k] = merge(existing, v)
		} else {
			bm[k] = v
		}
	}
	return bm
}

func matches(labels map[string]string, selector map[string]any) bool {
	for k, v := range selector {
		if labels[k] != fmt.Sprint(v) {
			return false
		}
	}
	return true
}

func dig(v any, keys ...string) any {
	for _, k := range keys {
		m, ok := v.(map[string]any)
		if !ok {
			fail("missing key " + k)
		}
		v = m[k]
	}
	return v
}

func deepCopy(v any) any {
	b, err := yaml.Marshal(v)
	check(err)
	var out any
	check(yaml.Unmarshal(b, &out))
	return out
}

func toAny(m map[string]string) map[string]any {
	out := map[string]any{}
	for k, v := range m {
		out[k] = v
	}
	return out
}

func check(err error) {
	if err != nil {
		fail(err.Error())
	}
}

func fail(msg string) {
	fmt.Fprintln(os.Stderr, "appset-render:", msg)
	os.Exit(1)
}
