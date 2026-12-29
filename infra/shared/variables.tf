variable "aws_region" {
  description = "AWS region for shared resources and Budgets API (must be us-east-1)."
  type        = string
  default     = "us-east-1"

  validation {
    condition     = var.aws_region == "us-east-1"
    error_message = "aws_region must be us-east-1 for aws-container-docguard and AWS Budgets."
  }
}

variable "project_prefix" {
  description = "Short lowercase prefix applied to all shared AWS resources."
  type        = string
  default     = "docguard"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,20}$", var.project_prefix))
    error_message = "project_prefix must be lowercase alphanumeric with hyphens only."
  }
}

variable "environment" {
  description = "Deployment environment label (for example: lab)."
  type        = string
  default     = "lab"
}

variable "cost_center" {
  description = "Cost allocation tag value used in AWS Cost Explorer and Kubernetes labels."
  type        = string
  default     = "docguard"
}

variable "monthly_budget_limit_usd" {
  description = "Hard monthly USD ceiling for the AWS Budgets guardrail."
  type        = number
  default     = 20

  validation {
    condition     = var.monthly_budget_limit_usd > 0 && var.monthly_budget_limit_usd <= 20
    error_message = "monthly_budget_limit_usd must be > 0 and <= 20 USD per project FinOps policy."
  }
}

variable "budget_alert_thresholds" {
  description = "ACTUAL percentage thresholds for budget alerts (25/50/75/100 = $5/$10/$15/$20 at $20 cap)."
  type        = list(number)
  default     = [25, 50, 75, 100]

  validation {
    condition     = length(var.budget_alert_thresholds) > 0 && alltrue([for t in var.budget_alert_thresholds : t > 0 && t <= 100])
    error_message = "budget_alert_thresholds must contain percentages between 1 and 100."
  }
}

variable "budget_alert_emails" {
  description = "Email addresses notified when ACTUAL or FORECASTED spend crosses thresholds. Supply via gitignored terraform.tfvars or TF_VAR_budget_alert_emails."
  type        = list(string)

  validation {
    condition     = length(var.budget_alert_emails) > 0
    error_message = "Provide at least one alert email via terraform.tfvars (gitignored) or TF_VAR_budget_alert_emails."
  }
}

variable "vpc_cidr" {
  description = "CIDR block for the shared 2-AZ lab VPC."
  type        = string
  default     = "10.42.0.0/16"

  validation {
    condition     = can(cidrhost(var.vpc_cidr, 0))
    error_message = "vpc_cidr must be a valid IPv4 CIDR block."
  }
}

variable "s3_expiration_days" {
  description = "Number of days before uploaded lab PDFs expire automatically from S3."
  type        = number
  default     = 7

  validation {
    condition     = var.s3_expiration_days >= 1 && var.s3_expiration_days <= 30
    error_message = "s3_expiration_days must be between 1 and 30 days for lab FinOps hygiene."
  }
}

variable "sqs_visibility_timeout_seconds" {
  description = "SQS visibility timeout in seconds (must exceed worker stopTimeout + p95 inference latency)."
  type        = number
  default     = 90

  validation {
    condition     = var.sqs_visibility_timeout_seconds >= 60 && var.sqs_visibility_timeout_seconds <= 300
    error_message = "sqs_visibility_timeout_seconds must be between 60 and 300 seconds."
  }
}
