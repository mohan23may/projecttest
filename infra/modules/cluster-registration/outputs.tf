output "cluster_spec_yaml" {
  description = "Cluster specification for Rafay (rctl apply -f), rendered from the variables."
  value       = terraform_data.rafay_cluster.output.spec
}

output "argocd_cluster_labels" {
  description = "Labels for the cluster's Argo CD cluster secret."
  value       = local.argocd_cluster_labels
}

output "gpu_count" {
  description = "GPUs the cluster contributes to the environment's pool."
  value       = sum([for p in var.node_pools : p.nodes * p.gpus_per_node])
}
