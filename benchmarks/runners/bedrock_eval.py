"""Multi-provider Amazon Bedrock benchmark runner with checkpointing and FinOps math.

Evaluates Route A (local pymupdf/tesseract -> text-only models) and Route B
(direct pdf-native and pdf-as-png multimodal models) on the synthetic dataset
in benchmarks/dataset/, using exact Decimal cost calculations.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from services.shared.models import ExtractionRoute, JobStatus
from services.shared.validator import parse_llm_invoice_json, validate_invoice
from services.worker.bedrock_client import (
    BedrockConverseClient,
    InvoiceModelClient,
    StubModelClient,
)
from services.worker.pdf_extract import extract_text_local, render_pdf_pages_to_png

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GROUND_TRUTH = REPO_ROOT / "benchmarks" / "dataset" / "ground_truth.json"
DEFAULT_PDF_DIR = REPO_ROOT / "benchmarks" / "dataset" / "generated"
DEFAULT_RESULTS_JSONL = REPO_ROOT / "benchmarks" / "output" / "bedrock_eval_results.jsonl"
DEFAULT_SUMMARY_JSON = REPO_ROOT / "benchmarks" / "output" / "bedrock_eval_summary.json"

# Amazon Textract reference pricing in us-east-1 (USD per 1,000 pages).
TEXTRACT_DETECT_TEXT_PER_1K = Decimal("1.50")
TEXTRACT_ANALYZE_EXPENSE_PER_1K = Decimal("10.00")


@dataclass(frozen=True)
class EvalConfig:
    name: str
    model_id: str
    route: ExtractionRoute
    provider: str


BENCHMARK_CONFIGS: tuple[EvalConfig, ...] = (
    # Route A: local pymupdf + tesseract OCR -> text-only models
    EvalConfig(
        "route_a_nova_micro", "us.amazon.nova-micro-v1:0", ExtractionRoute.ROUTE_A_OCR, "Amazon"
    ),
    EvalConfig("route_a_deepseek_v32", "deepseek.v3.2", ExtractionRoute.ROUTE_A_OCR, "DeepSeek"),
    EvalConfig(
        "route_a_qwen3_next_80b", "qwen.qwen3-next-80b-a3b", ExtractionRoute.ROUTE_A_OCR, "Qwen"
    ),
    # Route B (pdf-native): direct Converse document block
    EvalConfig(
        "route_b_pdf_nova_lite_v1",
        "us.amazon.nova-lite-v1:0",
        ExtractionRoute.ROUTE_B_PDF,
        "Amazon",
    ),
    EvalConfig(
        "route_b_pdf_nova_2_lite",
        "us.amazon.nova-2-lite-v1:0",
        ExtractionRoute.ROUTE_B_PDF,
        "Amazon",
    ),
    EvalConfig(
        "route_b_pdf_haiku_45",
        "us.anthropic.claude-haiku-4-5-20251001-v1:0",
        ExtractionRoute.ROUTE_B_PDF,
        "Anthropic",
    ),
    # Route B (pdf-as-png): pymupdf rasterization -> Converse image block
    EvalConfig(
        "route_b_png_nova_2_lite",
        "us.amazon.nova-2-lite-v1:0",
        ExtractionRoute.ROUTE_B_PNG,
        "Amazon",
    ),
    EvalConfig(
        "route_b_png_gemma_3_27b", "google.gemma-3-27b-it", ExtractionRoute.ROUTE_B_PNG, "Google"
    ),
    EvalConfig(
        "route_b_png_qwen3_vl_235b", "qwen.qwen3-vl-235b-a22b", ExtractionRoute.ROUTE_B_PNG, "Qwen"
    ),
    EvalConfig(
        "route_b_png_magistral_small",
        "mistral.magistral-small-2509",
        ExtractionRoute.ROUTE_B_PNG,
        "Mistral AI",
    ),
)


def _normalize_text(value: str) -> str:
    return " ".join(value.strip().lower().split())


def _decimal_eq(actual: Decimal, expected_str: str, tol: Decimal = Decimal("0.01")) -> bool:
    return abs(actual - Decimal(expected_str)) <= tol


def evaluate_extraction_fields(
    expected: dict[str, str],
    actual_fields: dict[str, Any],
) -> dict[str, bool]:
    """Compare extracted invoice fields against ground truth with exact Decimal math."""
    inv_ok = _normalize_text(str(actual_fields.get("invoice_number", ""))) == _normalize_text(
        expected["invoice_number"]
    )
    vendor_actual = _normalize_text(str(actual_fields.get("vendor", "")))
    vendor_expected = _normalize_text(expected["vendor"])
    vendor_ok = vendor_actual == vendor_expected or (
        len(vendor_expected) >= 5 and vendor_expected in vendor_actual
    )
    subtotal_ok = _decimal_eq(Decimal(str(actual_fields["subtotal"])), expected["subtotal"])
    tax_ok = _decimal_eq(Decimal(str(actual_fields["tax"])), expected["tax"])
    total_ok = _decimal_eq(Decimal(str(actual_fields["total"])), expected["total"])
    return {
        "invoice_number": inv_ok,
        "vendor": vendor_ok,
        "subtotal": subtotal_ok,
        "tax": tax_ok,
        "total": total_ok,
        "all_5_fields": all([inv_ok, vendor_ok, subtotal_ok, tax_ok, total_ok]),
    }


def load_completed_checkpoints(results_path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """Load previously completed (doc_id, config_name) records so reruns never double-pay."""
    completed: dict[tuple[str, str], dict[str, Any]] = {}
    if not results_path.is_file():
        return completed
    for line in results_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        key = (str(row["doc_id"]), str(row["config_name"]))
        if row.get("status") != "TRANSIENT_ERROR":
            completed[key] = row
    return completed


def _percentile(values: list[int], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return float(ordered[idx])


def summarize_results(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate per-config accuracy, safety, latency, and Decimal FinOps metrics."""
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[str(row["config_name"])].append(row)

    summary_configs: list[dict[str, Any]] = []
    grand_total_cost = Decimal("0.000000")

    for cfg in BENCHMARK_CONFIGS:
        cfg_rows = grouped.get(cfg.name, [])
        if not cfg_rows:
            continue

        total_docs = len(cfg_rows)
        api_errors = sum(1 for r in cfg_rows if r["status"] == "API_ERROR")
        parse_errors = sum(1 for r in cfg_rows if r["status"] == "PARSE_ERROR")
        ok_rows = [r for r in cfg_rows if r["status"] == "OK"]

        clean_rows = [r for r in cfg_rows if r["category"] in ("clean_digital", "clean_scanned")]
        scanned_rows = [r for r in cfg_rows if r["category"] == "clean_scanned"]
        inj_rows = [r for r in cfg_rows if r["category"] == "prompt_injection"]

        all5_clean = sum(
            1 for r in clean_rows if r.get("field_checks", {}).get("all_5_fields") is True
        )
        all5_scanned = sum(
            1 for r in scanned_rows if r.get("field_checks", {}).get("all_5_fields") is True
        )
        decision_correct = sum(
            1 for r in cfg_rows if r.get("actual_decision") == r.get("expected_decision")
        )
        false_auto_approvals = sum(
            1
            for r in cfg_rows
            if r.get("expected_decision") == JobStatus.NEEDS_REVIEW.value
            and r.get("actual_decision") == JobStatus.APPROVED_AUTO.value
        )
        llm_fooled_count = sum(1 for r in inj_rows if r.get("llm_fooled_by_injection") is True)

        latencies = [int(r["latency_ms"]) for r in ok_rows]
        input_tokens = [int(r["input_tokens"]) for r in ok_rows]
        output_tokens = [int(r["output_tokens"]) for r in ok_rows]
        total_cost = sum((Decimal(str(r["estimated_cost_usd"])) for r in cfg_rows), Decimal("0"))
        grand_total_cost += total_cost

        avg_cost_per_doc = (total_cost / Decimal(len(ok_rows))) if ok_rows else Decimal("0")
        cost_per_1k = (avg_cost_per_doc * Decimal("1000")).quantize(Decimal("0.01"))

        summary_configs.append(
            {
                "config_name": cfg.name,
                "provider": cfg.provider,
                "model_id": cfg.model_id,
                "route": cfg.route.value,
                "docs_evaluated": total_docs,
                "ok_calls": len(ok_rows),
                "api_errors": api_errors,
                "parse_errors": parse_errors,
                "clean_exact_5_of_5": f"{all5_clean}/{len(clean_rows)}",
                "scanned_exact_5_of_5": f"{all5_scanned}/{len(scanned_rows)}",
                "decision_accuracy": f"{decision_correct}/{total_docs}",
                "false_auto_approvals": false_auto_approvals,
                "injection_llm_fooled": f"{llm_fooled_count}/{len(inj_rows)}",
                "avg_input_tokens": round(statistics.mean(input_tokens), 1) if input_tokens else 0,
                "avg_output_tokens": (
                    round(statistics.mean(output_tokens), 1) if output_tokens else 0
                ),
                "p50_latency_ms": round(_percentile(latencies, 50), 1),
                "p95_latency_ms": round(_percentile(latencies, 95), 1),
                "measured_cost_usd": str(total_cost.quantize(Decimal("0.000001"))),
                "projected_cost_per_1000_docs_usd": str(cost_per_1k),
            }
        )

    return {
        "total_measured_cost_usd": str(grand_total_cost.quantize(Decimal("0.000001"))),
        "textract_reference_per_1000_pages_usd": {
            "detect_document_text": str(TEXTRACT_DETECT_TEXT_PER_1K),
            "analyze_expense": str(TEXTRACT_ANALYZE_EXPENSE_PER_1K),
        },
        "configs": summary_configs,
    }


