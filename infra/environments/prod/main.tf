# Production (section 11.1): customer services in two sites. Changes only through the pipeline (deploy.yml), after
# the same change was planned and applied in staging. Harbor replicates the platform projects to the second site
# (A1.24 second-site fail-over). Credentials come from the environment (see infra/environments/staging/main.tf).

terraform {
  required_version = ">= 1.9.0"
  required_providers {
    harbor   = { source = "goharbor/harbor", version = "~> 3.10" }
    keycloak = { source = "keycloak/keycloak", version = "~> 5.11" }
    dns      = { source = "hashicorp/dns", version = "~> 3.4" }
  }
  backend "s3" {
    bucket                      = "platform-tofu-state"
    key                         = "prod/platform.tfstate"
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
  environment = "prod"
  zone        = "platform.example"
  # Two sites; each runs a full cluster so either can take the other's traffic.
  clusters = {
    "prod-syd-1" = { site = "syd1", h100_nodes = 16, h200_nodes = 8, l40s_nodes = 4 }
    "prod-mel-1" = { site = "mel1", h100_nodes = 8, h200_nodes = 4, l40s_nodes = 2 }
  }
}

module "cluster" {
  source        = "../../modules/cluster-registration"
  for_each      = local.clusters
  environment   = local.environment
  cluster_name  = each.key
  site          = each.value.site
  rafay_project = var.rafay_project
  node_pools = {
    system = { nodes = 3 }
    h100   = { nodes = each.value.h100_nodes, gpu_type = "H100", gpus_per_node = 8 }
    h200   = { nodes = each.value.h200_nodes, gpu_type = "H200", gpus_per_node = 8 }
    l40s   = { nodes = each.value.l40s_nodes, gpu_type = "L40S", gpus_per_node = 4 }
  }
}

module "harbor" {
  source              = "../../modules/harbor"
  deployment_security = "high"
  replica_url         = var.harbor_replica_url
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
  identity_providers                 = var.staff_identity_providers
  identity_provider_secrets          = var.staff_identity_provider_secrets
  customer_identity_providers        = var.customer_identity_providers
  customer_identity_provider_secrets = var.customer_identity_provider_secrets
}

module "dns" {
  source            = "../../modules/dns"
  zone              = local.zone
  gateway_addresses = var.gateway_addresses
}

variable "rafay_project" {
  description = "Rafay project for production clusters (placeholder until confirmed with Rafay)."
  type        = string
  default     = "platform-prod"
}

variable "harbor_replica_url" {
  description = "Harbor at the second site."
  type        = string
  default     = "https://harbor.mel1.platform.example"
}

variable "gateway_addresses" {
  type    = list(string)
  default = ["192.0.2.30", "192.0.2.31"]
}

variable "staff_identity_providers" {
  description = "Staff OIDC identity providers by alias (non-secret settings)."
  type = map(object({
    display_name      = string
    authorization_url = string
    token_url         = string
    client_id         = string
  }))
  default = {}
}

variable "staff_identity_provider_secrets" {
  description = "Client secrets for staff_identity_providers (TF_VAR_ from the secret store)."
  type        = map(string)
  default     = {}
  sensitive   = true
}

variable "customer_identity_providers" {
  description = "Customer SSO (OIDC or SAML) brokered in the customer realm, by alias; see modules/keycloak/variables.tf."
  type        = any
  default     = {}
}

variable "customer_identity_provider_secrets" {
  description = "Client secrets for customer_identity_providers (TF_VAR_ from the secret store)."
  type        = map(string)
  default     = {}
  sensitive   = true
}

output "cluster_specs_yaml" {
  value = { for k, m in module.cluster : k => m.cluster_spec_yaml }
}

output "total_gpus" {
  value = sum([for m in module.cluster : m.gpu_count])
}
