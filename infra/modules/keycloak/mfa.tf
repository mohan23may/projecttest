# Second factor for organisation admins in the customer realm (docs/SECURITY.md).
#
# Browser flow "browser-org-admin-mfa" (bound as the realm's browser flow):
#   Cookie                                   ALTERNATIVE   (an existing SSO session)
#   Identity Provider Redirector             ALTERNATIVE   (kc_idp_hint: straight to the customer's identity provider)
#   forms                                    ALTERNATIVE
#     Username Password Form                 REQUIRED
#     org admin                              CONDITIONAL
#       Condition - user role = org-admin    REQUIRED
#       second factor                        REQUIRED
#         OTP Form                           ALTERNATIVE
#         WebAuthn Authenticator             ALTERNATIVE
# An org admin with no second factor yet is sent through OTP set-up (CONFIGURE_TOTP) before the session is created.
#
# Users who come through a customer identity provider are checked after the broker login with the same condition
# ("post-broker-org-admin-mfa"), unless that provider is trusted to have done MFA itself (trust_idp_mfa).

resource "keycloak_authentication_flow" "browser_mfa" {
  realm_id    = keycloak_realm.platform.id
  alias       = "browser-org-admin-mfa"
  description = "Browser sign-in; organisation admins need OTP or WebAuthn"
}

resource "keycloak_authentication_execution" "browser_cookie" {
  realm_id          = keycloak_realm.platform.id
  parent_flow_alias = keycloak_authentication_flow.browser_mfa.alias
  authenticator     = "auth-cookie"
  requirement       = "ALTERNATIVE"
  priority          = 10
}

resource "keycloak_authentication_execution" "browser_idp_redirector" {
  realm_id          = keycloak_realm.platform.id
  parent_flow_alias = keycloak_authentication_flow.browser_mfa.alias
  authenticator     = "identity-provider-redirector"
  requirement       = "ALTERNATIVE"
  priority          = 20
  depends_on        = [keycloak_authentication_execution.browser_cookie]
}

resource "keycloak_authentication_subflow" "browser_forms" {
  realm_id          = keycloak_realm.platform.id
  parent_flow_alias = keycloak_authentication_flow.browser_mfa.alias
  alias             = "browser-org-admin-mfa forms"
  provider_id       = "basic-flow"
  requirement       = "ALTERNATIVE"
  priority          = 30
  depends_on        = [keycloak_authentication_execution.browser_idp_redirector]
}

resource "keycloak_authentication_execution" "browser_password" {
  realm_id          = keycloak_realm.platform.id
  parent_flow_alias = keycloak_authentication_subflow.browser_forms.alias
  authenticator     = "auth-username-password-form"
  requirement       = "REQUIRED"
  priority          = 10
}

module "browser_admin_mfa" {
  source            = "./second-factor"
  realm_id          = keycloak_realm.platform.id
  parent_flow_alias = keycloak_authentication_subflow.browser_forms.alias
  alias_prefix      = "browser-org-admin-mfa"
  condition_role    = keycloak_role.org_admin.name
  priority          = 20
  depends_on        = [keycloak_authentication_execution.browser_password]
}

resource "keycloak_authentication_flow" "post_broker_mfa" {
  realm_id    = keycloak_realm.platform.id
  alias       = "post-broker-org-admin-mfa"
  description = "After a customer identity provider: organisation admins need OTP or WebAuthn here too"
}

module "post_broker_admin_mfa" {
  source            = "./second-factor"
  realm_id          = keycloak_realm.platform.id
  parent_flow_alias = keycloak_authentication_flow.post_broker_mfa.alias
  alias_prefix      = "post-broker-org-admin-mfa"
  condition_role    = keycloak_role.org_admin.name
  priority          = 10
}

resource "keycloak_authentication_bindings" "platform" {
  realm_id     = keycloak_realm.platform.id
  browser_flow = keycloak_authentication_flow.browser_mfa.alias
  depends_on   = [module.browser_admin_mfa]
}

resource "keycloak_required_action" "platform_configure_totp" {
  realm_id = keycloak_realm.platform.id
  alias    = "CONFIGURE_TOTP"
  name     = "Configure OTP"
  enabled  = true
}

resource "keycloak_required_action" "platform_webauthn_register" {
  realm_id = keycloak_realm.platform.id
  alias    = "webauthn-register"
  name     = "Webauthn Register"
  enabled  = true
}
