variable "aws_region" {
  description = "AWS region for the ephemeral EKS Auto Mode stack (must be us-east-1)."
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

variable "kubernetes_version" {
  description = "Amazon EKS Kubernetes minor version in Standard Support (avoid Extended Support surcharges)."
  type        = string
  default     = "1.37"

  validation {
    condition     = can(regex("^1\\.[0-9]{2}$", var.kubernetes_version))
    error_message = "kubernetes_version must follow the 1.XX format."
  }
}

variable "allowed_ingress_cidrs" {
  description = "CIDR blocks permitted to reach the EKS API public endpoint and managed ALB (restrict to your /32 IP)."
  type        = list(string)

  validation {
    condition = (
      length(var.allowed_ingress_cidrs) > 0 &&
      alltrue([for c in var.allowed_ingress_cidrs : can(cidrhost(c, 0)) && c != "0.0.0.0/0"])
    )
    error_message = "Provide valid non-wildcard IPv4 CIDR blocks in allowed_ingress_cidrs (0.0.0.0/0 is forbidden)."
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

variable "k8s_namespace" {
  description = "Kubernetes namespace hosting docguard-api and docguard-worker."
  type        = string
  default     = "docguard"
}

variable "keda_namespace" {
  description = "Kubernetes namespace hosting the KEDA operator."
  type        = string
  default     = "keda"
}
