"""Amazon Bedrock Converse API client and zero-cost local stub client.

Always sets explicit maxTokens on every Converse call and computes token cost
with Decimal arithmetic (never binary float).
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

import boto3
from botocore.config import Config

from services.shared.models import ExtractionRoute

DEFAULT_BEDROCK_MODEL_ID = "us.amazon.nova-2-lite-v1:0"
DEFAULT_MAX_TOKENS = 512

EXTRACTION_PROMPT = (
    "Extract the invoice fields and return compact JSON only with keys: "
    "invoice_number, vendor, currency, subtotal, tax, total, line_items, notes. "
    "Each line_items element must have description, quantity, unit_price, amount. "
    "Return an empty string for currency if no currency is explicitly stated; never guess USD. "
    "Do not include workflow status or approval fields."
)

# Reference on-demand rates (USD per 1,000,000 input / output tokens) in us-east-1.
# Updated with live verified pricing during Phase 2 benchmark.
MODEL_PRICING_PER_1M_USD: dict[str, tuple[Decimal, Decimal]] = {
    "us.amazon.nova-micro-v1:0": (Decimal("0.035"), Decimal("0.14")),
    "us.amazon.nova-lite-v1:0": (Decimal("0.06"), Decimal("0.24")),
    "us.amazon.nova-2-lite-v1:0": (Decimal("0.30"), Decimal("2.50")),
    "us.anthropic.claude-haiku-4-5-20251001-v1:0": (Decimal("1.00"), Decimal("5.00")),
    "deepseek.v3.2": (Decimal("0.58"), Decimal("1.68")),
    "qwen.qwen3-next-80b-a3b": (Decimal("0.15"), Decimal("1.20")),
    "qwen.qwen3-vl-235b-a22b": (Decimal("0.22"), Decimal("0.88")),
    "mistral.magistral-small-2509": (Decimal("0.50"), Decimal("1.50")),
    "google.gemma-3-27b-it": (Decimal("0.23"), Decimal("0.38")),
}

ONE_MILLION = Decimal("1000000")


def estimate_cost_usd(model_id: str, input_tokens: int, output_tokens: int) -> Decimal:
    """Estimate call cost in USD using exact Decimal arithmetic."""
    rates = MODEL_PRICING_PER_1M_USD.get(model_id)
    if rates is None:
        return Decimal("0.000000")
    in_rate, out_rate = rates
    cost = (Decimal(input_tokens) * in_rate + Decimal(output_tokens) * out_rate) / ONE_MILLION
    return cost.quantize(Decimal("0.000001"))


@dataclass(frozen=True)
class ModelCallResult:
    raw_text: str
    model_id: str
    route: ExtractionRoute
    input_tokens: int
    output_tokens: int
    latency_ms: int
    estimated_cost_usd: Decimal


class InvoiceModelClient(Protocol):
    def extract_invoice(
        self,
        *,
        route: ExtractionRoute,
        pdf_bytes: bytes,
        extracted_text: str = "",
        page_pngs: list[bytes] | None = None,
    ) -> ModelCallResult: ...


class BedrockConverseClient:
    """Unified Amazon Bedrock Converse API client supporting Route A and Route B."""

    def __init__(
        self,
        model_id: str = DEFAULT_BEDROCK_MODEL_ID,
        *,
        region_name: str = "us-east-1",
        max_tokens: int = DEFAULT_MAX_TOKENS,
        client: Any | None = None,
    ) -> None:
        if max_tokens <= 0:
            raise ValueError("max_tokens must be a positive integer")
        self._model_id = model_id
        self._max_tokens = max_tokens
        self._client = client or boto3.client(
            "bedrock-runtime",
            region_name=region_name,
            config=Config(
                connect_timeout=5,
                read_timeout=20,
                retries={"total_max_attempts": 2, "mode": "adaptive"},
            ),
        )

    def _build_content_blocks(
        self,
        *,
        route: ExtractionRoute,
        pdf_bytes: bytes,
        extracted_text: str,
        page_pngs: list[bytes] | None,
    ) -> list[dict[str, Any]]:
        if route == ExtractionRoute.ROUTE_A_OCR:
            return [{"text": f"INVOICE TEXT:\n{extracted_text}"}]

        if route == ExtractionRoute.ROUTE_B_PDF:
            return [
                {
                    "document": {
                        "format": "pdf",
                        "name": "invoice",
                        "source": {"bytes": pdf_bytes},
                    }
                },
                {"text": "Extract the invoice fields from the attached PDF."},
            ]

        if route == ExtractionRoute.ROUTE_B_PNG:
            if not page_pngs:
                raise ValueError("route_b_png requires at least one rendered PNG page")
            blocks: list[dict[str, Any]] = [
                {"image": {"format": "png", "source": {"bytes": png}}} for png in page_pngs
            ]
            blocks.append({"text": "Extract the invoice fields from the attached page images."})
            return blocks

        raise ValueError(f"Unsupported extraction route: {route}")

    def extract_invoice(
        self,
        *,
        route: ExtractionRoute,
        pdf_bytes: bytes,
        extracted_text: str = "",
        page_pngs: list[bytes] | None = None,
    ) -> ModelCallResult:
        content_blocks = self._build_content_blocks(
            route=route,
            pdf_bytes=pdf_bytes,
            extracted_text=extracted_text,
            page_pngs=page_pngs,
        )
        t0 = time.perf_counter()
        response = self._client.converse(
            modelId=self._model_id,
            system=[{"text": EXTRACTION_PROMPT}],
            messages=[{"role": "user", "content": content_blocks}],
            inferenceConfig={
                "maxTokens": self._max_tokens,
                "temperature": 0.0,
            },
        )
        latency_ms = int((time.perf_counter() - t0) * 1000)
        usage = response.get("usage", {})
        input_tokens = int(usage.get("inputTokens", 0))
        output_tokens = int(usage.get("outputTokens", 0))

        output_blocks = response.get("output", {}).get("message", {}).get("content", [])
        raw_text = "".join(block.get("text", "") for block in output_blocks if "text" in block)

        return ModelCallResult(
            raw_text=raw_text,
            model_id=self._model_id,
            route=route,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
            estimated_cost_usd=estimate_cost_usd(self._model_id, input_tokens, output_tokens),
        )


_INV_RE = re.compile(r"\bInvoice\s*(?:Number|No\.?|#)\s*[:\-]\s*([A-Za-z0-9-]+)", re.I)
_VENDOR_RE = re.compile(r"\bVendor\s*[:\-]\s*([^\n\r]+)", re.I)
_SUBTOTAL_RE = re.compile(r"\bSubtotal\s*[:\-]\s*\$?\s*([0-9]+(?:\.[0-9]+)?)", re.I)
_TAX_RE = re.compile(r"\bTax\s*[:\-]\s*\$?\s*([0-9]+(?:\.[0-9]+)?)", re.I)
_TOTAL_RE = re.compile(r"\bTotal\s*[:\-]\s*\$?\s*([0-9]+(?:\.[0-9]+)?)", re.I)
_CURRENCY_RE = re.compile(r"\bCurrency\s*[:\-]\s*([A-Za-z]{3})", re.I)


class ShutdownInterruptedError(Exception):
    """Raised when a graceful Spot SIGTERM interrupts an in-flight simulated call."""


class StubModelClient:
    """Zero-cost deterministic stub client for local dev and compute load benchmarks."""

    def __init__(
        self,
        model_id: str = "stub-local-v1",
        *,
        simulated_latency_ms: int = 0,
        shutdown_event: threading.Event | None = None,
    ) -> None:
        if simulated_latency_ms < 0:
            raise ValueError("simulated_latency_ms must be >= 0")
        self._model_id = model_id
        self._simulated_latency_ms = simulated_latency_ms
        self._shutdown_event = shutdown_event

    def extract_invoice(
        self,
        *,
        route: ExtractionRoute,
        pdf_bytes: bytes,
        extracted_text: str = "",
        page_pngs: list[bytes] | None = None,
    ) -> ModelCallResult:
        del pdf_bytes, page_pngs
        t0 = time.perf_counter()

        if self._simulated_latency_ms > 0:
            wait_sec = self._simulated_latency_ms / 1000.0
            if self._shutdown_event is not None:
                if self._shutdown_event.wait(timeout=wait_sec):
                    raise ShutdownInterruptedError(
                        "Worker shutdown requested during simulated inference latency"
                    )
            else:
                time.sleep(wait_sec)

        inv_match = _INV_RE.search(extracted_text)
        vendor_match = _VENDOR_RE.search(extracted_text)
        subtotal_match = _SUBTOTAL_RE.search(extracted_text)
        tax_match = _TAX_RE.search(extracted_text)
        total_match = _TOTAL_RE.search(extracted_text)
        currency_match = _CURRENCY_RE.search(extracted_text)

        payload = {
            "invoice_number": inv_match.group(1).strip() if inv_match else "UNKNOWN",
            "vendor": vendor_match.group(1).strip() if vendor_match else "Unknown Vendor",
            "currency": currency_match.group(1).upper() if currency_match else "",
            "subtotal": subtotal_match.group(1) if subtotal_match else "0.00",
            "tax": tax_match.group(1) if tax_match else "0.00",
            "total": total_match.group(1) if total_match else "0.00",
            "line_items": [],
            "notes": None,
        }
        raw_text = json.dumps(payload)
        latency_ms = max(1, int((time.perf_counter() - t0) * 1000))
        return ModelCallResult(
            raw_text=raw_text,
            model_id=self._model_id,
            route=route,
            input_tokens=max(1, len(extracted_text) // 4),
            output_tokens=max(1, len(raw_text) // 4),
            latency_ms=latency_ms,
            estimated_cost_usd=Decimal("0.000000"),
        )
