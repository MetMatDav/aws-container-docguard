# ADR-0006: Amazon ECS (Fargate / Fargate Spot) vs. Amazon EKS (Auto Mode + KEDA + Spot) Break-Even Criteria

## 1. Status & Date

- **Status:** Accepted
- **Date:** 2026-12-29
- **Phase:** Phase 5 (ECS vs. EKS Synthesis & FinOps Break-Even)

## 2. Context

In Phases 3 and 4, we deployed the exact same immutable container images (`docguard-lab-api:v0.3.1` and `docguard-lab-worker:v0.3.1`) from Amazon ECR onto two AWS container orchestration platforms in `us-east-1`, backed by identical shared infrastructure (`infra/shared`: VPC, free S3/DynamoDB Gateway Endpoints, S3, SQS+DLQ, DynamoDB) and identical Bedrock configuration (`us.amazon.nova-2-lite-v1:0`, `route_b_pdf`, `maxTokens=512`):

- **Platform A (`infra/ecs`):** Amazon ECS with Fargate On-Demand (`api`, `0.25 vCPU / 0.5 GB`) and Fargate Spot (`worker`, `0.5 vCPU / 1.0 GB`), CloudWatch SQS Step Scaling (`0 -> N -> 0`), and per-service IAM Task Roles.
- **Platform B (`infra/eks`):** Amazon EKS Auto Mode `1.37` (Standard Support) with `general-purpose` On-Demand (`c6a.large` hosting `api`, KEDA, and Kyverno), custom `docguard-spot` Spot `NodePool` (`worker`, `500m / 1024Mi` Guaranteed QoS), KEDA `ScaledObject` (`0 -> 6 -> 0`), EKS Pod Identity, and Kyverno `v1.20.0` CEL `ValidatingPolicy` guardrails.

A naive textbook narrative claims that EKS + Spot becomes cheaper than ECS Fargate Spot once monthly volume crosses some modest threshold. Our live `us-east-1` benchmarks ([`ecs-vs-eks-benchmark.md`](../evidence/ecs-vs-eks-benchmark.md)) and live AWS Price List API / EC2 Spot verification (`2026-12-29`) prove that narrative is **false for a single-workload, I/O-bound AI pipeline**, while also demonstrating substantial, measurable autoscaling and governance advantages for EKS Auto Mode + KEDA. We therefore need explicit, honest, quantitative selection criteria.

## 3. Decision

Adopt a **two-tier container orchestration policy** backed by measured `us-east-1` data:

1. **Default for standalone `aws-container-docguard` (and similar single-service I/O-bound AI pipelines): Amazon ECS (Fargate On-Demand + Fargate Spot).**
   - **Why it is unambiguously the best default here:**
     - **93% lower fixed compute baseline:** `$9.01/mo` (1x `api`) or `$18.02/mo` (2x HA) vs. `$135.55/mo` (1-node) or `$198.09/mo` (2-node HA) on EKS Auto Mode — saving **`$126.54–$180.07/month`** immediately with `$0.00/mo` control-plane fee.
     - **Lower variable worker compute under Guaranteed QoS:** Fargate Spot costs `~$0.0083 / 1,000 docs` (~70% Spot discount, zero bin-packing waste) vs. `~$0.0170 / 1,000 docs` on EKS Auto Mode `c6a.xlarge` Spot (where live `us-east-1` Spot discounts averaged ~52% and EKS Auto Mode's `12%` per-instance management fee is not discounted by Spot).
     - **AI dominates unit cost anyway:** Bedrock inference (`$0.66 / 1,000 docs`) accounts for **98.8%** of variable cost; optimizing worker compute on a standalone I/O-bound pipeline cannot recover `$127–$180/mo` of fixed EKS overhead at any realistic single-app volume.
     - **Stronger default isolation & lower ops burden:** Per-task Firecracker microVMs (no shared OS kernel) and zero Kubernetes upgrades, CRDs, or admission controllers to operate.
   - **Mitigating ECS's measured cold-start weakness (`192–244 s`):** If cold bursts under 1 minute are desired without paying for EKS, set `worker_min_capacity = 1` warm Fargate Spot task (`~$5.40/month`), keeping total ECS compute baseline at `$14.41/mo` (still **9.4x cheaper** than single-node EKS Auto Mode).

2. **Promotion criteria to Amazon EKS Auto Mode + KEDA + Spot (still the best Kubernetes compute choice once Kubernetes is justified):**
   Promote to **EKS Auto Mode + KEDA + Spot** when **any** of the following four concrete triggers holds:
   - **Trigger A — Multi-service platform amortization (`>= 10–15` microservices):** Sharing the `$73/mo` control plane and shared KEDA/Kyverno/observability add-ons across `>= 10–15` services drives per-service fixed platform overhead below `$12–$18/mo`, neutralizing ECS's fixed-cost advantage while unlocking uniform cluster-wide tooling.
   - **Trigger B — Strict scale-from-zero burst SLA (`< 60–90 s`) with zero overshoot:** Measured live in `us-east-1`, EKS Auto Mode + KEDA delivered **`47.73 s`** cold smoke (**5.1x faster** than ECS `244.0 s`), **`69.72 s`** cold burst scale-out to 6 Spot workers (**2.76x faster**), **`105.09 s`** total 40-PDF drain (**2.21x faster**), **zero** CloudWatch post-drain overshoot, and **`75.93 s`** pod / **`133.9 s`** Spot EC2 scale-to-zero (**2.24x faster** to `$0` worker compute).
   - **Trigger C — CPU/GPU-bound workloads (`compute > 50%` of unit cost) or aggressive bin-packing:** For workloads such as heavy local OCR (Route A Tesseract at 100% CPU), video/ML inference requiring GPUs, or dense over-committed I/O-bound pod packing (`20+` pods per node where Fargate's fixed CPU/RAM tiers waste capacity), EC2 Spot / Karpenter node flexibility beats Fargate.
   - **Trigger D — Mandatory Kubernetes ecosystem & runtime admission governance:** When compliance or multi-team engineering requires cluster-wide fail-closed admission policies (Kyverno CEL `ValidatingPolicy`), native `NetworkPolicy` L3/L4 segmentation across many namespaces, Kubernetes CRDs/operators, or multi-cloud portability.

## 4. Alternatives Considered

### Option A: Amazon EKS on AWS Fargate
- **Why rejected:** Combines EKS's `$73.00/mo` fixed control-plane cost with three hard technical limitations in `us-east-1`: **no Fargate Spot** (On-Demand Fargate only, `~3.3x` higher worker compute rate), **no EKS Pod Identity** (forces legacy IRSA + OIDC provider boilerplate), and **no native VPC CNI eBPF `NetworkPolicy`** (no DaemonSets). Only viable in the narrow niche of an *existing* EKS cluster needing per-pod microVM isolation for a small steady-state On-Demand service.

### Option B: Self-Managed EKS Node Groups / Standalone Karpenter (Instead of EKS Auto Mode)
- **Pros:** Eliminates EKS Auto Mode's `12%` per-instance management fee (`$0.00918/h` on `c6a.large`, `$0.01836/h` on `c6a.xlarge`), improving pure Spot unit economics at very high EC2 node counts.
- **Why rejected as the default EKS option for small/mid teams:** Requires manually operating Karpenter controllers, AWS Load Balancer Controller, EBS CSI driver, VPC CNI add-on upgrades, and AMI patching. For teams crossing into EKS for velocity and governance, EKS Auto Mode's `~$6.70/mo` per `c6a.large` management fee is far cheaper than engineering time — revisit only once monthly EC2 node spend exceeds `~$5,000–$10,000/mo` (where the `12%` fee reaches `$600–$1,200/mo` and justifies dedicated platform-engineering maintenance of self-managed Karpenter).

### Option C: Always Defaulting to EKS for Single-Service Startups / Small Pipelines
- **Why rejected:** Burns `$127–$180/mo` in avoidable fixed compute plus Kubernetes operational complexity with zero unit-cost payback on I/O-bound Bedrock workloads, while increasing security configuration surface (shared host kernel requiring PSS + Kyverno + `NetworkPolicy`).

### Option D: Custom Lambda SQS Poller Driving ECS `UpdateService`
- **Pros:** Can narrow ECS's CloudWatch SQS metric lag without paying `$73/mo` for EKS.
- **Why not adopted in the benchmark:** Adds custom glue code and state coordination outside native ECS Application Auto Scaling, whereas KEDA provides declarative, battle-tested queue-depth scaling out of the box on EKS. Remains a valid pragmatic optimization if a team stays on ECS and needs faster than `3 min` cold scale-out without keeping `1` warm Spot task.

## 5. Consequences & Verification

### Positive Consequences
- **Defensible FinOps decision:** Grounded in verified `us-east-1` AWS Price List API rates, live EC2 Spot prices, and identical-image runtime benchmarks rather than assumptions.
- **Zero lock-in between ECS and EKS:** Because `docguard-api:v0.3.1` and `docguard-worker:v0.3.1` are immutable, cloud-agnostic containers deployed via modular Terraform (`infra/shared` + `infra/ecs` or `infra/eks`), a team can start cleanly on **ECS Fargate/Spot** at `$100/mo` (2-AZ prod HA) and migrate the exact same images to **EKS Auto Mode + KEDA + Spot** the day it hits Trigger A, B, C, or D.
- **Clear awareness of EKS Extended Support risk:** Staying on EKS Standard Support (`1.37`, `$0.10/h`) is mandatory; letting a cluster drift into Extended Support (`$0.60/h` = `$438/mo`) increases fixed control-plane overhead by **6x**.

### Trade-offs & Revisit Triggers
- Re-evaluate ECS vs. EKS if AWS introduces native sub-minute SQS direct polling in ECS Application Auto Scaling (narrowing Trigger B), or if `docguard` shifts from Bedrock API calls (`$0.66/1k`) to self-hosted GPU/CPU inference (activating Trigger C).
- Re-evaluate EKS Auto Mode vs. self-managed Karpenter if monthly EKS EC2 spend scales beyond `~$5,000/mo`.

### Verification
- **Side-by-side synthesis & live AWS Pricing/Spot math:** [`docs/evidence/ecs-vs-eks-benchmark.md`](../evidence/ecs-vs-eks-benchmark.md).
- **Phase 3 ECS live benchmark:** [`docs/evidence/ecs-benchmark.md`](../evidence/ecs-benchmark.md) (`benchmarks/output/ecs_{smoke,burst,spot_chaos}_summary.json`).
- **Phase 4 EKS Auto Mode live benchmark:** [`docs/evidence/eks-benchmark.md`](../evidence/eks-benchmark.md) (`benchmarks/output/eks_{smoke,burst,spot_chaos}_summary.json`).
- **IaC parity & security suites:** `tests/infra/test_ecs_terraform.py`, `tests/infra/test_eks_terraform.py`, `tests/infra/test_k8s_manifests.py`.