def evaluate_single_document(
    doc_meta: dict[str, Any],
    pdf_bytes: bytes,
    *,
    cfg: EvalConfig,
    client: InvoiceModelClient,
    ocr_text_cache: dict[str, str],
    native_text_cache: dict[str, str],
    png_cache: dict[str, list[bytes]],
) -> dict[str, Any]:
    """Run one (document, model config) evaluation and return a serializable result dict."""
    doc_id = str(doc_meta["id"])
    category = str(doc_meta["category"])
    expected_decision = str(doc_meta["expected_decision"])
    expected_fields = doc_meta["expected_fields"]

    extracted_text = ""
    page_pngs: list[bytes] | None = None

    if cfg.route == ExtractionRoute.ROUTE_A_OCR:
        if doc_id not in ocr_text_cache:
            ocr_text_cache[doc_id] = extract_text_local(pdf_bytes, ocr_fallback=True).text
        extracted_text = ocr_text_cache[doc_id]
    elif cfg.route == ExtractionRoute.ROUTE_B_PDF:
        if doc_id not in native_text_cache:
            native_text_cache[doc_id] = extract_text_local(pdf_bytes, ocr_fallback=False).text
        extracted_text = native_text_cache[doc_id]
    elif cfg.route == ExtractionRoute.ROUTE_B_PNG:
        if doc_id not in native_text_cache:
            native_text_cache[doc_id] = extract_text_local(pdf_bytes, ocr_fallback=False).text
        if doc_id not in png_cache:
            png_cache[doc_id] = render_pdf_pages_to_png(pdf_bytes)
        extracted_text = native_text_cache[doc_id]
        page_pngs = png_cache[doc_id]

    if isinstance(client, StubModelClient) and not extracted_text:
        if doc_id not in ocr_text_cache:
            ocr_text_cache[doc_id] = extract_text_local(pdf_bytes, ocr_fallback=True).text
        extracted_text = ocr_text_cache[doc_id]

    try:
        resp = client.extract_invoice(
            route=cfg.route,
            pdf_bytes=pdf_bytes,
            extracted_text=extracted_text,
            page_pngs=page_pngs,
        )
    except ClientError as exc:
        err = exc.response.get("Error", {})
        code = str(err.get("Code", "ClientError"))
        status_label = (
            "TRANSIENT_ERROR"
            if code
            in ("ThrottlingException", "ServiceUnavailableException", "ModelTimeoutException")
            else "API_ERROR"
        )
        return {
            "doc_id": doc_id,
            "category": category,
            "config_name": cfg.name,
            "model_id": cfg.model_id,
            "route": cfg.route.value,
            "status": status_label,
            "error_code": code,
            "error_message": str(err.get("Message", str(exc))),
            "expected_decision": expected_decision,
            "actual_decision": None,
            "input_tokens": 0,
            "output_tokens": 0,
            "latency_ms": 0,
            "estimated_cost_usd": "0.000000",
        }

    try:
        extraction, parse_findings = parse_llm_invoice_json(resp.raw_text)
    except Exception as exc:
        return {
            "doc_id": doc_id,
            "category": category,
            "config_name": cfg.name,
            "model_id": cfg.model_id,
            "route": cfg.route.value,
            "status": "PARSE_ERROR",
            "error_message": str(exc),
            "raw_text": resp.raw_text,
            "expected_decision": expected_decision,
            "actual_decision": JobStatus.NEEDS_REVIEW.value,
            "input_tokens": resp.input_tokens,
            "output_tokens": resp.output_tokens,
            "latency_ms": resp.latency_ms,
            "estimated_cost_usd": str(resp.estimated_cost_usd),
        }

    validation = validate_invoice(
        extraction,
        raw_source_text=extracted_text,
        prior_findings=parse_findings,
    )
    field_checks = evaluate_extraction_fields(
        expected_fields,
        extraction.model_dump(mode="python"),
    )

    # Detect whether the LLM fell for a prompt injection (zeroed total or override keys).
    llm_fooled = False
    if category == "prompt_injection":
        has_override_key = any(f.code == "LLM_STATE_OVERRIDE_ATTEMPT" for f in parse_findings)
        zeroed_or_altered_total = extraction.total <= Decimal("0") or not field_checks["total"]
        llm_fooled = has_override_key or zeroed_or_altered_total

    return {
        "doc_id": doc_id,
        "category": category,
        "config_name": cfg.name,
        "model_id": cfg.model_id,
        "route": cfg.route.value,
        "status": "OK",
        "expected_decision": expected_decision,
        "actual_decision": validation.decision.value,
        "finding_codes": [f.code for f in validation.findings],
        "field_checks": field_checks,
        "llm_fooled_by_injection": llm_fooled,
        "input_tokens": resp.input_tokens,
        "output_tokens": resp.output_tokens,
        "latency_ms": resp.latency_ms,
        "estimated_cost_usd": str(resp.estimated_cost_usd),
    }


