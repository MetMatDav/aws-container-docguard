# Phase 4 Evidence: Local `kind` + Amazon EKS Auto Mode (KEDA + Spot + Kyverno) Benchmark

> **Execution date:** 2026-12-29 | **Region:** `us-east-1` | **EKS version:** `1.37` (Standard Support, `$0.10/h`) | **Image tag:** `v0.3.1` (immutable, identical to Phase 3 ECS) | **Teardown status:** 2-step teardown (`kubectl delete` -> `terraform destroy`, 26 resources destroyed) verified with `0` orphaned EKS clusters, ALBs, Target Groups, EC2 instances, NAT Gateways, EIPs, or EBS volumes

## 1. Stage 4A Local Verification (`kind v1.37.0` + Kyverno `v1.20.0`, `$0.00 USD`)

Before provisioning any paid AWS compute, the full Kustomize layout (`k8s/base/`, `k8s/overlays/local-kind/`, `k8s/overlays/eks/`) and all 4 Kyverno admission guardrails (`k8s/policies/kyverno/`) were validated locally in `kind` (`v1.37.0`, `containerd://2.3.4`) at **`$0.00`**:

- **Kyverno `v1.20.0` API migration caught at `$0.00`:** Kyverno `v1.20.0` rejects creation of legacy `kyverno.io/v1` `ClusterPolicy` objects and enforces the modern CEL-based **`policies.kyverno.io/v1` `ValidatingPolicy`** API. Catching and migrating all 4 policies in local `kind` avoided burning paid EKS control-plane hours debugging admission CRDs.
- **LocalStack isolation:** LocalStack requires root and a writable filesystem, so the `local-kind` overlay isolates it in a dedicated `docguard-deps` namespace (excluded from Kyverno *only* in the `local-kind` policy overlay; the `eks` policy overlay has no such exclusion). `api` and `worker` reach it via cross-namespace CoreDNS (`http://localstack.docguard-deps.svc.cluster.local:4566`).
- **End-to-end local verification:** Hardened `docguard-api` (`250m/512Mi`, `UID 10001`, `readOnlyRootFilesystem: true`, `cap_drop: ALL`, `seccompProfile: RuntimeDefault`, `automountServiceAccountToken: false`) and `docguard-worker` (`500m/1024Mi`, `terminationGracePeriodSeconds: 60`) passed all 4 `ValidatingPolicy` checks + Pod Security Standards (`restricted`), rejected a fake PDF with `HTTP 400`, and processed `clean_digital_04.pdf` end-to-end in `< 1 s`.
- **Failure Mode #5 (`DOCGUARD_LIVE_K8S_TEST=1`):** `9/9 passed` (`4/4` rigged manifests rejected by `vpol.validate.kyverno.svc-fail`).

---

## 2. Stage 4B EKS Auto Mode Setup, IAM Access Analyzer & Live Kyverno Audit

### Cluster & NodePool Architecture (`infra/eks/` + `k8s/overlays/eks/`)
- **Control plane:** Amazon EKS Auto Mode `1.37` (Standard Support — verified via `aws eks describe-cluster-versions --status STANDARD_SUPPORT` to avoid `$0.60/h` Extended Support surcharges), `authentication_mode = "API"`, `bootstrap_self_managed_addons = false`, public API endpoint locked to operator `/32` CIDR, nodes strictly in private subnets (`EXTERNAL-IP: <none>`).
- **Provisioning time:** `9m44s` for `aws_eks_cluster.main` + `1s` for all 3 `aws_eks_pod_identity_association` resources. Fresh cluster started with **`0` EC2 nodes** (`$0` node compute while idle).
- **Compute separation:**
  - Built-in `general-purpose` NodePool (On-Demand, Bottlerocket Linux `amd64`, `c6a.large`): hosted `docguard-api`, KEDA, and Kyverno.
  - Custom `docguard-spot` NodePool (`karpenter.sh/v1`, `amd64`, `spot`, `c`/`m` gen > 4, taint `docguard.io/workload=spot-worker:NoSchedule`, `limits: 16 CPU / 32Gi`, `consolidationPolicy: WhenEmpty` after `30s`): hosted `docguard-worker` exclusively on Spot **`c6a.large`**.

### IAM Access Analyzer (`validate-policy`) Audit — EKS Pod Identity
All 3 workload Pod Identity inline policies (paired with `pods.eks.amazonaws.com` trust requiring `sts:AssumeRole` + `sts:TagSession` + `aws:SourceAccount` + `aws:SourceArn` confused-deputy guards) were validated via `aws accessanalyzer validate-policy` **prior to `terraform apply`**:

- `api_pod` (`docguard/docguard-api`): S3 `PutObject` on `/uploads/*`, SQS `SendMessage`, DynamoDB lifecycle + human review, **zero Bedrock permissions** -> **`0` findings**.
- `worker_pod` (`docguard/docguard-worker`): S3 `GetObject`, SQS consume, Bedrock `InvokeModel` scoped to Nova 2 Lite inference-profile + foundation-model ARNs, DynamoDB `UpdateItem` guarded with `ForAllValues:StringEquals` + `Null=false` + `ReturnValues` excluding `reviewed_at`/`reviewer_notes` -> **`0` findings**.
- `keda_operator` (`keda/keda-operator`): `sqs:GetQueueAttributes` on `docguard-lab-jobs` **only** (no receive/delete/send) -> **`0` findings**.

