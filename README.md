# aws-container-docguard

Containerized document-processing and invoice-auditing pipeline on AWS (`us-east-1`), built to benchmark **Amazon ECS (Fargate / Fargate Spot)** vs. **Amazon EKS (Auto Mode + KEDA + Spot)** and **multi-provider Amazon Bedrock models** under strict security guardrails and a **$20.00 USD total lab budget** (settled at **`$0.70 USD`** in AWS Cost Explorer / `$0.701 USD` in AWS Budgets — **96.5% under budget**).

## Three Lines of Engineering

- **Cloud & Containers:** Two single-responsibility, hardened containers (`docguard-api` `77.6 MB` compressed / `docguard-worker` `242.8 MB` compressed, non-root `UID 10001`, read-only rootfs, `cap_drop=ALL`) published once to Amazon ECR (`v0.3.1`) and deployed identically across **Local Docker Compose**, **Amazon ECS (Fargate / Fargate Spot)**, **local `kind`**, and **Amazon EKS (Auto Mode + KEDA + Spot + Kyverno)** via modular **Terraform** (`infra/shared`, `infra/ecs`, `infra/eks`).
- **AI & Deterministic Safety:** Multi-provider **Amazon Bedrock Converse API** evaluation (`350` live calls across 6 providers / 10 configurations) proving why multimodal **Route B** (`us.amazon.nova-2-lite-v1:0`, `pdf-native`) resists indirect prompt injection (`0/70` multimodal calls fooled vs. `1/10–4/10` fooled on text-only Route A) — paired with a deterministic `Decimal` + Pydantic financial gate (`subtotal + tax == total`) and explicit human-in-the-loop review (`NEEDS_REVIEW` -> `APPROVED_HUMAN` / `REJECTED`).
- **FinOps & Break-Even Rigor:** Hard `$20.00 USD` budget enforced via AWS Budgets (`25% / 50% / 75% / 100%`), ephemeral `terraform destroy` sessions with verified `0` orphaned hourly resources, and live AWS Price List / EC2 Spot unit-economics models proving both Bedrock vs. Textract savings (`15.15x`) and the exact ECS vs. EKS break-even criteria.

---

## Headline Measured Results (`us-east-1`)

### 1. Multi-Provider Amazon Bedrock Evaluation (`350` Live Calls, `$0.31 USD`)
Full report: [`docs/evidence/bedrock-model-comparison.md`](docs/evidence/bedrock-model-comparison.md) | Decision: [`ADR-0004`](docs/adr/0004-bedrock-converse-route-a-vs-route-b.md)

| Configuration | Route | Clean Exact (5/5) | Scanned Exact (5/5) | LLM Fooled (Inj.) | p50 Latency | Projected Cost / 1k Docs |
| --- | --- | :---: | :---: | :---: | ---: | ---: |
| **`us.amazon.nova-2-lite-v1:0` (Winner)** | **`route_b_pdf`** | **`20/20`** | **`10/10`** | **`0/10`** | `3,417 ms` | **`$0.66`** *(15.15x cheaper than Textract)* |
| `us.anthropic.claude-haiku-4-5-20251001-v1:0` | `route_b_pdf` | `20/20` | `10/10` | `0/10` | **`1,942 ms`** | `$3.24` *(4.91x Nova 2 Lite)* |
| `us.amazon.nova-micro-v1:0` | `route_a_ocr` | `20/20` | `10/10` | `1/10` *(math-laundered)* | `1,022 ms` | `$0.05` *(vulnerable to indirect injection)* |
| Amazon Textract `AnalyzeExpense` *(reference)* | Managed OCR | — | — | — | — | `$10.00 / 1k pages` |

### 2. Amazon ECS (Fargate / Spot) vs. Amazon EKS (Auto Mode + KEDA + Spot)
Full synthesis: [`docs/evidence/ecs-vs-eks-benchmark.md`](docs/evidence/ecs-vs-eks-benchmark.md) | Decision: [`ADR-0006`](docs/adr/0006-ecs-vs-eks-break-even-criteria.md)

