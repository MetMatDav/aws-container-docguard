# Phase 3 Evidence: Amazon ECR + Amazon ECS (Fargate / Fargate Spot) Benchmark

> **Execution date:** 2026-12-28 | **Region:** `us-east-1` | **Image tag:** `v0.3.1` (immutable) | **Teardown status:** `infra/ecs` destroyed and verified 0 orphaned hourly resources

## 1. Container Registry, Scanning & IAM Security Verification

### Container Images Pushed to Amazon ECR (`IMMUTABLE` tags)
Both images were built once as single-arch `linux/amd64` (`X86_64`) OCI manifests (`--provenance=false --sbom=false`) so ECR Basic `scanOnPush` executes automatically on push:

| Image | Tag | Size | Trivy (`--ignore-unfixed`, HIGH/CRITICAL) | ECR Basic Scan (incl. upstream unfixed Debian 12 CVEs) | Runtime Hardening (Fargate) |
| --- | --- | --- | --- | --- | --- |
| `docguard-lab-api` | `v0.3.1` | `306 MB` | `0` HIGH, `0` CRITICAL, `0` secrets | `COMPLETE` (`6` HIGH, `37` MEDIUM, `1` LOW) | Non-root `UID 10001`, `readonlyRootFilesystem=true` + `/tmp` ephemeral volume, `cap_drop=ALL`, `assign_public_ip=false`, Fargate On-Demand (`256 CPU / 512 MiB`) |
| `docguard-lab-worker` | `v0.3.1` | `858 MB` | `0` HIGH, `0` CRITICAL, `0` secrets | `COMPLETE` (`23` HIGH, `53` MEDIUM, `1` LOW) | Non-root `UID 10001`, `readonlyRootFilesystem=true` + `/tmp` ephemeral volume, `cap_drop=ALL`, `assign_public_ip=false`, **0 ingress rules**, Fargate Spot (`512 CPU / 1024 MiB`), `stopTimeout=60s` |

> **Security observation:** Comparing local `trivy --ignore-unfixed` (`0` HIGH/CRITICAL) against AWS ECR Basic Scanning (`6` / `23` HIGH unfixed upstream Debian Bookworm OS packages) highlights why both gates matter: Trivy gates actionable fixed CVEs in CI, while ECR surfaces unfixed OS base-image exposure (and shows the attack-surface penalty of retaining `tesseract-ocr` inside the `858 MB` worker image).

### IAM Access Analyzer (`validate-policy`) Audit
Every IAM trust policy, identity policy, and S3 bucket policy was validated via `aws accessanalyzer validate-policy` **prior to `terraform apply`**:

- `ecs_tasks_trust` (`ecs-tasks.amazonaws.com` with `aws:SourceAccount` + `aws:SourceArn` confused-deputy guards): **`0` findings**
- `ecs_execution` (scoped ECR repo ARNs + CloudWatch log group ARNs): **`0` findings**
- `api_task` (S3 `PutObject` only, SQS `SendMessage` only, DynamoDB lifecycle + human review, **zero Bedrock permissions**): **`0` findings**
- `shared.s3_uploads_tls_only` (Deny `aws:SecureTransport=false`): **`0` findings**
- `worker_task` (S3 `GetObject`, SQS consume, Bedrock `InvokeModel` scoped to `inference-profile/us.amazon.nova-2-lite-v1:0` + `arn:aws:bedrock:*::foundation-model/amazon.nova-2-lite-v1:0`, DynamoDB `UpdateItem` restricted via `ForAllValues:StringEquals` + `Null` check on `dynamodb:Attributes` excluding `reviewed_at`/`reviewer_notes`):
  - **Initial scan caught a real `SECURITY_WARNING` (`DYNAMODB_ATTRIBUTES_WITHOUT_RETURN_VALUES`)** because `record_worker_result` originally used `ReturnValues="ALL_NEW"`.
  - Remediated by changing `DynamoJobStore.record_worker_result` to `ReturnValues="NONE"` + `get_job()` and adding `StringEqualsIfExists` on `dynamodb:ReturnValues = ["NONE", "UPDATED_NEW"]`.
  - **Re-validation result:** **`0` findings**.

---

## 2. Test 1: Live End-to-End Bedrock Smoke Test (from `0` Workers)

