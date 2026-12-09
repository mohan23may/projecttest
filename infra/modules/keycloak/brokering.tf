# Customer single sign-on: Keycloak brokers each customer's own identity provider (OIDC or SAML) in the customer realm
# (SPEC.md 17.4; docs/IDENTITY-AND-ROLES.md). Per provider:
# - every user who signs in through it gets that customer's organisation id (`organisation_id` -> `tenant_id` claim),
#   set by the provider mapper (FORCE: re-applied at each sign-in, so a user cannot carry another tenant's id);
# - members of the customer's admin group (an IdP claim or SAML attribute) join `org-admins` and so become organisation
#   admins, and must pass the second factor here unless `trust_idp_mfa` says the customer's provider already did MFA;
# - the provider's email is trusted only when `trust_email` is set (the console API refuses unverified emails).
# Client secrets come from `customer_identity_provider_secrets` (TF_VAR_ from the secret store), never from Git.

locals {
  oidc_idps = { for k, v in var.customer_identity_providers : k => v if v.protocol == "oidc" }
  saml_idps = { for k, v in var.customer_identity_providers : k => v if v.protocol == "saml" }
}

resource "keycloak_oidc_identity_provider" "customer" {
  for_each                     = local.oidc_idps
  realm                        = keycloak_realm.platform.id
  alias                        = each.key
  display_name                 = each.value.display_name
  authorization_url            = each.value.oidc.authorization_url
  token_url                    = each.value.oidc.token_url
  jwks_url                     = each.value.oidc.jwks_url
  issuer                       = each.value.oidc.issuer
  logout_url                   = each.value.oidc.logout_url
  client_id                    = each.value.oidc.client_id
  client_secret                = var.customer_identity_provider_secrets[each.key]
  validate_signature           = true
  default_scopes               = "openid profile email"
  trust_email                  = each.value.trust_email
  store_token                  = false
  sync_mode                    = "FORCE"
  hide_on_login_page           = true   # customers arrive with kc_idp_hint or their e-mail domain
  post_broker_login_flow_alias = each.value.trust_idp_mfa ? null : keycloak_authentication_flow.post_broker_mfa.alias
  extra_config                 = { pkceEnabled = "true", pkceMethod = "S256" }
}

resource "keycloak_saml_identity_provider" "customer" {
  for_each                     = local.saml_idps
  realm                        = keycloak_realm.platform.id
  alias                        = each.key
  display_name                 = each.value.display_name
  entity_id                    = "https://${var.keycloak_host}/realms/${keycloak_realm.platform.realm}"
  single_sign_on_service_url   = each.value.saml.sso_url
  single_logout_service_url    = each.value.saml.slo_url
  signing_certificate          = each.value.saml.signing_certificate
  validate_signature           = true
  want_assertions_signed       = true
  want_authn_requests_signed   = true
  post_binding_response        = true
  post_binding_authn_request   = true
  post_binding_logout          = true
  name_id_policy_format        = "Email"
  principal_type               = "SUBJECT"
  trust_email                  = each.value.trust_email
  store_token                  = false
  sync_mode                    = "FORCE"
  hide_on_login_page           = true
  post_broker_login_flow_alias = each.value.trust_idp_mfa ? null : keycloak_authentication_flow.post_broker_mfa.alias

  lifecycle {
    precondition {
      condition     = var.keycloak_host != null
      error_message = "Set keycloak_host: SAML service-provider entity ids are built from it."
    }
  }
}

locals {
  customer_idp_aliases = merge(
    { for k, p in keycloak_oidc_identity_provider.customer : k => p.alias },
    { for k, p in keycloak_saml_identity_provider.customer : k => p.alias },
  )
}

# The customer's organisation id on every user from this provider.
resource "keycloak_hardcoded_attribute_identity_provider_mapper" "tenant" {
  for_each                = local.customer_idp_aliases
  realm                   = keycloak_realm.platform.id
  name                    = "tenant-id"
  identity_provider_alias = each.value
  attribute_name          = "organisation_id"
  attribute_value         = var.customer_identity_providers[each.key].tenant_id
  user_session            = false
  extra_config            = { syncMode = "FORCE" }
}

# The customer's admin group or role, from their provider, makes the user a member of org-admins.
resource "keycloak_custom_identity_provider_mapper" "admins" {
  for_each                 = { for k, v in local.customer_idp_aliases : k => v if var.customer_identity_providers[k].admin_claim != null }
  realm                    = keycloak_realm.platform.id
  name                     = "org-admins"
  identity_provider_alias  = each.value
  identity_provider_mapper = var.customer_identity_providers[each.key].protocol == "oidc" ? "oidc-advanced-group-idp-mapper" : "saml-advanced-group-idp-mapper"
  extra_config = merge(
    { syncMode = "FORCE", group = "/${keycloak_group.org_admins.name}", "are.claim.values.regex" = "false", "are.attribute.values.regex" = "false" },
    var.customer_identity_providers[each.key].protocol == "oidc"
    ? { claims = jsonencode([{ key = var.customer_identity_providers[each.key].admin_claim.name, value = var.customer_identity_providers[each.key].admin_claim.value }]) }
    : { attributes = jsonencode([{ key = var.customer_identity_providers[each.key].admin_claim.name, value = var.customer_identity_providers[each.key].admin_claim.value }]) },
  )
}
