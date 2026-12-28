# ADR-0003: DynamoDB over Aurora PostgreSQL and Aurora DSQL for Job State and Audit

## 1. Status & Date

- **Status:** Accepted
- **Date:** 2026-12-28
- **Phase:** Phase 0 (Foundation & Guardrails)

## 2. Context

`aws-container-docguard` processes uploaded PDF invoices asynchronously across two containerized services (`api` and `worker`) deployed identically to Local Docker Compose, Amazon ECS (Fargate / Fargate Spot), and Amazon EKS (Auto Mode + Spot) under a hard **$20.00 USD** total AWS budget in `us-east-1`.

The persistence layer only needs to store and query job metadata, extracted invoice JSON, model token/cost telemetry, deterministic validation findings, and human review decisions. Raw PDF binaries live in Amazon S3 (7-day expiration lifecycle), so database records stay small (typically `< 10 KB`, well below DynamoDB's 400 KB item limit).

Required access patterns are strictly known upfront:
1. Create a `QUEUED` job record by `job_id` (`PutItem` with `attribute_not_exists(job_id)`).
2. Read a single job by `job_id` (`GetItem` for `GET /jobs/{id}`).
3. Atomically transition job state from `worker` (`QUEUED -> PROCESSING -> APPROVED_AUTO | NEEDS_REVIEW | FAILED`) using conditional writes so Spot interruptions and SQS redeliveries never corrupt or double-approve a job.
4. Atomically record human review (`NEEDS_REVIEW -> APPROVED_HUMAN | REJECTED`) from `api` without granting `worker` IAM permission to modify human-review attributes or granting `api` Bedrock access.
5. List recent jobs filtered by `status` (e.g., `NEEDS_REVIEW` queue for the minimal static UI) via a single Global Secondary Index (`status` PK + `created_at` SK).

Key constraints:
- **FinOps:** Must stay near `$0.00` idle cost across ephemeral Terraform sessions without consuming the `$20.00 USD` compute/Bedrock benchmark budget.
- **Ephemeral velocity:** Must provision in seconds via Terraform (`infra/shared`) and run cleanly locally via LocalStack (`$0.00` Docker Compose dev loop).
- **Operational simplicity:** Keep focus on Docker, ECR, ECS, EKS, and Bedrock rather than SQL schema migrations, connection pooling, or VPC database subnet management.

## 3. Decision

Use **Amazon DynamoDB** (On-Demand billing mode in `infra/shared`, with a single primary key `job_id` and a `status-created_at-index` GSI) as the sole operational state and audit store for `api` and `worker`.

Exact design boundaries:
- **Raw PDFs stay in S3:** Never store binary PDF payloads in DynamoDB items.
- **Conditional writes enforce the state machine:** All state transitions in `api` and `worker` use DynamoDB `ConditionExpression` checks (preventing invalid transitions such as overwriting `APPROVED_HUMAN` or double-processing on Spot retry).
- **IAM least-privilege separation:**
  - `api` Task Role / Pod Identity: `dynamodb:PutItem`, `dynamodb:GetItem`, `dynamodb:Query` (table + GSI), and `dynamodb:UpdateItem` for human review fields.
  - `worker` Task Role / Pod Identity: `dynamodb:GetItem` and `dynamodb:UpdateItem` scoped via `dynamodb:Attributes` / application contract to extraction, telemetry, and automated status transitions (never human approval fields).
- **Local dev parity:** Phase 1 runs against LocalStack DynamoDB using the exact same `boto3` client code (`AWS_ENDPOINT_URL` override only).

## 4. Alternatives Considered

### Option A: Amazon Aurora PostgreSQL (Serverless v2)
- **Pros:** Full PostgreSQL dialect, ad-hoc SQL queries, complex `JOIN`s, extensions (`pgvector`, `PostGIS`), familiar relational modeling.
- **Why rejected:**
  - **Provisioning & VPC friction:** Standard VPC-attached Aurora clusters take ~10-15 minutes to provision and require DB subnet groups, security groups, and connection pooling from containers.
  - **Cost risk:** Auto-pause to `0 ACUs` is conditional on engine version/configuration; an unpaused `0.5 ACU` floor costs `~$45/month` compute alone, which would blow the `$20.00 USD` cap if misconfigured or left running.
  - **Unneeded relational features:** Our workload performs zero multi-table `JOIN`s or ad-hoc SQL analytics.

### Option B: Amazon Aurora DSQL
- **Pros:** Strongest relational contender — serverless distributed PostgreSQL with an Always Free tier (`100,000 DPUs/month` + `1 GB` storage), instant scale-to-zero, no VPC setup required, IAM authentication, and ~30-second time to first query.
- **Why rejected:**
  - **Unnecessary SQL layer:** Adds PostgreSQL client drivers, IAM auth token generation/refresh, and SQL schema migration tooling for strictly key-based access patterns (`job_id` + `status` index).
  - **Local dev parity:** DynamoDB integrates directly with the same LocalStack container already required for S3 and SQS in Phase 1, avoiding a separate local Postgres + schema migration stack solely to emulate DSQL.

## 5. Consequences & Verification

### Positive Consequences
- **Cost:** `$0.00` compute at idle (On-Demand pay-per-request, pennies per thousand lab requests; Always Free tier also covers 25 GB + 25 RCU/WCU in provisioned mode).
- **Speed & simplicity:** Provisions in ~5 seconds via Terraform, requires no VPC attachment (accessible over HTTPS or VPC Gateway Endpoint), and uses a single SDK (`boto3`) alongside S3, SQS, and Bedrock.
- **Concurrency safety:** DynamoDB conditional writes provide atomic optimistic locking for SQS redeliveries during Fargate Spot / EKS Spot interruptions.

### Trade-offs & Revisit Triggers
- **Fixed access patterns:** Ad-hoc cross-invoice SQL reporting or complex multi-entity `JOIN`s are awkward in DynamoDB. If `aws-container-docguard` ever evolves into a multi-tenant accounting platform requiring arbitrary relational reporting, re-evaluate **Aurora DSQL** (for serverless distributed SQL) or **Aurora PostgreSQL** (for full PG extensions/analytics).
- **Item size cap:** Items must stay below `400 KB`; large multi-page OCR text dumps or raw PDFs must remain in S3 with only S3 object keys and structured extraction fields stored in DynamoDB.

### Verification Plan
- **Phase 1:** Unit tests (`tests/unit/`), Hypothesis state-machine property tests (`tests/property/`), and end-to-end Docker Compose + LocalStack integration tests verifying conditional state transitions and Spot-retry idempotency.
- **Phase 3:** `infra/shared` Terraform validation (`make tf-validate`) + live DynamoDB table creation and ECS Task Role least-privilege verification.
- **Phase 4:** Live EKS Pod Identity least-privilege verification against the shared DynamoDB table.
