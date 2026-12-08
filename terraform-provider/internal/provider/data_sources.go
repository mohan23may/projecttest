package provider

import (
	"context"
	"net/http"
	"net/url"

	"github.com/hashicorp/terraform-plugin-framework/datasource"
	"github.com/hashicorp/terraform-plugin-framework/datasource/schema"
	"github.com/hashicorp/terraform-plugin-framework/types"

	"example.com/aicloud/terraform-provider-aicloud/internal/client"
)

// ------------------------------------------------------------------ aicloud_catalogue_skus (GET /v1/platform/catalogue)

type catalogueSKUsDataSource struct{ c *client.Client }

type skuModel struct {
	ID         types.String `tfsdk:"id"`
	Product    types.String `tfsdk:"product"`
	ServiceKey types.String `tfsdk:"service_key"`
	GPUType    types.String `tfsdk:"gpu_type"`
	Unit       types.String `tfsdk:"unit"`
	Pricing    types.String `tfsdk:"pricing"`
	BillingSKU types.String `tfsdk:"billing_sku"`
	Regions    []string     `tfsdk:"regions"`
	ListPrice  types.String `tfsdk:"list_price"`
	Status     types.String `tfsdk:"status"`
}

type catalogueModel struct {
	Product  types.String `tfsdk:"product"`
	Region   types.String `tfsdk:"region"`
	Version  types.String `tfsdk:"version"`
	Checksum types.String `tfsdk:"checksum"`
	Currency types.String `tfsdk:"currency"`
	SKUs     []skuModel   `tfsdk:"skus"`
}

func NewCatalogueSKUsDataSource() datasource.DataSource { return &catalogueSKUsDataSource{} }

func (d *catalogueSKUsDataSource) Metadata(_ context.Context, req datasource.MetadataRequest, resp *datasource.MetadataResponse) {
	resp.TypeName = req.ProviderTypeName + "_catalogue_skus"
}

func (d *catalogueSKUsDataSource) Schema(_ context.Context, _ datasource.SchemaRequest, resp *datasource.SchemaResponse) {
	str := func(desc string) schema.StringAttribute {
		return schema.StringAttribute{Computed: true, Description: desc}
	}
	resp.Schema = schema.Schema{
		Description: "The published product catalogue's SKUs (prices are list prices in the catalogue currency).",
		Attributes: map[string]schema.Attribute{
			"product":  schema.StringAttribute{Optional: true, Description: "Filter: product (managed_kubernetes, gpu_instance, ...)."},
			"region":   schema.StringAttribute{Optional: true, Description: "Filter: only SKUs sold in this region."},
			"version":  str("Catalogue version."),
			"checksum": str("Catalogue checksum."),
			"currency": str("Currency of list_price."),
			"skus": schema.ListNestedAttribute{Computed: true, NestedObject: schema.NestedAttributeObject{
				Attributes: map[string]schema.Attribute{
					"id": str(""), "product": str(""), "service_key": str(""), "gpu_type": str(""), "unit": str(""),
					"pricing": str(""), "billing_sku": str(""), "list_price": str(""), "status": str(""),
					"regions": schema.ListAttribute{Computed: true, ElementType: types.StringType},
				}}},
		},
	}
}

func (d *catalogueSKUsDataSource) Configure(_ context.Context, req datasource.ConfigureRequest, resp *datasource.ConfigureResponse) {
	d.c = clientFrom(req.ProviderData, resp.Diagnostics.AddError)
}

func (d *catalogueSKUsDataSource) Read(ctx context.Context, req datasource.ReadRequest, resp *datasource.ReadResponse) {
	var m catalogueModel
	resp.Diagnostics.Append(req.Config.Get(ctx, &m)...)
	q := url.Values{}
	if !m.Product.IsNull() {
		q.Set("product", m.Product.ValueString())
	}
	if !m.Region.IsNull() {
		q.Set("region", m.Region.ValueString())
	}
	var cat client.Catalogue
	if err := d.c.Do(ctx, http.MethodGet, "/platform/catalogue", q, nil, &cat); err != nil {
		apiError(resp.Diagnostics.AddError, "reading the catalogue", err)
		return
	}
	m.Version, m.Checksum, m.Currency = types.StringValue(cat.Version), types.StringValue(cat.Checksum), types.StringValue(cat.Currency)
	m.SKUs = make([]skuModel, 0, len(cat.SKUs))
	for _, s := range cat.SKUs {
		m.SKUs = append(m.SKUs, skuModel{ID: types.StringValue(s.ID), Product: types.StringValue(s.Product),
			ServiceKey: strOrNull(s.ServiceKey), GPUType: strOrNull(s.GPUType), Unit: types.StringValue(s.Unit),
			Pricing: types.StringValue(s.Pricing), BillingSKU: types.StringValue(s.BillingSKU), Regions: s.Regions,
			ListPrice: types.StringValue(s.ListPrice), Status: types.StringValue(s.Status)})
	}
	resp.Diagnostics.Append(resp.State.Set(ctx, &m)...)
}

// ------------------------------------------------------------------ aicloud_model (GET /v1/models?project_id=)

type modelDataSource struct{ c *client.Client }

type modelModel struct {
	ProjectID       types.String `tfsdk:"project_id"`
	Name            types.String `tfsdk:"name"`
	ID              types.String `tfsdk:"id"`
	Source          types.String `tfsdk:"source"`
	License         types.String `tfsdk:"license"`
	LatestVersionID types.String `tfsdk:"latest_version_id"`
	LatestStage     types.String `tfsdk:"latest_version_stage"`
}

