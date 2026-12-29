# Budget and FinOps Guardrails

## Hard Ceiling

- **Total project budget:** `$20.00 USD` across all AWS services in `us-east-1`.
- **AWS Budgets alerts (deployed first in Phase 0 via `infra/shared`):**
  - `25%` (`$5.00 USD`) — early check
  - `50%` (`$10.00 USD`) — mid-budget checkpoint
  - `75%` (`$15.00 USD`) — freeze non-essential experiments
  - `100%` (`$20.00 USD`) — hard stop

## Planned Budget Allocation vs. Actual Execution

| Bucket | Target Spend | Observed / Estimated Spend | Discipline |
| --- | --- | --- | --- |
| Local dev (`Docker Compose`, `kind`, `pytest`, `Kyverno`) | `$0.00` | **`$0.00`** | Build and test everything locally first |
| Shared baseline (`ECR`, `S3`, `SQS`, `DynamoDB`, `Budgets`) | `< $0.50` | **`$0.00`** *(ECR `320.46 MB` compressed < `500 MB` Free Tier)* | Always-free / pay-per-use + 7d S3 & ECR lifecycle policies |
| Phase 2: Multi-provider Bedrock benchmark (`370` total calls incl. pilot) | `~$3.00 - $4.00` | **`$0.31`** *(client-metered; Haiku portion `$0.1314` confirmed in CE)* | Explicit `maxTokens`; load tests use `stub` mode for compute-only benchmarks |
| Phase 3: Amazon ECS benchmark (ephemeral session, `~43m`) | `~$2.50 - $3.00` | **`~$0.10`** *(est.; pending 24–48h CE settlement)* | Deploy -> measure -> `terraform destroy` same session |
| Phase 4: Amazon EKS Auto Mode benchmark (ephemeral session, `~33m` EKS / `~50m` NAT) | `~$6.00 - $7.00` | **`~$0.13`** *(est.; pending 24–48h CE settlement)* | Never leave EKS (`$0.10/h`) + NAT (`$0.045/h`) + ALB (`$0.0225/h`) idle |
| Phase 5: Synthesis, ADRs, Cost Explorer audit & portfolio polish | `$0.00` | **`$0.00`** | Zero new AWS compute provisioned |
| **Total project spend** | **`<= $20.00`** | **`~$0.55` (`2.8%` of budget)** | **97.2% under hard ceiling** |

## AWS Cost Explorer & Budgets Reconciliation (`2026-12-29` Snapshot)

Queried live in `us-east-1` via `aws ce get-cost-and-usage` (`2026-12-01` to `2027-01-01`, `UnblendedCost` grouped by `SERVICE` + `RECORD_TYPE`) and `aws budgets describe-budgets` on `2026-12-29`:

- **AWS Budgets (`docguard-lab-monthly-usd-cap`):** `ActualSpend = $0.131 USD` / `$20.00 USD` (`HEALTHY`, zero alerts triggered).
- **AWS Cost Explorer (`Estimated: true`):**
  - `Claude Haiku 4.5 (Amazon Bedrock Edition)` (`Usage`): **`$0.1314456 USD`** (`$0.0066209` posted `2026-12-28` UTC from Phase 0 probe + `$0.1248247` posted `2026-12-29` UTC from Phase 2 pilot + 35-PDF full run — matching our local `Decimal` metering to 4 decimal places).
  - `Tax`: `$0.00 USD`.
  - **Settlement disclosure:** First-party AWS service usage from `2026-12-28` evening UTC-5 and `2026-12-29` (`Amazon Bedrock` Nova/DeepSeek/Qwen/Gemma/Mistral, `ECS Fargate/Spot`, `NAT Gateway`, `ALB`, `EKS Auto Mode`) had **not yet posted** into Cost Explorer (`Estimated: true`) at the time of this snapshot due to AWS's standard 24–48 hour billing settlement lag (and/or eligible Free Tier credits). Those line items remain explicitly labeled as `client-metered` or `hourly-rate estimate` in the ledger below rather than reported as `$0.00`.
- **Amazon ECR storage verification (`2026-12-29`):**
  - `docguard-lab-api:v0.3.1`: `77.62 MB` compressed (`306 MB` uncompressed).
  - `docguard-lab-worker:v0.3.1`: `242.84 MB` compressed (`858 MB` uncompressed).
  - Combined `v0.3.1` unique compressed storage: **`320.46 MB`** — well inside the `500 MB/month` ECR Free Tier (untagged manifests expire automatically after `1` day via lifecycle policy).

## Ephemeral Session Protocol & Persistent Baseline Status

Before ending **every** AWS compute session:
1. Run `terraform destroy` in `infra/ecs` or `infra/eks` (for EKS, delete Kubernetes `Ingress` / `ScaledObject` / `NodePool` first so EKS Auto Mode tears down managed ALBs and Spot EC2 nodes cleanly before `terraform destroy`).
2. Verify zero lingering ALBs, Target Groups, NAT Gateways, EIPs, EKS clusters, EC2 instances, or unattached EBS volumes.
3. Record session duration and Cost Explorer / metered actuals in the ledger below.

### Post-Phase-5 Shared Infrastructure Disposition
- **`infra/ecs/`:** Destroyed (`0` resources in state).
- **`infra/eks/`:** Destroyed (`0` resources in state).
- **`infra/shared/`:** Intentionally kept active at **`$0.00/hour`** while the sandbox account remains in use, preserving the active `$20.00 USD` AWS Budgets guardrail, free VPC Gateway Endpoints, and `v0.3.1` ECR images (`320.46 MB` compressed).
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
| 2026-12-29 | Phase 5: Synthesis, ADR-0006 & Portfolio Polish | 0h AWS compute | Cost Explorer + Pricing API + ECR read-only checks | `$0.00` *(verified)* | `~$0.55` | Reconciled CE (`$0.1314` Haiku posted, `Estimated: true`) + ECR (`320.46 MB` < `500 MB` Free Tier), published `ecs-vs-eks-benchmark.md`, `security-and-guardrails-evidence.md`, and `ADR-0006` |
