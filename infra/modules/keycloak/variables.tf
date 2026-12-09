variable "realm" {
  description = "Customer realm name."
  type        = string
  default     = "platform"
}

variable "operator_realm" {
  description = "Operator (staff) realm name."
  type        = string
  default     = "operators"
}

variable "display_name" {
  description = "Realm display name shown on the sign-in page."
  type        = string
  default     = "Cloud console"
}

variable "console_host" {
  description = "Host name of the console (oauth2-proxy in front of the console and its API), e.g. console.platform.example."
  type        = string
}

variable "operator_console_host" {
  description = "Host name of the operator console (its own oauth2-proxy). Default: operator.<console_host>."
  type        = string
  default     = null
}

variable "keycloak_host" {
  description = "Public host name of Keycloak (SAML service-provider entity ids are built from it)."
  type        = string
  default     = null
}

variable "webauthn_rp_id" {
  description = "WebAuthn relying party id: the registrable domain the sign-in pages are served from, e.g. platform.example."
  type        = string
  default     = ""
}

variable "session" {
  description = "Customer realm lifetimes. oauth2-proxy's cookie_refresh must be shorter than access_token_lifespan and its cookie_expire no longer than max_lifespan (deploy/components/oauth2-proxy)."
  type = object({
    access_token_lifespan = string
    idle_timeout          = string
    max_lifespan          = string
  })
  default = {
    access_token_lifespan = "5m"
    idle_timeout          = "30m"
    max_lifespan          = "10h"
  }
}

variable "operator_session" {
  description = "Operator realm lifetimes (shorter than the customer realm's)."
  type = object({
    access_token_lifespan = string
    idle_timeout          = string
    max_lifespan          = string
  })
  default = {
    access_token_lifespan = "5m"
    idle_timeout          = "15m"
    max_lifespan          = "8h"
  }
}

variable "password_policy" {
  description = "Customer realm password policy (local accounts; brokered users follow their own identity provider)."
  type        = string
  default     = "length(12) and maxLength(128) and notUsername and notEmail and passwordHistory(5) and upperCase(1) and lowerCase(1) and digits(1)"
}

variable "operator_password_policy" {
  description = "Operator realm password policy."
  type        = string
  default     = "length(16) and maxLength(128) and notUsername and notEmail and passwordHistory(12) and upperCase(1) and lowerCase(1) and digits(1) and specialChars(1)"
}

variable "app_clients" {
  description = "Confidential OIDC clients for platform web applications, by client id."
  type = map(object({
    name          = string
    redirect_uris = list(string)
  }))
  default = {}
}

variable "customer_identity_providers" {
  description = <<-EOT
    Customer identity providers brokered in the customer realm, by alias. One per customer (or more). `tenant_id` is the
    console organisation id every user of this provider belongs to. `admin_claim` names the claim (OIDC) or attribute
    (SAML) and value that make a user an organisation admin. `trust_idp_mfa` = true skips the local second factor for
    those admins because the customer's provider enforces MFA itself (record the evidence before setting it).
  EOT
  type = map(object({
    tenant_id     = string
    protocol      = string # oidc | saml
    display_name  = string
    trust_email   = optional(bool, true)
    trust_idp_mfa = optional(bool, false)
    admin_claim   = optional(object({ name = string, value = string }))
    oidc = optional(object({
      authorization_url = string
      token_url         = string
      jwks_url          = string
      issuer            = string
      client_id         = string
      logout_url        = optional(string)
    }))
    saml = optional(object({
      sso_url             = string
      slo_url             = optional(string)
      signing_certificate = string
    }))
  }))
  default = {}
  validation {
    condition = alltrue([for v in values(var.customer_identity_providers) :
    (v.protocol == "oidc" && v.oidc != null) || (v.protocol == "saml" && v.saml != null)])
    error_message = "Each customer identity provider needs protocol oidc with an oidc block, or saml with a saml block."
  }
}

variable "customer_identity_provider_secrets" {
  description = "Client secrets of the OIDC customer identity providers, by alias (set from the secret store, never in Git)."
  type        = map(string)
  default     = {}
  sensitive   = true
}

variable "identity_providers" {
  description = "Staff OIDC identity providers for the operator realm, by alias."
  type = map(object({
    display_name      = string
    authorization_url = string
    token_url         = string
    client_id         = string
    jwks_url          = optional(string)
    issuer            = optional(string)
  }))
  default = {}
}

variable "identity_provider_secrets" {
  description = "Client secrets of the staff identity providers, by alias (set from the secret store, never in Git)."
  type        = map(string)
  default     = {}
  sensitive   = true
}

locals {
  operator_console_host = coalesce(var.operator_console_host, "operator.${var.console_host}")
}
