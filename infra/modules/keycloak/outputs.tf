output "issuer" {
  description = "OIDC issuer path of the realm (append to the Keycloak URL)."
  value       = "/realms/${keycloak_realm.platform.realm}"
}

output "console_client_id" {
  value = keycloak_openid_client.console.client_id
}

output "api_audience" {
  description = "Audience the console API checks in access tokens."
  value       = keycloak_openid_client.console_api.client_id
}
