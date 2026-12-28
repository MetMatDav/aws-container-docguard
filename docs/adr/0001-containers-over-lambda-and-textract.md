# ADR-0001: Dedicated Containers (`pymupdf` + `tesseract` + Spot) over AWS Lambda and Amazon Textract

## 1. Status & Date

- **Status:** Accepted
- **Date:** 2026-12-28
- **Phase:** Phase 1 / 2 (Containerized Pipeline & Bedrock Evaluation)

## 2. Context

`aws-container-docguard` ingests untrusted PDF invoices over HTTP and runs asynchronous extraction, OCR/rasterization, Amazon Bedrock Converse API inference, and deterministic financial auditing under a strict **$20.00 USD** total AWS budget in `us-east-1`.

The processing pipeline has two sharply different workload profiles:
1. **HTTP ingestion & human-review API (`api`):** Low-latency, always-reachable web service behind an Application Load Balancer (ALB). Needs lightweight pre-AI PDF validation (`pypdf`), S3/DynamoDB/SQS SDKs, and **zero** OCR binaries or Amazon Bedrock invoke permissions.
2. **Asynchronous document processor (`worker`):** CPU- and memory-intensive batch consumer pulling from Amazon SQS. Must execute native C/C++ libraries (`pymupdf` for embedded text extraction and PNG rasterization, plus `tesseract 5.3.0` with English and Spanish traineddata for scanned PDFs on Route A), invoke Bedrock Converse API across Route A and Route B adapters, and tolerate Spot compute interruptions gracefully without losing jobs.

In addition, a core architectural goal of this project is to run the **exact same immutable container images** built once into Amazon ECR across Local Docker Compose (`$0`), Amazon ECS (Fargate / Fargate Spot), and Amazon EKS (Auto Mode + KEDA + Spot) for a fair platform and FinOps comparison.

Key constraints:
- **Native dependency footprint:** Bundling `pymupdf`, `tesseract-ocr`, `tesseract-ocr-eng`, and `tesseract-ocr-spa` requires native Linux shared libraries and language data files that exceed AWS Lambda's 250 MB unzipped zip-package limit.
- **Security & blast-radius isolation:** `api` must never ship OCR attack surface or Bedrock credentials, and `worker` must expose zero network ports and run read-only as a non-root user.
- **FinOps:** Per-page managed OCR APIs (such as Amazon Textract) add linear variable cost on top of LLM token spend, whereas local OCR inside Spot containers incurs zero per-page extraction API fees and scales to zero when the SQS queue is empty.

## 3. Decision

Package the pipeline as **two dedicated, multi-stage Docker containers** built from `python:3.13-slim-bookworm` with `uv:0.11.14` (`--frozen --no-dev --no-install-project`), deployed on **Amazon ECS (Fargate On-Demand for `api`, Fargate Spot for `worker`)** and **Amazon EKS (Auto Mode On-Demand `NodePool` for `api`, Spot `NodePool` + KEDA `0 -> N` scaling for `worker`)**:

1. **`docguard-api` (`services/api/Dockerfile`, 306 MB uncompressed):**
   - Installs only `--extra api` dependencies and copies only `services/shared` and `services/api`.
   - Excludes `tesseract-ocr`, `pymupdf`, and `services/worker` entirely, minimizing image size and CVE surface.
   - Exposes port `8000` with a built-in `/healthz` `HEALTHCHECK` and runs `uvicorn` via exec-form `CMD`.

2. **`docguard-worker` (`services/worker/Dockerfile`, 858 MB uncompressed):**
   - Installs `--extra worker` dependencies plus native `tesseract-ocr` (`5.3.0`), `tesseract-ocr-eng`, and `tesseract-ocr-spa`.
   - Excludes `services/api` and exposes **zero** ports (`EXPOSE` omitted; reinforced by Kubernetes `NetworkPolicy` blocking all ingress in Phase 4).
   - Uses exec-form JSON `CMD ["python", "-m", "services.worker.main"]` so Python runs as PID 1 and directly receives `SIGTERM` on Spot reclamation, triggering `shutdown_event` to release in-flight `PROCESSING` jobs back to `QUEUED` without deleting the SQS message.

3. **Shared container hardening (both images):**
   - Non-root numeric `USER 10001:10001` (`appuser`) compatible with Kubernetes `runAsNonRoot: true` admission policies.
   - Read-only root filesystem compatibility (`PYTHONDONTWRITEBYTECODE=1`, `PYTHONUNBUFFERED=1`; enforced via `read_only: true`, bounded `/tmp` tmpfs, `cap_drop: ALL`, and `no-new-privileges:true` in `docker-compose.yml` and K8s manifests).
   - `apt-get upgrade -y` plus explicit removal of runtime `pip`, `setuptools`, `wheel`, and `ensurepip`, achieving **0 HIGH and 0 CRITICAL Trivy CVEs** in Phase 1 scans.