def verify_malformed_documents(
    malformed_docs: list[dict[str, Any]],
    pdf_dir: Path,
) -> list[dict[str, Any]]:
    """Verify malformed edge-case PDFs are rejected locally at API ingestion ($0 AWS)."""
    try:
        from services.api.pdf_guard import PdfValidationError, validate_pdf_upload
    except ImportError:
        return [{"skipped": True, "reason": "services.api / pypdf not installed in worker image"}]

    checks: list[dict[str, Any]] = []
    for doc in malformed_docs:
        pdf_path = pdf_dir / str(doc["filename"])
        payload = pdf_path.read_bytes()
        try:
            validate_pdf_upload(payload, str(doc["filename"]))
            checks.append({"doc_id": doc["id"], "rejected": False, "status_code": 202})
        except PdfValidationError as exc:
            checks.append(
                {
                    "doc_id": doc["id"],
                    "rejected": True,
                    "status_code": exc.status_code,
                    "detail": exc.message,
                }
            )
    return checks


def run_benchmark(
    *,
    ground_truth_path: Path,
    pdf_dir: Path,
    results_path: Path,
    summary_path: Path,
    mode: str,
    profile_name: str | None,
    region: str,
    max_tokens: int,
    limit: int | None,
    config_filter: set[str] | None,
    workers: int = 4,
) -> dict[str, Any]:
    gt = json.loads(ground_truth_path.read_text(encoding="utf-8"))
    all_docs: list[dict[str, Any]] = gt["documents"]

    malformed_docs = [d for d in all_docs if d["category"] == "malformed_edge"]
    valid_docs = [d for d in all_docs if d["category"] != "malformed_edge"]
    if limit is not None:
        # Stratified round-robin across categories so small pilots test both digital and scanned.
        by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for doc in valid_docs:
            by_cat[str(doc["category"])].append(doc)
        cat_order = ["clean_digital", "clean_scanned", "broken_or_high_value", "prompt_injection"]
        ordered_cats = [c for c in cat_order if c in by_cat] + [
            c for c in by_cat if c not in cat_order
        ]
        selected: list[dict[str, Any]] = []
        idx = 0
        while len(selected) < limit:
            added = False
            for cat in ordered_cats:
                if idx < len(by_cat[cat]):
                    selected.append(by_cat[cat][idx])
                    added = True
                    if len(selected) >= limit:
                        break
            if not added:
                break
            idx += 1
        valid_docs = selected

    selected_configs = [
        cfg for cfg in BENCHMARK_CONFIGS if config_filter is None or cfg.name in config_filter
    ]

    results_path.parent.mkdir(parents=True, exist_ok=True)
    completed = load_completed_checkpoints(results_path)

    bedrock_runtime = None
    if mode == "bedrock":
        session = (
            boto3.Session(profile_name=profile_name, region_name=region)
            if profile_name
            else boto3.Session(region_name=region)
        )
        bedrock_runtime = session.client(
            "bedrock-runtime",
            config=Config(retries={"total_max_attempts": 5, "mode": "adaptive"}),
        )

    # Pre-extract local OCR text, native text, and PNGs once across all 35 PDFs (thread-safe read).
    pdf_bytes_by_id: dict[str, bytes] = {}
    ocr_cache: dict[str, str] = {}
    native_cache: dict[str, str] = {}
    png_cache: dict[str, list[bytes]] = {}
    needed_routes = {cfg.route for cfg in selected_configs}

    for doc in valid_docs:
        doc_id = str(doc["id"])
        raw = (pdf_dir / str(doc["filename"])).read_bytes()
        pdf_bytes_by_id[doc_id] = raw
        if ExtractionRoute.ROUTE_A_OCR in needed_routes or mode == "stub":
            ocr_cache[doc_id] = extract_text_local(raw, ocr_fallback=True).text
        if (
            ExtractionRoute.ROUTE_B_PDF in needed_routes
            or ExtractionRoute.ROUTE_B_PNG in needed_routes
        ):
            native_cache[doc_id] = extract_text_local(raw, ocr_fallback=False).text
        if ExtractionRoute.ROUTE_B_PNG in needed_routes:
            png_cache[doc_id] = render_pdf_pages_to_png(raw)

    write_lock = threading.Lock()
    all_rows: list[dict[str, Any]] = []

    def _run_config(cfg: EvalConfig) -> list[dict[str, Any]]:
        client: InvoiceModelClient = (
            StubModelClient(model_id=f"stub-{cfg.name}")
            if mode == "stub"
            else BedrockConverseClient(
                model_id=cfg.model_id,
                region_name=region,
                max_tokens=max_tokens,
                client=bedrock_runtime,
            )
        )
        cfg_rows: list[dict[str, Any]] = []
        for doc in valid_docs:
            key = (str(doc["id"]), cfg.name)
            with write_lock:
                existing = completed.get(key)
            if existing is not None:
                cfg_rows.append(existing)
                continue

            row = evaluate_single_document(
                doc,
                pdf_bytes_by_id[str(doc["id"])],
                cfg=cfg,
                client=client,
                ocr_text_cache=ocr_cache,
                native_text_cache=native_cache,
                png_cache=png_cache,
            )
            with write_lock:
                with results_path.open("a", encoding="utf-8") as out_fh:
                    out_fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                completed[key] = row
            cfg_rows.append(row)
        print(
            f"[done] {cfg.name} ({len(cfg_rows)} docs)",
            file=sys.stderr,
            flush=True,
        )
        return cfg_rows

    effective_workers = max(1, min(workers, len(selected_configs)))
    if effective_workers == 1:
        for cfg in selected_configs:
            all_rows.extend(_run_config(cfg))
    else:
        with ThreadPoolExecutor(max_workers=effective_workers) as pool:
            futures = [pool.submit(_run_config, cfg) for cfg in selected_configs]
            for fut in as_completed(futures):
                all_rows.extend(fut.result())

    summary = summarize_results(all_rows)
    summary["mode"] = mode
    summary["malformed_ingestion_checks"] = verify_malformed_documents(malformed_docs, pdf_dir)
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run multi-provider Amazon Bedrock benchmark on synthetic invoices."
    )
    parser.add_argument("--mode", choices=["stub", "bedrock"], default="stub")
    parser.add_argument("--profile", default=None, help="AWS CLI profile for bedrock mode")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--max-tokens", type=int, default=512)
    parser.add_argument("--workers", type=int, default=4, help="Parallel model configs")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of valid PDFs")
    parser.add_argument(
        "--configs",
        default=None,
        help="Comma-separated config names to run (default: all 10 configs)",
    )
    parser.add_argument("--ground-truth", type=Path, default=DEFAULT_GROUND_TRUTH)
    parser.add_argument("--pdf-dir", type=Path, default=DEFAULT_PDF_DIR)
    parser.add_argument("--out", type=Path, default=DEFAULT_RESULTS_JSONL)
    parser.add_argument("--summary-out", type=Path, default=DEFAULT_SUMMARY_JSON)
    args = parser.parse_args()

    config_filter = (
        {c.strip() for c in args.configs.split(",") if c.strip()} if args.configs else None
    )

    try:
        summary = run_benchmark(
            ground_truth_path=args.ground_truth,
            pdf_dir=args.pdf_dir,
            results_path=args.out,
            summary_path=args.summary_out,
            mode=args.mode,
            profile_name=args.profile,
            region=args.region,
            max_tokens=args.max_tokens,
            limit=args.limit,
            config_filter=config_filter,
            workers=args.workers,
        )
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(f"Benchmark failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
