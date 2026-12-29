"""Shared Pydantic domain schemas using Decimal for all monetary values."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# 4.5 MiB default aligns with Amazon Bedrock Converse API general document limit.
DEFAULT_MAX_PDF_BYTES = 4_718_592
DEFAULT_MAX_PDF_PAGES = 20
DEFAULT_MAX_AUTO_APPROVE_USD = Decimal("10000.00")


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(UTC).isoformat()


_CURRENCY_PREFIX_SUFFIX_RE = re.compile(
    r"^(?:[A-Z]{3}\s*|[€£$]\s*)|(?:\s*[A-Z]{3}|\s*[€£$])$", re.IGNORECASE
)


def _coerce_decimal(value: object) -> Decimal:
    """Coerce numeric strings, ints, or Decimals cleanly without float drift."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid Decimal amount")
    if isinstance(value, (int, str)):
        cleaned = value.strip() if isinstance(value, str) else value
        if isinstance(cleaned, str):
            # Strip currency symbols, ISO codes (e.g. "USD 1,801.00"), and thousands commas.
            cleaned = _CURRENCY_PREFIX_SUFFIX_RE.sub("", cleaned).strip()
            cleaned = _CURRENCY_PREFIX_SUFFIX_RE.sub("", cleaned).strip()
            cleaned = cleaned.replace("$", "").replace("€", "").replace("£", "")
            cleaned = cleaned.replace(",", "").strip()
        return Decimal(str(cleaned))
    if isinstance(value, float):
        # Convert through str() to avoid binary float representation artifacts.
        return Decimal(str(value))
    raise ValueError(f"Unsupported Decimal input type: {type(value).__name__}")


class JobStatus(StrEnum):
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    APPROVED_AUTO = "APPROVED_AUTO"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    APPROVED_HUMAN = "APPROVED_HUMAN"
    REJECTED = "REJECTED"
    FAILED = "FAILED"


class ExtractionRoute(StrEnum):
    ROUTE_A_OCR = "route_a_ocr"
    ROUTE_B_PDF = "route_b_pdf"
    ROUTE_B_PNG = "route_b_png"


class LineItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    description: str = Field(min_length=1, max_length=500)
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal

    @field_validator("quantity", "unit_price", "amount", mode="before")
    @classmethod
    def _parse_decimal(cls, value: object) -> Decimal:
        return _coerce_decimal(value)


class InvoiceExtraction(BaseModel):
    """Untrusted structured extraction proposed by an LLM (or local stub)."""

    model_config = ConfigDict(extra="ignore")

    invoice_number: str = Field(default="")
    vendor: str = Field(default="")
    currency: str = Field(default="USD")
    subtotal: Decimal
    tax: Decimal
    total: Decimal
    line_items: list[LineItem] = Field(default_factory=list)
    notes: str | None = None

    @field_validator("subtotal", "tax", "total", mode="before")
    @classmethod
    def _parse_decimal(cls, value: object) -> Decimal:
        return _coerce_decimal(value)

    @field_validator("currency", mode="before")
    @classmethod
    def _normalize_currency(cls, value: object) -> str:
        if value is None:
            return "USD"
        return str(value).strip().upper()


class ValidationFinding(BaseModel):
    code: str
    severity: Literal["ERROR", "WARNING"]
    message: str


class ValidationResult(BaseModel):
    decision: Literal[JobStatus.APPROVED_AUTO, JobStatus.NEEDS_REVIEW]
    passed: bool
    findings: list[ValidationFinding] = Field(default_factory=list)


class ModelTelemetry(BaseModel):
    model_id: str
    route: ExtractionRoute
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    latency_ms: int = Field(ge=0)
    estimated_cost_usd: Decimal = Field(default=Decimal("0.000000"))

    @field_validator("estimated_cost_usd", mode="before")
    @classmethod
    def _parse_cost(cls, value: object) -> Decimal:
        return _coerce_decimal(value)


class JobRecord(BaseModel):
    job_id: str
    status: JobStatus = JobStatus.QUEUED
    filename: str
    s3_key: str
    sha256: str
    size_bytes: int = Field(ge=1)
    page_count: int = Field(ge=1)
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    extraction: InvoiceExtraction | None = None
    validation: ValidationResult | None = None
    telemetry: ModelTelemetry | None = None
    error_message: str | None = None
    reviewer_notes: str | None = None
    reviewed_at: str | None = None