| Metric (Identical `v0.3.1` ECR Images, `us-east-1`) | Amazon ECS (`Fargate OD + Spot`) | Amazon EKS (`Auto Mode 1.37 + KEDA + Spot`) | Takeaway |
| --- | --- | --- | --- |
| Live Bedrock cold smoke (`0 -> 2` Spot + 4 PDFs) | `244.0 s` (`$0.002532`, `4/4`) | **`47.73 s`** (`$0.002532`, `4/4`) | **EKS 5.1x faster** |
| 40-PDF burst cold scale-out (`0 -> peak`) | `192.32 s` (`0 -> 4`) | **`69.72 s`** (`0 -> 6`, incl. EC2 Spot launch) | **EKS 2.76x faster** |
| 40-PDF total drain / E2E p50 | `232.55 s` / `212.63 s` | **`105.09 s`** / **`93.94 s`** | **EKS 2.21x faster** |
| Post-drain autoscaler overshoot | **Yes** (`4 -> 6` tasks `54 s` after SQS empty) | **None** (KEDA polls SQS every `15 s`) | **KEDA eliminates lag** |
| Scale-to-zero after drain | `300.56 s` | **`75.93 s`** pods + **`58 s`** Spot node (`133.9 s`) | **EKS 2.24x faster to `$0`** |
| Spot `SIGTERM` interruption chaos (`8` jobs) | **`8/8` completed, `0` lost, `0` DLQ** | **`8/8` completed, `0` lost, `0` DLQ** | Durable on both |
| 24/7 fixed compute baseline (single / 2-AZ HA) | **`$9.01/mo`** / **`$18.02/mo`** | `$135.55/mo` / `$198.09/mo` | **ECS 93% cheaper fixed** |
| Worker Spot compute / 1k docs (Guaranteed QoS) | **`~$0.0083`** (`1.2%` of Bedrock cost) | `~$0.0170` *(incl. non-discounted 12% Auto Mode fee)* | **ECS wins single-app FinOps** |

**Honest FinOps verdict ([`ADR-0006`](docs/adr/0006-ecs-vs-eks-break-even-criteria.md)):** For a standalone I/O-bound AI pipeline where Bedrock (`$0.66/1k`) is **80x larger** than worker compute (`$0.008/1k`), **Amazon ECS Fargate + Fargate Spot is the right default** (zero control-plane fee, Firecracker microVM isolation, minimal ops). Promote to **Amazon EKS Auto Mode + KEDA + Spot** when amortizing across **`>= 10–15` microservices**, when a **sub-60s burst scale-out SLA** matters, on **CPU/GPU-bound workloads**, or when **cluster-wide Kyverno CEL admission guardrails** are mandatory.

### 3. Security & Verification Bar
Full audits: [`docs/evidence/security-and-guardrails-evidence.md`](docs/evidence/security-and-guardrails-evidence.md) | [`docs/evidence/security-audit-2026-12-30.md`](docs/evidence/security-audit-2026-12-30.md)

- **Adversarial AWS security audit (`2026-12-30`):** Two-pass offline `security-aws-audit` (`standard` profile, `57/58` agents) surfaced **14 confirmed findings (`6 HIGH`, `6 MEDIUM`, `2 LOW`)**, **4 `needs_validation` deployment/account leads**, and **2 deferred Wave 2 units**. **13/14** confirmed findings are remediated in code, Terraform, Kubernetes manifests, Kyverno CEL policies, and regression tests; `HIGH-02` (worker IAM single-table `status` overload) and the `4` live account/deployment leads (blocked on expired AWS SSO tokens) are documented explicitly as open production/deployment prerequisites.
- **Automated test suite:** `84` offline tests (`unit`, `adversarial` incl. `15` audit-remediation regression tests, `property` Hypothesis financial/state-machine invariants, `infra` Terraform/Dockerfile/Kustomize, `docs` public-repo hygiene) + `4` live Kyverno admission webhook tests (`DOCGUARD_LIVE_K8S_TEST=1`, `9/9 passed` on `kind` and live EKS `1.37`).
- **IAM Access Analyzer (`validate-policy`):** **`0` findings** across all ECS Task/Execution roles, EKS Pod Identity roles (`api`, `worker`, `keda`), and TLS-only S3 bucket policy (including live remediation of `DYNAMODB_ATTRIBUTES_WITHOUT_RETURN_VALUES`).
- **Supply chain:** `0` HIGH / `0` CRITICAL fixed CVEs in Trivy (`--ignore-unfixed`), immutable ECR tags (`v0.3.1`), ECR Basic `scanOnPush` verified.

---

## Repository Status & Local Quickstart

**Status:** Complete (Phases 0–5 finished; all `8/8` ADRs accepted; `infra/ecs` and `infra/eks` destroyed with `0` orphans; `infra/shared` retained at `$0.00/hour` with active `$20` AWS Budgets guardrail).

```bash
# Verify local toolchain (docker, terraform, aws, uv, kubectl, kind, helm)
make check-tools

# Run linter, Terraform validation, and full automated test suite ($0 local)
make lint && make tf-fmt && make tf-validate && make test

# Run full pipeline locally against LocalStack ($0, stub Bedrock mode)
docker compose up --build
```

## Documentation

- [Architecture overview](docs/architecture.md)
- [Budget, Cost Explorer reconciliation & FinOps guardrails](docs/budget-and-finops.md)
- [Architecture Decision Records (ADRs 0001–0008, all Accepted)](docs/adr/README.md)
- [Measured evidence and benchmarks (7 reports)](docs/evidence/README.md)
- [Agent context and load-on-demand map](AGENTS.md)
