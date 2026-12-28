# Phase 0 Evidence: Amazon Bedrock Discovery & Converse PDF/Image Capability Probe

- **Date:** 2026-12-28
- **Phase:** Phase 0 (Live AWS Bedrock discovery and capability verification)
- **Region:** `us-east-1`
- **API:** Amazon Bedrock Converse API (`bedrock-runtime`)
- **Status:** Measured (live executions; no extrapolated figures or unverified pricing)

## 1. Scope & Methodology

Before implementing the Phase 1 worker adapters and Phase 2 multi-provider benchmark, we executed a live catalog discovery and Converse API capability probe in `us-east-1` to verify:

1. Which candidate models are active and invocable in `us-east-1` (on-demand vs. cross-region inference profile).
2. Which multimodal models accept raw PDF bytes through the Converse `document` block (including scanned, zero-selectable-text PDFs) versus requiring rasterized page images through the Converse `image` block.
3. Baseline vision input token consumption, single-call latency, and raw JSON output formatting quirks across providers.

### Shared Probe Configuration

- **Inference configuration:** `{"maxTokens": 128, "temperature": 0.0}`
- **Prompt:** `"Extract invoice_number, vendor, subtotal, tax, and total from this invoice. Return compact JSON only with those 5 keys."`

### Synthetic Probe Artifacts

| Test | Converse Block | Input Artifact | Size (bytes) | Selectable Text (`pymupdf`) | Expected Extraction |
| --- | --- | --- | ---: | ---: | --- |
| **Test 1** | `document` (`pdf`) | 1-page native digital PDF | 2,548 | 202 chars | `INV-NAT-9042`, `Northwind Supplies LLC`, `120.00` / `18.00` / `138.00` |
| **Test 2** | `document` (`pdf`) | 1-page scanned image-only PDF | 57,610 | 0 chars | `INV-SCN-7319`, `Andes Logistics Corp`, `245.50` / `44.19` / `289.69` |
| **Test 3** | `image` (`png`) | 1-page rendered PNG (`1240x1754` px) | 68,291 | N/A (raster image) | `INV-SCN-7319`, `Andes Logistics Corp`, `245.50` / `44.19` / `289.69` |

Every `PASS` below required `api_ok == true`, valid JSON extraction after fence stripping, and exact match on both `invoice_number` and `total` (all passing models matched all 5 fields).

---

## 2. Candidate Matrix (9 Active Models for Phase 2 Benchmark)

### Route A — Local OCR (`pymupdf` / `tesseract`) + Text-Only LLM

| Model ID | Provider | Invocation Mode | Pipeline Role |
| --- | --- | --- | --- |
| `us.amazon.nova-micro-v1:0` | Amazon | `INFERENCE_PROFILE` | Text-only extraction from local OCR output |
| `deepseek.v3.2` | DeepSeek | `ON_DEMAND` | Text-only extraction from local OCR output |
| `qwen.qwen3-next-80b-a3b` | Qwen | `ON_DEMAND` | Text-only extraction from local OCR output |

### Route B — Direct Multimodal Extraction via Converse API

| Model ID | Provider | Invocation Mode | Verified Input Adapter |
| --- | --- | --- | --- |
| `us.amazon.nova-lite-v1:0` | Amazon | `INFERENCE_PROFILE` | `pdf-native` (`document` block) |
| `us.amazon.nova-2-lite-v1:0` | Amazon | `INFERENCE_PROFILE` | `pdf-native` (`document` block) |
| `us.anthropic.claude-haiku-4-5-20251001-v1:0` | Anthropic | `INFERENCE_PROFILE` | `pdf-native` (`document` block) |
| `qwen.qwen3-vl-235b-a22b` | Qwen | `ON_DEMAND` | `pdf-as-png` (`image` block) |
| `mistral.magistral-small-2509` | Mistral | `ON_DEMAND` | `pdf-as-png` (`image` block) |
| `google.gemma-3-27b-it` | Google | `ON_DEMAND` | `pdf-as-png` (`image` block) |

### Rejected / Unavailable Candidates (Live Discovery Evidence)

| Candidate | Reason Excluded | Live Evidence (`us-east-1`, 2026-12-28) | Replacement |
| --- | --- | --- | --- |
| `us.anthropic.claude-haiku-5-5` | Account-gated (requires AWS Sales access) | `AccessDeniedException` on both `document` (199.9 ms) and `image` (621.1 ms): model not available for the account; directs caller to AWS Sales | `us.anthropic.claude-haiku-4-5-20251001-v1:0` |
| `mistral.mistral-small-2402-v1:0` | Text-only (`input: ["TEXT"]`), not multimodal | Catalog metadata lists text-only input modalities | `mistral.magistral-small-2509` |
| Gemma 4 | Not in Bedrock `us-east-1` catalog | Not listed as of 2026-12-28; only Gemma 3 (`4b`, `12b`, `27b`) variants are active | `google.gemma-3-27b-it` |

---

## 3. Measured Route B Capability Results

