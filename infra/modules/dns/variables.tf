variable "zone" {
  description = "DNS zone without the trailing dot, e.g. staging.platform.example."
  type        = string
}

variable "gateway_addresses" {
  description = "IPv4 addresses of the shared gateway's load balancer."
  type        = list(string)
  validation {
    condition     = alltrue([for a in var.gateway_addresses : can(cidrhost("${a}/32", 0))])
    error_message = "gateway_addresses must be IPv4 addresses."
  }
}

variable "gateway_hosts" {
  description = "Host labels inside the zone that point at the gateway."
  type        = list(string)
  default     = ["console", "api", "id", "harbor", "grafana", "mlflow", "notebooks"]
}

variable "ttl" {
  type    = number
  default = 300
}