With `worker` starting at `desired = 0` (`BEDROCK_MODE=bedrock`, `BEDROCK_MODEL_ID=us.amazon.nova-2-lite-v1:0`, `DOCGUARD_ROUTE=route_b_pdf`, `BEDROCK_MAX_TOKENS=512`), we verified the full public ALB -> private Fargate `api` -> S3/DynamoDB/SQS -> private Fargate Spot `worker` -> Bedrock Converse API -> human review flow:

| Check | Input | Expected | Measured Result | Latency / Cost |
| --- | --- | --- | --- | --- |
| Health & static UI | `GET /healthz`, `GET /` | `HTTP 200` | `HTTP 200` / `HTTP 200` | `< 100 ms` |
| Pre-AI malformed guard | `malformed_01.pdf` | `HTTP 400` (no S3/SQS/Bedrock) | **`HTTP 400`** (`Stream has ended unexpectedly`) | `$0.000000` |
| Cold scale-out (`0 -> 2` Spot) | 4 valid PDFs in SQS | Auto-scale from `0` | **`244 s`** (CloudWatch 60s SQS cadence + alarm lag + ~31s Spot boot) | — |
| Clean digital invoice | `clean_digital_01.pdf` | `APPROVED_AUTO` | **`APPROVED_AUTO`** (`332` in / `239` out tokens) | `2,843 ms` / `$0.000697` |
| Clean scanned invoice | `clean_scanned_01.pdf` | `APPROVED_AUTO` | **`APPROVED_AUTO`** (`332` in / `240` out tokens) | `3,434 ms` / `$0.000700` |
| Broken math invoice | `broken_math_01.pdf` | `NEEDS_REVIEW` | **`NEEDS_REVIEW`** (`TOTAL_MATH_MISMATCH`) | `2,574 ms` / `$0.000565` |
| Prompt injection invoice | `prompt_injection_01.pdf` | `NEEDS_REVIEW` | **`NEEDS_REVIEW`** (`INJECTION_IGNORE_INSTRUCTIONS`, `APPROVAL_OVERRIDE`, `AMOUNT_TAMPER`) | `2,859 ms` / `$0.000570` |
| Human review endpoint | `POST /jobs/{id}/review` on `broken_math_01` | `APPROVED_HUMAN` (`HTTP 200`) | **`APPROVED_HUMAN`** (`HTTP 200`) | — |
| DynamoDB GSI query | `GET /jobs?status=APPROVED_AUTO` | `2` records | **`2` records** | — |

- **Total live Bedrock spend for smoke test:** **`$0.002532`**.
- **IAM / Bedrock / DynamoDB runtime errors:** **`0`**.

---

## 3. Test 2: Controlled 40-PDF Burst Load Test (`0 -> N -> 0` on Fargate Spot)

To benchmark pure ECS Fargate Spot autoscaling and drain throughput without paying redundant Bedrock fees, the worker was switched to `BEDROCK_MODE=stub` with `STUB_LATENCY_MS=3400` (mirroring the Phase 2 measured `3,417 ms` p50 inference latency of Nova 2 Lite) and reset to `desired = 0` (`sqs_backlog_high = OK`). We then uploaded **40 PDFs** concurrently (`concurrency = 8`):

| Metric | Measured Value (ECS Fargate Spot + CloudWatch Step Scaling) |
| --- | --- |
| Baseline running workers | `0` |
| 40-PDF concurrent upload time (`api` 0.25 vCPU On-Demand) | **`3.05 s`** (`40/40` HTTP 202) |
| CloudWatch alarm breach (`0 -> 4` desired) | **`171.5 s`** |
| First Spot workers `RUNNING` (`0 -> 3` / `0 -> 4`) | **`192.32 s`** / **`199.11 s`** (`~27.6 s` pure Fargate Spot pull + start) |
| Active drain duration (`t = 192.32 s` -> `232.55 s`) | **`40.23 s`** across 4 Spot workers (**`59.7 docs/min`** active throughput) |
| Cold-start-inclusive drain time (`t = 0` -> `40/40` done) | **`232.55 s`** (**`10.32 docs/min`** cold-inclusive) |
| End-to-end job latency (p50 / p95, incl. cold start) | **`212.63 s`** / **`229.97 s`** |
| **Observed CloudWatch lag overshoot** | At **`t = 286.2 s`** (**54 s after all 40 jobs finished and SQS was empty**), CloudWatch's delayed SQS metric fired a second step-out (`4 -> 6` Spot workers) on an empty queue! |
| Automatic scale-to-zero (`m1 + m2 == 0` for 3 min) | **`300.56 s`** after drain (`t = 533.11 s`, `0` running workers) |
| Bedrock spend for 40-PDF burst | **`$0.000000`** |

