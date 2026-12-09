output "issuer" {
  description = "OIDC issuer path of the customer realm (append to the Keycloak URL): the API's OIDC_ISSUER."
  value       = "/realms/${keycloak_realm.platform.realm}"
}

output "operator_issuer" {
  description = "OIDC issuer path of the operator realm: the API's OPERATOR_OIDC_ISSUER."
  value       = "/realms/${keycloak_realm.operator.realm}"
}

output "console_client_id" {
  value = keycloak_openid_client.console.client_id
}

output "console_client_secret" {
  description = "Secret of the console client, for oauth2-proxy. Written to the secret store by the pipeline; never logged."
  value       = keycloak_openid_client.console.client_secret
  sensitive   = true
}

output "api_audience" {
  description = "Audience the console API checks in access tokens (OIDC_AUDIENCE)."
  value       = keycloak_openid_client.console_api.client_id
}

output "operator_console_client_id" {
  value = keycloak_openid_client.operator_console.client_id
}

output "operator_console_client_secret" {
  value     = keycloak_openid_client.operator_console.client_secret
  sensitive = true
}

output "operator_api_audience" {
  description = "Audience of operator tokens (OPERATOR_OIDC_AUDIENCE)."
  value       = keycloak_openid_client.operator_api.client_id
}
