output "ecs_cluster_name" {
  description = "Name of the Amazon ECS cluster."
  value       = aws_ecs_cluster.main.name
}

output "api_service_name" {
  description = "Name of the ECS Fargate On-Demand api service."
  value       = aws_ecs_service.api.name
}

output "worker_service_name" {
  description = "Name of the ECS Fargate Spot worker service."
  value       = aws_ecs_service.worker.name
}

output "alb_dns_name" {
  description = "Public DNS name of the Application Load Balancer."
  value       = aws_lb.api.dns_name
}

output "api_base_url" {
  description = "Base HTTP URL of the deployed docguard api."
  value       = "http://${aws_lb.api.dns_name}"
}

output "nat_gateway_id" {
  description = "Ephemeral lab NAT Gateway ID (destroyed automatically with infra/ecs)."
  value       = aws_nat_gateway.lab.id
}

output "api_task_role_arn" {
  description = "IAM Task Role ARN assigned to the api service (zero Bedrock permissions)."
  value       = aws_iam_role.api_task.arn
}

output "worker_task_role_arn" {
  description = "IAM Task Role ARN assigned to the worker service (scoped Bedrock + extraction-only DDB)."
  value       = aws_iam_role.worker_task.arn
}

output "api_log_group_name" {
  description = "CloudWatch Logs group name for api tasks."
  value       = aws_cloudwatch_log_group.api.name
}

output "worker_log_group_name" {
  description = "CloudWatch Logs group name for worker tasks."
  value       = aws_cloudwatch_log_group.worker.name
}
