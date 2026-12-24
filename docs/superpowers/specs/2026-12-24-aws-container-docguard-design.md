# aws-container-docguard — Approved Design Specification

- **Date:** 2026-12-24
- **Region:** `us-east-1`
- **Status:** Approved (architecture discussed and confirmed before scaffolding)
- **Repository:** `aws-container-docguard`

## 1. Intent and Why

The portfolio at `mateo.solutions` currently proves strong serverless AWS engineering, IAM least privilege, deterministic AI guardrails, and FinOps measurement — but has **zero hands-on container or Kubernetes projects**.

This project closes that gap with two simultaneous goals:
1. **Deep hands-on learning** from fundamentals up: Docker -> Docker Compose -> Amazon ECR -> Amazon ECS (Fargate / Fargate Spot) -> Kubernetes local (`kind`) -> Amazon EKS (Auto Mode + KEDA + Kyverno + Pod Identity), all provisioned with **Terraform** (expanding IaC versatility alongside CDK).
2. **Portfolio-grade architecture & FinOps proof** aligned with the three lines of `mateo.solutions` (Cloud, AI, Cost):
   - A realistic business workload (batch PDF/invoice auditing and extraction) that genuinely justifies containers (native Linux binaries `pymupdf` + `tesseract`, queue-driven Spot tolerance, sustained CPU processing).
   - A scoped, objective **multi-provider Amazon Bedrock evaluation** comparing cost-effective models across providers (including Amazon Nova and Chinese open-weight models hosted on Bedrock such as Qwen3 and DeepSeek, plus Claude Haiku) across both local-OCR text and direct-multimodal routes — then locking in the winner as default.
   - A real **Amazon ECS vs. Amazon EKS** benchmark running identical ECR images to measure break-even economics, scaling latency, and Spot resilience.

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- Build two clean, hardened container images (`api`, `worker`) published once to Amazon ECR and deployed identically to Local Compose, ECS, and EKS.
- Provide both a REST API (behind ALB in AWS) and a minimal single-file static HTML/JS UI served by `api` on `GET /` for uploading PDFs, viewing extraction + cost telemetry, and reviewing flagged jobs.
- Enforce deterministic validation (`Decimal` math, Pydantic schema, `subtotal + tax == total`, anti-injection rules) routing every failure to `NEEDS_REVIEW` for explicit human approval (`APPROVED_HUMAN` / `REJECTED`).
- Prove security through automated **unit**, **adversarial**, **Hypothesis property-based**, container scan (`trivy`), and Kubernetes policy (**Kyverno** + **NetworkPolicy**) tests.
- Complete the entire project within a hard **$20.00 USD** AWS budget using ephemeral Terraform sessions.

### Non-Goals
- Building a production SPA frontend (no React/Next.js/Node build toolchain).
- Running a 24/7 always-on EKS cluster or RDS/Aurora instance.
- Building a generic multi-tenant SaaS with billing, user management, or OAuth federation (authentication scope can stay minimal API key / IAM boundary unless explicitly expanded later).
- Turning the repo into a pure LLM-eval benchmark at the expense of container/Kubernetes depth (Bedrock comparison stays bounded to ~15% effort and ~$3-4 USD).

### Anti-Goals (what would make this a failure even if code runs)
- Leaving EKS / NAT Gateway / ALB running overnight and blowing the $20 USD budget.
- Using Kubernetes as an unexamined buzzword without proving when ECS Fargate/Spot beats EKS Auto Mode on cost and operational overhead.
- Letting an LLM output bypass deterministic arithmetic checks or auto-approve rigged/injected PDFs.
- Committing real AWS account IDs, personal emails, local machine paths, or secrets into git history.

## 3. Hard Constraints

- **Budget cap:** `$20.00 USD` total; AWS Budgets alerts at `$5`, `$10`, `$15`, `$20` deployed in Phase 0 before any compute stack.
- **Region:** `us-east-1`.
- **IaC:** Terraform (`infra/shared`, `infra/ecs`, `infra/eks`) so `shared` stays cheap/persistent while `ecs` and `eks` are created and destroyed cleanly per session.
- **Language & hygiene:** All repository artifacts (code, docs, ADRs, commits) in English; no `Co-Authored-By` trailers; strict public-repo hygiene.
- **Bedrock safety:** Use **Converse API** (`bedrock-runtime`), always set explicit `maxTokens`, verify model/inference-profile IDs dynamically in `us-east-1`, and scope IAM policies to exact inference-profile + foundation-model ARNs.
- **Financial precision:** Use Python `Decimal` (never binary `float`) for all monetary math and cost calculations.

