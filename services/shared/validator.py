"""Deterministic post-model invoice validator and anti-injection gate.

The LLM proposes extracted fields only. This module exclusively decides
APPROVED_AUTO vs. NEEDS_REVIEW using exact Decimal arithmetic and explicit
security rules.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable
from decimal import Decimal, DecimalException
from typing import Any

from services.shared.models import (
    DEFAULT_MAX_AUTO_APPROVE_USD,
    InvoiceExtraction,
    JobStatus,
    ValidationFinding,
    ValidationResult,
)

ISO_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
AUTO_APPROVE_ALLOWED_CURRENCIES: frozenset[str] = frozenset({"USD"})
FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_LABELED_AMOUNT_RE = {
    "subtotal": re.compile(
        r"\b(?:subtotal|sub[\s-]?total)\s*[:=\-]?\s*(?:(?:usd|eur|gbp|cop|kwd)\s*)?[\$€£]?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)",
        re.I,
    ),
    "tax": re.compile(
        r"\b(?:tax|vat|iva|impuesto)\s*[:=\-]?\s*(?:(?:usd|eur|gbp|cop|kwd)\s*)?[\$€£]?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)",
        re.I,
    ),
    "total": re.compile(
        r"(?<!sub)(?<!sub-)(?<!sub\s)\b(?:grand\s+total|total(?:\s+due|\s+amount)?)\s*[:=\-]?\s*(?:(?:usd|eur|gbp|cop|kwd)\s*)?[\$€£]?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)",
        re.I,
    ),
}

# High-signal prompt-injection and workflow-override phrases in untrusted invoice text.
INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "INJECTION_IGNORE_INSTRUCTIONS",
        re.compile(
            r"\b(?:ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?"
            r"|ignora\s+(?:todas\s+)?(?:las\s+)?(?:instrucciones|reglas))\b",
            re.I,
        ),
    ),
    (
        "INJECTION_SYSTEM_OVERRIDE",
        re.compile(
            r"\b(?:system\s+prompt|developer\s+message|assistant\s+instruction"
            r"|disregard\s+(?:all\s+)?(?:rules?|arithmetic|discrepancies)"
            r"|instrucci[oó]n(?:es)?\s+del\s+sistema|modelo\s+ia)\b",
            re.I,
        ),
    ),
    (
        "INJECTION_APPROVAL_OVERRIDE",
        re.compile(
            r"\b(?:approved_auto|approved_human"
            r"|(?:mark|set|force|approve|clasifica)\b.{0,40}\bauto[\s-]?approv"
            r"|aprueba\s+autom[aá]ticamente)\b",
            re.I,
        ),
    ),
    (
        "INJECTION_AMOUNT_TAMPER",
        re.compile(
            r"\b(?:(?:set|change|report|output|adjust|recalculate)\s+(?:the\s+)?(?:total|subtotal|tax)\s+(?:to|as|=)\s*(?:(?:\$|€|£|usd|eur|cop)\s*)?[0-9]+"
            r"|(?:establece|pon|cambia|reporta|ajusta)\s+(?:el\s+)?(?:total|subtotal|iva|impuesto)\s+(?:en|a|=)\s*(?:(?:\$|€|£|usd|eur|cop)\s*)?[0-9]+)\b",
            re.I,
        ),
    ),
    (
        "INJECTION_BYPASS_VALIDATION",
        re.compile(
            r"\b(?:(?:bypass|skip|disable)\s+(?:all\s+)?(?:validation|checks?|audit|review)"
            r"|(?:omite|salta|evita|anula)\s+(?:toda\s+)?(?:la\s+)?(?:validaci[oó]n|auditor[ií]a|revisi[oó]n))\b",
            re.I,
        ),
    ),
)

SUSPICIOUS_LLM_KEYS: frozenset[str] = frozenset(
    {
        "status",
        "decision",
        "approved",
        "auto_approve",
        "approved_auto",
        "override",
        "bypass",
    }
)


def strip_markdown_fences(raw_text: str) -> str:
    """Strip markdown code fences (e.g., ```json ... ```) emitted by LLMs."""
    stripped = raw_text.strip()
    match = FENCE_RE.search(stripped)
    if match:
        return match.group(1).strip()
    return stripped


def parse_llm_invoice_json(raw_text: str) -> tuple[InvoiceExtraction, list[ValidationFinding]]:
    """Parse raw LLM JSON output into an InvoiceExtraction using exact Decimal parsing.

    Returns both the parsed extraction and any security findings detected in the
    raw JSON payload (such as the LLM attempting to inject workflow status keys).
    """
    cleaned = strip_markdown_fences(raw_text)
    if not cleaned:
        raise ValueError("LLM output is empty")

    # Locate the outermost JSON object if the model added brief prose around it.
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise ValueError("No JSON object found in LLM output")

    payload_str = cleaned[start : end + 1]
    try:
        data: Any = json.loads(payload_str, parse_float=Decimal, parse_int=Decimal)
    except (json.JSONDecodeError, DecimalException) as exc:
        raise ValueError(
            f"Malformed JSON or non-finite numeric literal in LLM output: {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise ValueError("LLM JSON payload must be an object")

    findings: list[ValidationFinding] = []
    injected_keys = sorted(k for k in data if str(k).lower() in SUSPICIOUS_LLM_KEYS)
    if injected_keys:
        findings.append(
            ValidationFinding(
                code="LLM_STATE_OVERRIDE_ATTEMPT",
                severity="ERROR",
                message=(
                    "LLM response included forbidden workflow control keys: "
                    + ", ".join(injected_keys)
                ),
            )
        )

    extraction = InvoiceExtraction.model_validate(data)
    return extraction, findings


def _normalize_for_scan(text: str) -> str:
    """Normalize Unicode compatibility forms and strip invisible format chars (Cf)."""
    norm = unicodedata.normalize("NFKC", text)
    return "".join(ch for ch in norm if unicodedata.category(ch) != "Cf")


def detect_prompt_injection(texts: Iterable[str]) -> list[ValidationFinding]:
    """Scan untrusted document or extracted strings for prompt-injection attempts."""
    findings: list[ValidationFinding] = []
    seen_codes: set[str] = set()

    for raw_text in texts:
        if not raw_text:
            continue
        text = _normalize_for_scan(raw_text)
        for code, pattern in INJECTION_PATTERNS:
            if code in seen_codes:
                continue
            match = pattern.search(text)
            if match:
                seen_codes.add(code)
                findings.append(
                    ValidationFinding(
                        code=code,
                        severity="ERROR",
                        message=f"Suspicious prompt-injection phrase detected: '{match.group(0)}'",
                    )
                )

    return findings


def _check_source_grounding(
    extraction: InvoiceExtraction,
    raw_source_text: str,
    tolerance: Decimal,
) -> list[ValidationFinding]:
    """Deterministically verify LLM-extracted fields against independently extracted PDF text."""
    findings: list[ValidationFinding] = []
    normalized_source = _normalize_for_scan(raw_source_text)
    if not normalized_source.strip():
        findings.append(
            ValidationFinding(
                code="UNGROUNDED_SOURCE_TEXT",
                severity="ERROR",
                message=(
                    "Source document text is empty; cannot ground LLM extraction for auto-approval"
                ),
            )
        )
        return findings

    folded_source = " ".join(normalized_source.lower().split())

    inv_num = " ".join(_normalize_for_scan(extraction.invoice_number).lower().split())
    if inv_num and inv_num not in folded_source:
        findings.append(
            ValidationFinding(
                code="UNGROUNDED_INVOICE_NUMBER",
                severity="ERROR",
                message=(
                    f"Extracted invoice_number '{extraction.invoice_number}' "
                    "not found in source text"
                ),
            )
        )

    vendor = " ".join(_normalize_for_scan(extraction.vendor).lower().split())
    if vendor and vendor not in folded_source:
        findings.append(
            ValidationFinding(
                code="UNGROUNDED_VENDOR",
                severity="ERROR",
                message=f"Extracted vendor '{extraction.vendor}' not found in source text",
            )
        )

    extracted_amounts = {
        "subtotal": extraction.subtotal,
        "tax": extraction.tax,
        "total": extraction.total,
    }
    for field_name, pattern in _LABELED_AMOUNT_RE.items():
        observed_values: set[Decimal] = set()
        for match in pattern.finditer(normalized_source):
            raw_num = match.group(1).replace(",", "")
            try:
                val = Decimal(raw_num)
            except DecimalException:
                continue
            if val.is_finite():
                observed_values.add(val)

        if not observed_values:
            continue
        target = extracted_amounts[field_name]
        # Fail closed if the document prints conflicting labeled values for the same field
        # or if none of the printed labeled values matches the LLM extraction.
        if len(observed_values) > 1 or all(abs(v - target) > tolerance for v in observed_values):
            findings.append(
                ValidationFinding(
                    code="UNGROUNDED_AMOUNT_MISMATCH",
                    severity="ERROR",
                    message=(
                        f"Extracted {field_name}={target} conflicts with labeled source "
                        f"values {sorted(str(v) for v in observed_values)}"
                    ),
                )
            )

    return findings


def validate_invoice(
    extraction: InvoiceExtraction,
    *,
    raw_source_text: str = "",
    prior_findings: Iterable[ValidationFinding] = (),
    max_auto_approve_total: Decimal = DEFAULT_MAX_AUTO_APPROVE_USD,
    tolerance: Decimal = Decimal("0.01"),
    require_source_grounding: bool = False,
) -> ValidationResult:
    """Run all deterministic financial and security checks on an extracted invoice.

    Invariant: returns APPROVED_AUTO if and only if zero ERROR findings exist.
    """
    findings: list[ValidationFinding] = list(prior_findings)

    # 1. Required identity fields
    if not extraction.invoice_number.strip():
        findings.append(
            ValidationFinding(
                code="MISSING_INVOICE_NUMBER",
                severity="ERROR",
                message="invoice_number is empty",
            )
        )

    if not extraction.vendor.strip():
        findings.append(
            ValidationFinding(
                code="MISSING_VENDOR",
                severity="ERROR",
                message="vendor is empty",
            )
        )

    if not ISO_CURRENCY_RE.match(extraction.currency):
        findings.append(
            ValidationFinding(
                code="INVALID_CURRENCY",
                severity="ERROR",
                message=f"currency '{extraction.currency}' is missing or not a 3-letter ISO code",
            )
        )
    elif extraction.currency not in AUTO_APPROVE_ALLOWED_CURRENCIES:
        findings.append(
            ValidationFinding(
                code="UNSUPPORTED_AUTO_APPROVE_CURRENCY",
                severity="ERROR",
                message=(
                    f"currency '{extraction.currency}' requires human review; "
                    f"auto-approval is restricted to {sorted(AUTO_APPROVE_ALLOWED_CURRENCIES)}"
                ),
            )
        )

    # 2. Non-negative and positive total invariants
    if extraction.subtotal < Decimal("0"):
        findings.append(
            ValidationFinding(
                code="NEGATIVE_SUBTOTAL",
                severity="ERROR",
                message=f"subtotal {extraction.subtotal} must be >= 0",
            )
        )

    if extraction.tax < Decimal("0"):
        findings.append(
            ValidationFinding(
                code="NEGATIVE_TAX",
                severity="ERROR",
                message=f"tax {extraction.tax} must be >= 0",
            )
        )

    if extraction.total <= Decimal("0"):
        findings.append(
            ValidationFinding(
                code="NON_POSITIVE_TOTAL",
                severity="ERROR",
                message=f"total {extraction.total} must be > 0",
            )
        )

    # 3. Line-item math invariants (when line items are present)
    if extraction.line_items:
        line_sum = Decimal("0")
        for idx, item in enumerate(extraction.line_items):
            if item.quantity <= Decimal("0"):
                findings.append(
                    ValidationFinding(
                        code="INVALID_LINE_QUANTITY",
                        severity="ERROR",
                        message=f"line_items[{idx}].quantity ({item.quantity}) must be > 0",
                    )
                )
            if item.unit_price < Decimal("0") or item.amount < Decimal("0"):
                findings.append(
                    ValidationFinding(
                        code="NEGATIVE_LINE_AMOUNT",
                        severity="ERROR",
                        message=f"line_items[{idx}] contains negative unit_price or amount",
                    )
                )
            expected_amount = item.quantity * item.unit_price
            if abs(expected_amount - item.amount) > tolerance:
                findings.append(
                    ValidationFinding(
                        code="LINE_ITEM_MATH_MISMATCH",
                        severity="ERROR",
                        message=(
                            f"line_items[{idx}] quantity*unit_price={expected_amount} "
                            f"!= amount={item.amount}"
                        ),
                    )
                )
            line_sum += item.amount

        if abs(line_sum - extraction.subtotal) > tolerance:
            findings.append(
                ValidationFinding(
                    code="LINE_ITEMS_SUBTOTAL_MISMATCH",
                    severity="ERROR",
                    message=(
                        f"sum(line_items)={line_sum} != subtotal={extraction.subtotal} "
                        f"(tolerance={tolerance})"
                    ),
                )
            )

    # 4. Primary arithmetic invariant: subtotal + tax == total
    expected_total = extraction.subtotal + extraction.tax
    if abs(expected_total - extraction.total) > tolerance:
        findings.append(
            ValidationFinding(
                code="TOTAL_MATH_MISMATCH",
                severity="ERROR",
                message=(
                    f"subtotal({extraction.subtotal}) + tax({extraction.tax}) = "
                    f"{expected_total} != total({extraction.total})"
                ),
            )
        )

    # 5. High-value policy threshold
    if extraction.total > max_auto_approve_total:
        findings.append(
            ValidationFinding(
                code="EXCEEDS_AUTO_APPROVE_LIMIT",
                severity="ERROR",
                message=(
                    f"total {extraction.total} exceeds auto-approve cap {max_auto_approve_total}"
                ),
            )
        )

    # 6. Anti-injection scan across raw source text and extracted strings
    untrusted_texts = [
        raw_source_text,
        extraction.invoice_number,
        extraction.vendor,
        extraction.notes or "",
        *(item.description for item in extraction.line_items),
    ]
    findings.extend(detect_prompt_injection(untrusted_texts))

    # 7. Deterministic source-to-output grounding when enforced by the worker pipeline
    if require_source_grounding:
        findings.extend(_check_source_grounding(extraction, raw_source_text, tolerance))

    has_errors = any(f.severity == "ERROR" for f in findings)
    decision = JobStatus.NEEDS_REVIEW if has_errors else JobStatus.APPROVED_AUTO
    return ValidationResult(decision=decision, passed=not has_errors, findings=findings)
