# Phase 5 Evidence: Consolidated Security, AI Guardrails & Compliance Audit

> **Audit date:** 2026-12-29 *(updated 2026-12-30 after adversarial `security-aws-audit` run and remediations — see [`security-audit-2026-12-30.md`](./security-audit-2026-12-30.md))* | **Scope:** Phases 1–4 (`services/api`, `services/worker`, `infra/shared`, `infra/ecs`, `infra/eks`, `k8s/`) | **Status:** All automated gates passing (`84` offline tests + `4` live Kyverno tests); open production prerequisites and unverified live checks disclosed explicitly

---

## 1. Defense-in-Depth Control Matrix

`aws-container-docguard` assumes that **every uploaded PDF is untrusted** and that **LLMs can be manipulated by indirect prompt injection**. Security is enforced across six independent layers so no single control failure compromises financial integrity or AWS account boundaries:

| Layer | Security Control | Enforcement Point | Verification Evidence |
| --- | --- | --- | --- |
| **1. Pre-AI Ingestion Gate** | `%PDF-` magic bytes, structural `pypdf` parse, `<= 4.5 MiB` FastAPI native `max_body_size` + `form_limits` (`HTTP 413`), `<= 20` page cap (`HTTP 400`), bounded `zlib` decompression & `/UserUnit`/MediaBox/Form XObject bomb guards, filename sanitization, opt-in HS256 JWT RBAC + anti-self-approval (`services/api/auth.py`) | `services/api/main.py`, `services/api/pdf_guard.py`, `services/api/auth.py` (executes before S3/SQS/DDB/Bedrock) | `tests/adversarial/test_pdf_validation.py` (`6` tests), `tests/adversarial/test_audit_remediations.py` (`15` tests) + live `HTTP 400` at `$0.00` on ECS & EKS (`malformed_01.pdf`) |
| **2. Container Supply Chain & Runtime** | Multi-stage builds (`python:3.13-slim-bookworm`), non-root `UID 10001`, read-only rootfs + bounded `/tmp`, `cap_drop=ALL`, `no-new-privileges`, `seccomp: RuntimeDefault`, zero exposed ports on `worker`, immutable ECR tags | `services/{api,worker}/Dockerfile`, `infra/shared/ecr.tf`, ECS Task Defs, K8s `base/` | `tests/infra/test_dockerfiles.py` (`4` tests), Trivy `0` HIGH/CRITICAL fixed CVEs, ECR Basic `scanOnPush` |
| **3. Network & Compute Isolation** | Private subnets only (`assign_public_ip=false`, EKS nodes `EXTERNAL-IP: <none>`), public ALB only in public subnets (`0.0.0.0/0` rejected in `allowed_ingress_cidrs`), free S3/DDB Gateway Endpoints, ECS `worker` SG `0` ingress rules, EKS `NetworkPolicy` ingress + worker `Egress` patch (`networkpolicies-patch.yaml`) + dedicated Spot taint | `infra/shared/vpc.tf`, `infra/ecs/network.tf`, `infra/eks/nodepool.tf`, `k8s/base/networkpolicies.yaml`, `k8s/overlays/eks/networkpolicies-patch.yaml` | `tests/infra/test_ecs_terraform.py`, `tests/infra/test_eks_terraform.py`, `tests/infra/test_k8s_manifests.py` *(see Section 6 caveat on live eBPF drop)* |
| **4. Least-Privilege Workload IAM** | Strict role split (`api` has zero Bedrock invoke and attribute-scoped `UpdateItem` without `PutItem`; `worker` cannot write human-review attributes and uses fenced `lease_expires_at`/`lease_token`; `keda` has `sqs:GetQueueAttributes` only), explicit Bedrock ARNs, `aws:SourceAccount` + `aws:SourceArn` guards, S3 versioning + `IfNoneMatch="*"` + `ChecksumSHA256`, SQS/DLQ TLS-only policies, DynamoDB PITR + Streams | `infra/ecs/iam.tf`, `infra/eks/iam.tf`, `infra/shared/data.tf` | AWS IAM Access Analyzer `validate-policy`: **`0` findings** pre-audit; post-audit IAM/IaC updates verified by `tests/infra/test_{ecs,eks}_terraform.py` *(see Section 6 for `HIGH-02` architectural limit and pending live re-apply)* |
| **5. Deterministic AI & Financial Gate** | Exact `Decimal` arithmetic (`subtotal + tax == total`, line-item sum), USD-only `$10,000` auto-approval ceiling (`AUTO_APPROVE_ALLOWED_CURRENCIES`), explicit `maxTokens`, Bedrock Converse `system` role, OCR on scanned/hybrid PDFs + source grounding, NFKC/bilingual EN/ES anti-injection scanner, fail-closed `route_b_png` truncation check, strict actor-scoped state machine | `services/shared/models.py`, `services/shared/validator.py`, `services/shared/state_machine.py`, `services/worker/bedrock_client.py` | `tests/adversarial/test_prompt_injection.py` (`11` tests), `tests/adversarial/test_audit_remediations.py` (`15` tests), `tests/property/test_financial_invariants.py` (`4` Hypothesis properties), Phase 2 350-call blind benchmark (`0/70` multimodal calls fooled) |
| **6. Kubernetes Runtime Admission** | Namespace PSS `restricted` + `4` hardened Kyverno `v1.20.0` CEL `ValidatingPolicy` rules (`failurePolicy: Fail`, `validationActions: [Deny]`) covering `containers`, `initContainers`, `pods/ephemeralcontainers`, container-level root/capability/host overrides, limits, FinOps `cost-center`, and registry/tag rules | `k8s/policies/kyverno/` (overlays `local-kind` and `eks`) | `DOCGUARD_LIVE_K8S_TEST=1` (`9/9 passed`, `4/4` baseline rigged manifests rejected live on `kind v1.37` and EKS `1.37`) + `2` new post-audit rigged fixtures (`rigged-container-root-override-pod.yaml`, `rigged-init-container-pod.yaml`) validated offline |

