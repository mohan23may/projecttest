# A full deployment from code (programme work package C.10 "done when"): a project on the organisation's shared
# cluster, a dedicated endpoint serving a catalogue model, an API key for the application, and a bare-metal server.
#
#   export AICLOUD_API_URL=http://localhost:8000      # the API, without /v1
#   export AICLOUD_TOKEN=...                          # organisation admin token (dev:admin@harbourbank.test on a dev API)
#   tofu init && tofu apply                           # or terraform
#
# The organisation must be entitled to inference, models and bare_metal (an operator sets entitlements).

terraform {
  required_providers {
    aicloud = {
      source = "registry.opentofu.org/example/aicloud"
    }
  }
}

provider "aicloud" {}

variable "project_name" {
  type    = string
  default = "tf-demo"
}

variable "model" {
  type    = string
  default = "llama-3.1-8b-instruct"
}

data "aicloud_organisation_cluster" "shared" {
  name = "shared-serve"
}

resource "aicloud_project" "demo" {
  name        = var.project_name
  environment = "development"
  gpu_quota   = 16
  services    = ["inference", "models", "bare_metal"]
  cluster_id  = data.aicloud_organisation_cluster.shared.id
}

data "aicloud_model" "llm" {
  project_id = aicloud_project.demo.id
  name       = var.model
}

resource "aicloud_endpoint" "chat" {
  project_id       = aicloud_project.demo.id
  name             = "chat"
  type             = "dedicated"
  gpu_type         = "H200"
  model_version_id = data.aicloud_model.llm.latest_version_id
}

resource "aicloud_api_key" "app" {
  project_id = aicloud_project.demo.id
  name       = "app"
}

resource "aicloud_bare_metal_allocation" "trainer" {
  project_id = aicloud_project.demo.id
  name       = "trainer"
  gpu_type   = "H200"
  nodes      = 1
}

data "aicloud_catalogue_skus" "kubernetes" {
  product = "managed_kubernetes"
}

output "project_id" {
  value = aicloud_project.demo.id
}

output "endpoint_model" {
  description = "The model name applications send to the OpenAI-compatible API."
  value       = aicloud_endpoint.chat.model
}

output "endpoint_url" {
  value = aicloud_endpoint.chat.url
}

output "api_key" {
  value     = aicloud_api_key.app.secret
  sensitive = true
}

output "bare_metal" {
  value = {
    id     = aicloud_bare_metal_allocation.trainer.id
    status = aicloud_bare_metal_allocation.trainer.status
    gpus   = aicloud_bare_metal_allocation.trainer.gpus
  }
}

output "catalogue_version" {
  value = data.aicloud_catalogue_skus.kubernetes.version
}
