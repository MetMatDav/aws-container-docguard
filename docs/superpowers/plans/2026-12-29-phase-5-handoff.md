# Phase 5 Handoff & Readiness Brief (ECS vs. EKS Synthesis, FinOps Break-Even & Portfolio Polish)

> **Prepared:** 2026-12-29 (end of Phase 4) | **Next milestone:** Phase 5 (`$0.00 USD` AWS compute; pure synthesis, ADR-0006, documentation polish, and settled Cost Explorer reconciliation)

## 1. Verified State Entering Phase 5

- **Git baseline:** `main` at Phase 4 completion (`69` pytest tests green, `4` live Kyverno tests gated behind `DOCGUARD_LIVE_K8S_TEST=1`, `ruff check` clean, `terraform fmt` & `terraform validate` clean across `infra/shared`, `infra/ecs`, and `infra/eks`).
- **AWS account state (`us-east-1`):**
  - `infra/shared/` is **LIVE at `$0.00/hour`** (VPC, subnets, free S3/DynamoDB Gateway Endpoints, ECR `v0.3.1`, S3 7d lifecycle, SQS+DLQ, DynamoDB On-Demand + GSI, AWS Budgets `$20` monthly guardrail).
  - `infra/ecs/` is **COMPLETELY DESTROYED** (`terraform state list` = `0`).
  - `infra/eks/` is **COMPLETELY DESTROYED** (`terraform state list` = `0`; AWS CLI sweep confirmed `0` EKS clusters, `0` ALBs, `0` Target Groups, `0` active NAT Gateways, `0` EIPs, `0` active EC2 instances, `0` EBS volumes).
  - Local `kind` cluster `docguard-local` is **DELETED**.
- **FinOps position:** `~$0.55 / $20.00 USD` (`$0.32` metered through Phase 2 + `~$0.10` est. Phase 3 ECS + `~$0.13` est. Phase 4B EKS Auto Mode).
  - **Action at start of Phase 5:** run `aws ce get-cost-and-usage` (after the 24h AWS Cost Explorer billing lag settles) to replace the Phase 3 and Phase 4B estimates in `docs/budget-and-finops.md` with settled actuals.

## 2. Measured Evidence Already Complete (Zero New AWS Compute Required)

All live AWS benchmarks across Bedrock, ECS, and EKS are complete and documented:

| Artifact | Scope | Key Measured Results |
| --- | --- | --- |
| `docs/evidence/2026-12-28-bedrock-pdf-capability-probe.md` | Phase 0 | Live Bedrock Converse PDF/PNG capability probe across candidate models (`maxTokens=128`) |
| `docs/evidence/bedrock-model-comparison.md` | Phase 2 | 350-call blind benchmark (`$0.31`); winner `us.amazon.nova-2-lite-v1:0` on `route_b_pdf` (`$0.66/1k docs`, `0/10` injections fooled) -> `ADR-0004` |
| `docs/evidence/ecs-benchmark.md` | Phase 3 | ECS Fargate On-Demand `api` + Fargate Spot `worker` (`v0.3.1`): `244.0 s` live Bedrock cold smoke (`$0.002532`, `4/4`), `192.32 s` burst cold scale-out (`0 -> 4`), `232.55 s` total drain (`40.23 s` active), CloudWatch overshoot `4 -> 6` (`54 s` post-drain), `300.56 s` scale-to-zero, Spot `SIGTERM` `8/8` (`0` lost, `0` DLQ), Access Analyzer `0` findings |
| `docs/evidence/eks-benchmark.md` | Phase 4 | EKS Auto Mode `1.37` (Standard) + KEDA + Spot `docguard-spot` + Pod Identity + Kyverno `v1.20` CEL (`v0.3.1`): **`47.73 s`** live Bedrock cold smoke (**5.1x faster**, `$0.002532`, `4/4`), **`69.72 s`** burst cold scale-out (`0 -> 6`), **`105.09 s`** total drain (**2.21x faster**, `35.37 s` active, zero overshoot), **`75.93 s`** pod + **`58 s`** EC2 Spot scale-to-zero (`133.9 s` total), Spot `SIGTERM` `8/8` (`0` lost, `0` DLQ), Kyverno Failure Mode #5 `9/9 passed`, Access Analyzer `0` findings -> `ADR-0007` |

## 3. Phase 5 Deliverables Checklist (`$0.00 USD` AWS)

1. **Reconcile settled AWS Cost Explorer actuals:**
   - Query `aws ce get-cost-and-usage` for December 2026 and update `docs/budget-and-finops.md` with settled actuals per service/phase.
2. **Write `docs/evidence/ecs-vs-eks-benchmark.md`:**
   - Side-by-side synthesis of ECS Fargate/Spot vs. EKS Auto Mode + KEDA + Spot (plus architectural comparison note on why **EKS on Fargate** was not chosen: `$73/mo` control plane + no Fargate Spot + no EKS Pod Identity + no VPC CNI `NetworkPolicy`).
   - Exact unit-economics and **monthly document-volume break-even model** (fixed control-plane/base-node penalty of EKS vs. lower per-pod Spot bin-packing cost and 2-5x faster scale-out/scale-in).
3. **Write `docs/evidence/security-and-guardrails-evidence.md`:**
   - Consolidate all security evidence in one auditable document: Trivy vs. ECR Basic scan findings, IAM Access Analyzer `0`-finding audit (including Phase 3 `DYNAMODB_ATTRIBUTES_WITHOUT_RETURN_VALUES` remediation), adversarial PDF & prompt-injection test suite (`7/7` digital + multimodal `0/10`), Hypothesis financial/state-machine property tests, and Kyverno `v1.20` CEL Failure Mode #5 rejections (`kind` + EKS), plus honest disclosure of the unverified live `NetworkPolicy` packet-drop probe.
4. **Author `docs/adr/0006-ecs-vs-eks-break-even-criteria.md` (`Accepted`):**
   - Document concrete quantitative criteria for when a team should pick **Amazon ECS (Fargate / Fargate Spot)** vs. **Amazon EKS Auto Mode + KEDA + Spot** (and the narrow niche for **EKS on Fargate**), grounded in our measured `us-east-1` benchmarks. Update `docs/adr/README.md` (`0006` -> `Accepted`).
5. **Final Portfolio Polish (`README.md`, `docs/evidence/README.md`, cleanup check):**
   - Refresh `README.md` with final measured headline numbers (Bedrock winner, ECS vs. EKS comparison table, total spend `< $1 / $20` budget, test counts, architecture & ADR links).
   - Decide whether to keep `infra/shared/` at `$0.00/hour` (keeping the `$20` AWS Budgets guardrail active) or document optional full teardown steps.
   - Run full verification (`make lint`, `make tf-fmt`, `make tf-validate`, `make test`) and verify public-repo hygiene (`0` real account IDs, IPs, emails, profile names, or secrets).
