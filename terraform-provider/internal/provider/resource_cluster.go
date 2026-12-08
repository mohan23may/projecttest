package provider

import (
	"context"
	"fmt"
	"net/http"
	"time"

	"github.com/hashicorp/terraform-plugin-framework/resource"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/int64default"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/int64planmodifier"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/planmodifier"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/stringplanmodifier"
	"github.com/hashicorp/terraform-plugin-framework/types"

	"example.com/aicloud/terraform-provider-aicloud/internal/client"
)

// clusterResource manages a managed Kubernetes or Slurm cluster built from a catalogue shape
// (POST /v1/platform/clusters). `nodes` changes scale in place; `version` changes upgrade in place. Create, scale and
// upgrade wait until the cluster is ready again.
type clusterResource struct{ c *client.Client }

type clusterModel struct {
	ID          types.String `tfsdk:"id"`
	ProjectID   types.String `tfsdk:"project_id"`
	Name        types.String `tfsdk:"name"`
	Shape       types.String `tfsdk:"shape"`
	Region      types.String `tfsdk:"region"`
	Version     types.String `tfsdk:"version"`
	Nodes       types.Int64  `tfsdk:"nodes"`
	WaitSeconds types.Int64  `tfsdk:"wait_timeout_seconds"`
	Type        types.String `tfsdk:"type"`
	GPUType     types.String `tfsdk:"gpu_type"`
	GPUs        types.Int64  `tfsdk:"gpus"`
	Status      types.String `tfsdk:"status"`
}

func NewClusterResource() resource.Resource { return &clusterResource{} }

func (r *clusterResource) Metadata(_ context.Context, req resource.MetadataRequest, resp *resource.MetadataResponse) {
	resp.TypeName = req.ProviderTypeName + "_cluster"
}

func (r *clusterResource) Schema(_ context.Context, _ resource.SchemaRequest, resp *resource.SchemaResponse) {
	rs := []planmodifier.String{stringplanmodifier.RequiresReplace()}
	keep := []planmodifier.String{stringplanmodifier.UseStateForUnknown()}
	resp.Schema = schema.Schema{
		Description: "A managed Kubernetes or Slurm cluster from a catalogue shape (see aicloud_catalogue_skus and the API's cluster_shapes).",
		Attributes: map[string]schema.Attribute{
			"id":         schema.StringAttribute{Computed: true, PlanModifiers: keep},
			"project_id": schema.StringAttribute{Required: true, PlanModifiers: rs},
			"name":       schema.StringAttribute{Required: true, PlanModifiers: rs},
			"shape":      schema.StringAttribute{Required: true, PlanModifiers: rs},
			"region": schema.StringAttribute{Optional: true, Computed: true,
				PlanModifiers: []planmodifier.String{stringplanmodifier.RequiresReplace(), stringplanmodifier.UseStateForUnknown()}},
			"version": schema.StringAttribute{Optional: true, Computed: true, PlanModifiers: keep,
				Description: "Kubernetes version; a higher supported version upgrades in place."},
			"nodes": schema.Int64Attribute{Optional: true, Computed: true,
				PlanModifiers: []planmodifier.Int64{int64planmodifier.UseStateForUnknown()}, Description: "Node count; changes scale in place."},
			"wait_timeout_seconds": schema.Int64Attribute{Optional: true, Computed: true, Default: int64default.StaticInt64(1800)},
			"type":                 schema.StringAttribute{Computed: true, PlanModifiers: keep},
			"gpu_type":             schema.StringAttribute{Computed: true, PlanModifiers: keep},
			"gpus":                 schema.Int64Attribute{Computed: true},
			"status":               schema.StringAttribute{Computed: true},
		},
	}
}

func (r *clusterResource) Configure(_ context.Context, req resource.ConfigureRequest, resp *resource.ConfigureResponse) {
	r.c = clientFrom(req.ProviderData, resp.Diagnostics.AddError)
}

func applyCluster(c *client.Cluster, m *clusterModel) {
	m.ID, m.Name, m.Shape = types.StringValue(c.ID), types.StringValue(c.Name), types.StringValue(c.Shape)
	m.Region, m.Version, m.Nodes = types.StringValue(c.Region), types.StringValue(c.Version), types.Int64Value(c.Nodes)
	m.Type, m.GPUType, m.GPUs = types.StringValue(c.Type), types.StringValue(c.GPUType), types.Int64Value(c.GPUs)
	m.Status = types.StringValue(c.Status)
	if m.WaitSeconds.IsNull() || m.WaitSeconds.IsUnknown() { // after import
		m.WaitSeconds = types.Int64Value(1800)
	}
}

func (r *clusterResource) get(ctx context.Context, m *clusterModel) (*client.Cluster, error) {
	var c client.Cluster
	err := r.c.Do(ctx, http.MethodGet, "/platform/clusters/"+m.ID.ValueString(), client.ProjectQuery(m.ProjectID.ValueString()), nil, &c)
	return &c, err
}

