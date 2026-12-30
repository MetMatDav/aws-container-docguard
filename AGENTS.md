# aws-container-docguard — Agent Context (SSOT)

Containerized document-processing and invoice-auditing pipeline on AWS (`us-east-1`), comparing **Amazon ECS (Fargate / Fargate Spot)** vs. **Amazon EKS (Auto Mode + KEDA + Spot)** and evaluating multi-provider **Amazon Bedrock** models under a strict **$20 USD total budget**.

## Working style (mandatory)

- **Be direct, honest, and non-complacent:** Never flatter or agree by default. If an architectural choice, assumption, scope expansion, or implementation has a flaw, call it out plainly with reasoning.
- **Think independently and be self-critical:** Challenge weak trade-offs (including your own prior proposals), surface hidden AWS costs or interview objections early, and decide jointly before documenting or building.
- **Discuss architecture before documenting:** Never write or alter architectural decisions without aligning with the user first.
- **Teach while building:** The user is learning Docker, ECR, ECS, Kubernetes, EKS, and Terraform hands-on. Explain *why* each container/K8s/Terraform piece exists, not just copy-paste commands.

## Hard rules

1. **Language:** All repository artifacts (code, comments, docs, ADRs, commits) in **English**. Reply to the user in **Spanish** when they write in Spanish.
2. **Attribution:** Never add `Co-Authored-By` trailers to commits or PRs.
3. **Public-repo hygiene:** Never commit real AWS account IDs (use `123456789012` or `111122223333`), personal emails (use `example.com`), public IPs (RFC 5737 only), local home-directory paths, SSO profile names, or real secrets.
4. **Budget ceiling ($20 USD total):** Never deploy persistent EKS/NAT/ALB stacks without an explicit ephemeral teardown plan (`terraform destroy`) and active AWS Budgets alerts ($5 / $10 / $15). Develop and test locally ($0) before touching AWS.
5. **Security & AI invariants:**
   - The LLM proposes extracted fields only; deterministic code (`Decimal`, Pydantic, arithmetic `subtotal + tax == total`, anti-injection checks) decides `APPROVED_AUTO` vs. `NEEDS_REVIEW`.
   - Strict IAM least privilege: `api` has no Bedrock invoke permissions; `worker` has no human-approval write permissions.
   - Always pass explicit `maxTokens` in every Bedrock Converse API call.
   - No em dashes in AWS resource names or descriptions (use hyphens `-`).
6. **Testing bar:** Every core component ships with unit tests, adversarial security tests (malformed PDFs, prompt injection), and Hypothesis property-based tests (financial and state-machine invariants).

## Commands

- `make check-tools` — verify local CLIs (`docker`, `terraform`, `aws`, `uv`, `kubectl`, `kind`, `helm`)
- `make lint` / `make fmt` — `ruff check` / `ruff format`
- `make test` — full `pytest` suite (`test-unit`, `test-adversarial`, `test-property`)
- `make tf-fmt` / `make tf-validate` — Terraform formatting and validation

## Context map (load on demand — do not preload everything)

Read only the file needed for the current task to avoid burning tokens. **Never preload `docs/superpowers/` or `docs/adr/`** unless the task explicitly needs them.

| Topic | Source of truth |
| --- | --- |
| Project overview & status | `README.md` |
| Approved system architecture & trust boundaries | `docs/architecture.md` |
| $20 USD budget cap, alerts & ephemeral teardown ledger | `docs/budget-and-finops.md` |
| Architecture Decision Records (index & templates) | `docs/adr/README.md` |
| Measured Bedrock, ECS-vs-EKS & security audit evidence | `docs/evidence/README.md` |
| Adversarial AWS security audit & remediation ledger (`2026-12-30`) | `docs/evidence/security-audit-2026-12-30.md` |
| Approved design spec *(read on demand only)* | `docs/superpowers/specs/2026-12-24-aws-container-docguard-design.md` |
| Phased implementation roadmap *(read on demand only)* | `docs/superpowers/plans/2026-12-24-master-roadmap.md` |
| Phase 4 handoff & readiness brief *(completed)* | `docs/superpowers/plans/2026-12-28-phase-4-eks-handoff.md` |
| Phase 5 handoff & readiness brief *(completed)* | `docs/superpowers/plans/2026-12-29-phase-5-handoff.md` |

## Planned code layout

- `services/api/` — FastAPI REST service, HS256 JWT RBAC (`auth.py`), minimal static UI (`GET /`), bounded PDF guard, Dockerfile
- `services/worker/` — SQS consumer, `pymupdf`/`tesseract` extractor, Bedrock Converse client, deterministic validator, Dockerfile
- `infra/shared/` — Terraform: AWS Budgets, ECR, S3, SQS+DLQ, DynamoDB, VPC
- `infra/ecs/` — Terraform: ECS Cluster, Fargate/Spot services, ALB, SQS autoscaling
- `infra/eks/` — Terraform: EKS Auto Mode, NodePools (On-Demand + Spot), Pod Identity, KEDA, Kyverno
- `k8s/` — Kubernetes manifests (`base/` + overlays `local-kind/` and `eks/`)
- `benchmarks/` — Synthetic PDF test set (clean, scanned, broken, injection) + Bedrock & load runners
- `tests/` — `unit/`, `adversarial/`, `property/`, `infra/`, `docs/`
