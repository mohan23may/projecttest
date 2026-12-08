output "hosts" {
  description = "Fully qualified names created."
  value       = concat([for h in var.gateway_hosts : "${h}.${var.zone}"], ["*.inference.${var.zone}"])
}