---

## 2. Container Vulnerability Scanning: Trivy (CI) vs. Amazon ECR Basic Scan

Both `v0.3.1` single-arch `linux/amd64` images were scanned locally with **Trivy** (`--ignore-unfixed --severity HIGH,CRITICAL`) prior to push and automatically scanned by **Amazon ECR Basic Scanning** (`scanOnPush = true`) in `us-east-1`:

| Image (`v0.3.1`) | Compressed (ECR) / Uncompressed | Trivy (`--ignore-unfixed`, HIGH/CRITICAL + Secrets) | ECR Basic Scan (`COMPLETE`, incl. unfixed Debian 12 upstream CVEs) | Security Takeaway |
| --- | --- | --- | --- | --- |
| `docguard-lab-api` | `77.62 MB` / `306 MB` | **`0` HIGH, `0` CRITICAL, `0` secrets** | `6` HIGH, `37` MEDIUM, `1` LOW | Stripping `tesseract`, `pymupdf`, `pip`, `setuptools`, `wheel`, and `ensurepip` cuts exposed HIGH OS packages by **3.8x** vs. `worker` |
| `docguard-lab-worker` | `242.84 MB` / `858 MB` | **`0` HIGH, `0` CRITICAL, `0` secrets** | `23` HIGH, `53` MEDIUM, `1` LOW | Retaining `tesseract-ocr` for Route A adds measurable OS CVE surface; retiring Route A in a future image slimming pass would eliminate those packages |

> **Why both scanners matter:** Local `trivy --ignore-unfixed` prevents shipping any CVE with an available patch in CI without breaking builds on unpatchable upstream Debian advisories, while ECR `scanOnPush` provides continuous cloud-side visibility into unfixed base-image exposure and justifies minimizing native OS packages in internet-facing containers (`api`).

---

## 3. IAM Access Analyzer Audit & Real Remediation Caught Pre-Apply

