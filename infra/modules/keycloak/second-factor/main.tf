# A second-factor step (OTP or WebAuthn) inside an authentication flow. With `condition_role` it applies only to users
# with that realm role (a CONDITIONAL subflow with "Condition - user role"); without it, to everyone (REQUIRED).

terraform {
  required_providers {
    keycloak = {
      source  = "keycloak/keycloak"
      version = "~> 5.11"
    }
  }
}

variable "realm_id" {
  type = string
}

variable "parent_flow_alias" {
  type = string
}

variable "alias_prefix" {
  description = "Prefix of the subflow aliases (unique in the realm)."
  type        = string
}

variable "condition_role" {
  description = "Realm role that requires the second factor; null requires it for every user."
  type        = string
  default     = null
}

variable "priority" {
  type    = number
  default = 20
}

locals {
  conditional = var.condition_role != null
}

# Conditional wrapper (only with condition_role).
resource "keycloak_authentication_subflow" "condition" {
  count             = local.conditional ? 1 : 0
  realm_id          = var.realm_id
  parent_flow_alias = var.parent_flow_alias
  alias             = "${var.alias_prefix} condition"
  provider_id       = "basic-flow"
  requirement       = "CONDITIONAL"
  priority          = var.priority
}

resource "keycloak_authentication_execution" "role" {
  count             = local.conditional ? 1 : 0
  realm_id          = var.realm_id
  parent_flow_alias = keycloak_authentication_subflow.condition[0].alias
  authenticator     = "conditional-user-role"
  requirement       = "REQUIRED"
  priority          = 10
}

resource "keycloak_authentication_execution_config" "role" {
  count        = local.conditional ? 1 : 0
  realm_id     = var.realm_id
  execution_id = keycloak_authentication_execution.role[0].id
  alias        = "${var.alias_prefix} role"
  config = {
    condUserRole = var.condition_role
    negate       = "false"
  }
}

# The second factor itself: one of OTP or WebAuthn (two alternatives inside a REQUIRED subflow).
resource "keycloak_authentication_subflow" "second_factor" {
  realm_id          = var.realm_id
  parent_flow_alias = local.conditional ? keycloak_authentication_subflow.condition[0].alias : var.parent_flow_alias
  alias             = "${var.alias_prefix} second factor"
  provider_id       = "basic-flow"
  requirement       = "REQUIRED"
  priority          = local.conditional ? 20 : var.priority
  depends_on        = [keycloak_authentication_execution.role]
}

resource "keycloak_authentication_execution" "otp" {
  realm_id          = var.realm_id
  parent_flow_alias = keycloak_authentication_subflow.second_factor.alias
  authenticator     = "auth-otp-form"
  requirement       = "ALTERNATIVE"
  priority          = 10
}

resource "keycloak_authentication_execution" "webauthn" {
  realm_id          = var.realm_id
  parent_flow_alias = keycloak_authentication_subflow.second_factor.alias
  authenticator     = "webauthn-authenticator"
  requirement       = "ALTERNATIVE"
  priority          = 20
  depends_on        = [keycloak_authentication_execution.otp]
}

output "subflow_alias" {
  value = keycloak_authentication_subflow.second_factor.alias
}
