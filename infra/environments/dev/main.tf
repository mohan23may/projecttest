# Development (section 11.1): engineer sandboxes, no customer data, rebuilt from code. Dev pulls images from the
# staging Harbor, so it has no Harbor of its own.
# Credentials come from the environment (see infra/environments/staging/main.tf).

terraform {
  required_version = ">= 1.9.0"
  required_providers {
    keycloak = { source = "keycloak/keycloak", version = "~> 5.11" }
    dns      = { source = "hashicorp/dns", version = "~> 3.4" }
  }
  backend "s3" {
    bucket                      = "platform-tofu-state"
    key                         = "dev/platform.tfstate"
    region                      = "us-east-1"
    endpoints                   = { s3 = "https://s3.storage.platform.example" }
    use_path_style              = true
    skip_credentials_validation = true
    skip_region_validation      = true
    skip_requesting_account_id  = true
    skip_metadata_api_check     = true
  }
}

provider "keycloak" {}
provider "dns" {}

locals {
  environment = "dev"
  zone        = "dev.platform.example"
}

module "cluster" {
  source        = "../../modules/cluster-registration"
  environment   = local.environment
  cluster_name  = "dev-1"
  site          = var.site
  rafay_project = var.rafay_project
  node_pools = {
    system = { nodes = 3 }
    l40s   = { nodes = 1, gpu_type = "L40S", gpus_per_node = 2 }
  }
}

module "keycloak" {
  source         = "../../modules/keycloak"
  console_host   = "console.${local.zone}"
  keycloak_host  = "keycloak.${local.zone}"
  webauthn_rp_id = local.zone
  app_clients = {
    grafana = { name = "Grafana", redirect_uris = ["https://grafana.${local.zone}/login/generic_oauth"] }
    mlflow  = { name = "MLflow", redirect_uris = ["https://mlflow.${local.zone}/*"] }
  }
}

module "dns" {
  source            = "../../modules/dns"
  zone              = local.zone
  gateway_addresses = var.gateway_addresses
  gateway_hosts     = ["console", "api", "id", "grafana", "mlflow"]
}

variable "site" {
  type    = string
  default = "syd1"
}

variable "rafay_project" {
  description = "Rafay project for dev clusters (placeholder until confirmed with Rafay)."
  type        = string
  default     = "platform-dev"
}

variable "gateway_addresses" {
  type    = list(string)
  default = ["192.0.2.20"]
}

output "cluster_spec_yaml" {
  value = module.cluster.cluster_spec_yaml
}
