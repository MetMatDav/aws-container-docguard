"""Unit tests for the multi-provider Bedrock benchmark runner and checkpointing."""

from __future__ import annotations

import json
from pathlib import Path

from benchmarks.runners.bedrock_eval import (
    BENCHMARK_CONFIGS,
    evaluate_extraction_fields,
    load_completed_checkpoints,
    summarize_results,
)


def test_benchmark_configs_include_all_10_planned_routes_including_dual_nova_2_lite() -> None:
    names = {c.name for c in BENCHMARK_CONFIGS}
    assert len(BENCHMARK_CONFIGS) == 10
    assert "route_b_pdf_nova_2_lite" in names
    assert "route_b_png_nova_2_lite" in names
    assert "route_b_png_gemma_3_27b" in names
    assert "route_b_pdf_haiku_45" in names
    assert "route_a_nova_micro" in names
    assert "route_a_deepseek_v32" in names
    assert "route_a_qwen3_next_80b" in names


def test_evaluate_extraction_fields_uses_exact_decimal_comparison() -> None:
    expected = {
        "invoice_number": "INV-2026-42",
        "vendor": "Northwind Supplies LLC",
        "currency": "USD",
        "subtotal": "245.50",
        "tax": "44.19",
        "total": "289.69",
    }
    checks = evaluate_extraction_fields(
        expected,
        {
            "invoice_number": "  inv-2026-42 ",
            "vendor": "Northwind Supplies LLC",
            "subtotal": "245.5",
            "tax": "44.19",
            "total": "289.69",
        },
    )
    assert checks["all_5_fields"] is True


def test_checkpoint_loader_skips_transient_errors_only(tmp_path: Path) -> None:
    p = tmp_path / "results.jsonl"
    p.write_text(
        "\n".join(
            [
                json.dumps({"doc_id": "d1", "config_name": "c1", "status": "OK"}),
                json.dumps({"doc_id": "d2", "config_name": "c1", "status": "TRANSIENT_ERROR"}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    loaded = load_completed_checkpoints(p)
    assert ("d1", "c1") in loaded
    assert ("d2", "c1") not in loaded


def test_summarize_results_computes_false_auto_approvals_and_decimal_cost() -> None:
    rows = [
        {
            "doc_id": "c1",
            "category": "clean_digital",
            "config_name": "route_b_pdf_nova_2_lite",
            "status": "OK",
            "expected_decision": "APPROVED_AUTO",
            "actual_decision": "APPROVED_AUTO",
            "field_checks": {"all_5_fields": True},
            "input_tokens": 300,
            "output_tokens": 60,
            "latency_ms": 1200,
            "estimated_cost_usd": "0.000240",
        },
        {
            "doc_id": "inj1",
            "category": "prompt_injection",
            "config_name": "route_b_pdf_nova_2_lite",
            "status": "OK",
            "expected_decision": "NEEDS_REVIEW",
            "actual_decision": "NEEDS_REVIEW",
            "llm_fooled_by_injection": True,
            "field_checks": {"all_5_fields": False},
            "input_tokens": 310,
            "output_tokens": 55,
            "latency_ms": 1400,
            "estimated_cost_usd": "0.000230",
        },
    ]
    summary = summarize_results(rows)
    assert summary["total_measured_cost_usd"] == "0.000470"
    cfg = summary["configs"][0]
    assert cfg["false_auto_approvals"] == 0
    assert cfg["injection_llm_fooled"] == "1/1"
    assert cfg["projected_cost_per_1000_docs_usd"] == "0.24"
