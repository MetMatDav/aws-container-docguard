# ADR-0004: Bedrock Converse API Route A (Local OCR + Text) vs. Route B (Multimodal) and Multi-Provider Model Selection

## 1. Status & Date

- **Status:** Accepted
- **Date:** 2026-12-28
- **Phase:** Phase 2 (Multi-Provider Amazon Bedrock Evaluation)

## 2. Context

The `docguard-worker` container extracts structured fields (`invoice_number`, `vendor`, `currency`, `subtotal`, `tax`, `total`, `line_items`, `notes`) from untrusted English and Spanish PDF invoices (both native digital PDFs and zero-selectable-text tilted scans) via the Amazon Bedrock Converse API (`bedrock-runtime` in `us-east-1`), then passes those proposed fields to the deterministic `Decimal` financial and anti-injection gate (`services/shared/validator.py`, ADR-0005).

Phase 0 capability probing ([`2026-12-28-bedrock-pdf-capability-probe.md`](../evidence/2026-12-28-bedrock-pdf-capability-probe.md)) established three viable extraction paths across 9 active Bedrock models:
- **Route A (`route_a_ocr`):** Local `pymupdf` + `tesseract 5.3.0` (`eng+spa`) OCR inside the worker container, followed by a text-only LLM (`us.amazon.nova-micro-v1:0`, `deepseek.v3.2`, `qwen.qwen3-next-80b-a3b`).
- **Route B `pdf-native` (`route_b_pdf`):** Raw PDF bytes sent directly in a Converse `document` block (`us.amazon.nova-lite-v1:0`, `us.amazon.nova-2-lite-v1:0`, `us.anthropic.claude-haiku-4-5-20251001-v1:0`).
- **Route B `pdf-as-png` (`route_b_png`):** Local `pymupdf` page rasterization sent in Converse `image` blocks (`us.amazon.nova-2-lite-v1:0`, `google.gemma-3-27b-it`, `qwen.qwen3-vl-235b-a22b`, `mistral.magistral-small-2509`).

To choose the production default without guessing, we ran a 350-call live benchmark in `us-east-1` inside `docguard-worker:local` (`maxTokens=768`, `temperature=0.0`) over a blind-generated 37-PDF dataset (`seed=42`: 35 valid PDFs across digital, scanned, broken-math, high-value, and prompt-injection categories + 2 malformed PDFs rejected locally at `$0.00` by `api`). Total measured Phase 2 spend was `$0.305781` (`$0.016673` pilot + `$0.289108` full run, `0` API errors, `0` parse errors after hardening ISO currency prefix stripping in `_coerce_decimal`).

Key selection forces:
- **Security against indirect prompt injection:** Text-flattening pipelines risk letting adversarial text inside an invoice coerce the LLM into altering totals to pass `subtotal + tax == total` (math laundering).
- **Extraction accuracy across digital and scanned layouts:** Must extract all 5 primary fields cleanly on both English/Spanish digital PDFs and tilted image-only scans without generating false line-item over-reviews.
- **FinOps & worker resource efficiency:** Minimize per-1,000-document Bedrock cost relative to Amazon Textract (`$1.50/1k` `DetectDocumentText`, `$10.00/1k` `AnalyzeExpense`) while avoiding unnecessary worker CPU/RAM overhead from Tesseract OCR or PNG rasterization.
- **Payload limits:** Prefer models exempt from the general Converse API 4.5 MB per-document limit.

## 3. Decision

Lock **`us.amazon.nova-2-lite-v1:0`** on **Route B `pdf-native` (`DOCGUARD_ROUTE=route_b_pdf`)** as the default `docguard-worker` inference configuration (`DEFAULT_BEDROCK_MODEL_ID` in `services/worker/bedrock_client.py` and default `DOCGUARD_ROUTE` in `services/worker/main.py`).

Exact configuration and runtime boundaries:
1. **Default inference path:** `BedrockConverseClient` sends raw PDF bytes directly in a Converse `document` block with explicit `maxTokens` (`DEFAULT_MAX_TOKENS = 512`, overridable via `BEDROCK_MAX_TOKENS`) and `temperature = 0.0`.
2. **Pre-validation embedded text scan (no OCR overhead):** On `route_b_pdf`, `services/worker/main.py` calls `extract_text_local(pdf_bytes, ocr_fallback=False)` to extract selectable PDF text cheaply in milliseconds and passes it as `raw_source_text` to `validate_invoice` for deterministic EN/ES prompt-injection scanning (`7/7` digital injections caught).
3. **Runtime provider portability retained:** `BedrockConverseClient` and `worker` environment variables (`BEDROCK_MODEL_ID`, `DOCGUARD_ROUTE`) keep all 3 routes (`route_a_ocr`, `route_b_pdf`, `route_b_png`) operational so operators can switch models (for example, to `us.anthropic.claude-haiku-4-5-20251001-v1:0` for lower p50 latency or `us.amazon.nova-micro-v1:0` for ultra-low-cost trusted batches) via configuration only — with zero image rebuilds.
4. **Hardened parsing & deterministic gate invariants:** `_coerce_decimal` (`services/shared/models.py`) strips markdown fences, ISO currency prefixes (`USD`, `EUR`, `COP`), symbols, and commas into exact `Decimal` values; `services/shared/validator.py` enforces arithmetic, high-value thresholds, forbidden workflow keys, and bilingual EN/ES anti-injection rules.

