provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project     = "aws-container-docguard"
      Environment = var.environment
      Stack       = "shared"
      CostCenter  = var.cost_center
      ManagedBy   = "terraform"
    }
  }
}

data "aws_caller_identity" "current" {}
