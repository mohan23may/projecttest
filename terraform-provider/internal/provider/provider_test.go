package provider

import (
	"context"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"testing"
	"time"

	"github.com/hashicorp/terraform-plugin-framework/provider"
	"github.com/hashicorp/terraform-plugin-framework/providerserver"
	"github.com/hashicorp/terraform-plugin-framework/resource"
	"github.com/hashicorp/terraform-plugin-go/tfprotov6"
	tfresource "github.com/hashicorp/terraform-plugin-testing/helper/resource"
	"github.com/hashicorp/terraform-plugin-testing/terraform"
)

// TestSchemasAreValid checks every resource and data source schema without a CLI binary.
func TestSchemasAreValid(t *testing.T) {
	ctx := context.Background()
	p := New("test")()
	var presp provider.SchemaResponse
	p.Schema(ctx, provider.SchemaRequest{}, &presp)
	if presp.Diagnostics.HasError() {
		t.Fatal(presp.Diagnostics)
	}
	for _, f := range p.Resources(ctx) {
		var resp resource.SchemaResponse
		f().Schema(ctx, resource.SchemaRequest{}, &resp)
		if resp.Diagnostics.HasError() {
			t.Fatal(resp.Diagnostics)
		}
		if diags := resp.Schema.ValidateImplementation(ctx); diags.HasError() {
			t.Fatal(diags)
		}
	}
	if got := len(p.DataSources(ctx)); got != 3 {
		t.Fatalf("data sources: %d", got)
	}
}

// tofuPath finds an OpenTofu (or Terraform) binary for the plan/apply tests; they are skipped without one.
func tofuPath(t *testing.T) string {
	if p := os.Getenv("TF_ACC_TERRAFORM_PATH"); p != "" {
		return p
	}
	for _, name := range []string{"tofu", "terraform"} {
		if p, err := exec.LookPath(name); err == nil {
			return p
		}
	}
	if gp := os.Getenv("GOPATH"); gp != "" {
		if p := filepath.Join(gp, "bin", "tofu"); fileExists(p) {
			return p
		}
	}
	t.Skip("no tofu or terraform binary: plan/apply tests skipped")
	return ""
}

func fileExists(p string) bool { _, err := os.Stat(p); return err == nil }

func factories(f *fakeAPI) map[string]func() (tfprotov6.ProviderServer, error) {
	return map[string]func() (tfprotov6.ProviderServer, error){
		"aicloud": providerserver.NewProtocol6WithError(&aicloudProvider{version: "test", pollInterval: 10 * time.Millisecond}),
	}
}

func setupCLI(t *testing.T, f *fakeAPI) {
	bin := tofuPath(t)
	t.Setenv("TF_ACC_TERRAFORM_PATH", bin)
	if filepath.Base(bin) == "tofu" {
		t.Setenv("TF_ACC_PROVIDER_HOST", "registry.opentofu.org") // the address tofu resolves `aicloud` to
	}
	t.Setenv("AICLOUD_API_URL", f.srv.URL)
	t.Setenv("AICLOUD_TOKEN", fakeToken)
}

const fullConfig = `
data "aicloud_organisation_cluster" "shared" { name = "shared-serve" }

resource "aicloud_project" "demo" {
  name       = "tf-demo"
  gpu_quota  = 16
  services   = %s
  cluster_id = data.aicloud_organisation_cluster.shared.id
}

data "aicloud_model" "llm" {
  project_id = aicloud_project.demo.id
  name       = %q
}

resource "aicloud_endpoint" "chat" {
  project_id       = aicloud_project.demo.id
  name             = "chat"
  gpu_type         = "H200"
  model_version_id = data.aicloud_model.llm.latest_version_id
}

resource "aicloud_api_key" "app" {
  project_id = aicloud_project.demo.id
  name       = "app"
}

resource "aicloud_bare_metal_allocation" "box" {
  project_id = aicloud_project.demo.id
  name       = "box"
  gpu_type   = "H200"
  nodes      = 1
}

resource "aicloud_cluster" "k8s" {
  project_id = aicloud_project.demo.id
  name       = "k1"
  shape      = "k8s-h200-small"
  nodes      = %d
}

data "aicloud_catalogue_skus" "k8s" { product = "managed_kubernetes" }

output "sku_ids" { value = join(",", [for s in data.aicloud_catalogue_skus.k8s.skus : s.id]) }
`

func config(services string, model string, nodes int) string {
	return fmt.Sprintf(fullConfig, services, model, nodes)
}

