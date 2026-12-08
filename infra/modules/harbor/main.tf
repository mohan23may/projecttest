# Harbor projects, proxy caches and replication (F.2, section 3.3, section 3.10 "mirrored to the private registry").
#
# - Proxy-cache projects mirror the upstream registries the platform pulls from; nodes' containerd mirrors point at
#   them, so every image a cluster runs passes through Harbor and its Trivy scanner.
# - `platform` holds the platform's own images (console API and web, vLLM builds); `models` holds model artefacts.
# - Production replicates `platform` to the second site's Harbor (A1.24 second-site fail-over).

terraform {
  required_providers {
    harbor = {
      source  = "goharbor/harbor"
      version = "~> 3.10"
    }
  }
}

resource "harbor_registry" "upstream" {
  for_each      = var.proxy_caches
  name          = each.key
  provider_name = each.value.provider_name
  endpoint_url  = each.value.endpoint_url
  description   = "Upstream for the ${each.key} proxy-cache project"
}

resource "harbor_project" "proxy" {
  for_each               = var.proxy_caches
  name                   = each.key
  registry_id            = harbor_registry.upstream[each.key].registry_id
  public                 = false
  vulnerability_scanning = true
  storage_quota          = each.value.storage_quota_gb
}

resource "harbor_project" "platform" {
  for_each               = toset(["platform", "inference", "models"])
  name                   = each.key
  public                 = false
  vulnerability_scanning = true
  auto_sbom_generation   = true
  # Images with a critical finding cannot be pulled (F.7 scan gate at run time, not only in the pipeline).
  deployment_security = var.deployment_security
  storage_quota       = var.platform_storage_quota_gb
}

# Retention keeps what a rule matches and deletes the rest: release tags (v*) always stay, anything else stays while
# it has been pulled in the last 90 days.
resource "harbor_retention_policy" "platform" {
  for_each = harbor_project.platform
  scope    = each.value.id
  schedule = "Daily"
  rule {
    always_retain = true
    repo_matching = "**"
    tag_matching  = "v*"
  }
  rule {
    n_days_since_last_pull = 90
    repo_matching          = "**"
    tag_matching           = "**"
  }
}

resource "harbor_garbage_collection" "main" {
  schedule        = "weekly"
  delete_untagged = true
}

resource "harbor_interrogation_services" "main" {
  default_scanner           = "Trivy"
  vulnerability_scan_policy = "Daily"
}

resource "harbor_registry" "replica" {
  count         = var.replica_url == null ? 0 : 1
  name          = "second-site"
  provider_name = "harbor"
  endpoint_url  = var.replica_url
  description   = "Harbor at the second site (fail-over target)"
}

resource "harbor_replication" "to_replica" {
  for_each           = var.replica_url == null ? toset([]) : toset(["platform", "inference", "models"])
  name               = "${each.key}-to-second-site"
  action             = "push"
  registry_id        = harbor_registry.replica[0].registry_id
  schedule           = "event_based"
  override           = true
  deletion           = false
  execute_on_changed = true
  filters {
    name = "${each.key}/**"
  }
}