func NewModelDataSource() datasource.DataSource { return &modelDataSource{} }

func (d *modelDataSource) Metadata(_ context.Context, req datasource.MetadataRequest, resp *datasource.MetadataResponse) {
	resp.TypeName = req.ProviderTypeName + "_model"
}

func (d *modelDataSource) Schema(_ context.Context, _ datasource.SchemaRequest, resp *datasource.SchemaResponse) {
	resp.Schema = schema.Schema{
		Description: "A model the project can see (catalogue or its own), by name, with its latest version for aicloud_endpoint.",
		Attributes: map[string]schema.Attribute{
			"project_id":           schema.StringAttribute{Required: true},
			"name":                 schema.StringAttribute{Required: true},
			"id":                   schema.StringAttribute{Computed: true},
			"source":               schema.StringAttribute{Computed: true},
			"license":              schema.StringAttribute{Computed: true},
			"latest_version_id":    schema.StringAttribute{Computed: true},
			"latest_version_stage": schema.StringAttribute{Computed: true},
		},
	}
}

func (d *modelDataSource) Configure(_ context.Context, req datasource.ConfigureRequest, resp *datasource.ConfigureResponse) {
	d.c = clientFrom(req.ProviderData, resp.Diagnostics.AddError)
}

func (d *modelDataSource) Read(ctx context.Context, req datasource.ReadRequest, resp *datasource.ReadResponse) {
	var m modelModel
	resp.Diagnostics.Append(req.Config.Get(ctx, &m)...)
	models, err := client.List[client.Model](ctx, d.c, "/models", client.ProjectQuery(m.ProjectID.ValueString()))
	if err != nil {
		apiError(resp.Diagnostics.AddError, "listing models", err)
		return
	}
	for _, x := range models {
		if x.Name != m.Name.ValueString() {
			continue
		}
		m.ID, m.Source, m.License = types.StringValue(x.ID), types.StringValue(x.Source), strOrNull(x.License)
		m.LatestVersionID, m.LatestStage = types.StringNull(), types.StringNull()
		if x.LatestVersion != nil {
			m.LatestVersionID, m.LatestStage = types.StringValue(x.LatestVersion.ID), types.StringValue(x.LatestVersion.Stage)
		}
		resp.Diagnostics.Append(resp.State.Set(ctx, &m)...)
		return
	}
	resp.Diagnostics.AddError("Model not found", "No model named "+m.Name.ValueString()+" is visible to the project.")
}

// ------------------------------------------------------------------ aicloud_organisation_cluster (GET /v1/clusters)

type orgClusterDataSource struct{ c *client.Client }

type orgClusterModel struct {
	Name     types.String `tfsdk:"name"`
	ID       types.String `tfsdk:"id"`
	Type     types.String `tfsdk:"type"`
	GPUType  types.String `tfsdk:"gpu_type"`
	GPUCount types.Int64  `tfsdk:"gpu_count"`
	Status   types.String `tfsdk:"status"`
}

func NewOrgClusterDataSource() datasource.DataSource { return &orgClusterDataSource{} }

func (d *orgClusterDataSource) Metadata(_ context.Context, req datasource.MetadataRequest, resp *datasource.MetadataResponse) {
	resp.TypeName = req.ProviderTypeName + "_organisation_cluster"
}

func (d *orgClusterDataSource) Schema(_ context.Context, _ datasource.SchemaRequest, resp *datasource.SchemaResponse) {
	resp.Schema = schema.Schema{
		Description: "A cluster registered to the organisation, by name, to attach to an aicloud_project (cluster_id).",
		Attributes: map[string]schema.Attribute{
			"name":      schema.StringAttribute{Required: true},
			"id":        schema.StringAttribute{Computed: true},
			"type":      schema.StringAttribute{Computed: true},
			"gpu_type":  schema.StringAttribute{Computed: true},
			"gpu_count": schema.Int64Attribute{Computed: true},
			"status":    schema.StringAttribute{Computed: true},
		},
	}
}

func (d *orgClusterDataSource) Configure(_ context.Context, req datasource.ConfigureRequest, resp *datasource.ConfigureResponse) {
	d.c = clientFrom(req.ProviderData, resp.Diagnostics.AddError)
}

func (d *orgClusterDataSource) Read(ctx context.Context, req datasource.ReadRequest, resp *datasource.ReadResponse) {
	var m orgClusterModel
	resp.Diagnostics.Append(req.Config.Get(ctx, &m)...)
	var clusters []client.OrgCluster
	if err := d.c.Do(ctx, http.MethodGet, "/clusters", nil, nil, &clusters); err != nil {
		apiError(resp.Diagnostics.AddError, "listing clusters", err)
		return
	}
	for _, c := range clusters {
		if c.Name == m.Name.ValueString() {
			m.ID, m.Type, m.GPUType = types.StringValue(c.ID), types.StringValue(c.Type), types.StringValue(c.GPUType)
			m.GPUCount, m.Status = types.Int64Value(c.GPUCount), types.StringValue(c.Status)
			resp.Diagnostics.Append(resp.State.Set(ctx, &m)...)
			return
		}
	}
	resp.Diagnostics.AddError("Cluster not found", "No organisation cluster named "+m.Name.ValueString()+".")
}
