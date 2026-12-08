package client

// API objects the provider manages; only the fields it uses. JSON names follow the API (docs/api/openapi.json).

type ProjectCluster struct {
	ID        string `json:"id"`
	Name      string `json:"name"`
	Namespace string `json:"namespace"`
}

type Project struct {
	ID            string           `json:"id"`
	Name          string           `json:"name"`
	Environment   string           `json:"environment"`
	Status        string           `json:"status"`
	GPUQuota      int64            `json:"gpu_quota"`
	MonthlyBudget *int64           `json:"monthly_budget"`
	Services      []string         `json:"services"`
	Clusters      []ProjectCluster `json:"clusters"`
}

type ProjectIn struct {
	Name          string   `json:"name"`
	Environment   string   `json:"environment,omitempty"`
	GPUQuota      int64    `json:"gpu_quota"`
	MonthlyBudget *int64   `json:"monthly_budget,omitempty"`
	Services      []string `json:"services"`
	ClusterID     string   `json:"cluster_id,omitempty"`
}

type Route struct {
	ModelVersionID string `json:"model_version_id"`
	ModelName      string `json:"model_name"`
	TrafficPercent int64  `json:"traffic_percent"`
	Role           string `json:"role"`
}

type Endpoint struct {
	ID             string  `json:"id"`
	ProjectID      string  `json:"project_id"`
	Name           string  `json:"name"`
	Type           string  `json:"type"`
	GPUType        *string `json:"gpu_type"`
	GPUsPerReplica int64   `json:"gpus_per_replica"`
	MinReplicas    int64   `json:"min_replicas"`
	MaxReplicas    int64   `json:"max_replicas"`
	Engine         string  `json:"engine"`
	Routing        *string `json:"routing"`
	Status         string  `json:"status"`
	URL            *string `json:"url"`
	Model          *string `json:"model"`
	Routes         []Route `json:"routes"`
}

type EndpointIn struct {
	Name           string `json:"name"`
	Type           string `json:"type"`
	GPUType        string `json:"gpu_type,omitempty"`
	GPUsPerReplica int64  `json:"gpus_per_replica"`
	MinReplicas    int64  `json:"min_replicas"`
	MaxReplicas    int64  `json:"max_replicas"`
	Engine         string `json:"engine"`
}

type APIKey struct {
	ID        string   `json:"id"`
	Name      string   `json:"name"`
	LastFour  string   `json:"last_four"`
	Scopes    []string `json:"scopes"`
	CreatedAt string   `json:"created_at"`
	RevokedAt *string  `json:"revoked_at"`
	Secret    string   `json:"secret,omitempty"`
}

type BareMetal struct {
	ID         string  `json:"id"`
	Name       string  `json:"name"`
	GPUType    string  `json:"gpu_type"`
	Nodes      int64   `json:"nodes"`
	GPUs       int64   `json:"gpus"`
	SKU        string  `json:"sku"`
	Status     string  `json:"status"`
	ImageID    string  `json:"image_id"`
	Term       string  `json:"term"`
	TermMonths int64   `json:"term_months"`
	Acceptance string  `json:"acceptance"`
	AcceptedAt *string `json:"accepted_at"`
	ReleasedAt *string `json:"released_at"`
}

type BareMetalIn struct {
	Name       string `json:"name"`
	GPUType    string `json:"gpu_type"`
	Nodes      int64  `json:"nodes"`
	ImageID    string `json:"image_id,omitempty"`
	Term       string `json:"term"`
	TermMonths int64  `json:"term_months"`
}

type Cluster struct {
	ID                 string `json:"id"`
	Name               string `json:"name"`
	Type               string `json:"type"`
	Shape              string `json:"shape"`
	GPUType            string `json:"gpu_type"`
	Nodes              int64  `json:"nodes"`
	GPUs               int64  `json:"gpus"`
	Status             string `json:"status"`
	Version            string `json:"version"`
	Region             string `json:"region"`
	ControlPlaneRegion string `json:"control_plane_region"`
	ProjectID          string `json:"project_id"`
}

type ClusterIn struct {
	Name    string `json:"name"`
	Shape   string `json:"shape"`
	Region  string `json:"region,omitempty"`
	Version string `json:"version,omitempty"`
	Nodes   int64  `json:"nodes,omitempty"`
}

type SKU struct {
	ID         string   `json:"id"`
	Product    string   `json:"product"`
	ServiceKey *string  `json:"service_key"`
	GPUType    *string  `json:"gpu_type"`
	Unit       string   `json:"unit"`
	Pricing    string   `json:"pricing"`
	BillingSKU string   `json:"billing_sku"`
	Regions    []string `json:"regions"`
	ListPrice  string   `json:"list_price"`
	Status     string   `json:"status"`
}

type Catalogue struct {
	Version  string `json:"version"`
	Checksum string `json:"checksum"`
	Currency string `json:"currency"`
	SKUs     []SKU  `json:"skus"`
}

type ModelVersion struct {
	ID      string `json:"id"`
	Version int64  `json:"version"`
	Stage   string `json:"stage"`
}

type Model struct {
	ID            string        `json:"id"`
	Name          string        `json:"name"`
	Source        string        `json:"source"`
	License       *string       `json:"license"`
	LatestVersion *ModelVersion `json:"latest_version"`
}

// OrgCluster is a cluster registered to the organisation (GET /v1/clusters) that a project can attach.
type OrgCluster struct {
	ID       string `json:"id"`
	Name     string `json:"name"`
	Type     string `json:"type"`
	GPUType  string `json:"gpu_type"`
	GPUCount int64  `json:"gpu_count"`
	Status   string `json:"status"`
}
