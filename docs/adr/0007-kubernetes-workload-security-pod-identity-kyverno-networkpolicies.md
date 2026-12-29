# ADR-0007: Kubernetes Workload Security — EKS Pod Identity, Kyverno CEL Admission Guardrails, and NetworkPolicies

## 1. Status & Date

- **Status:** Accepted
- **Date:** 2026-12-29

## 2. Context

Deploying `aws-container-docguard` to Kubernetes (`kind` locally and Amazon EKS Auto Mode in `us-east-1`) introduces a fundamentally different threat surface compared to ECS Fargate:

1. **Shared host kernel:** On EKS Auto Mode, multiple pods share the Bottlerocket Linux kernel of an EC2 node (unlike Fargate's per-task Firecracker microVM boundary). Privileged containers, root users, writable root filesystems, or excessive Linux capabilities increase container-escape blast radius.
2. **Workload IAM authentication:** `docguard-api`, `docguard-worker`, and `keda-operator` each require strictly different AWS permissions (`api` must never invoke Bedrock; `worker` must never overwrite human-review fields; `keda-operator` must only read SQS queue depth). Static AWS keys in Secrets/ConfigMaps are unacceptable, and legacy IRSA adds OIDC provider management and ARN annotations on every `ServiceAccount`.
3. **Drift & misconfiguration risk:** Hardening manifests in Git does not stop an operator or CI bug from applying a root pod, omitting CPU/memory limits, dropping FinOps `cost-center` labels, or pulling an untrusted `nginx:latest` image from Docker Hub.
4. **Kyverno API evolution:** Testing locally against Kyverno `v1.20.0` revealed that legacy `kyverno.io/v1` `ClusterPolicy` creation is removed in v1.20 in favor of CEL-based `policies.kyverno.io/v1` `ValidatingPolicy`.

## 3. Decision

We enforce a **four-layer defense-in-depth security posture** across `k8s/base/`, `k8s/overlays/eks/`, `k8s/policies/kyverno/`, and `infra/eks/`:

1. **Pod & Namespace Hardening (parity with ECS Fargate):**
   - `Namespace/docguard` enforces Kubernetes Pod Security Standards at `restricted` (`enforce`, `audit`, `warn`).
   - Both `docguard-api` and `docguard-worker` run with `runAsNonRoot: true`, `runAsUser: 10001`, `readOnlyRootFilesystem: true` (bounded `emptyDir` mounted at `/tmp`), `allowPrivilegeEscalation: false`, `capabilities.drop: ["ALL"]`, `seccompProfile.type: RuntimeDefault`, `automountServiceAccountToken: false` (pods have zero Kubernetes API credentials), and Guaranteed QoS (`requests == limits`).
2. **EKS Pod Identity (3 least-privilege IAM roles, zero static keys):**
   - `docguard/docguard-api` -> `docguard-lab-eks-api-role`: S3 `PutObject` on `/uploads/*`, SQS `SendMessage`, DynamoDB lifecycle/human-review; **zero Bedrock permissions**.
   - `docguard/docguard-worker` -> `docguard-lab-eks-worker-role`: S3 `GetObject`, SQS consume, Bedrock `InvokeModel` scoped to Nova 2 Lite inference-profile + foundation-model ARNs, DynamoDB `UpdateItem` gated by `ForAllValues:StringEquals` + `Null=false` + `ReturnValues` excluding `reviewed_at`/`reviewer_notes`.
   - `keda/keda-operator` -> `docguard-lab-eks-keda-role`: `sqs:GetQueueAttributes` on `docguard-lab-jobs` only.
   - All three trust policies require `pods.eks.amazonaws.com` with `sts:AssumeRole` + `sts:TagSession` plus `aws:SourceAccount` and `aws:SourceArn` confused-deputy conditions.
   - Note: setting `automountServiceAccountToken: false` disables Kubernetes API tokens without breaking EKS Pod Identity (which injects credentials via the node-level Pod Identity Agent).
3. **In-Cluster Admission Guardrails via Kyverno CEL (`policies.kyverno.io/v1` `ValidatingPolicy`, `failurePolicy: Fail`, `validationActions: [Deny]`):**
   - `require-non-root-and-readonly-fs`: blocks root UID, privilege escalation, or writable rootfs cluster-wide (outside system namespaces).
   - `require-resource-requests-limits`: blocks containers missing CPU/memory requests or limits.
   - `require-cost-center-label`: enforces FinOps attribution label on every workload.
   - `restrict-image-registry`: restricts `local-kind` to `docguard-{api,worker}:v*` and `eks` to private ECR (`<ACCOUNT_ID>.dkr.ecr.us-east-1.amazonaws.com/docguard-lab-*:v*`), rejecting external registries and `:latest`.
   - LocalStack in `local-kind` is isolated in `docguard-deps` (excluded only in the local policy overlay; never excluded in the EKS overlay).
4. **Workload & Network Isolation:**
   - Dedicated `docguard-spot` NodePool tainted with `docguard.io/workload=spot-worker:NoSchedule` isolates Spot workers from On-Demand control/API workloads.
   - `NetworkPolicy/docguard-worker-deny-ingress` (`ingress: []`) and `NetworkPolicy/docguard-api-allow-http-only` (`TCP 8000`) declare least-privilege L3/L4 boundaries.

## 4. Alternatives Considered

- **IRSA (IAM Roles for Service Accounts via OIDC):** Rejected for new EKS Auto Mode clusters because EKS Pod Identity eliminates OIDC thumbprint/provider boilerplate, removes IAM ARN coupling from Kubernetes YAML (`ServiceAccount` manifests stay 100% portable between `kind` and EKS), and natively supports cross-cluster role reuse with `aws:SourceArn` scoping.
- **Legacy `kyverno.io/v1` `ClusterPolicy`:** Rejected after live verification in `kind` showed Kyverno `v1.20.0` blocks creation of legacy policy types; migrating to CEL `ValidatingPolicy` aligns with upstream Kubernetes CEL admission standards.
- **Kyverno `Audit` mode instead of `Deny` + `failurePolicy: Fail`:** Rejected because `Audit` only emits background reports and allows insecure pods to run; `Deny` + `Fail` provides fail-closed admission enforcement.
- **Installing Cilium/Calico in `kind` just for local `NetworkPolicy` testing:** Rejected as unnecessary local lab complexity; `kind` validates manifest schema and Kyverno admission while EKS Auto Mode provides native VPC CNI eBPF `NetworkPolicy` support.

## 5. Consequences & Verification

- **Positive:** Identical container images (`v0.3.1`) run with zero code changes across Docker Compose, ECS Fargate, local `kind`, and EKS Auto Mode; all IAM policies pass AWS IAM Access Analyzer with **`0` findings**; insecure deployments are blocked before pod creation both locally and in AWS.
- **Trade-offs / Caveats:**
  - Running Kyverno (`4` controller pods) and KEDA (`3` pods) adds baseline memory/CPU overhead to the On-Demand node (`c6a.large`) that ECS Fargate does not incur.
  - Fail-closed admission (`failurePolicy: Fail`) requires HA replicas (`>= 2`) of `kyverno-admission-controller` in production so a single pod restart never blocks deployments (single-replica mode was used only in the ephemeral lab).
  - Live packet-drop verification of `NetworkPolicy` on a warm listening worker socket was not completed before ephemeral teardown (recorded transparently in `docs/evidence/eks-benchmark.md`).
- **Verification Evidence:**
  - Static manifest, policy, and Terraform suites: `tests/infra/test_k8s_manifests.py`, `tests/infra/test_eks_terraform.py`.
  - Live Failure Mode #5 admission rejections (`4/4` rigged fixtures blocked on both `kind` and live EKS `1.37`): `DOCGUARD_LIVE_K8S_TEST=1 uv run pytest -v tests/infra/test_k8s_manifests.py` (`9/9 passed`).
  - IAM Access Analyzer (`validate-policy`, `0` findings across `api_pod`, `worker_pod`, `keda_operator`) and full live benchmark results recorded in `docs/evidence/eks-benchmark.md`.
