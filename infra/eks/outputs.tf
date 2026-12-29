output "cluster_name" {
  description = "Name of the ephemeral Amazon EKS Auto Mode cluster."
  value       = aws_eks_cluster.main.name
}

output "cluster_arn" {
  description = "ARN of the Amazon EKS Auto Mode cluster."
  value       = aws_eks_cluster.main.arn
}

output "cluster_endpoint" {
  description = "Kubernetes API server endpoint URL."
  value       = aws_eks_cluster.main.endpoint
}

output "cluster_version" {
  description = "Running Kubernetes version on the EKS cluster."
  value       = aws_eks_cluster.main.version
}

output "kubeconfig_command" {
  description = "AWS CLI command to configure local kubectl for this EKS cluster."
  value       = "aws eks update-kubeconfig --region ${var.aws_region} --name ${aws_eks_cluster.main.name}"
}

output "api_pod_role_arn" {
  description = "IAM role ARN bound to docguard/docguard-api via EKS Pod Identity."
  value       = aws_iam_role.api_pod.arn
}

output "worker_pod_role_arn" {
  description = "IAM role ARN bound to docguard/docguard-worker via EKS Pod Identity."
  value       = aws_iam_role.worker_pod.arn
}

output "keda_operator_role_arn" {
  description = "IAM role ARN bound to keda/keda-operator via EKS Pod Identity."
  value       = aws_iam_role.keda_operator.arn
}

output "nat_gateway_id" {
  description = "ID of the ephemeral lab NAT Gateway (destroyed with infra/eks)."
  value       = aws_nat_gateway.lab.id
}