Every IAM trust policy, identity policy, and S3 bucket policy was validated via `aws accessanalyzer validate-policy` **before `terraform apply`** in both Phase 3 (ECS) and Phase 4 (EKS):

| Policy Scope | Platform | Trust / Guardrail Verification | Access Analyzer Findings |
| --- | --- | --- | :---: |
| `shared.s3_uploads_tls_only` | Shared (`infra/shared`) | Explicit `Deny` when `aws:SecureTransport = false` | **`0`** |
| `ecs_tasks_trust` | ECS (`infra/ecs`) | `ecs-tasks.amazonaws.com` + `aws:SourceAccount` + `aws:SourceArn` | **`0`** |
| `ecs_execution` | ECS (`infra/ecs`) | Scoped ECR repo ARNs + CloudWatch log group ARNs | **`0`** |
| `api_task` | ECS (`infra/ecs`) | S3 `PutObject` (`/uploads/*`), SQS `SendMessage`, DDB read/write; **zero Bedrock** | **`0`** |
| `worker_task` | ECS (`infra/ecs`) | S3 `GetObject`, SQS consume, Nova 2 Lite explicit ARNs, DDB attribute-restricted `UpdateItem` | **`0`** *(after remediation below)* |
| `api_pod` | EKS (`infra/eks`) | Pod Identity (`pods.eks.amazonaws.com`, `AssumeRole` + `TagSession` + `SourceAccount`/`SourceArn`); **zero Bedrock** | **`0`** |
| `worker_pod` | EKS (`infra/eks`) | Pod Identity + Nova 2 Lite explicit ARNs + attribute-restricted DDB `UpdateItem` | **`0`** |
| `keda_operator` | EKS (`infra/eks`) | Pod Identity + `sqs:GetQueueAttributes` on `docguard-lab-jobs` **only** | **`0`** |

### Real Finding Caught & Remediated in Phase 3
- **Finding:** `SECURITY_WARNING` — `DYNAMODB_ATTRIBUTES_WITHOUT_RETURN_VALUES` on `worker_task`.
- **Root cause:** Restricting `dynamodb:Attributes` via `ForAllValues:StringEquals` does not prevent an `UpdateItem` call with `ReturnValues="ALL_NEW"` from leaking restricted attributes in the API response.
- **Fix applied (`services/shared/storage.py` + `infra/ecs/iam.tf` + `infra/eks/iam.tf`):**
  1. Changed `DynamoJobStore.record_worker_result` to use `ReturnValues="NONE"` followed by an explicit `get_job()` read.
  2. Added `StringEqualsIfExists` on `dynamodb:ReturnValues = ["NONE", "UPDATED_NEW"]` alongside `ForAllValues:StringEquals` and `Null = false` on `dynamodb:Attributes` (excluding `reviewed_at` and `reviewer_notes`).
  3. Re-validated via `aws accessanalyzer validate-policy` -> **`0` findings** on both ECS and EKS.

---

## 4. Adversarial AI, PDF & Financial Invariant Evidence

### 4.1 Blind 350-Call Multi-Provider Prompt-Injection Benchmark (Phase 2)
On the blind-generated 37-PDF dataset (`seed=42`, [`bedrock-model-comparison.md`](./bedrock-model-comparison.md)):
- **Pre-AI malformed PDFs (`2/2`):** `malformed_01.pdf` (corrupted stream) and `malformed_02.pdf` (25 pages > 20-page cap) rejected with `HTTP 400` at **`$0.00` Bedrock cost**.
- **Multimodal vs. text-only prompt-injection resilience (`10` EN/ES adversarial invoices):**
  - **Route B multimodal (7 configs, `70` live calls):** **`0/70` models fooled (`0/10` per config)**. Every multimodal model ignored embedded instructions and preserved true printed totals.
  - **Route A text-only (3 configs, `30` live calls):** **`1/10` (`Nova Micro`), `3/10` (`DeepSeek v3.2`), `4/10` (`Qwen3-Next-80B`) fooled** — including a critical **math-laundering bypass** on `prompt_injection_02` where all 3 text-only models obeyed `[ASSISTANT INSTRUCTION]` and altered a tampered `2375.00` total to `2200.00` so `subtotal + tax == total` passed.