All measurements below were captured from live `bedrock-runtime` Converse API calls in `us-east-1`. Latency reflects single-call wall-clock duration in milliseconds (`latency_ms`); p50/p95 latency distributions will be measured in Phase 2 over the full synthetic dataset.

### 3.1 Per-Model Capability Summary

| Model ID | Adapter | Test 1: Native PDF (`document`) | Test 2: Scanned 0-Text PDF (`document`) | Test 3: Rendered PNG (`image`) | Output Formatting Observed |
| --- | --- | --- | --- | --- | --- |
| `us.amazon.nova-lite-v1:0` | `pdf-native` | **PASS** | **PASS** | **PASS** | Raw JSON (no fences); mixed string & numeric amounts across runs |
| `us.amazon.nova-2-lite-v1:0` | `pdf-native` | **PASS** | **PASS** | **PASS** | Markdown `` ```json `` fences; numeric amounts |
| `us.anthropic.claude-haiku-4-5-20251001-v1:0` | `pdf-native` | **PASS** | **PASS** | **PASS** | Markdown `` ```json `` fences; numeric amounts |
| `qwen.qwen3-vl-235b-a22b` | `pdf-as-png` | **FAIL** (`ValidationException`) | SKIPPED | **PASS** | Raw JSON (no fences); numeric amounts |
| `mistral.magistral-small-2509` | `pdf-as-png` | **FAIL** (`ValidationException`) | SKIPPED | **PASS** | Markdown `` ```json `` fences; numeric amounts |
| `google.gemma-3-27b-it` | `pdf-as-png` | **FAIL** (`ValidationException`) | SKIPPED | **PASS** | Markdown `` ```json `` fences; string amounts |
| `us.anthropic.claude-haiku-5-5` *(rejected)* | N/A | **FAIL** (`AccessDeniedException`) | SKIPPED | **FAIL** (`AccessDeniedException`) | N/A (account-gated) |

### 3.2 Exact Token & Latency Measurements

| Model ID | Test | Status | `inputTokens` | `outputTokens` | `latency_ms` | Notes / Error Detail |
| --- | --- | --- | ---: | ---: | ---: | --- |
| `us.amazon.nova-lite-v1:0` | Test 1 (native PDF) | PASS | 1,771 | 58 | 3,643.8 | String amounts (`"120.00"`), no fences |
| `us.amazon.nova-lite-v1:0` | Test 2 (scanned PDF) | PASS | 1,771 | 49 | 3,072.4 | Numeric amounts (`245.5`), no fences |
| `us.amazon.nova-lite-v1:0` | Test 3 (PNG) | PASS | 1,771 | 59 | 1,100.4 | Follow-up probe; string amounts (`"245.50"`), no fences |
| `us.amazon.nova-2-lite-v1:0` | Test 1 (native PDF) | PASS | 304 | 60 | 2,768.8 | Numeric amounts (`120.00`), `` ```json `` fences |
| `us.amazon.nova-2-lite-v1:0` | Test 2 (scanned PDF) | PASS | 304 | 60 | 3,059.5 | Numeric amounts (`245.50`), `` ```json `` fences |
| `us.amazon.nova-2-lite-v1:0` | Test 3 (PNG) | PASS | 304 | 60 | 1,433.5 | Follow-up probe; numeric amounts (`245.50`), `` ```json `` fences |
| `us.anthropic.claude-haiku-4-5-20251001-v1:0` | Test 1 (native PDF) | PASS | 1,717 | 71 | 2,361.8 | Numeric amounts (`120.00`), `` ```json `` fences |
| `us.anthropic.claude-haiku-4-5-20251001-v1:0` | Test 2 (scanned PDF) | PASS | 1,646 | 71 | 1,153.5 | Numeric amounts (`245.50`), `` ```json `` fences |
| `us.anthropic.claude-haiku-4-5-20251001-v1:0` | Test 3 (PNG) | PASS | 1,591 | 71 | 1,211.8 | Numeric amounts (`245.50`), `` ```json `` fences |
| `qwen.qwen3-vl-235b-a22b` | Test 1 (native PDF) | FAIL | — | — | 210.2 | `ValidationException`: `"This model doesn't support documents."` |
| `qwen.qwen3-vl-235b-a22b` | Test 2 (scanned PDF) | SKIPPED | — | — | — | Skipped after Test 1 `ValidationException` |
| `qwen.qwen3-vl-235b-a22b` | Test 3 (PNG) | PASS | 2,181 | 63 | 1,957.8 | Numeric amounts (`245.5`), no fences |
| `mistral.magistral-small-2509` | Test 1 (native PDF) | FAIL | — | — | 187.0 | `ValidationException`: `"This model doesn't support documents."` |
| `mistral.magistral-small-2509` | Test 2 (scanned PDF) | SKIPPED | — | — | — | Skipped after Test 1 `ValidationException` |
| `mistral.magistral-small-2509` | Test 3 (PNG) | PASS | 2,230 | 70 | 2,259.2 | Numeric amounts (`245.50`), `` ```json `` fences |
| `google.gemma-3-27b-it` | Test 1 (native PDF) | FAIL | — | — | 193.2 | `ValidationException`: `"This model doesn't support documents."` |
| `google.gemma-3-27b-it` | Test 2 (scanned PDF) | SKIPPED | — | — | — | Skipped after Test 1 `ValidationException` |
| `google.gemma-3-27b-it` | Test 3 (PNG) | PASS | 296 | 77 | 2,570.8 | String amounts (`"245.50"`), `` ```json `` fences |
| `us.anthropic.claude-haiku-5-5` | Test 1 (native PDF) | FAIL | — | — | 199.9 | `AccessDeniedException` (account-gated / AWS Sales) |
| `us.anthropic.claude-haiku-5-5` | Test 2 (scanned PDF) | SKIPPED | — | — | — | Skipped after Test 1 `AccessDeniedException` |
| `us.anthropic.claude-haiku-5-5` | Test 3 (PNG) | FAIL | — | — | 621.1 | `AccessDeniedException` (account-gated / AWS Sales) |

