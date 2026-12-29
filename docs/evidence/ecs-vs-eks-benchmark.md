# Phase 5 Evidence: Amazon ECS (Fargate / Fargate Spot) vs. Amazon EKS (Auto Mode + KEDA + Spot)

> **Synthesis date:** 2026-12-29 | **Region:** `us-east-1` | **Identical immutable ECR images:** `docguard-lab-api:v0.3.1` (`77.62 MB` compressed / `306 MB` uncompressed) and `docguard-lab-worker:v0.3.1` (`242.84 MB` compressed / `858 MB` uncompressed) | **Underlying live runs:** [`ecs-benchmark.md`](./ecs-benchmark.md) (Phase 3) and [`eks-benchmark.md`](./eks-benchmark.md) (Phase 4)

---

## 1. Executive Verdict (Honest Engineering Synthesis)

Running the **exact same immutable `v0.3.1` container images**, the **exact same shared data plane** (`infra/shared`: S3, SQS+DLQ, DynamoDB, VPC + free Gateway Endpoints), the **exact same Bedrock configuration** (`us.amazon.nova-2-lite-v1:0`, `route_b_pdf`, `maxTokens=512`), and the **exact same load profile** (`40`-PDF burst at `concurrency=8`, `STUB_LATENCY_MS=3400`) on both platforms produced two sharp, counter-intuitive findings:

1. **Performance & Autoscaling Winner — Amazon EKS Auto Mode + KEDA + Spot:**
   - **5.1x faster** cold end-to-end live Bedrock smoke (`47.73 s` vs. `244.0 s`).
   - **2.76x faster** cold scale-out to peak workers (`69.72 s` including EC2 Spot launch vs. `192.32 s`).
   - **2.21x faster** total 40-PDF burst drain (`105.09 s` vs. `232.55 s`), with **zero post-drain overshoot** (whereas ECS CloudWatch Step Scaling falsely scaled `4 -> 6` Spot tasks **54 s after** SQS was already empty).
   - **3.96x faster** pod scale-to-zero (`75.93 s` vs. `300.56 s`), and still **2.24x faster** to `$0` worker compute even after including Spot EC2 node consolidation (`133.9 s` total).
2. **FinOps & Default Architecture Winner for Single-Workload `docguard` — Amazon ECS (Fargate On-Demand + Fargate Spot):**
   - For a **single I/O-bound AI pipeline** like `docguard`, **EKS Auto Mode NEVER reaches a pure compute-dollar break-even against ECS Fargate Spot.**
   - ECS incurs **`$0.00/mo` control plane** (`$9.01/mo` total compute baseline for `api`) vs. **`$135.55/mo`** for single-node EKS Auto Mode (`$73.00/mo` control plane + `$62.55/mo` `c6a.large` On-Demand + Auto Mode management fee) — a **`+$126.54/mo`** fixed penalty (`+$180.08/mo` in 2-AZ HA).
   - Even on variable worker compute, Bedrock inference (**`$0.66 / 1,000 docs`**) is **~80x larger** than Fargate Spot worker compute (**`~$0.0083 / 1,000 docs`**), and EKS Auto Mode's non-discounted 12% per-instance management fee (`$0.00918/h` on `c6a.large`, `$0.01836/h` on `c6a.xlarge`) makes EKS Auto Mode Spot *slightly more expensive per worker-hour* than Fargate Spot under strict Guaranteed QoS (`500m / 1Gi`).
   - Therefore, **ECS Fargate + Fargate Spot is the right default architectural decision for standalone `docguard`**, while **EKS Auto Mode + KEDA + Spot is the right decision once a team crosses clear multi-service amortization, sub-60s burst SLA, CPU/GPU-bound compute, or cluster-wide Kubernetes governance thresholds** (formalized in [`ADR-0006`](../adr/0006-ecs-vs-eks-break-even-criteria.md)).

---

## 2. Head-to-Head Measured Benchmark (`us-east-1`, Identical `v0.3.1` Images)

All runtime metrics below come verbatim from `benchmarks/output/ecs_*.json` and `benchmarks/output/eks_*.json`.

