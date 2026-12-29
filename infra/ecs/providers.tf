provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project     = "aws-container-docguard"
      Environment = var.environment
      Stack       = "ecs"
      CostCenter  = var.cost_center
      ManagedBy   = "terraform"
    }
  }
}

data "aws_caller_identity" "current" {}

data "terraform_remote_state" "shared" {
  backend = "local"

  config = {
    path = "${path.module}/../shared/terraform.tfstate"
  }
}
