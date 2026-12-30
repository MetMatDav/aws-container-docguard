# Budget and FinOps Guardrails

## Hard Ceiling

- **Total project budget:** `$20.00 USD` across all AWS services in `us-east-1`.
- **AWS Budgets alerts (deployed first in Phase 0 via `infra/shared`):**
  - `25%` (`$5.00 USD`) — early check
  - `50%` (`$10.00 USD`) — mid-budget checkpoint
  - `75%` (`$15.00 USD`) — freeze non-essential experiments
  - `100%` (`$20.00 USD`) — hard stop

## Planned Budget Allocation vs. Actual Execution

| Bucket | Target Spend | Observed / Settled Spend (`2026-12-30` CE) | Discipline |
| --- | --- | --- | --- |
| Local dev (`Docker Compose`, `kind`, `pytest`, `Kyverno`) | `$0.00` | **`$0.00`** | Build and test everything locally first |
| Shared baseline (`ECR`, `S3`, `SQS`, `DynamoDB`, `Budgets`) | `< $0.50` | **`$0.0023`** *(ECR `$0.0010`, DynamoDB `$0.0007`, S3 `$0.0006`; ECR Free Tier did not apply on this member account, `~$0.03/mo` at `320.46 MB`)* | Always-free / pay-per-use + 7d S3 & ECR lifecycle policies |
| Phase 0 & 2: Multi-provider Bedrock probe + benchmark (`370` calls) | `~$3.00 - $4.00` | **`$0.3654`** *(CE settled: Amazon Bedrock `$0.2339` + Claude Haiku 4.5 `$0.1314`, incl. smoke calls)* | Explicit `maxTokens`; load tests use `stub` mode for compute-only benchmarks |
| Phase 3 & 4: Ephemeral ECS (`~43m`) + EKS Auto Mode (`~33m` EKS / `~50m` NAT) compute & networking | `~$8.50 - $10.00` | **`$0.2637`** *(CE settled: EC2-Other/NAT/EBS `$0.1160`, ALB `$0.0452`, EKS `$0.0414`, EC2 Compute `$0.0363`, VPC IPv4 `$0.0150`, ECS `$0.0098`)* | Deploy -> measure -> `terraform destroy` same session (`0` orphans) |
| Phase 5: Cost Explorer CLI reconciliation (`7` API calls @ `$0.01`) | `$0.00` | **`$0.0700`** *(CE API metering)* | Zero new AWS compute provisioned |
| **Total project spend** | **`<= $20.00`** | **`$0.7014` (`$0.701` Budgets / `3.5%` of budget)** | **96.5% under hard ceiling** |

## AWS Cost Explorer & Budgets Reconciliation (`2026-12-30` Settled Snapshot)

Queried live in `us-east-1` via `aws ce get-cost-and-usage` (`2026-12-01` to `2027-01-01`, `UnblendedCost` grouped by `SERVICE` + `RECORD_TYPE`) and `aws budgets describe-budgets` on `2026-12-30` (superseding the `2026-12-29` `~$0.55` pre-settlement estimate when only `$0.1314` of Claude Haiku 4.5 had posted):

- **AWS Budgets (`docguard-lab-monthly-usd-cap`):** `ActualSpend = $0.701 USD` / `$20.00 USD` (`HEALTHY`, zero alerts triggered).
- **AWS Cost Explorer (`UnblendedCost`, `Usage` only, `$0.00` Tax/Credits, `Estimated: true`):**
  - `Amazon Bedrock`: **`$0.233927 USD`**
  - `Claude Haiku 4.5 (Amazon Bedrock Edition)`: **`$0.131446 USD`**
  - `EC2 - Other` *(NAT Gateway, EBS, data transfer)*: **`$0.115964 USD`**
  - `AWS Cost Explorer` *(`7` CLI reconciliation calls @ `$0.01`)*: **`$0.070000 USD`**
  - `Amazon Elastic Load Balancing` *(ECS + EKS ALBs)*: **`$0.045235 USD`**
  - `Amazon Elastic Container Service for Kubernetes` *(EKS Auto Mode control plane)*: **`$0.041439 USD`**
  - `Amazon Elastic Compute Cloud - Compute` *(EKS Auto Mode OD + Spot nodes)*: **`$0.036281 USD`**
  - `Amazon Virtual Private Cloud` *(Public IPv4 hours)*: **`$0.014990 USD`**
  - `Amazon Elastic Container Service` *(ECS Fargate OD + Spot)*: **`$0.009754 USD`**
  - `Amazon EC2 Container Registry (ECR)`: **`$0.001037 USD`** *(billed at standard `$0.10/GB-mo` pro-rata; ECR Free Tier did not apply on this org member account)*
  - `Amazon DynamoDB`: **`$0.000672 USD`**
  - `Amazon Simple Storage Service`: **`$0.000639 USD`**
  - **Settled total (`2026-12-01` to `2027-01-01`):** **`$0.701384 USD`** (`$0.70 USD`, `96.5%` under the `$20.00 USD` hard cap).
- **Amazon ECR storage verification (`2026-12-29`):**
  - `docguard-lab-api:v0.3.1`: `77.62 MB` compressed (`306 MB` uncompressed).
  - `docguard-lab-worker:v0.3.1`: `242.84 MB` compressed (`858 MB` uncompressed).
  - Combined `v0.3.1` unique compressed storage: **`320.46 MB`** (`~$0.03/month` at `$0.10/GB-month`; untagged manifests expire automatically after `1` day via lifecycle policy).

