package provider

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
)

// fakeAPI mimics the parts of the API v1 the provider uses, with the same paths, query parameters, status codes,
// pagination and error envelope ({"error": {"code", "message"}}). State is in memory. The real API is exercised by the
// acceptance run in examples/full-deployment (docs/developer/provider.md).
type fakeAPI struct {
	mu        sync.Mutex
	srv       *httptest.Server
	n         int
	projects  map[string]map[string]any
	endpoints map[string]map[string]any
	keys      map[string]map[string]any
	metal     map[string]map[string]any
	clusters  map[string]map[string]any
	// clusterPolls is how many GETs a new or changed cluster stays "provisioning" for.
	clusterPolls map[string]int
	calls        []string
}

const fakeToken = "dev:admin@harbourbank.test"

func newFakeAPI() *fakeAPI {
	f := &fakeAPI{projects: map[string]map[string]any{}, endpoints: map[string]map[string]any{},
		keys: map[string]map[string]any{}, metal: map[string]map[string]any{}, clusters: map[string]map[string]any{},
		clusterPolls: map[string]int{}}
	f.srv = httptest.NewServer(http.HandlerFunc(f.handle))
	return f
}

func (f *fakeAPI) id(prefix string) string { f.n++; return fmt.Sprintf("%s-%d", prefix, f.n) }

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	if v != nil {
		json.NewEncoder(w).Encode(v)
	}
}

func deny(w http.ResponseWriter, status int, code, msg string) {
	writeJSON(w, status, map[string]any{"error": map[string]string{"code": code, "message": msg}})
}

