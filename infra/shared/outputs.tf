output "aws_account_id" {
  description = "Target AWS account ID where shared FinOps guardrails are deployed."
  value       = data.aws_caller_identity.current.account_id
}

output "aws_region" {
  description = "Target AWS region."
  value       = var.aws_region
}

output "budget_name" {
  description = "Name of the monthly AWS Budgets guardrail."
  value       = aws_budgets_budget.project_monthly.name
}

output "budget_arn" {
  description = "ARN of the monthly AWS Budgets guardrail."
  value       = aws_budgets_budget.project_monthly.arn
}

output "budget_limit_usd" {
  description = "Configured monthly USD cap."
  value       = aws_budgets_budget.project_monthly.limit_amount
}

output "vpc_id" {
  description = "ID of the shared 2-AZ VPC."
  value       = aws_vpc.main.id
}

output "vpc_cidr" {
  description = "CIDR block of the shared VPC."
  value       = aws_vpc.main.cidr_block
}

output "public_subnet_ids" {
  description = "Public subnet IDs across 2 AZs (ALB and ephemeral lab NAT Gateway)."
  value       = aws_subnet.public[*].id
}

output "private_subnet_ids" {
  description = "Private subnet IDs across 2 AZs (ECS Fargate tasks and EKS worker nodes)."
  value       = aws_subnet.private[*].id
}

output "private_route_table_id" {
  description = "Private route table ID where ephemeral compute stacks attach a temporary NAT route."
  value       = aws_route_table.private.id
}

output "ecr_api_repository_url" {
  description = "ECR repository URL for the api container image."
  value       = aws_ecr_repository.services["api"].repository_url
}

output "ecr_api_repository_arn" {
  description = "ECR repository ARN for the api container image."
  value       = aws_ecr_repository.services["api"].arn
}

output "ecr_worker_repository_url" {
  description = "ECR repository URL for the worker container image."
  value       = aws_ecr_repository.services["worker"].repository_url
}

output "ecr_worker_repository_arn" {
  description = "ECR repository ARN for the worker container image."
  value       = aws_ecr_repository.services["worker"].arn
}

output "s3_bucket_name" {
  description = "Private S3 bucket name for uploaded invoice PDFs."
  value       = aws_s3_bucket.uploads.id
}

output "s3_bucket_arn" {
  description = "Private S3 bucket ARN for uploaded invoice PDFs."
  value       = aws_s3_bucket.uploads.arn
}

output "sqs_queue_url" {
  description = "Main SQS job queue URL."
  value       = aws_sqs_queue.jobs.url
}

output "sqs_queue_name" {
  description = "Main SQS job queue name (used by CloudWatch alarms and KEDA)."
  value       = aws_sqs_queue.jobs.name
}

output "sqs_queue_arn" {
  description = "Main SQS job queue ARN."
  value       = aws_sqs_queue.jobs.arn
}

output "sqs_dlq_url" {
  description = "Dead-letter SQS queue URL."
  value       = aws_sqs_queue.jobs_dlq.url
}

output "sqs_dlq_arn" {
  description = "Dead-letter SQS queue ARN."
  value       = aws_sqs_queue.jobs_dlq.arn
}

output "ddb_table_name" {
  description = "DynamoDB jobs table name."
  value       = aws_dynamodb_table.jobs.name
}

output "ddb_table_arn" {
  description = "DynamoDB jobs table ARN."
  value       = aws_dynamodb_table.jobs.arn
}
