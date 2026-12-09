# Operator realm: Sharon AI platform staff only (docs/SECURITY.md). Separate from the customer realm so that no
# customer account, customer identity provider or customer admin can ever hold the operator role.
# - MFA (OTP or WebAuthn) for everyone, on every sign-in, also after the staff identity provider.
# - Tighter lifetimes and lockout than the customer realm.
# - The console API's operator routes accept only access tokens from this realm with audience `operator-api` and the
#   realm role `platform-operator` (OPERATOR_OIDC_ISSUER, OPERATOR_OIDC_AUDIENCE, OPERATOR_ROLE).

resource "keycloak_realm" "operator" {
  realm                    = var.operator_realm
  enabled                  = true
  display_name             = "${var.display_name} operators"
  ssl_required             = "all"
  registration_allowed     = false
  reset_password_allowed   = false   # staff reset through the staff identity provider or an admin
  remember_me              = false
  login_with_email_allowed = true
  duplicate_emails_allowed = false

  access_token_lifespan        = var.operator_session.access_token_lifespan
  sso_session_idle_timeout     = var.operator_session.idle_timeout
  sso_session_max_lifespan     = var.operator_session.max_lifespan
  client_session_idle_timeout  = var.operator_session.idle_timeout
  client_session_max_lifespan  = var.operator_session.max_lifespan
  offline_session_idle_timeout = var.operator_session.idle_timeout
  revoke_refresh_token         = true
  refresh_token_max_reuse      = 0

  password_policy = var.operator_password_policy

  otp_policy {
    type              = "totp"
    algorithm         = "HmacSHA256"
    digits            = 6
    period            = 30
    look_ahead_window = 1
    code_reusable     = false
  }

  web_authn_policy {
    relying_party_entity_name         = "${var.display_name} operators"
    relying_party_id                  = var.webauthn_rp_id
    signature_algorithms              = ["ES256", "RS256"]
    user_verification_requirement     = "required"
    avoid_same_authenticator_register = true
  }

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
      max_login_failures               = 3
      max_secondary_auth_failures      = 3
      wait_increment_seconds           = 300
      max_failure_wait_seconds         = 3600
      failure_reset_time_seconds       = 43200
      quick_login_check_milli_seconds  = 1000
      minimum_quick_login_wait_seconds = 120
    }
  }
}

resource "keycloak_role" "platform_operator" {
  realm_id    = keycloak_realm.operator.id
  name        = "platform-operator"
  description = "Operates the platform: the console API's operator routes (/v1/internal)"
}

# The operator console's sign-in client (a second oauth2-proxy release in front of the operator views).
resource "keycloak_openid_client" "operator_console" {
  realm_id                        = keycloak_realm.operator.id
  client_id                       = "operator-console"
  name                            = "Operator console"
  enabled                         = true
  access_type                     = "CONFIDENTIAL"
  standard_flow_enabled           = true
  implicit_flow_enabled           = false
  direct_access_grants_enabled    = false
  service_accounts_enabled        = false
  pkce_code_challenge_method      = "S256"
  valid_redirect_uris             = ["https://${local.operator_console_host}/oauth2/callback"]
  valid_post_logout_redirect_uris = ["https://${local.operator_console_host}/*"]
  web_origins                     = ["https://${local.operator_console_host}"]
}

resource "keycloak_openid_client" "operator_api" {
  realm_id                     = keycloak_realm.operator.id
  client_id                    = "operator-api"
  name                         = "Console API (operator routes)"
  enabled                      = true
  access_type                  = "CONFIDENTIAL"
  standard_flow_enabled        = false
  direct_access_grants_enabled = false
  service_accounts_enabled     = false
}

resource "keycloak_openid_audience_protocol_mapper" "operator_api_audience" {
  realm_id                 = keycloak_realm.operator.id
  client_id                = keycloak_openid_client.operator_console.id
  name                     = "operator-api-audience"
  included_client_audience = keycloak_openid_client.operator_api.client_id
  add_to_access_token      = true
  add_to_id_token          = false
}

# Browser flow: cookie, or the staff identity provider, or username and password; then always a second factor.
resource "keycloak_authentication_flow" "operator_browser" {
  realm_id    = keycloak_realm.operator.id
  alias       = "operator-browser-mfa"
  description = "Operator sign-in; OTP or WebAuthn for everyone"
}

