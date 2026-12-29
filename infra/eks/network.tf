locals {
  cluster_name = "${var.project_prefix}-${var.environment}-eks"
  all_subnet_ids = concat(
    data.terraform_remote_state.shared.outputs.public_subnet_ids,
    data.terraform_remote_state.shared.outputs.private_subnet_ids,
  )
}

# Ephemeral single-AZ lab NAT Gateway owned by infra/eks so tearing down the cluster
# eliminates all hourly charges (EKS + NAT + EIP) and leaves infra/shared at $0/hour.
resource "aws_eip" "nat" {
  domain = "vpc"

  tags = {
    Name = "${var.project_prefix}-${var.environment}-eks-nat-eip"
  }
}

resource "aws_nat_gateway" "lab" {
  allocation_id = aws_eip.nat.id
  subnet_id     = data.terraform_remote_state.shared.outputs.public_subnet_ids[0]

  tags = {
    Name = "${var.project_prefix}-${var.environment}-eks-nat"
  }
}

resource "aws_route" "private_nat" {
  route_table_id         = data.terraform_remote_state.shared.outputs.private_route_table_id
  destination_cidr_block = "0.0.0.0/0"
  nat_gateway_id         = aws_nat_gateway.lab.id
}

# Attach ephemeral cluster-discovery tag to shared subnets for EKS Auto Mode ALB
# placement without mutating infra/shared state. Removed cleanly on destroy.
resource "aws_ec2_tag" "subnet_cluster_shared" {
  count = length(local.all_subnet_ids)

  resource_id = local.all_subnet_ids[count.index]
  key         = "kubernetes.io/cluster/${local.cluster_name}"
  value       = "shared"
}