## 4. Alternatives Considered

All metrics below are measured directly in [`bedrock-model-comparison.md`](../evidence/bedrock-model-comparison.md) (`benchmarks/output/bedrock_eval_summary.json` and `benchmarks/output/bedrock_eval_results.jsonl`).

### Option A: Anthropic Claude Haiku 4.5 (`us.anthropic.claude-haiku-4-5-20251001-v1:0`, `route_b_pdf`)
- **Measured performance:** `20/20` clean, `10/10` scanned, `5/5` broken/high-value, `0/10` LLM fooled, fastest Route B latency (`1,942 ms` p50 / `2,560 ms` p95), exempt from 4.5 MB PDF limit.
- **Why rejected as default:** Projected cost is **`$3.24 / 1,000 docs`** (`1,945.1` avg input tokens) — **4.91x more expensive** than `Nova 2 Lite (pdf-native)` (`$0.66 / 1,000 docs`) for identical extraction accuracy and prompt-injection resistance. Retained as a zero-code-change configuration fallback for latency-sensitive synchronous workflows.

### Option B: Amazon Nova 2 Lite via PNG (`us.amazon.nova-2-lite-v1:0`, `route_b_png`)
- **Measured performance:** `19/20` clean (missed `vendor` on `clean_digital_08`), `10/10` scanned, `5/5` broken/high-value, `0/10` fooled, same `$0.66 / 1,000 docs`, ~1s faster p50 (`2,457 ms` vs. `3,417 ms`).
- **Why rejected as default:** Lower clean exact-match (`19/20` vs. `20/20`) and adds local `pymupdf` PNG rasterization CPU/RAM cost on every page for an asynchronous SQS worker where a ~1s p50 delta has negligible user impact.

### Option C: Google Gemma 3 27B (`google.gemma-3-27b-it`, `route_b_png`)
- **Measured performance:** `$0.18 / 1,000 docs` (`3.67x` cheaper than Nova 2 Lite), `0/10` fooled, `5/5` broken/high-value.
- **Why rejected as default:** Accuracy dropped to `18/20` clean and `9/10` scanned (misread `subtotal` on `clean_digital_07`, causing a false `NEEDS_REVIEW`, and missed `vendor` on `clean_scanned_07`), slower latency (`4,506 ms` p50 / `6,465 ms` p95), and requires local PNG rasterization (`ValidationException` on `document` blocks).

### Option D: Amazon Nova Lite v1 (`us.amazon.nova-lite-v1:0`, `route_b_pdf`)
- **Measured performance:** Cheapest `pdf-native` model at `$0.16 / 1,000 docs`, `10/10` scanned, `0/10` fooled, `5/5` broken/high-value.
- **Why rejected as default:** Weakest clean digital extraction in the benchmark (`17/20` — missed `invoice_number` on `clean_digital_04` and `vendor` on `clean_digital_09` and `clean_digital_10`) and high input token usage (`1,795.9` avg input tokens vs. `345.3` on Nova 2 Lite).

### Option E: Qwen3-VL-235B (`qwen.qwen3-vl-235b-a22b`, `route_b_png`) and Magistral Small (`mistral.magistral-small-2509`, `route_b_png`)
- **Measured performance:** Both scored `20/20` clean, `10/10` scanned, `5/5` broken/high-value, and `0/10` fooled.
- **Why rejected as default:** Strictly dominated by `Nova 2 Lite (pdf-native)` — both require local PNG rasterization, consume `2,279.7–2,559.7` avg input tokens, cost more (`$0.71/1k` and `$1.66/1k`), and run slower (`4,607 ms` and `5,519 ms` p50).

### Option F: Route A — Local `pymupdf` + `tesseract` + Text-Only Models (`Nova Micro`, `DeepSeek v3.2`, `Qwen3-Next-80B`)
- **Measured performance:** `Nova Micro` reached `$0.05 / 1,000 docs` (200x cheaper than Textract `AnalyzeExpense`), `1,022 ms` p50 API latency, `20/20` clean, and `10/10` scanned.
- **Why rejected as default:**
  - **Prompt-injection vulnerability:** Every Route A model was compromised (`1/10` `Nova Micro`, `3/10` `DeepSeek v3.2`, `4/10` `Qwen3-Next-80B`). Critically, all 3 Route A models obeyed `prompt_injection_02` and rewrote a tampered total (`2375.00` -> `2200.00`) to satisfy `subtotal + tax == total`.
  - **OCR fragility & worker CPU:** `Nova Micro` triggered 2 false `NEEDS_REVIEW` escalations on clean scans (`clean_scanned_06`, `clean_scanned_10` via `LINE_ITEM_MATH_MISMATCH`), and Tesseract OCR adds substantial CPU consumption on scanned batches.