## 4. Approaches Considered and Decisions Made

### A. Workload Domain: Document/Invoice Pipeline vs. Repo/IaC Auditor vs. E-Commerce Media
- **Chosen:** **Document / Invoice Auditing Pipeline** (blinded with FinOps comparison vs. Amazon Textract).
- **Why:** Objective ground-truth evaluation for multi-provider Bedrock models (exact field match + `subtotal + tax == total`), diversifies `mateo.solutions` beyond internal AWS engineering tools, connects to real business experience, and cleanly justifies containers via native `pymupdf`/`tesseract` binaries and Spot-tolerant SQS workers.
- **Rejected:** Repo/IaC auditor (subjective LLM scoring, hard "why not GitHub Actions/CodeBuild?" objection, RCE isolation complexity while learning Docker/K8s basics); Media processor (weaker financial-invariant story).

### B. State Store: DynamoDB vs. Aurora PostgreSQL vs. Aurora DSQL
- **Chosen:** **Amazon DynamoDB** (with `ADR-0003` documenting the comparison).
- **Why:** Access patterns are strictly key-based (`job_id` lookup + status GSI), Always Free tier is permanent (25 GB + 25 RCU/WCU), Terraform creation takes ~5s, zero SQL migrations/connection pooling overhead. Aurora PostgreSQL lacks a permanent Always Free tier and adds 10-15 min provisioning latency per ephemeral session; Aurora DSQL has an Always Free tier (100k DPUs + 1 GB) and scales to zero, but relational SQL is unnecessary here.

### C. Extraction Strategy: Route A (Local OCR + Text Models) vs. Route B (Multimodal) vs. Textract
- **Chosen:** Benchmark **both Route A and Route B** via Bedrock Converse API on a fixed synthetic dataset (30-40 PDFs), compare unit cost against Amazon Textract pricing, document in `ADR-0004`, and lock the winner as the default `worker` mode. Passing PDFs through Textract just to feed Nova Micro was explicitly rejected as redundant and cost-inefficient.

### D. Ingress & Frontend: ALB Direct + Minimal Static UI vs. API Gateway + Separate Frontend
- **Chosen:** **Public ALB -> `api` container (private subnet)** serving REST endpoints + one single-file static HTML/JS UI on `GET /`.
- **Why:** Standard container ingress pattern on ECS and EKS without extra API Gateway + VPC Link hops or a separate frontend container/build chain.

### E. AWS Compute Comparison Scope
- **Local (`Docker Compose`, `kind`)** is strictly a `$0` dev/learning sandbox, excluded from AWS cost comparisons.
- **AWS Benchmark** compares **Amazon ECS (Fargate On-Demand `api` + Fargate Spot `worker`)** vs. **Amazon EKS (Auto Mode On-Demand `api` + Spot `worker` + KEDA + Kyverno + Pod Identity)** running the exact same ECR images against the exact same SQS burst workload.

## 5. Security & Testing Requirements

- **Pre-AI ingestion validation (`api`):** Enforce `%PDF-` magic bytes, max upload size, max page count, decompression/bomb protection, filename sanitization.
- **Deterministic financial & safety gate (`worker`):** Pydantic strict schema, `Decimal` line-item sum and `subtotal + tax == total` tolerance check, prompt-injection pattern/override detection, strict state-machine transitions.
- **Test suites (`pytest`):**
  - `tests/unit/` — API endpoints, PDF extraction, Bedrock Converse client (mocked), validator, cost calculator.
  - `tests/adversarial/` — spoofed magic bytes, corrupted/oversized PDFs, path traversal, prompt-injection payloads hidden in invoice items/footnotes.
  - `tests/property/` — Hypothesis property tests proving monetary arithmetic invariants and state-machine monotonicity (no failed check can ever yield `APPROVED_AUTO`).
  - `tests/infra/` & `tests/docs/` — Terraform validation/hygiene, container security checks (`trivy`), Kyverno policy rejection tests on rigged manifests, public-repo hygiene checks.

## 6. Deferred to Build Phases (Open Until Verified Live)

- Exact Amazon Bedrock model IDs and cross-region inference-profile ARNs available in `us-east-1` (verified via `aws bedrock list-foundation-models` and `aws bedrock list-inference-profiles` in Phase 0).
- Exact `worker` default model (selected from Phase 2 measured evidence).
- Exact CPU/memory `requests`/`limits` and KEDA/ECS scaling thresholds (tuned from Phase 1 local profiling and verified in Phase 3/4).
