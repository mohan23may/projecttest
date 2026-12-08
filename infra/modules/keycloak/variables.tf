variable "realm" {
  description = "Realm name."
  type        = string
  default     = "platform"
}

variable "display_name" {
  description = "Realm display name shown on the sign-in page."
  type        = string
  default     = "Cloud console"
}

variable "console_host" {
  description = "Host name of the console, e.g. console.platform.example."
  type        = string
}

variable "app_clients" {
  description = "Confidential OIDC clients for platform web applications, by client id."
  type = map(object({
    name          = string
    redirect_uris = list(string)
  }))
  default = {}
}

variable "identity_providers" {
  description = "Staff OIDC identity providers, by alias."
  type = map(object({
    display_name      = string
    authorization_url = string
    token_url         = string
    client_id         = string
  }))
  default = {}
}

variable "identity_provider_secrets" {
  description = "Client secrets of the staff identity providers, by alias (set from the secret store, never in Git)."
  type        = map(string)
  default     = {}
  sensitive   = true
}
