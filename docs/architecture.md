# Architecture Overview

> Region: `us-east-1` | IaC: Terraform (modular: `infra/shared`, `infra/ecs`, `infra/eks`) | Container Registry: Amazon ECR

## High-Level Data Flow

```mermaid
flowchart LR
    Client["Client / Minimal Static UI / CLI"] --> ALB["Public ALB (2 AZs)"]
    ALB --> API["api Container (FastAPI, Private Subnet, On-Demand)"]
    API -->|Validate & store raw PDF| S3["Private S3 Bucket (7d lifecycle)"]
    API -->|Create QUEUED record| DDB["DynamoDB (On-Demand / Always Free)"]
    API -->|Enqueue job_id| SQS["SQS Queue (doc-jobs)"]
    SQS -->|maxReceiveCount=3| DLQ["SQS DLQ"]
    SQS -->|Scale 0..N| Worker["worker Container (Python + pymupdf + tesseract, Spot)"]
    Worker -->|Read PDF| S3
    Worker -->|Converse API: Route A text or Route B multimodal| Bedrock["Amazon Bedrock (Multi-Provider)"]
    Worker -->|Deterministic checks: Pydantic + Decimal math + anti-injection| Decision{"All checks pass?"}
    Decision -->|Yes| Auto["DDB: APPROVED_AUTO"]
    Decision -->|No| Review["DDB: NEEDS_REVIEW"]
    Client -->|POST /jobs/{id}/review| API
    API -->|Human approval/rejection| DDB
```

## Core Components

### 1. Application Containers (Single Build in Amazon ECR)
The exact same container images are built once (multi-stage, non-root `UID 10001`, scanned with `trivy`) and deployed to Local Compose, Amazon ECS, and Amazon EKS:

- **`api` (FastAPI + single-file static UI on `GET /`):**
  - Accepts PDF uploads via REST API (`POST /jobs`) or the minimal static UI (no Node/React build pipeline).
  - Performs pre-AI validation: `%PDF-` magic bytes, max file size, max page count, sanitized filename. Rejects invalid payloads before touching S3/SQS/Bedrock.
  - Exposes job status, extracted payload, token/USD cost telemetry, and human review endpoint (`POST /jobs/{id}/review`).
- **`worker` (Python + native Linux binaries `pymupdf` & `tesseract`):**
  - Long-polls SQS (`doc-jobs`) and handles graceful `SIGTERM` shutdown for Spot interruptions.
  - Supports two documented extraction paths (benchmarked in [`docs/evidence/bedrock-model-comparison.md`](evidence/bedrock-model-comparison.md) and locked in [`ADR-0004`](adr/0004-bedrock-converse-route-a-vs-route-b.md)):
    - **Route A (Local extraction + text-only models):** Extracts native text via `pymupdf` or OCR via `tesseract` inside the container ($0 extraction cost) and sends text to low-cost text models via Bedrock Converse API (e.g., Nova Micro, DeepSeek, Qwen3).
    - **Route B (Direct multimodal — selected default):** Sends document/image directly via Bedrock Converse API to multimodal models (`us.amazon.nova-2-lite-v1:0` on `route_b_pdf` at `$0.66/1k docs` and `0/10` injections fooled) without local OCR.
  - Runs a **deterministic post-model validator** (`Decimal` arithmetic, Pydantic schema, `subtotal + tax == total`, anomaly and prompt-injection checks).

### 2. Shared Data & Messaging Layer (`infra/shared`)
- **Amazon ECR:** Private repositories (`api`, `worker`) with scan-on-push and lifecycle policies (purge untagged after 1 day; keep last 5 tagged images).
- **Amazon S3:** Private bucket with SSE-S3 and 7-day object expiration lifecycle rule.
- **Amazon SQS + DLQ:** Decouples HTTP ingestion from heavy document processing, drives queue-depth autoscaling (ECS Auto Scaling / EKS KEDA), and provides fault tolerance during Spot interruptions.
- **Amazon DynamoDB:** Stores job state machine, model telemetry, validation findings, and audit trail. Selected over Aurora PostgreSQL (no permanent Always Free tier; 10-15 min provisioning overhead in ephemeral labs) and Aurora DSQL (key-value access pattern needs no SQL/drivers); see [`ADR-0003`](adr/0003-dynamodb-over-aurora-postgresql-and-dsql.md).

### 3. Two AWS Compute Targets (Fair Benchmark)
Local environments (`Docker Compose` and `kind`) are **$0 learning/dev sandboxes** and are NOT part of the AWS cost benchmark. The AWS benchmark compares two container orchestration models running identical ECR images:

| Dimension | Platform A: Amazon ECS (`infra/ecs`) | Platform B: Amazon EKS (`infra/eks`) |
| --- | --- | --- |
| Model | Serverless containers (Fargate / Fargate Spot) | Managed Kubernetes (EKS Auto Mode + Karpenter) |
| Control plane cost | `$0` | `$0.10/hour` (~`$73/month` if left running 24/7) |
| `api` compute | Fargate On-Demand behind ALB | EKS Auto Mode On-Demand `NodePool` + managed ALB Ingress |
| `worker` compute | Fargate Spot | EKS Auto Mode Spot `NodePool` |
| Queue scaling | ECS Service Auto Scaling (CloudWatch SQS metric) | KEDA `ScaledObject` (scale `0 -> N` from SQS) |
| Workload IAM | Separate Task Execution Role + per-service Task Role | EKS Pod Identity per `ServiceAccount` |
| Cluster guardrails | Task definition constraints + IAM + ECR scan | Kyverno policies (block root, missing limits/tags, external registries) + `NetworkPolicy` |

### 4. Trust Boundaries & Security Invariants
1. **No direct Internet access to containers:** Both `api` and `worker` run in private subnets (2 AZs); only the ALB sits in public subnets. Lab mode uses 1 NAT Gateway (~`$0.09` per 2h ephemeral session; production HA uses 2 NAT Gateways — documented in `ADR-0002`).
2. **Role separation:**
   - `api` Task Role / Pod Identity: `s3:PutObject`, `sqs:SendMessage`, DynamoDB read/write (including human review endpoint). **Zero Bedrock permissions.**
   - `worker` Task Role / Pod Identity: `s3:GetObject`, `sqs:ReceiveMessage`/`DeleteMessage`, `bedrock:InvokeModel` scoped to explicit inference-profile + foundation-model ARNs, DynamoDB update of extraction fields only. **Cannot write human approval fields.**
3. **Deterministic gate:** Untrusted PDF text can trigger prompt injection; the LLM has read-only text transformation responsibility and can never bypass `Decimal` arithmetic or state-machine invariants.
4. **Kubernetes double lock:** CI checks (`trivy`, manifest validation) + in-cluster **Kyverno** admission policies + **NetworkPolicies** (zero ingress allowed to `worker` pods).
