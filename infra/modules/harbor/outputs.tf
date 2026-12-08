output "proxy_cache_projects" {
  description = "Proxy-cache project names, for the nodes' containerd mirror configuration."
  value       = { for k, p in harbor_project.proxy : k => p.name }
}

output "platform_projects" {
  description = "Projects for the platform's own images and model artefacts."
  value       = [for p in harbor_project.platform : p.name]
}