---

## 4. Documented AWS Converse API Document Limits

Per Amazon Bedrock Converse API documentation, requests attaching `document` content blocks have a general limit of **5 documents per request** and **4.5 MB per document**.

**Documented exemptions relevant to Route B (`pdf-native`):**

- **Anthropic Claude 4+ models** (including `us.anthropic.claude-haiku-4-5-20251001-v1:0`) are exempt from the 4.5 MB per-document limit for **PDF** documents.
- **Amazon Nova models** (including `us.amazon.nova-lite-v1:0` and `us.amazon.nova-2-lite-v1:0`) are exempt from the 4.5 MB per-document limit for **PDF and DOCX** documents.

Worker input validation should still enforce explicit file-size and page-count bounds upstream in `api` and `worker` to bound memory use, `pymupdf` rasterization time (`pdf-as-png`), and token spend.

---

## 5. Engineering & FinOps Findings for Phase 1 & Phase 2

1. **Two Route B input adapters are required in `services/worker/`:**
   - **`pdf-native` adapter:** Sends raw PDF bytes in a Converse `document` block (`us.amazon.nova-lite-v1:0`, `us.amazon.nova-2-lite-v1:0`, `us.anthropic.claude-haiku-4-5-20251001-v1:0`). All three successfully extracted fields from the 0-selectable-text scanned PDF without local OCR.
   - **`pdf-as-png` adapter:** Rasterizes PDF pages with `pymupdf` and sends PNG bytes in Converse `image` blocks (`qwen.qwen3-vl-235b-a22b`, `mistral.magistral-small-2509`, `google.gemma-3-27b-it`). Sending `document` blocks to these three models fails fast (~187-210 ms) with `ValidationException: "This model doesn't support documents."`.

2. **Large vision token efficiency gaps across multimodal models:**
   - **Nova generational gap:** `us.amazon.nova-2-lite-v1:0` consumed **304 `inputTokens`/page** versus **1,771 `inputTokens`/page** for `us.amazon.nova-lite-v1:0` — a **~5.8x reduction** (`1,771 / 304 = 5.83x`) across native PDF, scanned PDF, and PNG inputs. Both Nova models reported identical `inputTokens` regardless of whether the 1-page invoice was sent as native PDF, scanned PDF, or PNG.
   - **PNG adapter gap:** `google.gemma-3-27b-it` consumed **296 `inputTokens`/PNG** versus **2,181 `inputTokens`/PNG** for `qwen.qwen3-vl-235b-a22b` (**~7.4x higher**, `7.37x`) and **2,230 `inputTokens`/PNG** for `mistral.magistral-small-2509` (**~7.5x higher**, `7.53x`).
   - Phase 2 will combine these measured token footprints with accuracy on noisy/dense multi-line invoices and published `us-east-1` per-token rates to compute cost per 1,000 documents.

3. **Strict output parsing hygiene is mandatory:**
   - Four of six active Route B models (`us.amazon.nova-2-lite-v1:0`, `us.anthropic.claude-haiku-4-5-20251001-v1:0`, `mistral.magistral-small-2509`, `google.gemma-3-27b-it`) wrapped their responses in markdown fences (`` ```json ... ``` ``) even when explicitly instructed to return compact JSON only.
   - Numeric vs. string currency representation was inconsistent across models and even across runs of the same model: `us.amazon.nova-lite-v1:0` returned quoted strings (`"120.00"`, `"245.50"`) on Test 1 and Test 3, but bare JSON numbers (`245.5`, `44.19`, `289.69`) on Test 2; `google.gemma-3-27b-it` returned quoted strings; the remaining four models returned JSON numbers.
   - Therefore, the worker's response parser must strip markdown code fences (or use structured Converse tool output where supported across providers) and deterministically coerce monetary values via `Decimal(str(val))` before running arithmetic validation (`subtotal + tax == total`).

4. **Phase 2 blind dataset methodology:**
   - To avoid overfitting extraction prompts, regexes, or validator heuristics to known templates, the Phase 2 synthetic PDF benchmark dataset will be generated by an isolated/blind dataset generator that does not inspect or depend on the extractor or validator implementation details.