| Dimension / Metric | Platform A: Amazon ECS (`infra/ecs`) | Platform B: Amazon EKS Auto Mode (`infra/eks`) | Measured Delta |
| --- | --- | --- | --- |
| **Compute model** | Fargate On-Demand (`api`) + Fargate Spot (`worker`) | EKS Auto Mode `1.37` (Standard): `general-purpose` OD (`api`, KEDA, Kyverno) + `docguard-spot` Spot (`worker`) | Both isolate Spot workers |
| **Container sizing parity** | `api`: `0.25 vCPU / 0.5 GB`; `worker`: `0.5 vCPU / 1.0 GB` | `api`: `250m / 512Mi`; `worker`: `500m / 1024Mi` (Guaranteed QoS) | Identical allocations |
| **Workload IAM** | Task Execution Role + per-service Task Roles (`0` Access Analyzer findings) | EKS Pod Identity (`api`, `worker`, `keda` roles; `0` Access Analyzer findings) | Both least-privilege, zero static keys |
| **Isolation boundary** | Per-task Firecracker microVM (no shared OS kernel) | Shared Bottlerocket EC2 kernel + PSS `restricted` + Kyverno CEL + Spot `NodePool` taint | Fargate stronger default kernel isolation |
| **Live Bedrock smoke (cold `0 -> 2` Spot + 4 PDFs)** | `244.0 s` wall-clock (`4/4` accurate, `HTTP 400` malformed, `$0.002532`) | **`47.73 s`** wall-clock (`4/4` accurate, `HTTP 400` malformed, `$0.002532`) | **EKS 5.1x faster** |
| **40-PDF upload time (`concurrency=8`)** | `3.05 s` (`40/40` HTTP 202) | **`2.47 s`** (`40/40` HTTP 202) | **EKS 19% faster** |
| **40-PDF cold scale-out (`0 -> peak`)** | `192.32 s` (`0 -> 3`; `199.11 s` for `4/4`) | **`69.72 s`** (`0 -> 6`, incl. Spot EC2 node boot + ECR pull) | **EKS 2.76x faster** |
| **40-PDF active drain duration** | `40.23 s` (`59.7 docs/min`, 4 workers) | **`35.37 s`** (`67.9 docs/min`, 6 workers) | **EKS +13.7% active rate** |
| **40-PDF total cold-inclusive drain** | `232.55 s` (`10.32 docs/min`) | **`105.09 s`** (`22.84 docs/min`) | **EKS 2.21x faster** |
| **40-PDF E2E latency (p50 / p95)** | `212.63 s` / `229.97 s` | **`93.94 s` / `103.48 s`** | **EKS 2.26x lower p50** |
| **Post-drain autoscaler overshoot** | **Yes** — CloudWatch scaled `4 -> 6` tasks **54 s after** SQS was empty | **None** — KEDA polls SQS directly every `15 s` | **KEDA eliminates overshoot** |
| **Scale-to-zero after drain** | `300.56 s` (tasks to `0`) | **`75.93 s`** (pods to `0`) + **`58 s`** (Spot EC2 node `1 -> 0`) = **`133.9 s`** | **EKS 3.96x faster pods / 2.24x faster `$0` compute** |
| **Spot `SIGTERM` chaos (`8` in-flight jobs)** | **`8/8` completed, `0` lost, `0` DLQ** (`214.74 s`, graceful `SIGTERM` log verified) | **`8/8` completed, `0` lost, `0` DLQ** (`156.29 s`, pod exited `< 2 s`) | Tie on durability (`0` data loss) |
| **In-cluster admission guardrails** | None native (enforced via Terraform/IAM/CI) | **Kyverno `v1.20` CEL `ValidatingPolicy`** (`4/4` rigged manifests blocked live) | EKS enforces cluster-wide runtime admission |

### Why EKS + KEDA Was 2.2x–5.1x Faster Than ECS + CloudWatch

The cold-start gap was **not** caused by Fargate being slow — pure Fargate Spot container boot took only **`~27.6 s`** (`171.5 s` alarm breach -> `199.11 s` `4/4 RUNNING`), which is comparable to EKS Auto Mode's **`~22 s`** (`47.92 s` KEDA scale trigger -> `69.72 s` `6/6 Running` on a freshly provisioned Bottlerocket Spot EC2 node).

The bottleneck on ECS was **CloudWatch SQS metric lag**:
- SQS publishes `ApproximateNumberOfMessagesVisible` to CloudWatch on a 60-second cadence, and CloudWatch alarms require evaluation windows before triggering Application Auto Scaling (`171.5 s` elapsed before ECS even raised `desiredCount`).
- That same delayed pipeline caused the post-drain overshoot (`t = 286.2 s`, 54 seconds *after* all 40 jobs finished) and forced a conservative `300.56 s` Metric Math scale-in window (`Visible + NotVisible == 0` for 3 periods).
- By contrast, **KEDA polls `sqs:GetQueueAttributes` directly every 15 seconds** via EKS Pod Identity, reacting immediately to queue bursts and scaling back to zero cleanly in `75.93 s` (`60 s` cooldown + polling interval).

> **Fairness note:** ECS can achieve faster scaling if paired with a custom Lambda/EventBridge poller calling `UpdateService` (or keeping `min_capacity = 1` warm Spot worker at `~$5.40/month`). Keeping `1` warm Fargate Spot worker eliminates the `171.5 s` cold-start penalty for small bursts while keeping ECS fixed baseline at `$14.41/mo` — still **9.4x cheaper** than single-node EKS Auto Mode (`$135.55/mo`).