4. **OCR and Textract boundary:**
   - Use local `pymupdf` + `tesseract 5.3.0` (Route A) or direct Bedrock Converse multimodal calls (`pdf-native` / `pdf-as-png`, Route B) for runtime extraction at `$0` OCR API cost.
   - Retain **Amazon Textract** explicitly as an external **pricing reference benchmark in Phase 2** so cost-per-1,000-documents comparisons remain transparent and grounded.

## 4. Alternatives Considered

### Option A: AWS Lambda (Zip or Container Image) + Amazon Textract
- **Pros:** Zero cluster management, native SQS event-source mapping, per-millisecond billing at ultra-low request volume, managed OCR/table extraction with Amazon Textract.
- **Why rejected:**
  - **Packaging & runtime friction:** Standard Lambda zip deployments cannot hold `pymupdf` + `tesseract` + traineddata (250 MB unzipped cap). Lambda container images support up to 10 GB, but an 858 MB OCR image still incurs higher cold-start latency during bursts, a hard 15-minute execution ceiling, and no Spot compute discount for sustained CPU-bound OCR batches.
  - **Per-page OCR cost:** Amazon Textract bills per page (and higher for `AnalyzeDocument` / `AnalyzeExpense`), adding a recurring API fee even when native PDF text (`pymupdf`), local `tesseract`, or low-token multimodal models (e.g., `us.amazon.nova-2-lite-v1:0` at 304 `inputTokens`/page in Phase 0 evidence) already extract clean fields.
  - **Missing architectural objective:** Lambda bypasses container orchestration entirely, eliminating the ability to benchmark ECS Fargate Spot vs. EKS Auto Mode + KEDA Spot with identical OCI artifacts.

### Option B: Single Monolithic Container Image for Both `api` and `worker`
- **Pros:** One Dockerfile and one ECR repository to build, scan, and tag.
- **Why rejected:**
  - **Bloated API attack surface:** Shipping `tesseract-ocr` and `pymupdf` (858 MB vs. 306 MB) inside the internet-facing `api` container widens the OS/native-library CVE surface and slows `api` autoscaling pulls by nearly 3x.
  - **Weakened separation of concerns:** Separating images reinforces the strict runtime boundary (`api` has no worker code or Bedrock permissions; `worker` has no HTTP server or human-approval paths).

## 5. Consequences & Verification

### Positive Consequences
- **Clean security posture:** Both images run non-root (`UID 10001`), support read-only root filesystems, isolate binary dependencies (`306 MB` API vs. `858 MB` worker), and scan cleanly with **0 HIGH/CRITICAL Trivy CVEs**.
- **Spot-safe throughput:** Exec-form `CMD` + `SIGTERM` signal handling in `services/worker/main.py` allows Fargate Spot and EKS Spot workers to absorb interruptions gracefully while SQS redelivers interrupted jobs automatically.
- **Portability & FinOps clarity:** Identical ECR images run unchanged across Local Docker Compose, ECS, and EKS, with `$0` per-page OCR API fees and scale-to-zero workers when idle.

### Trade-offs & Revisit Triggers
- **OCR quality ceiling on complex layouts:** `tesseract 5.3.0` on noisy scans or dense multi-column tables can underperform managed document AI. Phase 2 will benchmark Route A (`pymupdf` + `tesseract` + text LLMs) against Route B (direct multimodal Bedrock models) and compare unit economics against published Amazon Textract pricing; if complex form/table fidelity justifies Textract, it can be introduced as an optional Route C adapter without changing container boundaries.
- **Idle ALB / EKS control-plane baseline:** Unlike Lambda, persistent ALB and EKS control planes incur hourly charges; mitigated in this project by ephemeral Terraform teardown discipline (`docs/budget-and-finops.md`).

### Verification
- **Static Dockerfile & isolation invariants:** `tests/infra/test_dockerfiles.py` — `test_dockerfiles_use_multistage_non_root_numeric_uid_and_exec_cmd`, `test_api_image_excludes_worker_binaries_and_code`, `test_worker_image_includes_tesseract_and_exposes_no_ports`, `test_dockerignore_blocks_secrets_and_infra_state`.
- **Worker Spot `SIGTERM`, idempotency & route behavior:** `tests/unit/test_worker.py` — `test_worker_approves_clean_invoice_and_deletes_sqs_message`, `test_worker_graceful_sigterm_releases_job_without_deleting_sqs_message`, `test_worker_idempotency_never_overwrites_human_reviewed_job`, `test_bedrock_converse_client_always_sets_explicit_max_tokens_for_all_routes`.
- **Container build & vulnerability scans (Phase 1):** Local builds measured `docguard-api` at `306 MB` and `docguard-worker` at `858 MB` with `0 HIGH / 0 CRITICAL` Trivy CVEs after removing runtime `pip`/`setuptools`/`wheel`/`ensurepip`, validated end-to-end under `docker compose` with `read_only: true` and `cap_drop: ALL`.