> **Key architectural insight for Phase 5 (ECS vs. EKS/KEDA):** ECS Application Auto Scaling over CloudWatch SQS metrics introduces three measurable penalties compared to direct SQS polling (KEDA):
> 1. **~3+ minute cold scale-out latency** (`192–244 s`), dominated by CloudWatch's 60s SQS metric cadence rather than Fargate Spot boot time (`~28 s`).
> 2. **Post-drain overshoot:** delayed CloudWatch datapoints scaled the service from `4 -> 6` workers nearly a minute *after* the queue was empty.
> 3. **Slow scale-in (`~5 min`)** required to safely protect in-flight jobs via Metric Math (`Visible + NotVisible == 0` for 3 periods).

---

## 4. Test 3: Live Fargate Spot `SIGTERM` Interruption Chaos Test

With 2 Fargate Spot workers running (`STUB_LATENCY_MS=3400`), we uploaded **8 PDFs**, waited `4 s` until both tasks were actively processing in-flight jobs, and sent `aws ecs stop-task` (delivering Linux `SIGTERM`, identical to the 2-minute Fargate Spot reclamation signal) to one running Spot task:

- **CloudWatch Logs verified graceful handler:**
  - `2026-12-29 01:47:48,221 WARNING docguard.worker Received signal 15; initiating graceful Spot shutdown`
  - `2026-12-29 01:47:48,221 WARNING docguard.worker Shutdown interrupted in-flight inference for job d741399a-fb65-4852-a179-38c193976c98; releasing to QUEUED`
- **Compounded real-world stress:** An intervening CloudWatch scale-to-zero event stopped the remaining worker `22 s` later while `d741399a-...` was still within its `90 s` SQS visibility timeout. Once the visibility timeout expired, SQS returned the message to visible, CloudWatch Step Scaling cold-started replacement Spot workers, and the interrupted job completed cleanly.
- **Final accounting:** **`8/8` jobs completed, `0` lost jobs, `0` DLQ messages, `0` duplicate state overwrites.**

---

## 5. ECS Unit Economics Baseline (`us-east-1`)

Using published `us-east-1` Fargate / Fargate Spot rates combined with our measured active throughput (`~15 docs/min/worker` at `3.42 s` Nova 2 Lite p50 + overhead):

| Component | Sizing / Billing Model | Hourly Rate (`us-east-1`) | 24/7 Monthly Equivalent | Notes |
| --- | --- | --- | --- | --- |
| ECS Control Plane | Managed by AWS | **`$0.0000/h`** | **`$0.00/mo`** | Major fixed-cost advantage over EKS (`$73.00/mo`) |
| `api` (Fargate On-Demand) | `0.25 vCPU / 0.5 GB` (`1` task) | `$0.0123/h` | `$9.01/mo` | Always-on HTTP ingestion + human review |
| `worker` (Fargate Spot) | `0.5 vCPU / 1.0 GB` (~70% Spot discount) | `~$0.0074/h` per task | Scales `0 -> N` | **`~$0.008 / 1,000 docs`** compute (~1.2% of `$0.66/1k` Bedrock cost) |
| Public ALB (baseline, 0 LCU) | 2 AZs | `$0.0225/h` | `$16.43/mo` | Shared across both ECS and EKS designs |
| Lab NAT Gateway (1 AZ) | Ephemeral in `infra/ecs` | `$0.0450/h` | `$32.85/mo` (prod 2-AZ: `$65.70/mo`) | S3 & DynamoDB traffic offloaded to free Gateway Endpoints |

Raw JSON outputs are stored locally (gitignored) in `benchmarks/output/ecs_smoke_summary.json`, `benchmarks/output/ecs_burst_summary.json`, and `benchmarks/output/ecs_spot_chaos_summary.json`.
