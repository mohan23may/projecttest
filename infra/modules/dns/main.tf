# DNS records for the platform's public names (F.2), through RFC 2136 dynamic updates (hashicorp/dns). The TSIG key
# comes from the environment (DNS_UPDATE_KEYNAME, DNS_UPDATE_KEYSECRET, DNS_UPDATE_KEYALGORITHM), never from Git.

terraform {
  required_providers {
    dns = {
      source  = "hashicorp/dns"
      version = "~> 3.4"
    }
  }
}

# Every service behind the shared Envoy Gateway points at its load-balancer address.
resource "dns_a_record_set" "gateway" {
  for_each  = toset(var.gateway_hosts)
  zone      = "${var.zone}."
  name      = each.key
  addresses = var.gateway_addresses
  ttl       = var.ttl
}

# Inference endpoints: <endpoint>.inference.<zone>.
resource "dns_a_record_set" "inference_wildcard" {
  zone      = "${var.zone}."
  name      = "*.inference"
  addresses = var.gateway_addresses
  ttl       = var.ttl
}
