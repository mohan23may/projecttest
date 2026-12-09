# Staging (section 11.1): a small real GPU pool mirroring the production blueprint. Every change passes here first.
#
#   tofu init && tofu plan
# Credentials come from the environment, set by the pipeline from the secret store: AWS_* (state bucket),
# HARBOR_URL/HARBOR_USERNAME/HARBOR_PASSWORD, KEYCLOAK_URL/KEYCLOAK_CLIENT_ID/KEYCLOAK_CLIENT_SECRET,
# DNS_UPDATE_SERVER/DNS_UPDATE_KEYNAME/DNS_UPDATE_KEYALGORITHM/DNS_UPDATE_KEYSECRET.

terraform {
  required_version = ">= 1.9.0"
  required_providers {
    harbor   = { source = "goharbor/harbor", version = "~> 3.10" }
    keycloak = { source = "keycloak/keycloak", version = "~> 5.11" }
    dns      = { source = "hashicorp/dns", version = "~> 3.4" }
  }
  backend "s3" {
    bucket                      = "platform-tofu-state"
    key                         = "staging/platform.tfstate"
    region                      = "us-east-1"
    endpoints                   = { s3 = "https://s3.storage.platform.example" }
    use_path_style              = true
    skip_credentials_validation = true
    skip_region_validation      = true
    skip_requesting_account_id  = true
    skip_metadata_api_check     = true
  }
}

provider "harbor" {}
provider "keycloak" {}
provider "dns" {}

locals {
  environment = "staging"
  zone        = "staging.platform.example"
}

module "cluster" {
  source        = "../../modules/cluster-registration"
  environment   = local.environment
  cluster_name  = "staging-1"
  site          = var.site
  rafay_project = var.rafay_project
  node_pools = {
    system = { nodes = 3 }
    h100   = { nodes = 2, gpu_type = "H100", gpus_per_node = 8 }
    l40s   = { nodes = 1, gpu_type = "L40S", gpus_per_node = 4 }
  }
}

module "harbor" {
  source              = "../../modules/harbor"
  deployment_security = "critical"
}

module "keycloak" {
  source         = "../../modules/keycloak"
  console_host   = "console.${local.zone}"
  keycloak_host  = "keycloak.${local.zone}"
  webauthn_rp_id = local.zone
  app_clients = {
    grafana    = { name = "Grafana", redirect_uris = ["https://grafana.${local.zone}/login/generic_oauth"] }
    jupyterhub = { name = "Notebooks", redirect_uris = ["https://notebooks.${local.zone}/hub/oauth_callback"] }
    harbor     = { name = "Harbor", redirect_uris = ["https://harbor.${local.zone}/c/oidc/callback"] }
    mlflow     = { name = "MLflow", redirect_uris = ["https://mlflow.${local.zone}/*"] }
  }
}

module "dns" {
  source            = "../../modules/dns"
  zone              = local.zone
  gateway_addresses = var.gateway_addresses
}

variable "site" {
  type    = string
  default = "syd1"
}

variable "rafay_project" {
  description = "Rafay project for staging clusters (placeholder until confirmed with Rafay)."
  type        = string
  default     = "platform-staging"
}

variable "gateway_addresses" {
  description = "Load-balancer addresses of the staging gateway."
  type        = list(string)
  default     = ["192.0.2.10"]
}

output "cluster_spec_yaml" {
  value = module.cluster.cluster_spec_yaml
}

output "argocd_cluster_labels" {
  value = module.cluster.argocd_cluster_labels
}
