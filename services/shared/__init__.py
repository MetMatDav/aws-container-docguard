"""Shared domain models, state machine, and deterministic validator."""

from services.shared.models import (
    DEFAULT_MAX_AUTO_APPROVE_USD,
    DEFAULT_MAX_PDF_BYTES,
    DEFAULT_MAX_PDF_PAGES,
    ExtractionRoute,
    InvoiceExtraction,
    JobRecord,
    JobStatus,
    LineItem,
    ModelTelemetry,
    ValidationFinding,
    ValidationResult,
)
from services.shared.state_machine import (
    ALLOWED_TRANSITIONS,
    AUTOMATED_TARGET_STATES,
    HUMAN_ONLY_TARGET_STATES,
    InvalidStateTransitionError,
    assert_transition,
    can_transition,
)
from services.shared.validator import (
    detect_prompt_injection,
    parse_llm_invoice_json,
    strip_markdown_fences,
    validate_invoice,
)

__all__ = [
    "ALLOWED_TRANSITIONS",
    "AUTOMATED_TARGET_STATES",
    "DEFAULT_MAX_AUTO_APPROVE_USD",
    "DEFAULT_MAX_PDF_BYTES",
    "DEFAULT_MAX_PDF_PAGES",
    "ExtractionRoute",
    "HUMAN_ONLY_TARGET_STATES",
    "InvalidStateTransitionError",
    "InvoiceExtraction",
    "JobRecord",
    "JobStatus",
    "LineItem",
    "ModelTelemetry",
    "ValidationFinding",
    "ValidationResult",
    "assert_transition",
    "can_transition",
    "detect_prompt_injection",
    "parse_llm_invoice_json",
    "strip_markdown_fences",
    "validate_invoice",
]