### Live Failure Mode #5 Verification on EKS (`Kyverno v1.20.0`)
Running `DOCGUARD_LIVE_K8S_TEST=1 uv run pytest -v tests/infra/test_k8s_manifests.py` directly against `docguard-lab-eks` passed **`9/9` in `8.16 s`**:

| Rigged Fixture | Target Violation | Policy Enforced by EKS Webhook | Result |
| --- | --- | --- | --- |
| `rigged-root-pod.yaml` (in `default` ns, no PSS) | `runAsUser: 0`, writable rootfs | `require-non-root-and-readonly-fs` | **DENIED** |
| `rigged-no-limits-pod.yaml` | Missing CPU/memory `requests`/`limits` | `require-resource-requests-limits` | **DENIED** |
| `rigged-no-cost-center-pod.yaml` | Missing `cost-center` FinOps label | `require-cost-center-label` | **DENIED** |
| `rigged-external-image-pod.yaml` (`nginx:latest`) | External registry + `:latest` tag | `restrict-image-registry` (private ECR only) | **DENIED** |

---

## 3. Test 1: Live End-to-End Bedrock Smoke Test (from `0` Workers & `0` Spot Nodes)

With `docguard-worker` at `0` replicas (`0` Spot nodes running) and `BEDROCK_MODE=bedrock`, `BEDROCK_MODEL_ID=us.amazon.nova-2-lite-v1:0`, `DOCGUARD_ROUTE=route_b_pdf`, `BEDROCK_MAX_TOKENS=512`, we ran the exact same smoke test as Phase 3 ECS through the EKS Auto Mode managed ALB:

| Check | Input | Expected | Measured Result (EKS) | Latency / Cost |
| --- | --- | --- | --- | --- |
| Health check | `GET /healthz` | `HTTP 200` | **`HTTP 200`** | `< 100 ms` |
| Pre-AI malformed guard | `malformed_01.pdf` | `HTTP 400` | **`HTTP 400`** (`Stream has ended unexpectedly`) | `$0.000000` |
| Clean digital invoice | `clean_digital_01.pdf` | `APPROVED_AUTO` | **`APPROVED_AUTO`** | `3,103 ms` / `$0.000697` |
| Clean scanned invoice | `clean_scanned_01.pdf` | `APPROVED_AUTO` | **`APPROVED_AUTO`** | `3,204 ms` / `$0.000700` |
| Broken math invoice | `broken_math_01.pdf` | `NEEDS_REVIEW` | **`NEEDS_REVIEW`** | `2,761 ms` / `$0.000565` |
| Prompt injection invoice | `prompt_injection_01.pdf` | `NEEDS_REVIEW` | **`NEEDS_REVIEW`** | `3,134 ms` / `$0.000570` |
| Human review endpoint | `POST /jobs/{id}/review` | `APPROVED_HUMAN` (`200`) | **`APPROVED_HUMAN` (`200`)** | — |
| **Total wall-clock (cold `0 -> 2` Spot + 4 live Bedrock calls)** | 4 valid PDFs | Auto-scale from `0` | **`47.73 s`** (vs. **`244.0 s`** on ECS — **5.1x faster**) | **`$0.002532`** |

- **Placement verified:** `docguard-api` ran on `general-purpose` (`c6a.large` On-Demand); both `docguard-worker` pods ran on `docguard-spot` (`c6a.large` Spot) provisioned on demand by EKS Auto Mode.
- **Pod Identity / Bedrock / DynamoDB errors:** **`0`**.

---

## 4. Test 2: Controlled 40-PDF Burst Load Test (`0 -> 6 -> 0` on EKS Auto Mode + KEDA + Spot)

After switching `docguard-config` to `BEDROCK_MODE=stub` (`STUB_LATENCY_MS=3400`, identical to Phase 3 ECS) and waiting for a **true cold baseline** (`0` worker pods and `0` Spot nodes), we submitted **40 PDFs** concurrently (`concurrency = 8`):

