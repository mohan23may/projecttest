# Platform cluster registration (F.2, C.1, C.2). Each cluster is created and managed by Rafay (section 3.4); this
# module holds what the platform needs to know about it and what Argo CD needs to deploy the blueprint to it.
#
# NOT BUILT: the Rafay call itself. There is no public Rafay API reference for this programme (docs/PROGRAMME-BUILD.md
# rule 1), so no Rafay provider resource is declared. The module renders the cluster specification Rafay will be
# given (for `rctl apply` or the Rafay provider once the reference and credentials exist) and the labels of the Argo
# CD cluster secret that select the environment's ApplicationSet (deploy/argocd/platform-apps). Replace
# `terraform_data.rafay_cluster` with the Rafay provider's cluster resource when access exists.

locals {
  cluster_spec = {
    apiVersion = "infra.k8smgmt.io/v3"
    kind       = "Cluster"
    metadata = {
      name    = var.cluster_name
      project = var.rafay_project
      labels = {
        "platform.example/environment" = var.environment
        "platform.example/site"        = var.site
      }
    }
    spec = {
      type      = var.cluster_type
      blueprint = { name = var.rafay_blueprint, version = var.rafay_blueprint_version }
      config = {
        kubernetesVersion = var.kubernetes_version
        location          = var.site
        nodePools = [for name, pool in var.node_pools : {
          name     = name
          gpuType  = pool.gpu_type
          gpuCount = pool.gpus_per_node
          nodes    = pool.nodes
          labels   = pool.gpu_type == null ? {} : { "nvidia.com/gpu.present" = "true" }
          taints   = pool.gpu_type == null ? [] : [{ key = "nvidia.com/gpu", value = "present", effect = "NoSchedule" }]
        }]
      }
    }
  }

  # Labels for the Argo CD cluster secret; the secret itself (with the cluster's credentials) is written by the
  # registration job from the secret store, never by this module.
  argocd_cluster_labels = {
    "argocd.argoproj.io/secret-type" = "cluster"
    "platform.example/environment"   = var.environment
    "platform.example/site"          = var.site
  }
}

resource "terraform_data" "rafay_cluster" {
  input = {
    api_endpoint = var.rafay_api_endpoint
    spec         = yamlencode(local.cluster_spec)
  }
}
