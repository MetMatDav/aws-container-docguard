# Ephemeral single-AZ lab NAT Gateway owned by infra/ecs so a single `terraform destroy`
# eliminates all hourly charges (NAT + EIP + ALB + ECS) and leaves infra/shared at $0/hour.
resource "aws_eip" "nat" {
  domain = "vpc"

  tags = {
    Name = "${var.project_prefix}-${var.environment}-ecs-nat-eip"
  }
}

resource "aws_nat_gateway" "lab" {
  allocation_id = aws_eip.nat.id
  subnet_id     = data.terraform_remote_state.shared.outputs.public_subnet_ids[0]

  tags = {
    Name = "${var.project_prefix}-${var.environment}-ecs-nat"
  }
}

resource "aws_route" "private_nat" {
  route_table_id         = data.terraform_remote_state.shared.outputs.private_route_table_id
  destination_cidr_block = "0.0.0.0/0"
  nat_gateway_id         = aws_nat_gateway.lab.id
}

# Security Group: Public ALB (ingress locked to operator CIDRs; egress only to api SG)
resource "aws_security_group" "alb" {
  name        = "${var.project_prefix}-${var.environment}-ecs-alb-sg"
  description = "Public ALB ingress restricted to operator lab CIDRs"
  vpc_id      = data.terraform_remote_state.shared.outputs.vpc_id

  tags = {
    Name = "${var.project_prefix}-${var.environment}-ecs-alb-sg"
  }
}

resource "aws_vpc_security_group_ingress_rule" "alb_http" {
  for_each = toset(var.allowed_ingress_cidrs)

  security_group_id = aws_security_group.alb.id
  description       = "Allow HTTP from approved lab operator CIDR"
  cidr_ipv4         = each.value
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
}

resource "aws_vpc_security_group_egress_rule" "alb_to_api" {
  security_group_id            = aws_security_group.alb.id
  description                  = "Forward HTTP traffic only to api tasks on port 8000"
  referenced_security_group_id = aws_security_group.api.id
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
}

# Security Group: api Fargate tasks (ingress only from ALB; HTTPS egress to AWS APIs)
resource "aws_security_group" "api" {
  name        = "${var.project_prefix}-${var.environment}-ecs-api-sg"
  description = "Private Fargate api tasks accepting traffic only from ALB"
  vpc_id      = data.terraform_remote_state.shared.outputs.vpc_id

  tags = {
    Name = "${var.project_prefix}-${var.environment}-ecs-api-sg"
  }
}

resource "aws_vpc_security_group_ingress_rule" "api_from_alb" {
  security_group_id            = aws_security_group.api.id
  description                  = "Allow port 8000 only from ALB security group"
  referenced_security_group_id = aws_security_group.alb.id
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
}

resource "aws_vpc_security_group_egress_rule" "api_https" {
  security_group_id = aws_security_group.api.id
  description       = "Allow HTTPS egress to AWS APIs (S3, SQS, DynamoDB, ECR, Logs)"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

# Security Group: worker Fargate Spot tasks (ZERO ingress rules; HTTPS egress only)
resource "aws_security_group" "worker" {
  name        = "${var.project_prefix}-${var.environment}-ecs-worker-sg"
  description = "Private Fargate Spot worker tasks with zero inbound access"
  vpc_id      = data.terraform_remote_state.shared.outputs.vpc_id

  tags = {
    Name = "${var.project_prefix}-${var.environment}-ecs-worker-sg"
  }
}

resource "aws_vpc_security_group_egress_rule" "worker_https" {
  security_group_id = aws_security_group.worker.id
  description       = "Allow HTTPS egress to AWS APIs (S3, SQS, DynamoDB, Bedrock, ECR, Logs)"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}
