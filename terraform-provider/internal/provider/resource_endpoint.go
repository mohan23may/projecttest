package provider

import (
	"context"
	"net/http"
	"strings"

	"github.com/hashicorp/terraform-plugin-framework/path"
	"github.com/hashicorp/terraform-plugin-framework/resource"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/int64default"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/int64planmodifier"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/planmodifier"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/stringdefault"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/stringplanmodifier"
	"github.com/hashicorp/terraform-plugin-framework/types"

	"example.com/aicloud/terraform-provider-aicloud/internal/client"
)

// endpointResource manages an inference endpoint (POST /v1/endpoints) and the model version it serves
// (POST /v1/endpoints/{id}/deploy, strategy replace). Changing model_version_id redeploys in place.
type endpointResource struct{ c *client.Client }

type endpointModel struct {
	ID             types.String `tfsdk:"id"`
	ProjectID      types.String `tfsdk:"project_id"`
	Name           types.String `tfsdk:"name"`
	Type           types.String `tfsdk:"type"`
	GPUType        types.String `tfsdk:"gpu_type"`
	GPUsPerReplica types.Int64  `tfsdk:"gpus_per_replica"`
	MinReplicas    types.Int64  `tfsdk:"min_replicas"`
	MaxReplicas    types.Int64  `tfsdk:"max_replicas"`
	Engine         types.String `tfsdk:"engine"`
	ModelVersionID types.String `tfsdk:"model_version_id"`
	Status         types.String `tfsdk:"status"`
	URL            types.String `tfsdk:"url"`
	Model          types.String `tfsdk:"model"`
}

func NewEndpointResource() resource.Resource { return &endpointResource{} }

func (r *endpointResource) Metadata(_ context.Context, req resource.MetadataRequest, resp *resource.MetadataResponse) {
	resp.TypeName = req.ProviderTypeName + "_endpoint"
}

func (r *endpointResource) Schema(_ context.Context, _ resource.SchemaRequest, resp *resource.SchemaResponse) {
	rs := []planmodifier.String{stringplanmodifier.RequiresReplace()}
	ri := []planmodifier.Int64{int64planmodifier.RequiresReplace()}
	keep := []planmodifier.String{stringplanmodifier.UseStateForUnknown()}
	resp.Schema = schema.Schema{
		Description: "An inference endpoint, optionally serving a model version (deployed with the replace strategy).",
		Attributes: map[string]schema.Attribute{
			"id":         schema.StringAttribute{Computed: true, PlanModifiers: keep},
			"project_id": schema.StringAttribute{Required: true, PlanModifiers: rs},
			"name":       schema.StringAttribute{Required: true, PlanModifiers: rs},
			"type": schema.StringAttribute{Optional: true, Computed: true, Default: stringdefault.StaticString("dedicated"),
				PlanModifiers: rs, Description: "dedicated, serverless or batch."},
			"gpu_type": schema.StringAttribute{Optional: true, PlanModifiers: rs},
			"gpus_per_replica": schema.Int64Attribute{Optional: true, Computed: true, Default: int64default.StaticInt64(1),
				PlanModifiers: ri},
			"min_replicas": schema.Int64Attribute{Optional: true, Computed: true, Default: int64default.StaticInt64(1), PlanModifiers: ri},
			"max_replicas": schema.Int64Attribute{Optional: true, Computed: true, Default: int64default.StaticInt64(1), PlanModifiers: ri},
			"engine": schema.StringAttribute{Optional: true, Computed: true, Default: stringdefault.StaticString("vllm"),
				PlanModifiers: rs, Description: "vllm or nim."},
			"model_version_id": schema.StringAttribute{Optional: true,
				Description: "Model version to serve at 100 percent (see data source aicloud_model). Changing it redeploys."},
			"status": schema.StringAttribute{Computed: true},
			"url":    schema.StringAttribute{Computed: true, PlanModifiers: keep, Description: "OpenAI-compatible base URL."},
			"model":  schema.StringAttribute{Computed: true, PlanModifiers: keep, Description: "Model name clients send (project/endpoint)."},
		},
	}
}

func (r *endpointResource) Configure(_ context.Context, req resource.ConfigureRequest, resp *resource.ConfigureResponse) {
	r.c = clientFrom(req.ProviderData, resp.Diagnostics.AddError)
}

func (r *endpointResource) apply(e *client.Endpoint, m *endpointModel) {
	m.ID = types.StringValue(e.ID)
	m.ProjectID = types.StringValue(e.ProjectID)
	m.Name = types.StringValue(e.Name)
	m.Type = types.StringValue(e.Type)
	m.GPUType = strOrNull(e.GPUType)
	m.GPUsPerReplica = types.Int64Value(e.GPUsPerReplica)
	m.MinReplicas = types.Int64Value(e.MinReplicas)
	m.MaxReplicas = types.Int64Value(e.MaxReplicas)
	m.Engine = types.StringValue(e.Engine)
	m.Status = types.StringValue(e.Status)
	m.URL = strOrNull(e.URL)
	m.Model = strOrNull(e.Model)
	// Track the served version only when this configuration manages it, so drift (another deploy) shows in plan.
	if !m.ModelVersionID.IsNull() {
		m.ModelVersionID = types.StringNull()
		for _, rt := range e.Routes {
			if rt.Role != "canary" {
				m.ModelVersionID = types.StringValue(rt.ModelVersionID)
			}
		}
	}
}