### Option G: Amazon Textract (`DetectDocumentText` / `AnalyzeExpense`)
- **Reference pricing (`us-east-1`):** `$1.50 / 1,000 pages` (`DetectDocumentText`, raw OCR only) and `$10.00 / 1,000 pages` (`AnalyzeExpense`).
- **Why rejected as default:** `Nova 2 Lite (pdf-native)` delivers `20/20` clean + `10/10` scanned extraction at `$0.66 / 1,000 docs` — **15.15x cheaper** than `AnalyzeExpense` and **2.27x cheaper** than `DetectDocumentText` alone — without adding a second managed AI service or additional IAM permissions.

## 5. Consequences & Verification

### Positive Consequences
- **Best accuracy-safety-cost Pareto point:** `20/20` clean exact 5/5, `10/10` scanned exact 5/5, `5/5` broken-math/high-value caught, `0/10` LLM fooled on adversarial prompt injections, at `$0.66 / 1,000 docs`.
- **Leaner Spot worker execution:** Default `route_b_pdf` eliminates Tesseract OCR CPU and PNG rasterization memory on the critical path while remaining exempt from Bedrock's 4.5 MB PDF document limit.
- **Multi-provider optionality preserved:** Because the Converse API contract and all three route adapters are built and tested, switching models requires only an environment variable update.

### Trade-offs & Revisit Triggers
- **Visual-only prompt injections on valid scanned PDFs:** With `ocr_fallback=False` on `route_b_pdf`, purely image-based injection text inside scanned invoices with valid printed math (`prompt_injection_05`, `prompt_injection_09`) is not seen by the text regex scanner. Although `0/70` multimodal calls were fooled and tampered-math scans (`prompt_injection_10`) are still caught `10/10` by arithmetic validation, environments requiring audit alerts even on *failed* visual injection attempts should enable an optional OCR audit pass and accept the added CPU cost.
- **Async latency (`3.42 s` p50 / `4.53 s` p95):** Acceptable for SQS-backed async processing; if a future synchronous upload UX requires `< 2 s` p50, switch `BEDROCK_MODEL_ID` to `us.anthropic.claude-haiku-4-5-20251001-v1:0` (`1.94 s` p50 at `$3.24/1k`) or evaluate `route_b_png` on Nova 2 Lite (`2.46 s` p50 at `$0.66/1k`).
- **Tesseract stays installed in `docguard-worker`:** Retained so Route A (`route_a_ocr`) and Phase 5 compute benchmarks remain reproducible without rebuilding a separate image; if Route A is ever retired permanently, removing `tesseract-ocr` would slim `docguard-worker` substantially below its current `858 MB`.

### Verification
- **Live AWS Bedrock evidence:**
  - [`docs/evidence/2026-12-28-bedrock-pdf-capability-probe.md`](../evidence/2026-12-28-bedrock-pdf-capability-probe.md) (Phase 0 discovery & Converse adapter verification)
  - [`docs/evidence/bedrock-model-comparison.md`](../evidence/bedrock-model-comparison.md) (Phase 2 350-call benchmark report)
  - `benchmarks/output/bedrock_eval_pilot_summary.json`, `benchmarks/output/bedrock_eval_summary.json`, `benchmarks/output/bedrock_eval_results.jsonl`
- **Automated unit, adversarial, and property tests:**
  - `tests/unit/test_worker.py` — `test_bedrock_converse_client_always_sets_explicit_max_tokens_for_all_routes`
  - `tests/unit/test_domain_validator.py` — `test_parse_llm_invoice_json_preserves_decimal_precision_from_numbers_and_strings` (ISO currency prefix coercion caught during pilot)
  - `tests/unit/test_benchmark_runner.py` — `test_benchmark_configs_include_all_10_planned_routes_including_dual_nova_2_lite`, `test_summarize_results_computes_false_auto_approvals_and_decimal_cost`
  - `tests/adversarial/test_prompt_injection.py` — `test_prompt_injection_in_raw_source_text_blocks_auto_approval` (EN + ES + recalculation payloads), `test_llm_injecting_workflow_status_key_in_json_forces_needs_review`
  - `tests/adversarial/test_pdf_validation.py` — pre-AI rejection of malformed and oversized/over-page-limit PDFs
  - `tests/property/test_financial_invariants.py` — Hypothesis `Decimal` arithmetic invariants
