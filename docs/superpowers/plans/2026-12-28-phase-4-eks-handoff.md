# Phase 4 Handoff & Readiness Brief (Local `kind` -> Amazon EKS Auto Mode)

> **Prepared:** 2026-12-28 (end of Phase 3) | **Next milestone:** Phase 4A (`$0.00` local `kind` + Kyverno) -> Phase 4B (ephemeral `infra/eks/` in `us-east-1`)

## 1. Verified State Entering Phase 4

- **Git baseline:** `main` at Phase 3 completion (`60` pytest tests green, `ruff check` clean, `terraform fmt` & `terraform validate` clean).
- **AWS account state (`us-east-1`):**
  - `infra/shared/` is **LIVE at `$0.00/hour`**:
    - 2-AZ VPC (`10.42.0.0/16`) with public (`kubernetes.io/role/elb=1`) and private (`kubernetes.io/role/internal-elb=1`) subnets already tagged for EKS Auto Mode ALB discovery.
    - Empty private route table ready for `infra/eks/` to attach/destroy its ephemeral single-AZ NAT Gateway (`ADR-0002`).
    - Free S3 and DynamoDB Gateway VPC Endpoints (`$0.00/hour`).
    - Amazon ECR repositories (`docguard-lab-api`, `docguard-lab-worker`, `IMMUTABLE` tags) with `v0.3.1` (`linux/amd64`, single-manifest, Trivy 0 HIGH/CRITICAL) pushed and scanned.
    - Private S3 bucket (7d expiry, TLS-only), SQS + DLQ (`maxReceiveCount=3`, `visibility_timeout=90s`), DynamoDB table (`PAY_PER_REQUEST` + `status-created_at-index` GSI), and AWS Budgets `$20` monthly guardrail (`25/50/75/100%`).
  - `infra/ecs/` is **COMPLETELY DESTROYED** (`terraform state list` empty; AWS CLI sweep confirmed `0` NAT Gateways, `0` EIPs, `0` ALBs, `0` ECS clusters, `0` EC2 instances).
- **FinOps position:** `~$0.42 / $20.00 USD` (`$0.32` metered through Phase 2 + `~$0.10` estimated for the ~43m Phase 3 ECS session). Run `aws ce get-cost-and-usage` at the start of Phase 4 to replace the Phase 3 estimate with settled Cost Explorer actuals once the 24h billing lag clears.
- **Measured ECS baseline to beat/compare in Phase 4 (`docs/evidence/ecs-benchmark.md`):**
  - Live Bedrock smoke (`us.amazon.nova-2-lite-v1:0`, `route_b_pdf`): `4/4` accurate, `HTTP 400` malformed rejection, `$0.002532` Bedrock spend, **`244 s`** cold `0 -> 2` scale-out.
  - 40-PDF burst (`BEDROCK_MODE=stub`, `STUB_LATENCY_MS=3400`): `3.05 s` upload, **`192.3 s`** cold `0 -> 4` scale-out (`~27.6 s` pure Fargate Spot pull+start), **`40.2 s`** active drain (`59.7 docs/min`), CloudWatch lag overshoot (`4 -> 6` workers 54s *after* queue empty), **`300.6 s`** scale-to-zero.
  - Spot `SIGTERM` chaos: **`8/8`** completed, **`0`** lost jobs, **`0`** DLQ messages.

## 2. Stage 4A Plan: Local Kubernetes (`kind`) + Kyverno (`$0.00 USD`)

Start here before provisioning any AWS compute:

