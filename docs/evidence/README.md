# Measured Evidence and Benchmarks

All figures published in this directory must come from real executions in `us-east-1` (never extrapolated guesses presented as measurements).

## Published Evidence Artifacts

1. **[`2026-12-28-bedrock-pdf-capability-probe.md`](./2026-12-28-bedrock-pdf-capability-probe.md)** (Phase 0)
   - Live `us-east-1` Amazon Bedrock catalog discovery and Converse API (`bedrock-runtime`) PDF/image capability probe across candidate models (`maxTokens: 128`, `temperature: 0.0`).
   - Locks the 9 active Phase 2 benchmark models (3 Route A text-only + 6 Route B multimodal), documents rejected/unavailable candidates with live error evidence, splits Route B into `pdf-native` vs. `pdf-as-png` adapters, and records exact `inputTokens`, `outputTokens`, `latency_ms`, and JSON formatting behavior.

2. **[`bedrock-model-comparison.md`](./bedrock-model-comparison.md)** (Phase 2)
   - Live `us-east-1` 350-call benchmark (`$0.016673` pilot + `$0.289108` full run = `~$0.31 USD`, `0` API errors, `0` parse errors) inside `docguard-worker:local` across all 10 configurations (3 Route A + 3 Route B `pdf-native` + 4 Route B `pdf-as-png`) on the blind-generated 37-PDF dataset (`seed=42`, including 2 malformed PDFs rejected locally with HTTP 400 at `$0.00`).
   - Proves Route B multimodal prompt-injection resilience (`0/10` fooled across all 7 multimodal configs vs. `1/10–4/10` fooled in Route A, including math-laundering bypass on `prompt_injection_02`), benchmarks FinOps against Amazon Textract (`$1.50` / `$10.00` per 1k pages), documents post-benchmark validator hardening (`7/7` digital injections caught), and backs `ADR-0004` (`us.amazon.nova-2-lite-v1:0` on `route_b_pdf` at `$0.66/1k docs`).

3. **[`ecs-benchmark.md`](./ecs-benchmark.md)** (Phase 3)
   - Live `us-east-1` deployment of immutable `v0.3.1` images (`docguard-api`, `docguard-worker`) via Amazon ECR onto Amazon ECS (Fargate On-Demand `api` behind ALB + Fargate Spot `worker` with CloudWatch SQS Step Scaling `0 -> N -> 0` + ephemeral NAT Gateway + free S3/DynamoDB Gateway Endpoints).
   - Captures IAM Access Analyzer 0-finding verification (including live remediation of `DYNAMODB_ATTRIBUTES_WITHOUT_RETURN_VALUES`), live Bedrock smoke test (`$0.002532`, `4/4` accurate + `HTTP 400` malformed rejection + human review), 40-PDF burst load test (`192.3 s` cold scale-out, `59.7 docs/min` active drain, CloudWatch lag overshoot `4 -> 6` after drain, `300.6 s` scale-to-zero), live Spot `SIGTERM` interruption recovery (`8/8` recovered, `0` lost, `0` DLQ), and verified zero-orphan teardown.

4. **[`eks-benchmark.md`](./eks-benchmark.md)** (Phase 4)
   - Stage 4A local `kind v1.37.0` + Kyverno `v1.20.0` (`$0.00`, migrating to CEL `policies.kyverno.io/v1` `ValidatingPolicy`) followed by live `us-east-1` ephemeral Amazon EKS Auto Mode `1.37` (Standard Support) with EKS Pod Identity (3 least-privilege roles, `0` Access Analyzer findings), custom Spot `NodePool` (`docguard-spot`), KEDA SQS `0 -> 6 -> 0`, and managed ALB.
   - Captures live Kyverno Failure Mode #5 rejections (`9/9 passed`, `4/4` rigged manifests denied), live Bedrock smoke test (`47.73 s` cold `0 -> 2` Spot vs. `244.0 s` on ECS — **5.1x faster**, `$0.002532`, `4/4` accurate), 40-PDF burst load test (`69.72 s` cold scale-out `0 -> 6`, `105.09 s` total drain vs. `232.55 s` on ECS, zero overshoot, `75.93 s` pod scale-to-zero + `58 s` Spot node consolidation), Spot `SIGTERM` chaos (`8/8` completed, `0` lost, `0` DLQ), and verified zero-orphan 2-step teardown.

## Planned Evidence Artifacts

1. **`ecs-vs-eks-benchmark.md`** (Phase 5)
   - Identical ECR images (`api` + `worker`) and identical load-test burst profile against SQS (`doc-jobs`) in `us-east-1`.
   - Compares **Amazon ECS (Fargate On-Demand `api` + Fargate Spot `worker`)** vs. **Amazon EKS (Auto Mode On-Demand `api` + Spot `worker` + KEDA)**.
   - Metrics: fixed baseline cost, variable compute cost per 1,000 docs, scale-out latency from queue burst, Spot interruption recovery (zero lost jobs via SQS), and monthly volume break-even point.

2. **`security-and-guardrails-evidence.md`** (Phase 4 & 5)
   - Results of `trivy` container scans, adversarial PDF/injection tests, Hypothesis property-based tests, and Kyverno admission rejections on rigged Kubernetes manifests.
