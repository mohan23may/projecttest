variable "proxy_caches" {
  description = "Proxy-cache projects by name, with the upstream registry each one mirrors."
  type = map(object({
    provider_name    = string
    endpoint_url     = string
    storage_quota_gb = number
  }))
  default = {
    dockerhub = { provider_name = "docker-hub", endpoint_url = "https://hub.docker.com", storage_quota_gb = 500 }
    ghcr      = { provider_name = "github", endpoint_url = "https://ghcr.io", storage_quota_gb = 500 }
    quay      = { provider_name = "quay", endpoint_url = "https://quay.io", storage_quota_gb = 200 }
    nvcr      = { provider_name = "docker-registry", endpoint_url = "https://nvcr.io", storage_quota_gb = 1000 }
    k8s       = { provider_name = "docker-registry", endpoint_url = "https://registry.k8s.io", storage_quota_gb = 200 }
  }
}

variable "deployment_security" {
  description = "Block pulls of images with findings at or above this severity (critical, high, medium, low, none)."
  type        = string
  default     = "critical"
  validation {
    condition     = contains(["critical", "high", "medium", "low", "none"], var.deployment_security)
    error_message = "deployment_security must be critical, high, medium, low or none."
  }
}

variable "platform_storage_quota_gb" {
  description = "Storage quota of each platform project in GB (-1 for none)."
  type        = number
  default     = 2000
}

variable "replica_url" {
  description = "URL of the second site's Harbor to replicate platform projects to; null for no replication."
  type        = string
  default     = null
}