resource "keycloak_authentication_execution" "operator_cookie" {
  realm_id          = keycloak_realm.operator.id
  parent_flow_alias = keycloak_authentication_flow.operator_browser.alias
  authenticator     = "auth-cookie"
  requirement       = "ALTERNATIVE"
  priority          = 10
}

resource "keycloak_authentication_execution" "operator_idp_redirector" {
  realm_id          = keycloak_realm.operator.id
  parent_flow_alias = keycloak_authentication_flow.operator_browser.alias
  authenticator     = "identity-provider-redirector"
  requirement       = "ALTERNATIVE"
  priority          = 20
  depends_on        = [keycloak_authentication_execution.operator_cookie]
}

resource "keycloak_authentication_subflow" "operator_forms" {
  realm_id          = keycloak_realm.operator.id
  parent_flow_alias = keycloak_authentication_flow.operator_browser.alias
  alias             = "operator-browser-mfa forms"
  provider_id       = "basic-flow"
  requirement       = "ALTERNATIVE"
  priority          = 30
  depends_on        = [keycloak_authentication_execution.operator_idp_redirector]
}

resource "keycloak_authentication_execution" "operator_password" {
  realm_id          = keycloak_realm.operator.id
  parent_flow_alias = keycloak_authentication_subflow.operator_forms.alias
  authenticator     = "auth-username-password-form"
  requirement       = "REQUIRED"
  priority          = 10
}

module "operator_browser_mfa" {
  source            = "./second-factor"
  realm_id          = keycloak_realm.operator.id
  parent_flow_alias = keycloak_authentication_subflow.operator_forms.alias
  alias_prefix      = "operator-browser-mfa"
  priority          = 20
  depends_on        = [keycloak_authentication_execution.operator_password]
}

# After the staff identity provider: the second factor here as well.
resource "keycloak_authentication_flow" "operator_post_broker" {
  realm_id    = keycloak_realm.operator.id
  alias       = "operator-post-broker-mfa"
  description = "After the staff identity provider: OTP or WebAuthn"
}

module "operator_post_broker_mfa" {
  source            = "./second-factor"
  realm_id          = keycloak_realm.operator.id
  parent_flow_alias = keycloak_authentication_flow.operator_post_broker.alias
  alias_prefix      = "operator-post-broker-mfa"
  priority          = 10
}

resource "keycloak_authentication_bindings" "operator" {
  realm_id     = keycloak_realm.operator.id
  browser_flow = keycloak_authentication_flow.operator_browser.alias
  depends_on   = [module.operator_browser_mfa]
}

# Every operator enrols a second factor at first sign-in.
resource "keycloak_required_action" "operator_configure_totp" {
  realm_id       = keycloak_realm.operator.id
  alias          = "CONFIGURE_TOTP"
  name           = "Configure OTP"
  enabled        = true
  default_action = true
}

resource "keycloak_required_action" "operator_webauthn_register" {
  realm_id = keycloak_realm.operator.id
  alias    = "webauthn-register"
  name     = "Webauthn Register"
  enabled  = true
}

# Staff sign in through the company identity provider (OIDC). Client secrets come from variables that are set from the
# secret store at plan time (TF_VAR_...), never from Git. The platform-operator role is granted in this realm by an
# admin (or a mapper the security team adds), never by default.
resource "keycloak_oidc_identity_provider" "staff" {
  for_each                     = var.identity_providers
  realm                        = keycloak_realm.operator.id
  alias                        = each.key
  display_name                 = each.value.display_name
  authorization_url            = each.value.authorization_url
  token_url                    = each.value.token_url
  jwks_url                     = each.value.jwks_url
  issuer                       = each.value.issuer
  client_id                    = each.value.client_id
  client_secret                = var.identity_provider_secrets[each.key]
  default_scopes               = "openid profile email"
  validate_signature           = each.value.jwks_url != null
  trust_email                  = true
  store_token                  = false
  sync_mode                    = "FORCE"
  post_broker_login_flow_alias = keycloak_authentication_flow.operator_post_broker.alias
  extra_config                 = { pkceEnabled = "true", pkceMethod = "S256" }
}
