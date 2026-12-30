variable "aws_region" {
  description = "AWS region for the ephemeral ECS stack (must be us-east-1)."
  type        = string
  default     = "us-east-1"

  validation {
    condition     = var.aws_region == "us-east-1"
    error_message = "aws_region must be us-east-1."
  }
}

variable "project_prefix" {
  description = "Short lowercase prefix matching infra/shared."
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
  description = "Cost allocation tag value used in AWS Cost Explorer."
  type        = string
  default     = "docguard"
}

variable "image_tag" {
  description = "Immutable ECR image tag shared by api and worker containers (never latest)."
  type        = string

  validation {
    condition     = length(var.image_tag) > 0 && lower(var.image_tag) != "latest"
    error_message = "image_tag must be a non-empty immutable tag (do not use latest)."
  }
}

variable "allowed_ingress_cidrs" {
  description = "CIDR blocks permitted to reach the public lab ALB on HTTP port 80 (restrict to your /32 IP)."
  type        = list(string)

  validation {
    condition = (
      length(var.allowed_ingress_cidrs) > 0 &&
      alltrue([for c in var.allowed_ingress_cidrs : can(cidrhost(c, 0)) && c != "0.0.0.0/0"])
    )
    error_message = "Provide valid non-wildcard IPv4 CIDR blocks in allowed_ingress_cidrs (0.0.0.0/0 is forbidden)."
  }
}

variable "api_desired_count" {
  description = "Number of Fargate On-Demand api tasks."
  type        = number
  default     = 1
}

variable "api_cpu" {
  description = "Fargate CPU units for the api task (256 = 0.25 vCPU)."
  type        = number
  default     = 256
}

variable "api_memory" {
  description = "Fargate memory in MiB for the api task."
  type        = number
  default     = 512
}

variable "worker_desired_count" {
  description = "Initial desired count for worker tasks (managed by SQS Step Scaling after creation)."
  type        = number
  default     = 0
}

variable "worker_min_capacity" {
  description = "Minimum worker tasks for Application Auto Scaling (0 enables true scale-to-zero)."
  type        = number
  default     = 0
}

variable "worker_max_capacity" {
  description = "Maximum worker tasks allowed during burst load tests."
  type        = number
  default     = 6

  validation {
    condition     = var.worker_max_capacity >= 1 && var.worker_max_capacity <= 10
    error_message = "worker_max_capacity must be between 1 and 10 to protect the lab budget."
  }
}

variable "worker_cpu" {
  description = "Fargate Spot CPU units for the worker task (512 = 0.5 vCPU)."
  type        = number
  default     = 512
}

variable "worker_memory" {
  description = "Fargate Spot memory in MiB for the worker task."
  type        = number
  default     = 1024
}

variable "bedrock_mode" {
  description = "Worker inference mode: bedrock (live Bedrock Converse API) or stub ($0 compute benchmark)."
  type        = string
  default     = "bedrock"

  validation {
    condition     = contains(["bedrock", "stub"], var.bedrock_mode)
    error_message = "bedrock_mode must be either bedrock or stub."
  }
}

variable "bedrock_model_id" {
  description = "Bedrock model or cross-region inference profile ID (ADR-0004 default: Nova 2 Lite)."
  type        = string
  default     = "us.amazon.nova-2-lite-v1:0"
}

variable "bedrock_foundation_model_id" {
  description = "Underlying Bedrock foundation model ID paired with cross-region inference profile IAM ARN."
  type        = string
  default     = "amazon.nova-2-lite-v1:0"
}

variable "bedrock_max_tokens" {
  description = "Explicit maxTokens cap passed to every Bedrock Converse API call."
  type        = number
  default     = 512

  validation {
    condition     = var.bedrock_max_tokens >= 64 && var.bedrock_max_tokens <= 2048
    error_message = "bedrock_max_tokens must be between 64 and 2048."
  }
}

variable "docguard_route" {
  description = "Worker extraction route (route_b_pdf, route_b_png, or route_a_ocr)."
  type        = string
  default     = "route_b_pdf"

  validation {
    condition     = contains(["route_b_pdf", "route_b_png", "route_a_ocr"], var.docguard_route)
    error_message = "docguard_route must be route_b_pdf, route_b_png, or route_a_ocr."
  }
}

variable "stub_latency_ms" {
  description = "Simulated per-invoice latency in ms when bedrock_mode = stub (0 for instant, 3400 to mirror Nova 2 Lite p50)."
  type        = number
  default     = 0

  validation {
    condition     = var.stub_latency_ms >= 0 && var.stub_latency_ms <= 30000
    error_message = "stub_latency_ms must be between 0 and 30000 ms."
  }
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention in days for ECS task logs."
  type        = number
  default     = 7
}
