variable "environment" {
  description = "dev, staging or prod; selects the Argo CD ApplicationSet (C.1 blueprint) the cluster receives."
  type        = string
  validation {
    condition     = contains(["dev", "staging", "prod"], var.environment)
    error_message = "environment must be dev, staging or prod."
  }
}

variable "cluster_name" {
  type = string
}

variable "site" {
  description = "Data-centre site of the cluster, e.g. syd1."
  type        = string
}

variable "cluster_type" {
  description = "Rafay cluster type (placeholder until the Rafay reference is confirmed)."
  type        = string
  default     = "mks"
}

variable "kubernetes_version" {
  type    = string
  default = "v1.33.1"
}

# --- Rafay placeholders: values confirmed with Rafay in weeks 1-4 (section 14.3 partner checks). -------------------
variable "rafay_api_endpoint" {
  description = "Rafay controller API endpoint (placeholder)."
  type        = string
  default     = "https://console.rafay.example"
}

variable "rafay_project" {
  description = "Rafay project that owns the cluster (placeholder)."
  type        = string
}

variable "rafay_blueprint" {
  description = "Rafay blueprint name. The platform's own blueprint is the Argo CD ApplicationSet; this one only carries Rafay's base add-ons."
  type        = string
  default     = "minimal"
}

variable "rafay_blueprint_version" {
  type    = string
  default = "latest"
}

variable "node_pools" {
  description = "Node pools by name. gpu_type null means a CPU-only pool."
  type = map(object({
    nodes         = number
    gpu_type      = optional(string)
    gpus_per_node = optional(number, 0)
  }))
}