// waitReady polls until the cluster is ready; failed states end the wait with an error.
func (r *clusterResource) waitReady(ctx context.Context, m *clusterModel) (*client.Cluster, error) {
	var last *client.Cluster
	err := r.c.Poll(ctx, time.Duration(m.WaitSeconds.ValueInt64())*time.Second, func() (bool, error) {
		c, err := r.get(ctx, m)
		if err != nil {
			return false, err
		}
		last = c
		switch c.Status {
		case "ready":
			return true, nil
		case "failed", "upgrade_failed", "deleted":
			return false, fmt.Errorf("cluster is %s", c.Status)
		}
		return false, nil
	})
	return last, err
}

func (r *clusterResource) Create(ctx context.Context, req resource.CreateRequest, resp *resource.CreateResponse) {
	var m clusterModel
	resp.Diagnostics.Append(req.Plan.Get(ctx, &m)...)
	if resp.Diagnostics.HasError() {
		return
	}
	in := client.ClusterIn{Name: m.Name.ValueString(), Shape: m.Shape.ValueString()}
	if !m.Region.IsUnknown() && !m.Region.IsNull() {
		in.Region = m.Region.ValueString()
	}
	if !m.Version.IsUnknown() && !m.Version.IsNull() {
		in.Version = m.Version.ValueString()
	}
	if !m.Nodes.IsUnknown() && !m.Nodes.IsNull() {
		in.Nodes = m.Nodes.ValueInt64()
	}
	var c client.Cluster
	if err := r.c.Do(ctx, http.MethodPost, "/platform/clusters", client.ProjectQuery(m.ProjectID.ValueString()), in, &c); err != nil {
		apiError(resp.Diagnostics.AddError, "creating cluster", err)
		return
	}
	applyCluster(&c, &m)
	resp.Diagnostics.Append(resp.State.Set(ctx, &m)...) // saved first, so a timeout does not leak the cluster
	ready, err := r.waitReady(ctx, &m)
	if err != nil {
		apiError(resp.Diagnostics.AddError, "waiting for the cluster", err)
		return
	}
	applyCluster(ready, &m)
	resp.Diagnostics.Append(resp.State.Set(ctx, &m)...)
}

func (r *clusterResource) Read(ctx context.Context, req resource.ReadRequest, resp *resource.ReadResponse) {
	var m clusterModel
	resp.Diagnostics.Append(req.State.Get(ctx, &m)...)
	c, err := r.get(ctx, &m)
	if client.IsNotFound(err) || (err == nil && c.Status == "deleted") {
		resp.State.RemoveResource(ctx)
		return
	}
	if err != nil {
		apiError(resp.Diagnostics.AddError, "reading cluster", err)
		return
	}
	applyCluster(c, &m)
	resp.Diagnostics.Append(resp.State.Set(ctx, &m)...)
}

func (r *clusterResource) Update(ctx context.Context, req resource.UpdateRequest, resp *resource.UpdateResponse) {
	var plan, state clusterModel
	resp.Diagnostics.Append(req.Plan.Get(ctx, &plan)...)
	resp.Diagnostics.Append(req.State.Get(ctx, &state)...)
	if resp.Diagnostics.HasError() {
		return
	}
	q := client.ProjectQuery(state.ProjectID.ValueString())
	steps := []struct {
		changed bool
		path    string
		body    any
	}{
		{!plan.Nodes.IsUnknown() && plan.Nodes.ValueInt64() != state.Nodes.ValueInt64(), "/scale", map[string]int64{"nodes": plan.Nodes.ValueInt64()}},
		{!plan.Version.IsUnknown() && plan.Version.ValueString() != state.Version.ValueString(), "/upgrade", map[string]string{"version": plan.Version.ValueString()}},
	}
	for _, s := range steps {
		if !s.changed {
			continue
		}
		if _, err := r.waitReady(ctx, &plan); err != nil {
			apiError(resp.Diagnostics.AddError, "waiting for the cluster", err)
			return
		}
		if err := r.c.Do(ctx, http.MethodPost, "/platform/clusters/"+state.ID.ValueString()+s.path, q, s.body, nil); err != nil {
			apiError(resp.Diagnostics.AddError, "changing cluster ("+s.path[1:]+")", err)
			return
		}
	}
	c, err := r.waitReady(ctx, &plan)
	if err != nil {
		apiError(resp.Diagnostics.AddError, "waiting for the cluster", err)
		return
	}
	applyCluster(c, &plan)
	resp.Diagnostics.Append(resp.State.Set(ctx, &plan)...)
}

func (r *clusterResource) Delete(ctx context.Context, req resource.DeleteRequest, resp *resource.DeleteResponse) {
	var m clusterModel
	resp.Diagnostics.Append(req.State.Get(ctx, &m)...)
	err := r.c.Do(ctx, http.MethodDelete, "/platform/clusters/"+m.ID.ValueString(), client.ProjectQuery(m.ProjectID.ValueString()), nil, nil)
	if err != nil && !client.IsNotFound(err) {
		apiError(resp.Diagnostics.AddError, "deleting cluster", err)
	}
}

// ImportState takes "<project_id>/<cluster_id>".
func (r *clusterResource) ImportState(ctx context.Context, req resource.ImportStateRequest, resp *resource.ImportStateResponse) {
	importProjectScoped(ctx, req, resp)
}