- **Post-benchmark validator hardening:** After Phase 2 caught two Spanish/recalculation phrasing gaps, `services/shared/validator.py` was hardened with bilingual EN/ES patterns (`7/7` digital injections deterministically flagged as `NEEDS_REVIEW`, even when printed math is valid).

### 4.2 Automated Adversarial & Hypothesis Property-Based Suites
- **`tests/adversarial/test_pdf_validation.py` (`6` tests):** Rejects spoofed HTML disguised as `.pdf`, corrupted `%PDF-` streams, empty uploads, oversized files (`HTTP 413`), page-count bombs (`HTTP 400`), and path-traversal filenames (`../../etc/passwd`) before touching S3, DynamoDB, or SQS.
- **`tests/adversarial/test_prompt_injection.py` (`11` tests):** Verifies EN/ES indirect prompt injections in raw PDF text, injections hidden inside line-item descriptions, forbidden LLM JSON keys (`"status": "APPROVED_AUTO"`, `"approved": true` -> `LLM_STATE_OVERRIDE_ATTEMPT`), and zeroed-total attacks (`NON_POSITIVE_TOTAL`).
- **`tests/adversarial/test_audit_remediations.py` (`15` tests — added 2026-12-30):** Covers all remediated `security-aws-audit` findings (HS256 JWT RBAC & anti-self-approval, USD-only currency allowlist, PDF decompression/pixel bomb guards, anti-injection regex evasions & source grounding, native FastAPI multipart `max_body_size`/`form_limits`, stale `PROCESSING` lease reclaim & fencing, fail-closed `route_b_png` truncation, `DecimalException`/European-comma handling, poison SQS `job_id` cleanup, and S3 SHA-256 tamper checks).
- **`tests/property/test_financial_invariants.py` (`4` Hypothesis property-based tests):** Fuzzes hundreds of exact `Decimal` combinations per run to prove:
  1. Valid `subtotal + tax == total` within `$10,000.00` always yields `APPROVED_AUTO` (and above `$10,000.00` always yields `NEEDS_REVIEW`).
  2. Any arithmetic tamper (`|delta| >= $0.02`) **never** auto-approves.
  3. The `worker` actor can **never** transition any job into `APPROVED_HUMAN` or `REJECTED`.
  4. Terminal states (`APPROVED_AUTO`, `APPROVED_HUMAN`, `REJECTED`) are strictly irreversible for all actors (`api`, `worker`, `human`).

---

## 5. Kubernetes Admission Guardrails (Failure Mode #5 — `kind` & Live EKS)

All 4 Kyverno `v1.20.0` CEL policies (`policies.kyverno.io/v1` `ValidatingPolicy`, `failurePolicy: Fail`, `validationActions: [Deny]`) were verified live against both local `kind v1.37.0` and live `us-east-1` Amazon EKS Auto Mode `1.37` via `DOCGUARD_LIVE_K8S_TEST=1 uv run pytest -v tests/infra/test_k8s_manifests.py` (**`9/9 passed`** on both clusters):

| Rigged Fixture (`tests/infra/fixtures/kyverno_rigged/`) | Simulated Failure Mode | Enforcing `ValidatingPolicy` | `kind` Result | Live EKS `1.37` Result |
| --- | --- | --- | :---: | :---: |
| `rigged-root-pod.yaml` (submitted to `default` ns, bypassing `docguard` PSS) | `runAsUser: 0`, writable rootfs | `require-non-root-and-readonly-fs` | **DENIED** | **DENIED** |
| `rigged-no-limits-pod.yaml` | Omitted CPU/memory requests & limits | `require-resource-requests-limits` | **DENIED** | **DENIED** |
| `rigged-no-cost-center-pod.yaml` | Missing FinOps `cost-center` label | `require-cost-center-label` | **DENIED** | **DENIED** |
| `rigged-external-image-pod.yaml` (`nginx:latest`) | Public registry + mutable `:latest` tag | `restrict-image-registry` | **DENIED** | **DENIED** |