1. **Author Kustomize manifests:**
   - `k8s/base/`: `Namespace`, `ServiceAccount` (`api`, `worker`), `ConfigMap`, `Deployment` (`api` + `worker`), `Service` (`api`), `NetworkPolicy` (zero ingress on `worker`, ingress to `api` port `8000` only).
   - Security parity with Docker Compose and ECS Fargate: `runAsNonRoot: true`, `runAsUser: 10001`, `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, `capabilities.drop: ["ALL"]`, `emptyDir` mounted at `/tmp`, explicit `resources.requests` and `resources.limits`, `terminationGracePeriodSeconds: 60` on `worker`, `cost-center: docguard` label on every workload.
   - `k8s/overlays/local-kind/`: points to local images (`docguard-api:v0.3.1`, `docguard-worker:v0.3.1` loaded via `kind load docker-image`) and LocalStack.
   - `k8s/overlays/eks/`: points to private ECR immutable tag `v0.3.1`, EKS Auto Mode `Ingress` (managed ALB restricted to operator `/32` CIDR), `nodeSelector`/tolerations for On-Demand (`api`) vs. Spot (`worker`), and **KEDA** `ScaledObject` (`0 -> 6` from SQS).
2. **Author Kyverno Admission Policies (`k8s/policies/kyverno/`):**
   - `require-non-root-and-readonly-fs`: reject pods running as root or writable rootfs.
   - `require-resource-requests-limits`: reject containers missing CPU/memory requests or limits.
   - `require-cost-center-label`: reject workloads missing `cost-center` label.
   - `restrict-image-registry` (EKS overlay / parameterized): reject container images outside the private ECR registry.
3. **Verify locally in `kind` (`$0.00`):**
   - Spin up `kind` cluster, install Kyverno via Helm, apply `k8s/policies/kyverno/` + `k8s/overlays/local-kind/`.
   - Pin Failure Mode #5 in `tests/infra/`: confirm rigged insecure manifests (root user, missing limits, missing `cost-center`, external image) are **rejected** by Kyverno admission webhook, while hardened `api` and `worker` deploy and pass end-to-end tests cleanly.

## 3. Stage 4B Pre-Flight Checklist: Ephemeral Amazon EKS Auto Mode (`~$6.00 - $7.00 USD` budget)

Before running `terraform apply` in `infra/eks/`:

1. **Align architecture with the user first** (per `AGENTS.md`):
   - Load the `aws-containers` skill (`references/eks.md` and Auto Mode / Pod Identity references) before authoring `infra/eks/`.
   - Confirm ephemeral NAT ownership inside `infra/eks/` (reusing `infra/shared`'s VPC, subnets, and Gateway Endpoints per `ADR-0002`).
   - Confirm EKS Auto Mode On-Demand `NodePool` (`api`) + Spot `NodePool` (`worker`), **EKS Pod Identity** (reusing the exact 0-finding least-privilege IAM policies from Phase 3, re-validated via `aws accessanalyzer validate-policy`), managed ALB `Ingress` locked to operator `/32`, **KEDA** (`pollingInterval: 15`, `cooldownPeriod: 60`, `0 -> 6`), and **Kyverno**.
2. **IAM deploy Permission Set updates needed before Stage 4B `apply`:**
   - Add `ec2:DisassociateAddress` (avoids the minor EIP retry during NAT teardown seen in Phase 3).
   - Add scoped EKS Auto Mode + Pod Identity permissions (`eks:*`, `iam:CreateRole`/`PassRole` for EKS cluster/node/Pod Identity roles and `eks.amazonaws.com` / `pods.eks.amazonaws.com` trust).
3. **Benchmark & teardown discipline:**
   - Extend `benchmarks/runners/platform_load_bench.py` with Kubernetes pod-count sampling (`kubectl` / `kubernetes` API) alongside SQS attributes.
   - Run the exact same 3 tests as ECS (`smoke` live Bedrock, `burst` 40 PDFs at `STUB_LATENCY_MS=3400`, Spot `SIGTERM` chaos) + live Kyverno rigged-manifest rejection test.
   - Immediately run `terraform destroy` in `infra/eks/` (remembering EKS control plane `$0.10/h` + NAT `$0.045/h` + ALB `$0.0225/h` + EC2 nodes) and verify `0` orphaned EKS clusters, EC2 instances, NAT Gateways, EIPs, ALBs, or EBS volumes.
   - Write `docs/evidence/eks-benchmark.md`, `ADR-0007`, and update `docs/budget-and-finops.md`.