## Ephemeral Session Protocol & Persistent Baseline Status

Before ending **every** AWS compute session:
1. Run `terraform destroy` in `infra/ecs` or `infra/eks` (for EKS, delete Kubernetes `Ingress` / `ScaledObject` / `NodePool` first so EKS Auto Mode tears down managed ALBs and Spot EC2 nodes cleanly before `terraform destroy`).
2. Verify zero lingering ALBs, Target Groups, NAT Gateways, EIPs, EKS clusters, EC2 instances, or unattached EBS volumes.
3. Record session duration and Cost Explorer / metered actuals in the ledger below.

### Post-Phase-5 Shared Infrastructure Disposition
- **`infra/ecs/`:** Destroyed (`0` resources in state).
- **`infra/eks/`:** Destroyed (`0` resources in state).
- **`infra/shared/`:** Intentionally kept active with zero hourly compute (`~$0.03/month` for `320.46 MB` compressed ECR `v0.3.1` images) while the sandbox account remains in use, preserving the active `$20.00 USD` AWS Budgets guardrail and free VPC Gateway Endpoints.
- **Optional full teardown (when retiring the sandbox completely):**
  ```bash
  # 1. Empty S3 bucket & ECR repos (if force_destroy is not enabled) or run:
  terraform -chdir=infra/shared destroy -var-file=terraform.tfvars
  ```

## Spend Ledger

| Date | Phase / Session | Duration | Services Active | Cost (USD) & Source | Cumulative (USD) | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| 2026-12-24 | Foundation & Design | 0h AWS | None (local only) | `$0.00` *(verified)* | `$0.00` | Repo, spec, roadmap initialized |
| 2026-12-28 | Phase 0: Bedrock Probe & Budgets | ~15m AWS | Bedrock (`converse` probe), AWS Budgets | `~$0.01` *(CE Haiku `$0.0066` + est. other models)* | `~$0.01` | Live PDF/PNG probe across 6 Route B models (`maxTokens=128`); `$20` monthly budget deployed (`HEALTHY`) in isolated sandbox account |
| 2026-12-28 | Phase 2: Multi-Provider Bedrock Benchmark | ~8m AWS | Bedrock (`converse`, 10 configs x 35 PDFs) | `$0.31` *(client-metered; CE Haiku `$0.1248` posted)* | `$0.32` | Pilot (`$0.017`) + full 350-call blind benchmark (`$0.289`) across Amazon, Anthropic, DeepSeek, Qwen, Google, Mistral (`maxTokens=768`); winner `us.amazon.nova-2-lite-v1:0` (`route_b_pdf`) |
| 2026-12-28 | Phase 3: ECR + ECS Fargate / Spot Benchmark | ~43m AWS | ECR, S3, SQS, DDB, NAT GW, ALB, ECS Fargate/Spot, Bedrock (`4` calls), CloudWatch | `~$0.10` *(est.; pending 24–48h CE settlement)* | `~$0.42` | Live Bedrock smoke (`$0.0025`), 40-PDF burst (`0 -> 4 -> 6 -> 0` Spot), Spot `SIGTERM` chaos (`8/8` recovered, `0` lost); `infra/ecs` destroyed and verified `0` orphans |
| 2026-12-29 | Phase 4A: Local `kind` + Kyverno | 0h AWS | None (local only) | `$0.00` *(verified)* | `~$0.42` | Kustomize `base` + `local-kind`/`eks` overlays, Kyverno `v1.20.0` CEL `ValidatingPolicy`, E2E LocalStack + Failure Mode #5 (`9/9 passed`) |
| 2026-12-29 | Phase 4B: Ephemeral EKS Auto Mode + KEDA + Spot + Kyverno | ~50m NAT / ~33m EKS | EKS `1.37` (Standard), NAT GW, ALB, EC2 Auto Mode (`c6a.large` OD + Spot), Pod Identity, Bedrock (`4` calls) | `~$0.13` *(est.; pending 24–48h CE settlement)* | `~$0.55` | Live Kyverno FM#5 (`9/9`), live Bedrock smoke (`47.73 s` cold `0 -> 2` Spot, `$0.0025`), 40-PDF burst (`69.72 s` cold `0 -> 6`, `105.09 s` drain, `75.93 s` pod + `58 s` node scale-to-zero), Spot `SIGTERM` (`8/8`, `0` lost, `0` DLQ); 2-step teardown verified `0` orphans |
| 2026-12-29 | Phase 5: Synthesis, ADR-0006 & Portfolio Polish | 0h AWS compute | Cost Explorer + Pricing API + ECR read-only checks | `$0.07` *(CE API calls)* | `~$0.55` *(pre-settlement est.)* | Reconciled CE (`$0.1314` Haiku posted, `Estimated: true`) + ECR (`320.46 MB`), published `ecs-vs-eks-benchmark.md`, `security-and-guardrails-evidence.md`, and `ADR-0006` |
| 2026-12-30 | Post-Audit Settlement Reconciliation | 0h AWS compute | Cost Explorer + Budgets settled (`infra/shared` active at `~$0.03/mo` ECR) | `+$0.1514` *(settlement delta)* | **`$0.7014`** *(verified CE / `$0.701` Budgets)* | All 1P Bedrock (`$0.3654`), ECS/EKS/NAT/ALB/VPC (`$0.2637`), shared (`$0.0023`), and CE API (`$0.0700`) charges settled; `96.5%` under `$20.00` cap |
