# aws-container-docguard — Master Phased Implementation Plan

> **For agentic workers:** Each phase below is an independently verifiable milestone. Before starting implementation of a phase (starting from Phase 1), generate or confirm that phase's detailed task-level TDD plan using `superpowers:writing-plans` so tasks stay sharp against live measurements from earlier phases.

**Goal:** Learn Docker, ECR, ECS, Kubernetes, EKS, and Terraform hands-on by building a hardened 2-container PDF/invoice auditing pipeline (`api` + `worker`) with multi-provider Bedrock evaluation and a measured ECS vs. EKS FinOps benchmark under a `$20.00 USD` total budget.

**Architecture:** Identical multi-stage non-root Docker images (`api` FastAPI + single-file UI, `worker` Python + `pymupdf` + `tesseract` + Bedrock Converse API + deterministic validator) stored in Amazon ECR, backed by shared S3, SQS+DLQ, and DynamoDB (`infra/shared`), and benchmarked across Amazon ECS Fargate/Spot (`infra/ecs`) and Amazon EKS Auto Mode + KEDA + Kyverno + Pod Identity (`infra/eks`).

**Tech Stack:** Python 3.13/3.14 (`uv`), FastAPI, Pydantic, `pymupdf`, `tesseract-ocr`, `boto3` (Bedrock Converse API), `pytest`, `hypothesis`, `ruff`, `trivy`, Docker, Docker Compose, Terraform 1.16, Amazon ECR/ECS/EKS/S3/SQS/DynamoDB/Bedrock, `kind`, `kubectl`, `helm`, KEDA, Kyverno.

**Spec:** `docs/superpowers/specs/2026-12-24-aws-container-docguard-design.md`

## Global Constraints

- Hard budget ceiling: `$20.00 USD` total across all AWS services in `us-east-1`; AWS Budgets alerts (`$5`, `$10`, `$15`, `$20`) MUST be live before deploying any compute stack.
- Ephemeral discipline: `infra/ecs` and `infra/eks` MUST be torn down with `terraform destroy` at the end of every lab session and verified clean.
- Public-repo hygiene: English-only repo artifacts; no `Co-Authored-By`; no real AWS account IDs, personal emails, local home paths, or secrets in tracked files.
- No em dashes in AWS resource names or descriptions (use hyphens `-`).
- All monetary/cost calculations MUST use `Decimal` (never `float`).
- Every Bedrock Converse API call MUST set explicit `maxTokens` and adaptive retries.
- LLM output is untrusted; deterministic checks exclusively control `APPROVED_AUTO` vs. `NEEDS_REVIEW`.

## Review Focus (Top 5 Failure Modes to Pin with Tests)

1. **Corrupted / spoofed / bomb PDFs uploaded to `api`:** A file named `.pdf` with non-PDF bytes, >max size, >max pages, or malformed streams must be rejected with `400`/`413` before touching S3, SQS, or Bedrock. *(Pinned in Phase 1 `tests/adversarial/`)*
2. **Prompt injection embedded in invoice line items or footnotes:** Text instructing the model to zero out totals or mark `APPROVED_AUTO` must never bypass deterministic `Decimal` arithmetic (`sum(items) == subtotal`, `subtotal + tax == total`) or state-machine guards. *(Pinned in Phase 1 `tests/adversarial/` and `tests/property/`)*
3. **Spot interruption mid-PDF processing:** Sending `SIGTERM` to a running `worker` must stop polling new SQS messages, let in-flight visibility timeout expire cleanly (or finish within grace period), and guarantee zero lost or double-approved jobs (idempotent DynamoDB conditional writes). *(Pinned in Phase 1 unit tests and Phase 3/4 live chaos check)*
4. **Unset `maxTokens` or wrong Bedrock ARN/profile scoping:** Calling a cross-region inference profile without both inference-profile ARN and wildcard-region foundation-model ARN causes `AccessDeniedException`, and omitting `maxTokens` causes silent quota reservation / `ThrottlingException`. *(Pinned in Phase 2 IAM & Bedrock client tests)*
5. **Rigged Kubernetes manifests bypassing cluster security:** A Deployment running as `root`, omitting `requests`/`limits`, missing `cost-center` label, or pulling an image outside the private ECR registry must be rejected by Kyverno admission policies in both `kind` and EKS. *(Pinned in Phase 4 `tests/infra/`)*

---

## Phased Roadmap

### Phase 0: Guardrails, Toolchain & Live Model Discovery (`~$0.00 USD`)

**Deliverables:**
- Python workspace setup (`pyproject.toml`, `uv` lockfile, `ruff`, `pytest`, `hypothesis`, `tests/docs/test_hygiene.py`).
- Install missing local Kubernetes CLIs (`kubectl`, `kind`, `helm`) and verify `make check-tools`.
- Live read-only check of Amazon Bedrock models and inference profiles in `us-east-1` (`aws bedrock list-foundation-models` + `aws bedrock list-inference-profiles`) to record exact candidate IDs for Route A (text) and Route B (multimodal).
- First Terraform module (`infra/shared` minimal bootstrap): **AWS Budgets alerts ($5 / $10 / $15 / $20)** deployed and verified in `us-east-1`.
- Write `ADR-0003` (DynamoDB vs. Aurora PostgreSQL vs. Aurora DSQL).

**Exit Gate:** `make test` (hygiene test green), `make check-tools` all `[ok]`, AWS Budgets active in account, exact Bedrock model IDs documented.

---

### Phase 1: Learn Docker Properly — Local 2-Container App & Test Suites (`$0.00 USD`)

