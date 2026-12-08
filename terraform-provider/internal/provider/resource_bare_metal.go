package provider

import (
	"context"
	"net/http"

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

// bareMetalResource manages a bare-metal allocation of whole GPU servers (POST /v1/bare-metal). Destroy releases it;
// the hosts then go through sanitisation before another tenant can have them.
type bareMetalResource struct{ c *client.Client }

type bareMetalModel struct {
	ID         types.String `tfsdk:"id"`
	ProjectID  types.String `tfsdk:"project_id"`
	Name       types.String `tfsdk:"name"`
	GPUType    types.String `tfsdk:"gpu_type"`
	Nodes      types.Int64  `tfsdk:"nodes"`
	ImageID    types.String `tfsdk:"image_id"`
	Term       types.String `tfsdk:"term"`
	TermMonths types.Int64  `tfsdk:"term_months"`
	GPUs       types.Int64  `tfsdk:"gpus"`
	SKU        types.String `tfsdk:"sku"`
	Status     types.String `tfsdk:"status"`
	Acceptance types.String `tfsdk:"acceptance"`
}

func NewBareMetalResource() resource.Resource { return &bareMetalResource{} }

func (r *bareMetalResource) Metadata(_ context.Context, req resource.MetadataRequest, resp *resource.MetadataResponse) {
	resp.TypeName = req.ProviderTypeName + "_bare_metal_allocation"
}

func (r *bareMetalResource) Schema(_ context.Context, _ resource.SchemaRequest, resp *resource.SchemaResponse) {
	rs := []planmodifier.String{stringplanmodifier.RequiresReplace()}
	ri := []planmodifier.Int64{int64planmodifier.RequiresReplace()}
	keep := []planmodifier.String{stringplanmodifier.UseStateForUnknown()}
	resp.Schema = schema.Schema{
		Description: "Whole 8-GPU servers for a project. Every node counts 8 GPUs against the project quota. Destroy releases the servers.",
		Attributes: map[string]schema.Attribute{
			"id":         schema.StringAttribute{Computed: true, PlanModifiers: keep},
			"project_id": schema.StringAttribute{Required: true, PlanModifiers: rs},
			"name":       schema.StringAttribute{Required: true, PlanModifiers: rs},
			"gpu_type":   schema.StringAttribute{Required: true, PlanModifiers: rs, Description: "H200, H100 or B200."},
			"nodes":      schema.Int64Attribute{Required: true, PlanModifiers: ri},
			"image_id": schema.StringAttribute{Optional: true, Computed: true,
				PlanModifiers: []planmodifier.String{stringplanmodifier.RequiresReplace(), stringplanmodifier.UseStateForUnknown()},
				Description:   "OS image; default the platform's hardened image."},
			"term": schema.StringAttribute{Optional: true, Computed: true, Default: stringdefault.StaticString("on_demand"),
				PlanModifiers: rs, Description: "on_demand, reserved or committed."},
			"term_months": schema.Int64Attribute{Optional: true, Computed: true, Default: int64default.StaticInt64(0), PlanModifiers: ri},
			"gpus":        schema.Int64Attribute{Computed: true},
			"sku":         schema.StringAttribute{Computed: true, PlanModifiers: keep},
			"status":      schema.StringAttribute{Computed: true},
			"acceptance":  schema.StringAttribute{Computed: true},
		},
	}
}

func (r *bareMetalResource) Configure(_ context.Context, req resource.ConfigureRequest, resp *resource.ConfigureResponse) {
	r.c = clientFrom(req.ProviderData, resp.Diagnostics.AddError)
}

func applyBareMetal(a *client.BareMetal, m *bareMetalModel) {
	m.ID, m.Name, m.GPUType = types.StringValue(a.ID), types.StringValue(a.Name), types.StringValue(a.GPUType)
	m.Nodes, m.GPUs = types.Int64Value(a.Nodes), types.Int64Value(a.GPUs)
	m.ImageID, m.Term, m.TermMonths = types.StringValue(a.ImageID), types.StringValue(a.Term), types.Int64Value(a.TermMonths)
	m.SKU, m.Status, m.Acceptance = types.StringValue(a.SKU), types.StringValue(a.Status), types.StringValue(a.Acceptance)
}

func (r *bareMetalResource) Create(ctx context.Context, req resource.CreateRequest, resp *resource.CreateResponse) {
	var m bareMetalModel
	resp.Diagnostics.Append(req.Plan.Get(ctx, &m)...)
	if resp.Diagnostics.HasError() {
		return
	}
	in := client.BareMetalIn{Name: m.Name.ValueString(), GPUType: m.GPUType.ValueString(), Nodes: m.Nodes.ValueInt64(),
		Term: m.Term.ValueString(), TermMonths: m.TermMonths.ValueInt64()}
	if !m.ImageID.IsUnknown() && !m.ImageID.IsNull() {
		in.ImageID = m.ImageID.ValueString()
	}
	var a client.BareMetal
	if err := r.c.Do(ctx, http.MethodPost, "/bare-metal", client.ProjectQuery(m.ProjectID.ValueString()), in, &a); err != nil {
		apiError(resp.Diagnostics.AddError, "ordering bare metal", err)
		return
	}
	applyBareMetal(&a, &m)
	resp.Diagnostics.Append(resp.State.Set(ctx, &m)...)
}

func (r *bareMetalResource) Read(ctx context.Context, req resource.ReadRequest, resp *resource.ReadResponse) {
	var m bareMetalModel
	resp.Diagnostics.Append(req.State.Get(ctx, &m)...)
	var a client.BareMetal
	err := r.c.Do(ctx, http.MethodGet, "/bare-metal/"+m.ID.ValueString(), client.ProjectQuery(m.ProjectID.ValueString()), nil, &a)
	if client.IsNotFound(err) || (err == nil && a.Status == "released") {
		resp.State.RemoveResource(ctx)
		return
	}
	if err != nil {
		apiError(resp.Diagnostics.AddError, "reading bare-metal allocation", err)
		return
	}
	applyBareMetal(&a, &m)
	resp.Diagnostics.Append(resp.State.Set(ctx, &m)...)
}

func (r *bareMetalResource) Update(_ context.Context, _ resource.UpdateRequest, resp *resource.UpdateResponse) {
	resp.Diagnostics.AddError("Not supported", "Every bare-metal attribute forces a new allocation.")
}

func (r *bareMetalResource) Delete(ctx context.Context, req resource.DeleteRequest, resp *resource.DeleteResponse) {
	var m bareMetalModel
	resp.Diagnostics.Append(req.State.Get(ctx, &m)...)
	err := r.c.Do(ctx, http.MethodDelete, "/bare-metal/"+m.ID.ValueString(), client.ProjectQuery(m.ProjectID.ValueString()), nil, nil)
	if err != nil && !client.IsNotFound(err) {
		apiError(resp.Diagnostics.AddError, "releasing bare metal", err)
	}
}

// ImportState takes "<project_id>/<allocation_id>".
func (r *bareMetalResource) ImportState(ctx context.Context, req resource.ImportStateRequest, resp *resource.ImportStateResponse) {
	importProjectScoped(ctx, req, resp)
}
