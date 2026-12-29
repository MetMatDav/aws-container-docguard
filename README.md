# aws-container-docguard

Containerized document-processing and invoice-auditing pipeline on AWS (`us-east-1`), built to learn and benchmark **Docker, Amazon ECR, Amazon ECS (Fargate / Fargate Spot), Kubernetes (`kind`), and Amazon EKS (Auto Mode + KEDA + Spot)** under strict security guardrails and a **$20 USD total lab budget**.

## Three Lines of Engineering

- **Cloud:** Two single-responsibility containers (`api` + `worker`) published once to Amazon ECR and deployed identically onto **Amazon ECS (serverless containers)** and **Amazon EKS (managed Kubernetes)** via modular **Terraform** (`infra/shared`, `infra/ecs`, `infra/eks`).
- **AI:** Multi-provider model evaluation via **Amazon Bedrock Converse API** comparing **Route A (local PDF/OCR extraction in Docker + low-cost text models such as Nova Micro, DeepSeek, Qwen3)** against **Route B (direct multimodal models such as Nova Lite and Claude Haiku)** — backed by deterministic Pydantic + financial-invariant validation (`subtotal + tax == total`) and explicit human review (`NEEDS_REVIEW`) whenever any rule fails.
- **Cost (FinOps):** Hard **$20 USD** project budget with AWS Budgets alerts ($5 / $10 / $15), ephemeral Terraform sessions (`terraform destroy` after every benchmark run), and measured unit-economics tables comparing:
  1. Multi-provider Bedrock models vs. Amazon Textract reference pricing (cost per 1,000 documents).
  2. Amazon ECS (Fargate / Fargate Spot) vs. Amazon EKS (Auto Mode + KEDA + Spot) break-even analysis.

## Repository Status

**Current phase:** Phase 3 complete (Amazon ECR + Amazon ECS Fargate / Fargate Spot live benchmark & zero-orphan teardown); ready for Phase 4 (`kind` -> Amazon EKS Auto Mode + KEDA + Kyverno).

## Documentation

- [Architecture overview](docs/architecture.md)
- [Budget and FinOps guardrails](docs/budget-and-finops.md)
- [Architecture Decision Records (ADRs)](docs/adr/README.md)
- [Measured evidence and benchmarks](docs/evidence/README.md)
- [Agent context and load-on-demand map](AGENTS.md)