**Deliverables:**
- Shared domain schemas & deterministic financial/security validator (`Decimal`, Pydantic, state machine).
- `services/api/`: FastAPI REST API (`POST /jobs`, `GET /jobs/{id}`, `GET /jobs`, `POST /jobs/{id}/review`, `GET /healthz`) + minimal single-file static UI on `GET /`.
- `services/worker/`: SQS consumer with graceful `SIGTERM`, local `pymupdf` + `tesseract` extraction, pluggable Bedrock Converse client (with local stub/replay mode for `$0` dev & compute load tests), deterministic gate.
- Production-grade multi-stage Dockerfiles (non-root `UID 10001`, minimal footprint, `.dockerignore`, `trivy` clean) + `docker-compose.yml` using LocalStack (S3 + SQS + DynamoDB) for a 100% local end-to-end flow.
- Full test suites: `tests/unit/`, `tests/adversarial/` (malformed PDFs, injection), `tests/property/` (Hypothesis financial & state-machine invariants).
- Write `ADR-0001`, `ADR-0005`, `ADR-0008`.

**Exit Gate:** End-to-end PDF upload -> LocalStack SQS -> `worker` OCR + deterministic validation -> `APPROVED_AUTO` / `NEEDS_REVIEW` -> human review works via `docker compose up`, `make test` 100% green, `trivy` passes with zero High/Critical issues.

---

### Phase 2: Multi-Provider Amazon Bedrock Benchmark (`~$3.00 - $4.00 USD`)

**Deliverables:**
- Synthetic PDF generator (`benchmarks/dataset/`): 30-40 realistic PDFs covering clean digital invoices, multi-vendor layouts, noisy scanned images (OCR stress), broken PDFs, and prompt-injection traps.
- Benchmark runner (`benchmarks/runners/bedrock_eval.py`) using **Bedrock Converse API** with explicit `maxTokens` and exact token/USD metering.
- Compare **Route A (local `pymupdf`/`tesseract` -> Nova Micro, DeepSeek, Qwen3)** vs. **Route B (direct multimodal -> Nova Lite, Claude Haiku)** + reference comparison against Amazon Textract pricing.
- Publish real measurements in `docs/evidence/bedrock-model-comparison.md` and lock the winning model as the `worker` default.
- Write `ADR-0004`.

**Exit Gate:** Real measured table published, winning model configured as default, cumulative spend under `$5.00 USD`.

---

### Phase 3: Amazon ECR + Amazon ECS (Fargate / Fargate Spot) (`~$2.50 - $3.00 USD`)

**Deliverables:**
- Complete `infra/shared/` Terraform: ECR repos (scan-on-push + lifecycle policies), S3 (private, 7d expiry), SQS + DLQ, DynamoDB table + status GSI, VPC (2 AZs, public + private subnets, 1 lab NAT Gateway).
- Build and push `api` and `worker` images to Amazon ECR.
- Implement `infra/ecs/` Terraform: ECS Cluster, separate Task Execution Role + least-privilege per-service Task Roles (`api` vs `worker`), ALB -> `api` (Fargate On-Demand), `worker` (Fargate Spot + SQS target/step scaling), CloudWatch Logs.
- Run controlled burst load test (with replay/stub mode for bulk compute + real Bedrock sample) and record metrics (scale-out latency, Spot behavior, cost/hour, cost per 1,000 docs).
- Tear down `infra/ecs` (+ NAT Gateway if separated) with `terraform destroy` and verify zero orphaned resources.
- Write `ADR-0002`.

**Exit Gate:** Live ECS evidence captured, `terraform destroy` clean, cumulative spend under `$9.00 USD`.

---

### Phase 4: Kubernetes Local (`kind`) -> Amazon EKS Auto Mode (`~$6.00 - $7.00 USD`)

**Deliverables:**
- **Stage 4A (`$0.00 USD` in `kind`):** Author `k8s/base/` + `k8s/overlays/local-kind/` (Deployments, Services, ConfigMaps, probes, `requests`/`limits`, `NetworkPolicy`, **Kyverno** policies). Verify rigged insecure manifests are rejected by Kyverno locally.
- **Stage 4B (Ephemeral `infra/eks/` in `us-east-1`):** Provision **Amazon EKS Auto Mode** with Terraform: On-Demand `NodePool` for `api`, Spot `NodePool` for `worker`, **EKS Pod Identity** (`api` and `worker` ServiceAccounts), managed ALB Ingress, **KEDA** `ScaledObject` (scale `0 -> N` from SQS), **Kyverno** admission policies, `NetworkPolicy`.
- Run the exact same burst load test + Spot interruption recovery test + rigged-manifest rejection test.
- Capture live evidence and execute `terraform destroy` immediately after each session (plus `aws-lab-janitor` verification sweep).
- Write `ADR-0007`.

**Exit Gate:** Live EKS evidence + Kyverno rejection evidence captured, `terraform destroy` clean, cumulative spend under `$17.00 USD`.

---

### Phase 5: Final FinOps Synthesis, Break-Even Analysis & Portfolio Polish (`~$0.00 USD`)

**Deliverables:**
- Publish `docs/evidence/ecs-vs-eks-benchmark.md` (measured break-even volume where EKS Auto Mode + Spot overcomes the `$73/month` control plane vs. ECS Fargate/Spot, plus operational complexity matrix).
- Publish `docs/evidence/security-and-guardrails-evidence.md` and finalize `docs/budget-and-finops.md` with actual Cost Explorer totals.
- Write `ADR-0006` (ECS vs. EKS decision framework) and polish `README.md` + CI workflow (`.github/workflows/ci.yml`) for public GitHub release and `mateo.solutions` showcase.

**Exit Gate:** Full test suite + hygiene checks green, zero AWS resources left running, total spend `<= $20.00 USD`.
