package provider

import (
	"context"
	"net/http"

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

// projectResource manages a project (POST /v1/projects). Services can change in place (PUT .../services). API v1 has
// no project deletion, so destroy only forgets the project and says so; `tofu import` adopts it again.
type projectResource struct{ c *client.Client }

type projectModel struct {
	ID            types.String `tfsdk:"id"`
	Name          types.String `tfsdk:"name"`
	Environment   types.String `tfsdk:"environment"`
	GPUQuota      types.Int64  `tfsdk:"gpu_quota"`
	MonthlyBudget types.Int64  `tfsdk:"monthly_budget"`
	Services      types.Set    `tfsdk:"services"`
	ClusterID     types.String `tfsdk:"cluster_id"`
	Status        types.String `tfsdk:"status"`
}

func NewProjectResource() resource.Resource { return &projectResource{} }

func (r *projectResource) Metadata(_ context.Context, req resource.MetadataRequest, resp *resource.MetadataResponse) {
	resp.TypeName = req.ProviderTypeName + "_project"
}

func (r *projectResource) Schema(_ context.Context, _ resource.SchemaRequest, resp *resource.SchemaResponse) {
	replace := []planmodifier.String{stringplanmodifier.RequiresReplace()}
	resp.Schema = schema.Schema{
		Description: "A project: the unit of access, quota and billing. Needs an organisation admin token. " +
			"Destroy removes the project from state only (API v1 has no project deletion).",
		Attributes: map[string]schema.Attribute{
			"id": schema.StringAttribute{Computed: true, PlanModifiers: []planmodifier.String{stringplanmodifier.UseStateForUnknown()}},
			"name": schema.StringAttribute{Required: true, PlanModifiers: replace,
				Description: "Lower-case letters, digits and hyphens; unique in the organisation."},
			"environment": schema.StringAttribute{Optional: true, Computed: true, Default: stringdefault.StaticString("development"),
				PlanModifiers: replace, Description: "production, development or sandbox."},
			"gpu_quota": schema.Int64Attribute{Optional: true, Computed: true, Default: int64default.StaticInt64(0),
				PlanModifiers: []planmodifier.Int64{int64planmodifier.RequiresReplace()}},
			"monthly_budget": schema.Int64Attribute{Optional: true,
				PlanModifiers: []planmodifier.Int64{int64planmodifier.RequiresReplace()}},
			"services": schema.SetAttribute{Required: true, ElementType: types.StringType,
				Description: "Service keys enabled in the project (for example inference, models, bare_metal, k8s)."},
			"cluster_id": schema.StringAttribute{Optional: true, PlanModifiers: replace,
				Description: "An organisation cluster to attach (see data source aicloud_organisation_cluster). Dedicated endpoints need one."},
			"status": schema.StringAttribute{Computed: true},
		},
	}
}

func (r *projectResource) Configure(_ context.Context, req resource.ConfigureRequest, resp *resource.ConfigureResponse) {
	r.c = clientFrom(req.ProviderData, resp.Diagnostics.AddError)
}

func (r *projectResource) apply(ctx context.Context, p *client.Project, m *projectModel) {
	m.ID = types.StringValue(p.ID)
	m.Name = types.StringValue(p.Name)
	m.Environment = types.StringValue(p.Environment)
	m.GPUQuota = types.Int64Value(p.GPUQuota)
	if p.MonthlyBudget != nil {
		m.MonthlyBudget = types.Int64Value(*p.MonthlyBudget)
	} else {
		m.MonthlyBudget = types.Int64Null()
	}
	m.Services, _ = types.SetValueFrom(ctx, types.StringType, p.Services)
	m.Status = types.StringValue(p.Status)
	// cluster_id stays as configured unless the configured cluster is no longer attached.
	if !m.ClusterID.IsNull() {
		found := false
		for _, c := range p.Clusters {
			found = found || c.ID == m.ClusterID.ValueString()
		}
		if !found {
			m.ClusterID = types.StringNull()
		}
	}
}

func (r *projectResource) Create(ctx context.Context, req resource.CreateRequest, resp *resource.CreateResponse) {
	var m projectModel
	resp.Diagnostics.Append(req.Plan.Get(ctx, &m)...)
	if resp.Diagnostics.HasError() {
		return
	}
	in := client.ProjectIn{Name: m.Name.ValueString(), Environment: m.Environment.ValueString(),
		GPUQuota: m.GPUQuota.ValueInt64(), ClusterID: m.ClusterID.ValueString()}
	if !m.MonthlyBudget.IsNull() {
		v := m.MonthlyBudget.ValueInt64()
		in.MonthlyBudget = &v
	}
	resp.Diagnostics.Append(m.Services.ElementsAs(ctx, &in.Services, false)...)
	var p client.Project
	if err := r.c.Do(ctx, http.MethodPost, "/projects", nil, in, &p); err != nil {
		apiError(resp.Diagnostics.AddError, "creating project", err)
		return
	}
	r.apply(ctx, &p, &m)
	resp.Diagnostics.Append(resp.State.Set(ctx, &m)...)
}

func (r *projectResource) Read(ctx context.Context, req resource.ReadRequest, resp *resource.ReadResponse) {
	var m projectModel
	resp.Diagnostics.Append(req.State.Get(ctx, &m)...)
	var p client.Project
	err := r.c.Do(ctx, http.MethodGet, "/projects/"+m.ID.ValueString(), nil, nil, &p)
	if client.IsNotFound(err) {
		resp.State.RemoveResource(ctx)
		return
	}
	if err != nil {
		apiError(resp.Diagnostics.AddError, "reading project", err)
		return
	}
	r.apply(ctx, &p, &m)
	resp.Diagnostics.Append(resp.State.Set(ctx, &m)...)
}

func (r *projectResource) Update(ctx context.Context, req resource.UpdateRequest, resp *resource.UpdateResponse) {
	var m projectModel
	resp.Diagnostics.Append(req.Plan.Get(ctx, &m)...)
	var services []string
	resp.Diagnostics.Append(m.Services.ElementsAs(ctx, &services, false)...)
	if resp.Diagnostics.HasError() {
		return
	}
	var p client.Project
	if err := r.c.Do(ctx, http.MethodPut, "/projects/"+m.ID.ValueString()+"/services", nil,
		map[string][]string{"services": services}, &p); err != nil {
		apiError(resp.Diagnostics.AddError, "updating project services", err)
		return
	}
	r.apply(ctx, &p, &m)
	resp.Diagnostics.Append(resp.State.Set(ctx, &m)...)
}

func (r *projectResource) Delete(ctx context.Context, _ resource.DeleteRequest, resp *resource.DeleteResponse) {
	resp.Diagnostics.AddWarning("Project kept",
		"API v1 has no project deletion: the project was removed from state but still exists. Its endpoints, keys, "+
			"allocations and clusters managed in this configuration were destroyed. Use `tofu import` to manage it again.")
}

func (r *projectResource) ImportState(ctx context.Context, req resource.ImportStateRequest, resp *resource.ImportStateResponse) {
	resource.ImportStatePassthroughID(ctx, path.Root("id"), req, resp)
}
