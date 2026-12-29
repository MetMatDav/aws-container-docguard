# Budget and FinOps Guardrails

## Hard Ceiling

- **Total project budget:** `$20.00 USD` across all AWS services in `us-east-1`.
- **AWS Budgets alerts (deployed first in Phase 0 via `infra/shared`):**
  - `25%` (`$5.00 USD`) — early check
  - `50%` (`$10.00 USD`) — mid-budget checkpoint
  - `75%` (`$15.00 USD`) — freeze non-essential experiments
  - `100%` (`$20.00 USD`) — hard stop

## Planned Budget Allocation

| Bucket | Target Spend | Discipline |
| --- | --- | --- |
| Local dev (`Docker Compose`, `kind`, `pytest`, `Kyverno`) | `$0.00` | Build and test everything locally first |
| Shared baseline (`ECR`, `S3`, `SQS`, `DynamoDB`, `Budgets`) | `< $0.50` | Always-free / pay-per-use + 7d S3 & ECR lifecycle policies |
| Phase 3: Amazon ECS benchmark (2-3 ephemeral sessions) | `~$2.50 - $3.00` | Deploy -> measure -> `terraform destroy` same session |
| Phase 4: Amazon EKS Auto Mode benchmark (3-4 sessions, ~2h each) | `~$6.00 - $7.00` | Never leave EKS (`$0.10/h`) + NAT (`$0.045/h`) + ALB (`$0.0225/h`) idle overnight |
| Phase 2/5: Multi-provider Bedrock benchmark (~30-40 synthetic PDFs) | `~$3.00 - $4.00` | Explicit `maxTokens`; load tests use replay/stub mode for compute-only benchmarks |
| Safety buffer (debugging, retries, re-deploys) | `~$6.00 - $7.50` | Absorbs real learning friction |

## Ephemeral Session Protocol (Mandatory for `infra/ecs` and `infra/eks`)

Before ending **every** AWS lab session:
1. Run `terraform destroy` in `infra/eks` or `infra/ecs` (and VPC NAT Gateway if isolated).
2. Verify zero lingering ALBs, NAT Gateways, EKS clusters, EC2 instances, or unattached EBS volumes (`aws-lab-janitor` sweep as secondary safety net).
3. Record session duration and Cost Explorer actuals in the ledger below.

## Spend Ledger

| Date | Phase / Session | Duration | Services Active | Actual Cost (USD) | Cumulative (USD) | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| 2026-12-24 | Foundation & Design | 0h AWS | None (local only) | `$0.00` | `$0.00` | Repo, spec, roadmap initialized |
| 2026-12-28 | Phase 0: Bedrock Probe & Budgets | ~15m AWS | Bedrock (`converse` probe), AWS Budgets | `< $0.01` *(est.)* | `< $0.01` | Live PDF/PNG probe across 6 Route B models (`maxTokens=128`); `$20` monthly budget deployed (`HEALTHY`) in isolated sandbox member account |
| 2026-12-28 | Phase 2: Multi-Provider Bedrock Benchmark | ~8m AWS | Bedrock (`converse`, 10 configs x 35 PDFs) | `$0.31` *(metered)* | `$0.32` | Pilot (`$0.017`) + full 350-call blind benchmark (`$0.289`) across Amazon, Anthropic, DeepSeek, Qwen, Google, Mistral (`maxTokens=768`); winner `us.amazon.nova-2-lite-v1:0` (`route_b_pdf`) |
| 2026-12-28 | Phase 3: ECR + ECS Fargate / Spot Benchmark | ~43m AWS | ECR, S3, SQS, DDB, NAT GW, ALB, ECS Fargate/Spot, Bedrock (`4` calls), CloudWatch | `~$0.10` *(est.; CE 24h lag)* | `~$0.42` | Live Bedrock smoke (`$0.0025`), 40-PDF burst (`0 -> 4 -> 6 -> 0` Spot), Spot `SIGTERM` chaos (`8/8` recovered, `0` lost); `infra/ecs` destroyed and verified `0` NAT/EIP/ALB/ECS/EC2 orphans |
| 2026-12-29 | Phase 4A: Local `kind` + Kyverno | 0h AWS | None (local only) | `$0.00` | `~$0.42` | Kustomize `base` + `local-kind`/`eks` overlays, Kyverno `v1.20.0` CEL `ValidatingPolicy`, E2E LocalStack + Failure Mode #5 (`9/9 passed`) |
| 2026-12-29 | Phase 4B: Ephemeral EKS Auto Mode + KEDA + Spot + Kyverno | ~50m NAT / ~33m EKS | EKS `1.37` (Standard), NAT GW, ALB, EC2 Auto Mode (`c6a.large` On-Demand + Spot), Pod Identity, Bedrock (`4` calls) | `~$0.13` *(est.; CE 24h lag)* | `~$0.55` | Live Kyverno FM#5 (`9/9`), live Bedrock smoke (`47.73 s` cold `0 -> 2` Spot, `$0.0025`), 40-PDF burst (`69.72 s` cold `0 -> 6`, `105.09 s` drain, `75.93 s` pod + `58 s` node scale-to-zero), Spot `SIGTERM` (`8/8`, `0` lost, `0` DLQ); 2-step teardown verified `0` EKS/ALB/EC2/NAT/EIP/EBS orphans |