// TestFullDeploymentAgainstFakeAPI drives plan/apply/update/destroy through the real CLI binary against an httptest
// server that mimics the API (C.10 done-when, unit level; the acceptance run uses the real API).
func TestFullDeploymentAgainstFakeAPI(t *testing.T) {
	f := newFakeAPI()
	defer f.srv.Close()
	setupCLI(t, f)
	services := `["inference", "models", "bare_metal", "k8s"]`
	tfresource.UnitTest(t, tfresource.TestCase{
		ProtoV6ProviderFactories: factories(f),
		Steps: []tfresource.TestStep{
			{
				Config: config(services, "llama-3.1-8b-instruct", 1),
				Check: tfresource.ComposeAggregateTestCheckFunc(
					tfresource.TestCheckResourceAttr("aicloud_project.demo", "status", "active"),
					tfresource.TestCheckResourceAttr("aicloud_project.demo", "cluster_id", "org-cluster-1"),
					tfresource.TestCheckResourceAttr("aicloud_endpoint.chat", "status", "ready"),
					tfresource.TestCheckResourceAttr("aicloud_endpoint.chat", "model_version_id", "mv-llama"), // found on page 2
					tfresource.TestCheckResourceAttr("aicloud_endpoint.chat", "model", "tf-demo/chat"),
					tfresource.TestCheckResourceAttr("aicloud_api_key.app", "secret", "sk-test-abcdwxyz"),
					tfresource.TestCheckResourceAttr("aicloud_api_key.app", "scopes.0", "inference"),
					tfresource.TestCheckResourceAttr("aicloud_bare_metal_allocation.box", "gpus", "8"),
					tfresource.TestCheckResourceAttr("aicloud_bare_metal_allocation.box", "image_id", "img-hardened"),
					tfresource.TestCheckResourceAttr("aicloud_cluster.k8s", "status", "ready"), // waited for
					tfresource.TestCheckResourceAttr("aicloud_cluster.k8s", "version", "1.32"),
					tfresource.TestCheckResourceAttr("data.aicloud_catalogue_skus.k8s", "skus.#", "1"),
					tfresource.TestCheckOutput("sku_ids", "k8s-h200-node"),
				),
			},
			{
				// In-place changes: services (PUT), a new model version (redeploy), cluster scale. Keys and allocations stay.
				Config: config(`["inference", "models", "bare_metal", "k8s", "serverless"]`, "gpt-oss-20b", 2),
				Check: tfresource.ComposeAggregateTestCheckFunc(
					tfresource.TestCheckTypeSetElemAttr("aicloud_project.demo", "services.*", "serverless"),
					tfresource.TestCheckResourceAttr("aicloud_endpoint.chat", "model_version_id", "mv-gpt"),
					tfresource.TestCheckResourceAttr("aicloud_cluster.k8s", "nodes", "2"),
					tfresource.TestCheckResourceAttr("aicloud_cluster.k8s", "gpus", "16"),
					func(*terraform.State) error {
						if n := f.count("keys", func(m map[string]any) bool { return true }); n != 1 {
							return fmt.Errorf("expected the key to be kept, have %d keys", n)
						}
						return nil
					},
				),
			},
			{
				ResourceName:            "aicloud_endpoint.chat",
				ImportState:             true,
				ImportStateIdFunc:       projectScopedID("aicloud_endpoint.chat"),
				ImportStateVerify:       true,
				ImportStateVerifyIgnore: []string{"model_version_id"},
			},
		},
		CheckDestroy: func(*terraform.State) error {
			live := func(m map[string]any) bool {
				return m["status"] != "deleted" && m["status"] != "released" && m["revoked_at"] == nil
			}
			for _, kind := range []string{"endpoints", "keys", "metal", "clusters"} {
				if n := f.count(kind, live); n != 0 {
					return fmt.Errorf("%d %s left after destroy", n, kind)
				}
			}
			return nil
		},
	})
}

func projectScopedID(name string) func(*terraform.State) (string, error) {
	return func(s *terraform.State) (string, error) {
		rs := s.RootModule().Resources[name]
		return rs.Primary.Attributes["project_id"] + "/" + rs.Primary.ID, nil
	}
}

// TestAPIErrorsSurfaceAsDiagnostics: the error envelope's code and message reach the user.
func TestAPIErrorsSurfaceAsDiagnostics(t *testing.T) {
	f := newFakeAPI()
	defer f.srv.Close()
	setupCLI(t, f)
	tfresource.UnitTest(t, tfresource.TestCase{
		ProtoV6ProviderFactories: factories(f),
		Steps: []tfresource.TestStep{
			{
				Config: `
resource "aicloud_project" "p" {
  name     = "no-cluster"
  services = ["inference"]
}
resource "aicloud_endpoint" "e" {
  project_id = aicloud_project.p.id
  name       = "chat"
  gpu_type   = "H200"
}`,
				ExpectError: regexp.MustCompile(`409 no_cluster: Dedicated and batch endpoints need a cluster`),
			},
			{
				Config: `
resource "aicloud_project" "p" {
  name     = "no-cluster"
  services = ["inference"]
}
resource "aicloud_cluster" "c" {
  project_id = aicloud_project.p.id
  name       = "c1"
  shape      = "huge"
}`,
				ExpectError: regexp.MustCompile(`422 invalid_request: Unknown cluster shape`),
			},
		},
	})
}
