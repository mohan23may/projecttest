# Keycloak realm and clients (F.3, section 3.8). One `platform` realm brokers customer identity providers; every
# token carries the user's organisation (tenant) id in the `org` claim, which the console API and the per-tenant
# dashboards use (F.6, F.8). Customer identity providers are added per tenant by the platform product; the ones listed
# in `identity_providers` here are the operator's own (staff sign-in).

terraform {
  required_providers {
    keycloak = {
      source  = "keycloak/keycloak"
      version = "~> 5.11"
    }
  }
}

resource "keycloak_realm" "platform" {
  realm                    = var.realm
  enabled                  = true
  display_name             = var.display_name
  ssl_required             = "external"
  registration_allowed     = false
  login_with_email_allowed = true
  duplicate_emails_allowed = false
  access_token_lifespan    = "5m"
  sso_session_idle_timeout = "30m"
  sso_session_max_lifespan = "10h"
  password_policy          = "length(12) and notUsername and notEmail and passwordHistory(5)"

  security_defenses {
    headers {
      x_frame_options                     = "DENY"
      content_security_policy             = "frame-src 'self'; frame-ancestors 'self'; object-src 'none';"
      x_content_type_options              = "nosniff"
      strict_transport_security           = "max-age=31536000; includeSubDomains"
      referrer_policy                     = "no-referrer"
      x_robots_tag                        = "none"
      content_security_policy_report_only = ""
    }
    brute_force_detection {
      permanent_lockout                = false
      max_login_failures               = 10
      wait_increment_seconds           = 60
      max_failure_wait_seconds         = 900
      failure_reset_time_seconds       = 43200
      quick_login_check_milli_seconds  = 1000
      minimum_quick_login_wait_seconds = 60
    }
  }
}

# The console (Next.js) signs users in with the authorisation code flow and PKCE; it holds no secret.
resource "keycloak_openid_client" "console" {
  realm_id                        = keycloak_realm.platform.id
  client_id                       = "console"
  name                            = "Cloud console"
  enabled                         = true
  access_type                     = "PUBLIC"
  standard_flow_enabled           = true
  direct_access_grants_enabled    = false
  pkce_code_challenge_method      = "S256"
  valid_redirect_uris             = ["https://${var.console_host}/*"]
  valid_post_logout_redirect_uris = ["https://${var.console_host}/*"]
  web_origins                     = ["https://${var.console_host}"]
}

# The console API validates access tokens issued for this audience (it replaces AUTH_MODE=mock, F.3).
resource "keycloak_openid_client" "console_api" {
  realm_id                 = keycloak_realm.platform.id
  client_id                = "console-api"
  name                     = "Console API"
  enabled                  = true
  access_type              = "CONFIDENTIAL"
  standard_flow_enabled    = false
  service_accounts_enabled = true
}

resource "keycloak_openid_audience_protocol_mapper" "console_api_audience" {
  realm_id                 = keycloak_realm.platform.id
  client_id                = keycloak_openid_client.console.id
  name                     = "console-api-audience"
  included_client_audience = keycloak_openid_client.console_api.client_id
  add_to_access_token      = true
  add_to_id_token          = false
}

# Platform web applications signing staff and customers in with OIDC (confidential clients; their secrets are read
# from Keycloak into the secret store, never committed).
resource "keycloak_openid_client" "apps" {
  for_each                     = var.app_clients
  realm_id                     = keycloak_realm.platform.id
  client_id                    = each.key
  name                         = each.value.name
  enabled                      = true
  access_type                  = "CONFIDENTIAL"
  standard_flow_enabled        = true
  direct_access_grants_enabled = false
  pkce_code_challenge_method   = "S256"
  valid_redirect_uris          = each.value.redirect_uris
  web_origins                  = ["+"]
}

# Tenant id claim: the user attribute `organisation_id`, set when a user joins an organisation (F.3).
resource "keycloak_openid_user_attribute_protocol_mapper" "org" {
  for_each            = merge({ console = keycloak_openid_client.console.id }, { for k, c in keycloak_openid_client.apps : k => c.id })
  realm_id            = keycloak_realm.platform.id
  client_id           = each.value
  name                = "organisation-id"
  user_attribute      = "organisation_id"
  claim_name          = "org"
  claim_value_type    = "String"
  add_to_id_token     = true
  add_to_access_token = true
  add_to_userinfo     = true
}

resource "keycloak_openid_group_membership_protocol_mapper" "groups" {
  for_each            = merge({ console = keycloak_openid_client.console.id }, { for k, c in keycloak_openid_client.apps : k => c.id })
  realm_id            = keycloak_realm.platform.id
  client_id           = each.value
  name                = "groups"
  claim_name          = "groups"
  full_path           = false
  add_to_id_token     = true
  add_to_access_token = true
}

resource "keycloak_role" "realm" {
  for_each    = toset(["platform-operator", "org-admin"])
  realm_id    = keycloak_realm.platform.id
  name        = each.key
  description = each.key == "platform-operator" ? "Operates the platform (operator routes)" : "Administers one organisation"
}

# Operator staff sign in through the company identity provider (OIDC). Client secrets come from variables that are
# set from the secret store at plan time (TF_VAR_...), never from Git.
resource "keycloak_oidc_identity_provider" "staff" {
  for_each          = var.identity_providers
  realm             = keycloak_realm.platform.id
  alias             = each.key
  display_name      = each.value.display_name
  authorization_url = each.value.authorization_url
  token_url         = each.value.token_url
  client_id         = each.value.client_id
  client_secret     = var.identity_provider_secrets[each.key]
  default_scopes    = "openid profile email"
  trust_email       = true
  sync_mode         = "FORCE"
}
