# Measured Evidence and Benchmarks

All figures published in this directory must come from real executions in `us-east-1` (never extrapolated guesses presented as measurements).

## Published Evidence Artifacts

1. **[`2026-12-28-bedrock-pdf-capability-probe.md`](./2026-12-28-bedrock-pdf-capability-probe.md)** (Phase 0)
   - Live `us-east-1` Amazon Bedrock catalog discovery and Converse API (`bedrock-runtime`) PDF/image capability probe across candidate models (`maxTokens: 128`, `temperature: 0.0`).
   - Locks the 9 active Phase 2 benchmark models (3 Route A text-only + 6 Route B multimodal), documents rejected/unavailable candidates with live error evidence, splits Route B into `pdf-native` vs. `pdf-as-png` adapters, and records exact `inputTokens`, `outputTokens`, `latency_ms`, and JSON formatting behavior.

## Planned Evidence Artifacts

1. **`bedrock-model-comparison.md`** (Phase 2)
   - Fixed synthetic dataset (~30-40 PDFs): clean digital invoices, multi-vendor heterogeneous layouts, noisy scanned PDFs (OCR stress), broken/corrupted PDFs, and prompt-injection payloads embedded in line items.
   - Compares **Route A (local `pymupdf`/`tesseract` + text models)** vs. **Route B (direct multimodal)** across the 9 active Amazon Bedrock models verified in [`2026-12-28-bedrock-pdf-capability-probe.md`](./2026-12-28-bedrock-pdf-capability-probe.md).
   - Metrics: field exact-match %, arithmetic pass rate, valid-JSON-on-first-try %, prompt-injection rejection rate, p95 latency, cost per 1,000 documents, and reference comparison against Amazon Textract pricing.

2. **`ecs-vs-eks-benchmark.md`** (Phase 5)
   - Identical ECR images (`api` + `worker`) and identical load-test burst profile against SQS (`doc-jobs`) in `us-east-1`.
   - Compares **Amazon ECS (Fargate On-Demand `api` + Fargate Spot `worker`)** vs. **Amazon EKS (Auto Mode On-Demand `api` + Spot `worker` + KEDA)**.
   - Metrics: fixed baseline cost, variable compute cost per 1,000 docs, scale-out latency from queue burst, Spot interruption recovery (zero lost jobs via SQS), and monthly volume break-even point.

3. **`security-and-guardrails-evidence.md`** (Phase 4 & 5)
   - Results of `trivy` container scans, adversarial PDF/injection tests, Hypothesis property-based tests, and Kyverno admission rejections on rigged Kubernetes manifests.
