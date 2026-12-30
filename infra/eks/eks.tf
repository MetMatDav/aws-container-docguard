resource "aws_eks_cluster" "main" {
  name                          = local.cluster_name
  role_arn                      = aws_iam_role.eks_cluster.arn
  version                       = var.kubernetes_version
  bootstrap_self_managed_addons = false
  enabled_cluster_log_types     = ["api", "audit", "authenticator"]

  access_config {
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = true
  }

  vpc_config {
    subnet_ids              = data.terraform_remote_state.shared.outputs.private_subnet_ids
    endpoint_private_access = true
    endpoint_public_access  = true
    public_access_cidrs     = var.allowed_ingress_cidrs
  }

  compute_config {
    enabled       = true
    node_pools    = ["general-purpose", "system"]
    node_role_arn = aws_iam_role.eks_node.arn
  }

  kubernetes_network_config {
    elastic_load_balancing {
      enabled = true
    }
  }

  storage_config {
    block_storage {
      enabled = true
    }
  }

  tags = {
    Name = local.cluster_name
  }

  depends_on = [
    aws_iam_role_policy_attachment.eks_cluster,
    aws_iam_role_policy_attachment.eks_node,
    aws_route.private_nat,
    aws_ec2_tag.subnet_cluster_shared,
  ]
}

resource "aws_eks_pod_identity_association" "api" {
  cluster_name    = aws_eks_cluster.main.name
  namespace       = var.k8s_namespace
  service_account = "docguard-api"
  role_arn        = aws_iam_role.api_pod.arn
}

resource "aws_eks_pod_identity_association" "worker" {
  cluster_name    = aws_eks_cluster.main.name
  namespace       = var.k8s_namespace
  service_account = "docguard-worker"
  role_arn        = aws_iam_role.worker_pod.arn
}

resource "aws_eks_pod_identity_association" "keda" {
  cluster_name    = aws_eks_cluster.main.name
  namespace       = var.keda_namespace
  service_account = "keda-operator"
  role_arn        = aws_iam_role.keda_operator.arn
}