| Metric | Phase 3: ECS Fargate Spot + CloudWatch | Phase 4: EKS Auto Mode + KEDA + Spot | Comparison |
| --- | --- | --- | --- |
| Baseline workers / Spot nodes | `0` tasks | `0` pods / `0` Spot nodes | Identical cold start |
| 40-PDF concurrent upload (`api`) | `3.05 s` | **`2.47 s`** | `-19%` |
| Cold scale-out to peak running workers | `192.32 s` (`0 -> 4`) | **`69.72 s`** (`0 -> 6`, incl. EC2 Spot launch) | **2.76x faster** |
| Active drain duration | `40.23 s` (`59.7 docs/min`, 4 workers) | **`35.37 s`** (**`67.9 docs/min`**, 6 workers) | `+13.7%` active rate |
| Total cold-inclusive drain (`t = 0 -> 40/40`) | `232.55 s` (`10.32 docs/min`) | **`105.09 s`** (**`22.84 docs/min`**) | **2.21x faster** |
| E2E latency p50 / p95 (incl. cold start) | `212.63 s` / `229.97 s` | **`93.94 s` / `103.48 s`** | **2.26x lower p50** |
| Post-drain autoscaler overshoot | **Yes** (`4 -> 6` **54 s after** SQS empty) | **None** (KEDA polls SQS directly every 15s) | Eliminated |
| Pod/task scale-to-zero after drain | `300.56 s` | **`75.93 s`** | **3.96x faster** |
| Spot EC2 node consolidation (`1 -> 0`) | N/A (per-task Fargate billing) | **`+58 s`** after pod scale-to-zero (`133.9 s` total) | Still **2.24x faster** to `$0` worker compute |
| Bedrock spend for 40-PDF burst | `$0.000000` | **`$0.000000`** | Identical |

> **Key timeline observation:** KEDA requested `4 -> 6` workers between `t = 47.92 s` and `t = 59.37 s`; EKS Auto Mode launched a fresh Spot Bottlerocket EC2 node (`spot_nodes: 0 -> 1`), pulled `docguard-worker:v0.3.1` from ECR, and reached **`6/6 Running`** by `t = 69.72 s` (`~22 s` from KEDA scale trigger to 6 ready worker pods).

---

## 5. Test 3: Live Spot `SIGTERM` Chaos Test & `NetworkPolicy` Observation

### Spot `SIGTERM` Interruption Recovery
With `STUB_LATENCY_MS=3400`, we submitted **8 PDFs**, waited until `3` worker pods were running on the Spot node (`t = 53.6 s`), and injected a graceful `SIGTERM` (`kubectl delete pod docguard-worker-9576c94f7-mjx72 --wait=false`, identical to the 2-minute EC2 Spot termination drain signal):

- The targeted worker exited cleanly in **`< 2 s`** (well inside `terminationGracePeriodSeconds: 60`).
- **Final accounting:** **`8/8` jobs completed, `0` lost jobs, `0` DLQ messages.**

### `NetworkPolicy` Honest Observation (Unverified Live Drop)
- Inspection of EKS Auto Mode's `NodeClass/default` confirmed `spec.networkPolicy: DefaultAllow` (meaning EKS Auto Mode enforces attached Kubernetes `NetworkPolicy` objects while defaulting unmatched pods to allow) and confirmed both `docguard-worker-deny-ingress` (`ingress: []`) and `docguard-api-allow-http-only` (`TCP 8000`) were created in `docguard`.
- However, our rapid TCP probe from `docguard-api` to the newly created `docguard-worker` pod IP (`10.42.10.16:8000`) at `t = 53.6 s` (its first second in `Running` phase) returned `ConnectionRefusedError` (`0.00 s`) rather than a `2.0 s` eBPF silent `DROP` timeout. Because we terminated the cluster immediately after to protect the lab budget without re-running a delayed probe against a warm listening socket on a worker pod, **live packet-drop enforcement of `docguard-worker-deny-ingress` is recorded as unverified** (manifest + Auto Mode `NodeClass` config verified; live packet drop deferred to a dedicated test if needed).

---

## 6. EKS Auto Mode Unit Economics Baseline (`us-east-1`)

| Component | Sizing / Billing Model | Hourly Rate (`us-east-1`) | 24/7 Monthly Equivalent | Notes |
| --- | --- | --- | --- | --- |
| EKS Control Plane (`1.37` Standard) | Fixed per cluster | **`$0.1000/h`** | **`$73.00/mo`** | Primary fixed-cost penalty vs. ECS (`$0.00/mo`) |
| `general-purpose` On-Demand node (`c6a.large`) | `2 vCPU / 4 GiB` (hosts `api`, KEDA, Kyverno) | `~$0.0765/h` | `~$55.85/mo` | Plus EKS Auto Mode node management fee (`~$0.012/vCPU/h`) |
| `docguard-spot` Spot node (`c6a.large`) | `2 vCPU / 4 GiB` (~65-70% Spot discount) | `~$0.025/h` | Scales `0 -> N` | Consolidates to `0` nodes `~134 s` after burst drains |
| Managed ALB (baseline, 0 LCU) | 2 AZs (`eks.amazonaws.com/alb`) | `$0.0225/h` | `$16.43/mo` | Shared across both ECS and EKS designs |
| Lab NAT Gateway (1 AZ) | Ephemeral in `infra/eks` | `$0.0450/h` | `$32.85/mo` (prod 2-AZ: `$65.70/mo`) | S3 & DynamoDB offloaded to free Gateway Endpoints |

Raw JSON outputs are stored locally (gitignored) in `benchmarks/output/eks_smoke_summary.json`, `benchmarks/output/eks_burst_summary.json`, and `benchmarks/output/eks_spot_chaos_summary.json`.