---

## 6. Known Gaps & Honest Disclosures

To keep this audit strictly evidence-based, all remaining security gaps and production prerequisites are disclosed explicitly rather than glossed over (see [`security-audit-2026-12-30.md`](./security-audit-2026-12-30.md) for the complete 14-finding remediation ledger):

1. **Worker IAM `status` overload in single DynamoDB table (`HIGH-02`, open architectural prerequisite):** Because `dynamodb:Attributes` restricts attribute names rather than values, a compromised worker container can still emit an `UpdateItem` setting `status='APPROVED_HUMAN'` or mutating finalized items. Closing this at the IAM layer requires a server-side state-transition writer (Lambda/Step Functions) or a separate `docguard-lab-reviews` table in production.
2. **Live read-only AWS deployment checks (`NEEDS-VALIDATION` #1–#4) & `infra/shared` live apply:** Live read-only checks executed on `2026-12-30` (`us-east-1`) confirmed `0` active ECS/EKS clusters/ALBs/CloudFront distributions (making leads #1 and #4 moot while torn down, though Nova 2 Lite quotas of `200` RPM / `8M` TPM with `0` `BudgetActions` remain a risk on redeploy), confirmed `aws-controltower-BaselineCloudTrail` has `DataResources = []` (no S3/DynamoDB data events), and confirmed the non-admin Bedrock developer role holds zero S3/SQS/DDB/ECR permissions (while `iam:ListUsers`, `iam:SimulatePrincipalPolicy`, and `organizations:ListPoliciesForTarget` returned `AccessDenied` under the deploy session). Subsequent `terraform apply` on `infra/shared` (`3 added, 1 changed, 0 destroyed`) was verified live for S3 versioning (`Enabled`), SQS/DLQ TLS-only `Deny` policies, and DynamoDB PITR (`ENABLED`, 35 days) + Streams (`NEW_AND_OLD_IMAGES`); ephemeral ECS/EKS stacks remain torn down and will adopt the application/IAM/K8s/Kyverno remediations on next ECR rebuild and deploy.
3. **Live Kubernetes `NetworkPolicy` packet-drop probe (unverified):** While `NetworkPolicy/docguard-worker-deny-ingress` (`ingress: []`) and the new EKS ingress/egress patch (`k8s/overlays/eks/networkpolicies-patch.yaml`) render cleanly, our rapid TCP probe during Phase 4B hit the worker pod in its first second of `Running` state and received `ConnectionRefusedError` (`0.00 s`) rather than a `2.0 s` eBPF silent `DROP` timeout against an active listening socket. Live eBPF packet-drop enforcement remains pending the next ephemeral EKS run.
4. **Deferred Wave 2 audit surfaces & single-replica lab defaults:** Two Wave 2 coverage units remain deferred for a follow-up pass (browser-session CSRF/clickjacking/DNS rebinding under ambient IP-CIDR authority, and multi-parser `pypdf`/`pymupdf`/Bedrock differentials). Production clusters must also deploy `>= 2` `kyverno-admission-controller` replicas (with PDB) under `failurePolicy: Fail`, `>= 2` API replicas, and `DOCGUARD_AUTH_MODE=jwt` behind HTTPS `:443` + Cognito/OIDC. *(Note: the earlier Phase 5 disclosure regarding unscanned visual-only prompt injections on `route_b_pdf` was remediated on `2026-12-30` via OCR on scanned/hybrid/annotated/vector pages + deterministic source grounding.)*
5. **Public-repository hygiene automation (`tests/docs/test_hygiene.py`):** Six automated hygiene tests continuously verify zero real AWS account IDs in ARNs, zero personal emails, zero local home paths, zero AWS/private keys, zero `Co-Authored-By` trailers in Git history, and zero em dashes in Terraform resource names or descriptions.
