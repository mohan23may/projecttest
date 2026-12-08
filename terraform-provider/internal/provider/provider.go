// Package provider is the OpenTofu/Terraform provider for the platform's public API v1 (programme work package
// C.10: "done when a customer automates a full deployment from code").
package provider

import (
	"context"
	"os"
	"time"

	"github.com/hashicorp/terraform-plugin-framework/datasource"
	"github.com/hashicorp/terraform-plugin-framework/provider"
	"github.com/hashicorp/terraform-plugin-framework/provider/schema"
	"github.com/hashicorp/terraform-plugin-framework/resource"
	"github.com/hashicorp/terraform-plugin-framework/types"

	"example.com/aicloud/terraform-provider-aicloud/internal/client"
)

// Address is the provider's registry address. Local builds are used through dev_overrides (docs/developer/provider.md).
const Address = "registry.opentofu.org/example/aicloud"

type aicloudProvider struct {
	version string
	// pollInterval overrides the client's poll interval (tests).
	pollInterval time.Duration
}

type providerModel struct {
	APIURL types.String `tfsdk:"api_url"`
	Token  types.String `tfsdk:"token"`
}

// New returns the provider factory used by main and by tests.
func New(version string) func() provider.Provider {
	return func() provider.Provider { return &aicloudProvider{version: version} }
}

func (p *aicloudProvider) Metadata(_ context.Context, _ provider.MetadataRequest, resp *provider.MetadataResponse) {
	resp.TypeName = "aicloud"
	resp.Version = p.version
}

func (p *aicloudProvider) Schema(_ context.Context, _ provider.SchemaRequest, resp *provider.SchemaResponse) {
	resp.Schema = schema.Schema{
		Description: "Manages projects, inference endpoints, API keys, bare-metal allocations and clusters through the public API v1.",
		Attributes: map[string]schema.Attribute{
			"api_url": schema.StringAttribute{Optional: true,
				Description: "API base URL, without /v1. Default: AICLOUD_API_URL, then http://localhost:8000."},
			"token": schema.StringAttribute{Optional: true, Sensitive: true,
				Description: "Console token (OIDC access token; dev:<email> only on a development API). Default: AICLOUD_TOKEN. Prefer the environment variable so the token stays out of configuration."},
		},
	}
}

func (p *aicloudProvider) Configure(ctx context.Context, req provider.ConfigureRequest, resp *provider.ConfigureResponse) {
	var cfg providerModel
	resp.Diagnostics.Append(req.Config.Get(ctx, &cfg)...)
	if resp.Diagnostics.HasError() {
		return
	}
	url := os.Getenv("AICLOUD_API_URL")
	if !cfg.APIURL.IsNull() && !cfg.APIURL.IsUnknown() {
		url = cfg.APIURL.ValueString()
	}
	if url == "" {
		url = "http://localhost:8000"
	}
	token := os.Getenv("AICLOUD_TOKEN")
	if !cfg.Token.IsNull() && !cfg.Token.IsUnknown() {
		token = cfg.Token.ValueString()
	}
	if token == "" {
		resp.Diagnostics.AddError("Missing token", "Set AICLOUD_TOKEN or the provider's token argument.")
		return
	}
	c := client.New(url, token)
	if p.pollInterval > 0 {
		c.PollInterval = p.pollInterval
	}
	resp.ResourceData = c
	resp.DataSourceData = c
}

func (p *aicloudProvider) Resources(_ context.Context) []func() resource.Resource {
	return []func() resource.Resource{
		NewProjectResource, NewEndpointResource, NewAPIKeyResource, NewBareMetalResource, NewClusterResource,
	}
}

func (p *aicloudProvider) DataSources(_ context.Context) []func() datasource.DataSource {
	return []func() datasource.DataSource{NewCatalogueSKUsDataSource, NewModelDataSource, NewOrgClusterDataSource}
}

// clientFrom extracts the configured client in a resource or data source Configure call.
func clientFrom(data any, add func(string, string)) *client.Client {
	if data == nil {
		return nil // provider not configured yet (validation)
	}
	c, ok := data.(*client.Client)
	if !ok {
		add("Unexpected provider data", "expected *client.Client")
	}
	return c
}

// apiError adds an API error as a diagnostic with a readable summary.
func apiError(add func(string, string), action string, err error) {
	add("Error "+action, err.Error())
}

func strOrNull(s *string) types.String {
	if s == nil {
		return types.StringNull()
	}
	return types.StringValue(*s)
}