func (f *fakeAPI) handle(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.calls = append(f.calls, r.Method+" "+r.URL.Path)
	if r.Header.Get("Authorization") != "Bearer "+fakeToken {
		deny(w, 401, "unauthenticated", "Missing or invalid token")
		return
	}
	var body map[string]any
	if r.Body != nil {
		json.NewDecoder(r.Body).Decode(&body)
	}
	parts := strings.Split(strings.TrimPrefix(r.URL.Path, "/v1/"), "/")
	pid := r.URL.Query().Get("project_id")
	if pid != "" && f.projects[pid] == nil {
		deny(w, 404, "not_found", "Project not found")
		return
	}
	route := r.Method + " " + parts[0]
	if len(parts) > 1 {
		route += "/" + strings.Join(parts[1:], "/")
	}
	switch {
	case route == "GET clusters":
		writeJSON(w, 200, []map[string]any{{"id": "org-cluster-1", "name": "shared-serve", "type": "kubernetes",
			"gpu_type": "H200", "gpu_count": 4, "status": "ready"}})
	case route == "GET platform/catalogue":
		skus := []map[string]any{
			{"id": "k8s-h200-node", "product": "managed_kubernetes", "service_key": "k8s", "gpu_type": "H200", "unit": "GPU-hour",
				"pricing": "on_demand", "billing_sku": "gpu.H200.cluster", "regions": []string{"au-syd-1"}, "list_price": "3.50", "status": "active"},
			{"id": "mkt-vector-db", "product": "marketplace", "service_key": nil, "gpu_type": nil, "unit": "month",
				"pricing": "subscription", "billing_sku": "mkt.vector-db", "regions": []string{"au-syd-1", "au-mel-1"}, "list_price": "100.00", "status": "active"},
		}
		if p := r.URL.Query().Get("product"); p != "" {
			var kept []map[string]any
			for _, s := range skus {
				if s["product"] == p {
					kept = append(kept, s)
				}
			}
			skus = kept
		}
		writeJSON(w, 200, map[string]any{"version": "2026.12.1", "checksum": "abc", "currency": "AUD", "skus": skus})
	case route == "GET models":
		// Two pages, to exercise the cursor.
		if r.URL.Query().Get("cursor") == "" {
			writeJSON(w, 200, map[string]any{"items": []map[string]any{{"id": "m1", "name": "gpt-oss-20b", "source": "catalogue",
				"license": "Apache-2.0", "latest_version": map[string]any{"id": "mv-gpt", "version": 1, "stage": "approved"}}}, "next_cursor": "1"})
		} else {
			writeJSON(w, 200, map[string]any{"items": []map[string]any{{"id": "m2", "name": "llama-3.1-8b-instruct", "source": "catalogue",
				"license": "Llama 3.1", "latest_version": map[string]any{"id": "mv-llama", "version": 1, "stage": "approved"}}}, "next_cursor": nil})
		}
	case route == "POST projects":
		for _, p := range f.projects {
			if p["name"] == body["name"] {
				deny(w, 409, "already_exists", "A project with this name exists")
				return
			}
		}
		p := map[string]any{"id": f.id("proj"), "name": body["name"], "environment": or(body["environment"], "development"),
			"status": "active", "gpu_quota": body["gpu_quota"], "monthly_budget": body["monthly_budget"], "services": body["services"],
			"clusters": []map[string]any{}}
		if cid, ok := body["cluster_id"].(string); ok && cid != "" {
			p["clusters"] = []map[string]any{{"id": cid, "name": "shared-serve", "namespace": body["name"]}}
		}
		f.projects[p["id"].(string)] = p
		writeJSON(w, 201, p)
	case r.Method == "GET" && parts[0] == "projects" && len(parts) == 2:
		if p := f.projects[parts[1]]; p != nil {
			writeJSON(w, 200, p)
		} else {
			deny(w, 404, "not_found", "Project not found")
		}
	case r.Method == "PUT" && parts[0] == "projects" && len(parts) == 3 && parts[2] == "services":
		p := f.projects[parts[1]]
		p["services"] = body["services"]
		writeJSON(w, 200, p)
	case route == "POST endpoints":
		if len(f.projects[pid]["clusters"].([]map[string]any)) == 0 && body["type"] == "dedicated" {
			deny(w, 409, "no_cluster", "Dedicated and batch endpoints need a cluster attached to the project")
			return
		}
		e := map[string]any{"id": f.id("ep"), "project_id": pid, "name": body["name"], "type": body["type"], "gpu_type": body["gpu_type"],
			"gpus_per_replica": body["gpus_per_replica"], "min_replicas": body["min_replicas"], "max_replicas": body["max_replicas"],
			"engine": body["engine"], "routing": "direct", "status": "pending", "url": nil, "model": nil, "routes": []any{}}
		f.endpoints[e["id"].(string)] = e
		writeJSON(w, 201, e)
	case parts[0] == "endpoints" && len(parts) >= 2:
		e := f.endpoints[parts[1]]
		if e == nil || e["project_id"] != pid {
			deny(w, 404, "not_found", "Endpoint not found")
			return
		}
		switch {
		case r.Method == "GET":
			writeJSON(w, 200, e)
		case r.Method == "DELETE":
			delete(f.endpoints, parts[1])
			writeJSON(w, 204, nil)
		case len(parts) == 3 && parts[2] == "deploy":
			v := body["model_version_id"].(string)
			if !strings.HasPrefix(v, "mv-") {
				deny(w, 404, "not_found", "Model version not found")
				return
			}
			e["status"], e["url"] = "ready", "http://gateway.test/v1"
			e["model"] = f.projects[pid]["name"].(string) + "/" + e["name"].(string)
			e["routes"] = []map[string]any{{"model_version_id": v, "model_name": v, "traffic_percent": 100, "role": "stable"}}
			writeJSON(w, 200, e)
		}
	case route == "POST api-keys":
		k := map[string]any{"id": f.id("key"), "project_id": pid, "name": body["name"], "last_four": "wxyz", "scopes": body["scopes"],
			"created_at": "2026-12-08T00:00:00", "created_by": "admin@harbourbank.test", "revoked_at": nil}
		f.keys[k["id"].(string)] = k
		out := map[string]any{"secret": "sk-test-abcdwxyz"}
		for kk, v := range k {
			out[kk] = v
		}
		writeJSON(w, 201, out)
	case route == "GET api-keys":
		var items []map[string]any
		for _, k := range f.keys {
			if k["project_id"] == pid {
				items = append(items, k)
			}
		}
		writeJSON(w, 200, map[string]any{"items": items, "next_cursor": nil})
	case r.Method == "DELETE" && parts[0] == "api-keys":
		if k := f.keys[parts[1]]; k != nil {
			k["revoked_at"] = "2026-12-08T01:00:00"
		}
		writeJSON(w, 204, nil)
	case route == "POST bare-metal":
		nodes := int(body["nodes"].(float64))
		a := map[string]any{"id": f.id("bm"), "project_id": pid, "name": body["name"], "gpu_type": body["gpu_type"], "nodes": nodes,
			"gpus": nodes * 8, "sku": "node." + body["gpu_type"].(string) + ".bare_metal", "status": "allocated",
			"image_id": or(body["image_id"], "img-hardened"), "term": body["term"], "term_months": body["term_months"],
			"acceptance": "accepted"}
		f.metal[a["id"].(string)] = a
		writeJSON(w, 201, a)
	case parts[0] == "bare-metal" && len(parts) == 2:
		a := f.metal[parts[1]]
		if a == nil || a["project_id"] != pid {
			deny(w, 404, "not_found", "Allocation not found")
			return
		}
		if r.Method == "DELETE" {
			a["status"] = "released"
		}
		writeJSON(w, 200, a)
	case route == "POST platform/clusters":
		if body["shape"] != "k8s-h200-small" {
			deny(w, 422, "invalid_request", "Unknown cluster shape")
			return
		}
		nodes := 1
		if v, ok := body["nodes"].(float64); ok {
			nodes = int(v)
		}
		c := map[string]any{"id": f.id("cl"), "project_id": pid, "name": body["name"], "type": "kubernetes", "shape": body["shape"],
			"gpu_type": "H200", "nodes": nodes, "gpus": nodes * 8, "status": "provisioning", "version": or(body["version"], "1.32"),
			"region": or(body["region"], "au-syd-1")}
		f.clusters[c["id"].(string)] = c
		f.clusterPolls[c["id"].(string)] = 2
		writeJSON(w, 201, c)
	case parts[0] == "platform" && parts[1] == "clusters" && len(parts) >= 3:
		c := f.clusters[parts[2]]
		if c == nil || c["project_id"] != pid {
			deny(w, 404, "not_found", "Cluster not found")
			return
		}
		switch {
		case r.Method == "GET":
			if f.clusterPolls[parts[2]] > 0 {
				f.clusterPolls[parts[2]]--
				if f.clusterPolls[parts[2]] == 0 {
					c["status"] = "ready"
				}
			}
			writeJSON(w, 200, c)
		case r.Method == "DELETE":
			c["status"] = "deleted"
			writeJSON(w, 200, c)
		case c["status"] != "ready":
			deny(w, 409, "cluster_busy", "The cluster is busy")
		case parts[3] == "scale":
			n := int(body["nodes"].(float64))
			c["nodes"], c["gpus"], c["status"] = n, n*8, "scaling"
			f.clusterPolls[parts[2]] = 1
			writeJSON(w, 200, c)
		case parts[3] == "upgrade":
			c["version"], c["status"] = body["version"], "upgrading"
			f.clusterPolls[parts[2]] = 1
			writeJSON(w, 200, c)
		}
	default:
		deny(w, 404, "not_found", "No route "+route)
	}
}

func or(v any, d string) any {
	if s, ok := v.(string); ok && s != "" {
		return s
	}
	return d
}

func (f *fakeAPI) count(kind string, pred func(map[string]any) bool) int {
	f.mu.Lock()
	defer f.mu.Unlock()
	src := map[string]map[string]map[string]any{"endpoints": f.endpoints, "keys": f.keys, "metal": f.metal, "clusters": f.clusters}[kind]
	n := 0
	for _, v := range src {
		if pred(v) {
			n++
		}
	}
	return n
}