func (r *endpointResource) deploy(ctx context.Context, m *endpointModel) (*client.Endpoint, error) {
	var e client.Endpoint
	err := r.c.Do(ctx, http.MethodPost, "/endpoints/"+m.ID.ValueString()+"/deploy", client.ProjectQuery(m.ProjectID.ValueString()),
		map[string]string{"model_version_id": m.ModelVersionID.ValueString(), "strategy": "replace"}, &e)
	return &e, err
}

func (r *endpointResource) Create(ctx context.Context, req resource.CreateRequest, resp *resource.CreateResponse) {
	var m endpointModel
	resp.Diagnostics.Append(req.Plan.Get(ctx, &m)...)
	if resp.Diagnostics.HasError() {
		return
	}
	in := client.EndpointIn{Name: m.Name.ValueString(), Type: m.Type.ValueString(), GPUType: m.GPUType.ValueString(),
		GPUsPerReplica: m.GPUsPerReplica.ValueInt64(), MinReplicas: m.MinReplicas.ValueInt64(),
		MaxReplicas: m.MaxReplicas.ValueInt64(), Engine: m.Engine.ValueString()}
	var e client.Endpoint
	if err := r.c.Do(ctx, http.MethodPost, "/endpoints", client.ProjectQuery(m.ProjectID.ValueString()), in, &e); err != nil {
		apiError(resp.Diagnostics.AddError, "creating endpoint", err)
		return
	}
	m.ID = types.StringValue(e.ID)
	if !m.ModelVersionID.IsNull() {
		deployed, err := r.deploy(ctx, &m)
		if err != nil {
			// Keep the endpoint in state so the next apply retries the deploy instead of leaking the endpoint.
			want := m.ModelVersionID
			m.ModelVersionID = types.StringNull()
			r.apply(&e, &m)
			resp.Diagnostics.Append(resp.State.Set(ctx, &m)...)
			apiError(resp.Diagnostics.AddError, "deploying model version "+want.ValueString(), err)
			return
		}
		e = *deployed
	}
	r.apply(&e, &m)
	resp.Diagnostics.Append(resp.State.Set(ctx, &m)...)
}

func (r *endpointResource) Read(ctx context.Context, req resource.ReadRequest, resp *resource.ReadResponse) {
	var m endpointModel
	resp.Diagnostics.Append(req.State.Get(ctx, &m)...)
	var e client.Endpoint
	err := r.c.Do(ctx, http.MethodGet, "/endpoints/"+m.ID.ValueString(), client.ProjectQuery(m.ProjectID.ValueString()), nil, &e)
	if client.IsNotFound(err) {
		resp.State.RemoveResource(ctx)
		return
	}
	if err != nil {
		apiError(resp.Diagnostics.AddError, "reading endpoint", err)
		return
	}
	r.apply(&e, &m)
	resp.Diagnostics.Append(resp.State.Set(ctx, &m)...)
}

func (r *endpointResource) Update(ctx context.Context, req resource.UpdateRequest, resp *resource.UpdateResponse) {
	var m endpointModel
	resp.Diagnostics.Append(req.Plan.Get(ctx, &m)...)
	if resp.Diagnostics.HasError() {
		return
	}
	var e *client.Endpoint
	var err error
	if m.ModelVersionID.IsNull() { // nothing to deploy; the API has no undeploy, so the served model stays
		e = &client.Endpoint{}
		err = r.c.Do(ctx, http.MethodGet, "/endpoints/"+m.ID.ValueString(), client.ProjectQuery(m.ProjectID.ValueString()), nil, e)
	} else {
		e, err = r.deploy(ctx, &m)
	}
	if err != nil {
		apiError(resp.Diagnostics.AddError, "deploying endpoint", err)
		return
	}
	r.apply(e, &m)
	resp.Diagnostics.Append(resp.State.Set(ctx, &m)...)
}

func (r *endpointResource) Delete(ctx context.Context, req resource.DeleteRequest, resp *resource.DeleteResponse) {
	var m endpointModel
	resp.Diagnostics.Append(req.State.Get(ctx, &m)...)
	err := r.c.Do(ctx, http.MethodDelete, "/endpoints/"+m.ID.ValueString(), client.ProjectQuery(m.ProjectID.ValueString()), nil, nil)
	if err != nil && !client.IsNotFound(err) {
		apiError(resp.Diagnostics.AddError, "deleting endpoint", err)
	}
}

// ImportState takes "<project_id>/<endpoint_id>".
func (r *endpointResource) ImportState(ctx context.Context, req resource.ImportStateRequest, resp *resource.ImportStateResponse) {
	importProjectScoped(ctx, req, resp)
}

func importProjectScoped(ctx context.Context, req resource.ImportStateRequest, resp *resource.ImportStateResponse) {
	parts := strings.SplitN(req.ID, "/", 2)
	if len(parts) != 2 || parts[0] == "" || parts[1] == "" {
		resp.Diagnostics.AddError("Bad import id", "Use <project_id>/<id>.")
		return
	}
	resp.Diagnostics.Append(resp.State.SetAttribute(ctx, path.Root("project_id"), parts[0])...)
	resp.Diagnostics.Append(resp.State.SetAttribute(ctx, path.Root("id"), parts[1])...)
}