---

## 3. Verified `us-east-1` Unit Economics & Break-Even Analysis

All pricing below was verified directly via the AWS Price List API (`aws pricing get-products`) and live `us-east-1` EC2 Spot history (`aws ec2 describe-spot-price-history`) on `2026-12-29` (`730 hours/month`).

### 3.1 Fixed Monthly Baseline (24/7 Production Comparison)

| Cost Layer | Amazon ECS (1x `api` / 2x HA) | Amazon EKS Auto Mode (1-node / 2-node HA) | Notes |
| --- | ---: | ---: | --- |
| **Control plane** | `$0.00` / `$0.00` | **`$73.00`** / **`$73.00`** | EKS Standard Support (`$0.10/h`; Extended Support would be `$0.60/h` = `$438/mo`) |
| **Base On-Demand compute** | `$9.01` / `$18.02` (`0.25 vCPU / 0.5 GB` Fargate OD) | **`$55.85`** / **`$111.69`** (`c6a.large` EC2 OD at `$0.0765/h`) | EKS base node hosts `api`, KEDA (`3` pods), and Kyverno (`4` pods) |
| **Auto Mode node management fee** | `$0.00` / `$0.00` | **`$6.70`** / **`$13.40`** (`$0.00918/h` per `c6a.large`, exact `12.0%` of EC2 OD) | Verified via `EKS-Auto:c6a.large-management-hours` |
| **Platform-specific fixed subtotal** | **`$9.01` / `$18.02`** | **`$135.55` / `$198.09`** | **EKS fixed penalty: `+$126.54/mo` (single) / `+$180.07/mo` (HA)** |
| **Shared network baseline (identical)** | `$49.28` (1-AZ lab NAT + ALB) / `$82.13` (2-AZ prod NAT + ALB) | `$49.28` (1-AZ lab NAT + ALB) / `$82.13` (2-AZ prod NAT + ALB) | ALB `$16.43/mo` + NAT `$32.85/mo` per AZ; S3/DDB free Gateway Endpoints |
| **Total 24/7 fixed baseline (2-AZ Prod HA)** | **`$100.15 / mo`** | **`$280.22 / mo`** | Identical data plane (`S3`, `SQS`, `DynamoDB`) billed per request |

### 3.2 Variable Cost per 1,000 Documents (`us-east-1`)

Using our measured Phase 2 Bedrock cost (`$0.66 / 1,000 docs` on `us.amazon.nova-2-lite-v1:0`, `route_b_pdf`) and steady-state worker throughput (`~14.9 docs/min/worker` ≈ `895 docs/worker-hr` at `3.42 s` Nova 2 Lite p50 + overhead):

| Variable Cost Component | ECS Fargate Spot (`0.5 vCPU / 1 GB`) | EKS Auto Mode Spot (Strict `500m / 1Gi` Guaranteed QoS) | EKS Auto Mode Spot (Aggressive I/O-Bound Bin-Packing, `100m / 256Mi`) |
| --- | --- | --- | --- |
| **Underlying Spot rate (`us-east-1`, `2026-12-29`)** | `~$0.0074 / worker-hr` (~70% off `$0.024685/h` OD) | `c6a.xlarge` Spot `~$0.0728/h` (~52% off `$0.153/h` OD) + `$0.01836/h` Auto Mode fee = `$0.0912/h` for `6` workers | Same `$0.0912/h` `c6a.xlarge` Spot + Auto Mode fee packed with `24` I/O-bound workers |
| **Effective worker-hour rate** | **`~$0.0074 / hr`** | **`~$0.0152 / hr`** *(Auto Mode 12% fee has NO Spot discount + kubelet overhead)* | **`~$0.0038 / hr`** |
| **Worker compute per 1,000 docs** | **`~$0.0083`** | **`~$0.0170`** | **`~$0.0042`** |
| **Bedrock Nova 2 Lite per 1,000 docs** | **`$0.6600`** | **`$0.6600`** | **`$0.6600`** |
| **Combined variable cost / 1,000 docs** | **`$0.6683`** (`98.8%` AI / `1.2%` compute) | **`$0.6770`** (`97.5%` AI / `2.5%` compute) | **`$0.6642`** (`99.4%` AI / `0.6%` compute) |

### 3.3 Monthly Volume Cost Curve & The Honest Break-Even Math

