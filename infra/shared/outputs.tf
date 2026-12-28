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
