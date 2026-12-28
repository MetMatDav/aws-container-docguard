# ADR-0008: Minimal Static Review UI Served by the `api` Container

## 1. Status & Date

- **Status:** Accepted
- **Date:** 2026-12-28
- **Phase:** Phase 1 (API Service & Human-in-the-Loop Console)

## 2. Context

`aws-container-docguard` includes a human-in-the-loop review workflow (`NEEDS_REVIEW -> APPROVED_HUMAN | REJECTED`) and needs a lightweight visual interface to upload PDF invoices, inspect job statuses, view extracted amounts alongside deterministic validation findings and Bedrock token/USD telemetry, and submit reviewer decisions during live demos on Local Docker Compose, Amazon ECS, and Amazon EKS.

However, this project is an **AWS container infrastructure, security, and FinOps benchmark** operating under a hard **$20.00 USD** total budget — not a frontend engineering showcase. Introducing a full single-page application (SPA) toolchain (Node.js, npm/pnpm, React/Next.js/Vite, bundler config, extra container or CloudFront/S3 hosting) would add build latency, dependency CVEs, CORS configuration, and Terraform complexity without advancing the core ECS vs. EKS or Bedrock evaluation goals.

At the same time, the UI displays fields derived directly from untrusted PDF uploads (filenames, extracted vendor names, invoice numbers, validation messages), so client-side rendering must be immune to Cross-Site Scripting (XSS).

## 3. Decision

Serve a **single-file static HTML/CSS/JS review console** (`services/api/static/index.html`, zero external CDN or npm dependencies) directly from `GET /` on the FastAPI `docguard-api` container (`services/api/main.py`), fronted by the existing public Application Load Balancer (ALB).

Exact design boundaries:
- **Zero frontend build pipeline:** `index.html` is read once at application startup (`STATIC_INDEX_PATH.read_text(encoding="utf-8")`) and returned via `HTMLResponse` on `GET /`. No Node.js runtime, npm lockfile, or bundler step exists in the repository or Dockerfiles.
- **Same-origin API consumption:** The console interacts solely with the existing REST endpoints (`POST /jobs`, `GET /jobs?status=...`, `POST /jobs/{job_id}/review`) on the same origin, eliminating cross-origin (CORS) configuration and extra routing rules on the ALB.
- **Strict DOM-based XSS prevention:** All dynamic values rendered in `services/api/static/index.html` (filenames, `job_id`, extracted `invoice_number`/`vendor`, validation finding messages, error strings, reviewer notes) are inserted exclusively through `document.createElement(...)` and `node.textContent = String(text)` via the `el()` helper — never via `innerHTML` or template-string HTML injection.
- **Clean API-first decoupling:** Because the console uses only the public JSON REST contract, a separate frontend stack can replace `GET /` in the future without modifying backend routes or domain logic.

## 4. Alternatives Considered

### Option A: Separate React / Next.js / Vite SPA Hosted on Amazon S3 + CloudFront
- **Pros:** Modern component ecosystem, rich client-side routing, edge caching via CloudFront, independent frontend release cadence.
- **Why rejected:**
  - **Infrastructure & teardown overhead:** Adds CloudFront distributions (slow ~5-10 minute create/destroy cycles during ephemeral lab sessions), Origin Access Control (OAC), extra S3 buckets, and CORS headers on the API.
  - **Supply-chain & maintenance noise:** Introduces a Node.js toolchain and hundreds of transitive npm dependencies to audit alongside Python/Docker/Terraform for a single-page audit table.

### Option B: Dedicated Frontend Container (`nginx` + Built SPA) in ECS / EKS
- **Pros:** Keeps UI assets completely out of the Python `api` container.
- **Why rejected:**
  - **Unnecessary compute & ECR sprawl:** Requires a third Dockerfile, third ECR repository, additional ALB target group / Ingress path rules, and extra Fargate or EKS tasks/pods — distorting the focused 2-service (`api` + `worker`) ECS vs. EKS cost and operations comparison.

### Option C: CLI / `curl`-Only Interface (No UI)
- **Pros:** Zero HTML/JS code to maintain.
- **Why rejected:**
  - **Poor human-review ergonomics:** Inspecting `NEEDS_REVIEW` validation findings, Bedrock telemetry, and submitting human approvals during live ECS/EKS demonstrations is significantly clearer and faster in a browser console than via raw `curl` commands.

## 5. Consequences & Verification

### Positive Consequences
- **Zero incremental AWS cost:** Adds `$0.00` in infrastructure spend, zero extra containers, and zero CloudFront provisioning delay during ephemeral `terraform apply` / `terraform destroy` runs.
- **Minimal image & CVE footprint:** `services/api/static/index.html` adds ~9 KB to the `306 MB` `docguard-api` image with zero third-party JS dependencies.
- **XSS-safe rendering:** Exclusive use of `textContent` DOM nodes prevents malicious PDF filenames or injected invoice text from executing scripts in the reviewer's browser.
- **Consistent UX across all targets:** Identical review console works out of the box on `http://127.0.0.1:8000` (Docker Compose / `kind`), ECS ALB DNS, and EKS ALB Ingress DNS.

### Trade-offs & Revisit Triggers
- **Limited UI richness:** No client-side PDF previewer, pagination state management, or rich role-based dashboards; polling is manual via the Refresh button or status filter change.
- **No built-in end-user authentication in v1:** The lab console relies on ephemeral deployment windows (or private/restricted ALB access). If `aws-container-docguard` moves to a multi-user production deployment, add Amazon Cognito / OIDC authentication (ALB OIDC action or JWT authorizer) and revisit whether a dedicated SPA (e.g., AWS Amplify Hosting or S3 + CloudFront) is warranted.

### Verification
- **API static UI & human-review contract tests:** `tests/unit/test_api.py` — `test_healthz_and_static_ui` (verifies `GET /` returns HTTP `200` with the console markup and `GET /healthz` returns service health), `test_upload_valid_pdf_creates_s3_ddb_and_sqs_entries`, `test_human_review_transitions_needs_review_and_rejects_invalid_state`, `test_get_and_review_missing_job_return_404`.
- **Implementation files:** `services/api/static/index.html` (verified `textContent`-only DOM construction) and `services/api/main.py` (`GET /` route).