| Monthly Volume | ECS Prod HA Total (`$100.15` fixed + `$0.6683/1k`) | EKS Auto Mode Prod HA — Strict QoS (`$280.22` fixed + `$0.6770/1k`) | EKS Auto Mode Prod HA — Dense Packing (`$280.22` fixed + `$0.6642/1k`) | Dominant Cost Driver |
| ---: | ---: | ---: | ---: | --- |
| **1,000 docs/mo** | `$100.82` | `$280.90` (`+179%`) | `$280.88` (`+179%`) | Fixed VPC/ALB/EKS baseline |
| **10,000 docs/mo** | `$106.83` | `$286.99` (`+169%`) | `$286.86` (`+169%`) | Fixed VPC/ALB/EKS baseline |
| **100,000 docs/mo** | `$166.98` | `$347.92` (`+108%`) | `$346.64` (`+108%`) | Fixed baseline + Bedrock (`$66`) |
| **1,000,000 docs/mo** | `$768.45` | `$957.22` (`+24.6%`) | `$944.42` (`+22.9%`) | Bedrock AI (`$660` = `86%` of ECS bill) |
| **10,000,000 docs/mo** | `$6,783.15` | `$7,050.22` (`+3.9%`) | `$6,922.22` (`+2.0%`) | Bedrock AI (`$6,600` = `97%` of ECS bill) |

**What the math proves (no hand-waving):**
1. Under **apples-to-apples Guaranteed QoS (`500m / 1Gi`)**, EKS Auto Mode Spot **never breaks even** against ECS Fargate Spot on pure compute dollars because:
   - EKS Auto Mode's `12%` node management fee is calculated on On-Demand EC2 rates and is **not discounted by Spot**.
   - Live `us-east-1` `c6a.xlarge` Spot discounts (`~52%`) were shallower than Fargate Spot's `~70%` discount, and EC2 nodes reserve CPU/RAM for Bottlerocket + kubelet.
2. Even with **aggressive Kubernetes bin-packing (`24` I/O-bound workers per `c6a.xlarge`, saving `$0.0041 / 1,000 docs`)**, recouping `$180.07/mo` of HA fixed overhead for a *single* workload would require **`~44 million documents/month`** (at which point Bedrock spend is `~$29,000/mo`, rendering the `$180/mo` platform difference `0.6%` of total spend).
3. **Where EKS Auto Mode ACTUALLY breaks even in production:**
   - **Multi-service amortization:** Once a team runs **10–15+ microservices** on the same EKS cluster, the `$73/mo` control plane + shared KEDA/Kyverno platform amortizes to **`$12–$18/mo` per service**, eliminating the fixed-cost penalty while giving every service sub-60s KEDA autoscaling and uniform Kyverno CEL guardrails.
   - **CPU/GPU-bound compute (e.g., Route A Tesseract OCR or self-hosted models):** When compute is `> 50%` of per-document cost instead of `1.2%` (and especially when GPU/Graviton Spot nodes or non-Auto-Mode Karpenter eliminate the 12% Auto Mode fee), EC2 Spot bin-packing + custom instance families yield real unit-cost savings.
   - **Strict burst-latency SLAs:** If downstream users or SLAs cannot tolerate ECS CloudWatch's `3+ minute` cold scale-out (`192–244 s`) or post-drain overshoot, EKS + KEDA's measured `47.7 s` smoke / `69.7 s` burst scale-out justifies the `$127–$180/mo` premium immediately.

---

## 4. Why "EKS on Fargate" Was Explicitly Excluded

Teams sometimes ask why we did not benchmark **Amazon EKS on AWS Fargate** as a middle ground between ECS Fargate and EKS Auto Mode. In `us-east-1`, EKS on Fargate combines the **worst constraints of both worlds** for `docguard`:

| Capability Required by `docguard` | ECS Fargate / Spot | EKS Auto Mode + Spot | EKS on Fargate |
| --- | --- | --- | --- |
| Control plane fee | **`$0.00/mo`** | `$73.00/mo` | `$73.00/mo` *(same fixed penalty)* |
| **Fargate Spot (~70% discount)** | **Supported** | N/A (uses EC2 Spot) | **Not supported** *(On-Demand Fargate only — `3.3x` higher worker rate)* |
| **EKS Pod Identity** | N/A (ECS Task Role) | **Supported** (`3` roles, `0` OIDC boilerplate) | **Not supported** *(requires legacy IRSA + OIDC provider)* |
| **Native VPC CNI `NetworkPolicy` (eBPF)** | N/A (ENI Security Groups) | **Supported** (`NodeClass` eBPF) | **Not supported** *(no VPC CNI DaemonSet on Fargate pods)* |
| DaemonSets / privileged system add-ons | N/A | **Supported** | **Not supported** |

**Narrow valid niche for EKS on Fargate:** Organizations that *already operate an EKS cluster* and need strict per-pod Firecracker microVM isolation for a small, steady-state On-Demand microservice (never Spot, no DaemonSets, no Pod Identity requirement). For `docguard`'s Spot-heavy batch workers, EKS on Fargate is strictly dominated by both ECS Fargate Spot and EKS Auto Mode.
