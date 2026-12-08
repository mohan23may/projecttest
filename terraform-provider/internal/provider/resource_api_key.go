package provider

import (
	"context"
	"net/http"

	"github.com/hashicorp/terraform-plugin-framework/attr"
	"github.com/hashicorp/terraform-plugin-framework/resource"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/listdefault"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/listplanmodifier"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/planmodifier"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/stringplanmodifier"
	"github.com/hashicorp/terraform-plugin-framework/types"

	"example.com/aicloud/terraform-provider-aicloud/internal/client"
)

// apiKeyResource manages a project API key (POST /v1/api-keys). The API returns the secret once, in the create
// response; the provider keeps it in state, marked sensitive, because there is no other way to read it again.
// Protect the state file (encrypted backend) or read the secret once into a secret manager.
type apiKeyResource struct{ c *client.Client }

type apiKeyModel struct {
	ID        types.String `tfsdk:"id"`
	ProjectID types.String `tfsdk:"project_id"`
	Name      types.String `tfsdk:"name"`
	Scopes    types.List   `tfsdk:"scopes"`
	Secret    types.String `tfsdk:"secret"`
	LastFour  types.String `tfsdk:"last_four"`
	CreatedAt types.String `tfsdk:"created_at"`
}

func NewAPIKeyResource() resource.Resource { return &apiKeyResource{} }

func (r *apiKeyResource) Metadata(_ context.Context, req resource.MetadataRequest, resp *resource.MetadataResponse) {
	resp.TypeName = req.ProviderTypeName + "_api_key"
}

func (r *apiKeyResource) Schema(_ context.Context, _ resource.SchemaRequest, resp *resource.SchemaResponse) {
	rs := []planmodifier.String{stringplanmodifier.RequiresReplace()}
	keep := []planmodifier.String{stringplanmodifier.UseStateForUnknown()}
	resp.Schema = schema.Schema{
		Description: "A project API key for the inference data plane. Destroy revokes it. The secret is returned once by " +
			"the API and kept in state as a sensitive value.",
		Attributes: map[string]schema.Attribute{
			"id":         schema.StringAttribute{Computed: true, PlanModifiers: keep},
			"project_id": schema.StringAttribute{Required: true, PlanModifiers: rs},
			"name":       schema.StringAttribute{Required: true, PlanModifiers: rs},
			"scopes": schema.ListAttribute{Optional: true, Computed: true, ElementType: types.StringType,
				Default:       listdefault.StaticValue(types.ListValueMust(types.StringType, []attr.Value{types.StringValue("inference")})),
				PlanModifiers: []planmodifier.List{listplanmodifier.RequiresReplace()}},
			"secret": schema.StringAttribute{Computed: true, Sensitive: true, PlanModifiers: keep,
				Description: "The key. Shown once by the API; empty after import."},
			"last_four":  schema.StringAttribute{Computed: true, PlanModifiers: keep},
			"created_at": schema.StringAttribute{Computed: true, PlanModifiers: keep},
		},
	}
}

func (r *apiKeyResource) Configure(_ context.Context, req resource.ConfigureRequest, resp *resource.ConfigureResponse) {
	r.c = clientFrom(req.ProviderData, resp.Diagnostics.AddError)
}

func (r *apiKeyResource) Create(ctx context.Context, req resource.CreateRequest, resp *resource.CreateResponse) {
	var m apiKeyModel
	resp.Diagnostics.Append(req.Plan.Get(ctx, &m)...)
	var scopes []string
	resp.Diagnostics.Append(m.Scopes.ElementsAs(ctx, &scopes, false)...)
	if resp.Diagnostics.HasError() {
		return
	}
	var k client.APIKey
	err := r.c.Do(ctx, http.MethodPost, "/api-keys", client.ProjectQuery(m.ProjectID.ValueString()),
		map[string]any{"name": m.Name.ValueString(), "scopes": scopes}, &k)
	if err != nil {
		apiError(resp.Diagnostics.AddError, "creating API key", err)
		return
	}
	m.ID, m.Secret = types.StringValue(k.ID), types.StringValue(k.Secret)
	m.LastFour, m.CreatedAt = types.StringValue(k.LastFour), types.StringValue(k.CreatedAt)
	m.Scopes, _ = types.ListValueFrom(ctx, types.StringType, k.Scopes)
	resp.Diagnostics.Append(resp.State.Set(ctx, &m)...)
}

func (r *apiKeyResource) Read(ctx context.Context, req resource.ReadRequest, resp *resource.ReadResponse) {
	var m apiKeyModel
	resp.Diagnostics.Append(req.State.Get(ctx, &m)...)
	keys, err := client.List[client.APIKey](ctx, r.c, "/api-keys", client.ProjectQuery(m.ProjectID.ValueString()))
	if client.IsNotFound(err) {
		resp.State.RemoveResource(ctx)
		return
	}
	if err != nil {
		apiError(resp.Diagnostics.AddError, "reading API keys", err)
		return
	}
	for _, k := range keys {
		if k.ID == m.ID.ValueString() {
			if k.RevokedAt != nil { // revoked outside this configuration: plan a new key
				resp.State.RemoveResource(ctx)
				return
			}
			m.Name, m.LastFour, m.CreatedAt = types.StringValue(k.Name), types.StringValue(k.LastFour), types.StringValue(k.CreatedAt)
			m.Scopes, _ = types.ListValueFrom(ctx, types.StringType, k.Scopes)
			if m.Secret.IsNull() || m.Secret.IsUnknown() {
				m.Secret = types.StringValue("") // imported: the secret cannot be read back
			}
			resp.Diagnostics.Append(resp.State.Set(ctx, &m)...)
			return
		}
	}
	resp.State.RemoveResource(ctx)
}

func (r *apiKeyResource) Update(_ context.Context, _ resource.UpdateRequest, resp *resource.UpdateResponse) {
	resp.Diagnostics.AddError("Not supported", "Every API key attribute forces a new key.")
}

func (r *apiKeyResource) Delete(ctx context.Context, req resource.DeleteRequest, resp *resource.DeleteResponse) {
	var m apiKeyModel
	resp.Diagnostics.Append(req.State.Get(ctx, &m)...)
	err := r.c.Do(ctx, http.MethodDelete, "/api-keys/"+m.ID.ValueString(), client.ProjectQuery(m.ProjectID.ValueString()), nil, nil)
	if err != nil && !client.IsNotFound(err) {
		apiError(resp.Diagnostics.AddError, "revoking API key", err)
	}
}

// ImportState takes "<project_id>/<key_id>"; the secret is not recoverable.
func (r *apiKeyResource) ImportState(ctx context.Context, req resource.ImportStateRequest, resp *resource.ImportStateResponse) {
	importProjectScoped(ctx, req, resp)
}
