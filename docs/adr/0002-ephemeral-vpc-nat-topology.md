# ADR-0002: Ephemeral VPC Topology - 1 NAT Gateway (Lab) vs. 2 NAT Gateways (Prod HA) and Free Gateway Endpoints

## 1. Status & Date

- **Status:** Accepted
- **Date:** 2026-12-28
- **Phase:** Phase 3 (Amazon ECR + Amazon ECS Fargate / Fargate Spot)

## 2. Context

Both `docguard-api` and `docguard-worker` containers run in **private subnets** across 2 Availability Zones in `us-east-1` (Trust Boundary #1 in [`docs/architecture.md`](../architecture.md)): only the public Application Load Balancer (ALB) sits in public subnets, and containers never receive public IPv4 addresses (`assign_public_ip = false`).

From private subnets, tasks require outbound HTTPS (`TCP 443`) connectivity to:
- **Amazon S3** (PDF uploads/downloads and ECR image layer storage)
- **Amazon DynamoDB** (job state machine and GSI queries)
- **Amazon ECR API (`ecr.api`, `ecr.dkr`)**, **Amazon SQS**, **Amazon Bedrock (`bedrock-runtime`)**, and **CloudWatch Logs**

Two competing forces govern VPC design under our `$20.00 USD` total project ceiling:
1. **Strict ephemeral teardown hygiene:** `infra/shared/` persists between lab sessions (holding AWS Budgets, ECR repos, S3, SQS+DLQ, DynamoDB, and VPC subnets). Any hourly-billed resource placed in `infra/shared/` would silently drain the budget (`$0.045/h` = `$1.08/day` = `$32.85/month`) if left active between sessions.
2. **Production realism without unnecessary cost:** Lab sessions last `30–60 minutes` per benchmark run, whereas production systems must survive a single-AZ failure without losing outbound egress.

## 3. Decision

Split VPC networking cleanly across persistent zero-cost infrastructure (`infra/shared/`) and ephemeral hourly compute stacks (`infra/ecs/`, and later `infra/eks/`):

1. **Persistent `$0.00/hour` baseline in `infra/shared/vpc.tf`:**
   - 2-AZ VPC (`10.42.0.0/16`), Internet Gateway, 2 public subnets (`kubernetes.io/role/elb=1`), 2 private subnets (`kubernetes.io/role/internal-elb=1`), public route table, and an empty private route table (no inline `route` blocks).
   - **AWS Gateway VPC Endpoints for S3 and DynamoDB (`$0.00/hour`, `$0.00/GB`):** Attached directly to the private route table so PDF transfers, ECR S3 layer downloads, and DynamoDB traffic stay on the AWS private backbone and never incur NAT Gateway data processing charges (`$0.045/GB`).
2. **Ephemeral single-AZ lab NAT Gateway owned by `infra/ecs/network.tf`:**
   - `aws_eip.nat`, `aws_nat_gateway.lab` (in public subnet AZ-a), and a standalone `aws_route.private_nat` (`0.0.0.0/0 -> nat_gw`) attached to `shared`'s private route table via `terraform_remote_state`.
   - Running a single `terraform destroy` inside `infra/ecs/` destroys the ALB, ECS services, NAT Gateway, EIP, and private default route atomically — returning `infra/shared/` to **`$0.00/hour`**.
3. **Production HA topology documented (not provisioned in lab):**
   - In production, provision **2 NAT Gateways** (1 per AZ) with **2 dedicated private route tables** (`private-rt-a -> nat-a`, `private-rt-b -> nat-b`) to eliminate cross-AZ egress charges (`$0.01/GB`) and single-AZ failure domains.

## 4. Alternatives Considered

### Option A: 2 NAT Gateways (1 per AZ) in Lab
- **Cost:** `$0.090/hour` (`$65.70/month`) vs. `$0.045/hour` (`$32.85/month`) for 1 NAT Gateway.
- **Why rejected for lab:** Doubles hourly egress cost during short ephemeral benchmark runs without changing ECS/EKS autoscaling or Bedrock behavior. Explicitly required for production HA.

### Option B: Persistent NAT Gateway inside `infra/shared/`
- **Risk:** `terraform destroy` in `infra/ecs/` or `infra/eks/` would leave the NAT Gateway running in `infra/shared/`, silently burning `$1.08/day` and exhausting the `$20.00` budget in 18 days.
- **Why rejected:** Violates the FinOps "single-command zero-burn teardown" invariant.

### Option C: VPC Interface Endpoints (AWS PrivateLink) Instead of NAT Gateway
- **Cost math (`us-east-1`):** Reaching private Fargate dependencies without a NAT Gateway requires 5 Interface Endpoints (`ecr.api`, `ecr.dkr`, `logs`, `sqs`, `bedrock-runtime`) across 2 AZs = `10 ENIs × $0.01/hour = $0.100/hour` (`$73.00/month`) — **2.22x more expensive** than 1 lab NAT Gateway (`$0.045/hour`)!
- **Why rejected:** Higher hourly cost for identical ephemeral lab sessions. Gateway Endpoints for S3 and DynamoDB are retained because they are genuinely free (`$0.00/hour`).

### Option D: Public Subnets with `assign_public_ip = true` on Fargate Tasks
- **Cost:** `$0.00/hour` NAT savings (though AWS charges `$0.005/hour` per public IPv4 address).
- **Why rejected:** Violates Trust Boundary #1 (zero public IP exposure on application containers and `worker` zero-ingress posture) and breaks apples-to-apples networking parity with EKS Auto Mode private worker nodes in Phase 4.

## 5. Consequences & Verification

### Positive Consequences
- **Zero idle burn between sessions:** Verified via `terraform destroy` in `infra/ecs/` followed by an AWS CLI orphan sweep confirming `0` active NAT Gateways, `0` allocated EIPs, `0` ALBs, and `0` ECS clusters while `infra/shared/` stays ready at `$0.00/hour`.
- **Private AWS backbone for highest-bandwidth traffic:** S3 PDF uploads/downloads, ECR S3 layer pulls, and DynamoDB operations bypass the NAT Gateway completely via free Gateway VPC Endpoints.
- **Clean multi-stack reuse:** The exact same `infra/shared/` VPC, subnets, and Gateway Endpoints will be reused by `infra/eks/` in Phase 4 with zero changes.

### Trade-offs & Revisit Triggers
- **Single-AZ egress SPOF in lab:** If AZ-a suffers an outage during a lab session, AZ-b tasks lose NAT egress. Revisit immediately for any staging/production environment by enabling per-AZ NAT Gateways and per-AZ private route tables.
- **Sequential compute benchmarks:** Because `infra/ecs/` and `infra/eks/` both attach `0.0.0.0/0` to `shared`'s private route table, only one compute stack may be deployed at a time — which aligns with our sequential ephemeral FinOps discipline.

### Verification
- **Static Terraform tests:** `tests/infra/test_ecs_terraform.py` (`test_shared_has_no_hourly_nat_gateway_and_has_free_gateway_endpoints`, `test_ecs_network_isolates_worker_and_owns_ephemeral_nat`).
- **Live AWS evidence:** [`docs/evidence/ecs-benchmark.md`](../evidence/ecs-benchmark.md) (live `us-east-1` ECS deploy, Bedrock smoke test, 40-PDF burst test, Spot interruption test, and verified zero-orphan teardown).
