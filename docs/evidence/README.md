# Measured Evidence and Benchmarks

All figures published in this directory must come from real executions in `us-east-1` (never extrapolated guesses presented as measurements).

## Planned Evidence Artifacts

1. **`bedrock-model-comparison.md`** (Phase 2)
   - Fixed synthetic dataset (~30-40 PDFs): clean digital invoices, multi-vendor heterogeneous layouts, noisy scanned PDFs (OCR stress), broken/corrupted PDFs, and prompt-injection payloads embedded in line items.
   - Compares **Route A (local `pymupdf`/`tesseract` + text models)** vs. **Route B (direct multimodal)** across providers on Amazon Bedrock (Nova Micro/Lite, Qwen3, DeepSeek, Claude Haiku — exact model IDs verified via `aws bedrock list-inference-profiles --region us-east-1`).
   - Metrics: field exact-match %, arithmetic pass rate, valid-JSON-on-first-try %, prompt-injection rejection rate, p95 latency, cost per 1,000 documents, and reference comparison against Amazon Textract pricing.

2. **`ecs-vs-eks-benchmark.md`** (Phase 5)
   - Identical ECR images (`api` + `worker`) and identical load-test burst profile against SQS (`doc-jobs`) in `us-east-1`.
   - Compares **Amazon ECS (Fargate On-Demand `api` + Fargate Spot `worker`)** vs. **Amazon EKS (Auto Mode On-Demand `api` + Spot `worker` + KEDA)**.
   - Metrics: fixed baseline cost, variable compute cost per 1,000 docs, scale-out latency from queue burst, Spot interruption recovery (zero lost jobs via SQS), and monthly volume break-even point.

3. **`security-and-guardrails-evidence.md`** (Phase 4 & 5)
   - Results of `trivy` container scans, adversarial PDF/injection tests, Hypothesis property-based tests, and Kyverno admission rejections on rigged Kubernetes manifests.
