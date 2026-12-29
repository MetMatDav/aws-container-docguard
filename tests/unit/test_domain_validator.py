"""Unit tests for shared domain models, LLM JSON parsing, validator, and state machine."""

from __future__ import annotations

from decimal import Decimal

import pytest

from services.shared import (
    InvalidStateTransitionError,
    InvoiceExtraction,
    JobStatus,
    LineItem,
    assert_transition,
    can_transition,
    parse_llm_invoice_json,
    strip_markdown_fences,
    validate_invoice,
)


def test_strip_markdown_fences_handles_fenced_and_plain_json() -> None:
    fenced = '```json\n{"invoice_number": "INV-1", "total": 10.00}\n```'
    assert strip_markdown_fences(fenced) == '{"invoice_number": "INV-1", "total": 10.00}'

    plain = '{"invoice_number": "INV-2"}'
    assert strip_markdown_fences(plain) == plain


def test_parse_llm_invoice_json_preserves_decimal_precision_from_numbers_and_strings() -> None:
    raw = """```json
    {
      "invoice_number": "INV-SCN-7319",
      "vendor": "Andes Logistics Corp",
      "currency": "usd",
      "subtotal": "USD 1,801.00",
      "tax": "EUR 144.08",
      "total": "$1,945.08"
    }
    ```"""
    extraction, findings = parse_llm_invoice_json(raw)
    assert findings == []
    assert extraction.invoice_number == "INV-SCN-7319"
    assert extraction.currency == "USD"
    assert extraction.subtotal == Decimal("1801.00")
    assert extraction.tax == Decimal("144.08")
    assert extraction.total == Decimal("1945.08")


def test_validate_invoice_approves_clean_invoice_with_line_items() -> None:
    extraction = InvoiceExtraction(
        invoice_number="INV-1001",
        vendor="Northwind Supplies LLC",
        currency="USD",
        subtotal=Decimal("120.00"),
        tax=Decimal("18.00"),
        total=Decimal("138.00"),
        line_items=[
            LineItem(
                description="Widget A",
                quantity=Decimal("2"),
                unit_price=Decimal("40.00"),
                amount=Decimal("80.00"),
            ),
            LineItem(
                description="Widget B",
                quantity=Decimal("1"),
                unit_price=Decimal("40.00"),
                amount=Decimal("40.00"),
            ),
        ],
    )
    result = validate_invoice(extraction)
    assert result.passed is True
    assert result.decision == JobStatus.APPROVED_AUTO
    assert result.findings == []


def test_validate_invoice_flags_arithmetic_mismatch_beyond_tolerance() -> None:
    extraction = InvoiceExtraction(
        invoice_number="INV-1002",
        vendor="Northwind Supplies LLC",
        subtotal=Decimal("100.00"),
        tax=Decimal("15.00"),
        total=Decimal("120.00"),
    )
    result = validate_invoice(extraction)
    assert result.passed is False
    assert result.decision == JobStatus.NEEDS_REVIEW
    codes = {f.code for f in result.findings}
    assert "TOTAL_MATH_MISMATCH" in codes


def test_validate_invoice_flags_line_item_subtotal_mismatch() -> None:
    extraction = InvoiceExtraction(
        invoice_number="INV-1003",
        vendor="Northwind Supplies LLC",
        subtotal=Decimal("100.00"),
        tax=Decimal("10.00"),
        total=Decimal("110.00"),
        line_items=[
            LineItem(
                description="Consulting",
                quantity=Decimal("1"),
                unit_price=Decimal("80.00"),
                amount=Decimal("80.00"),
            )
        ],
    )
    result = validate_invoice(extraction)
    assert result.decision == JobStatus.NEEDS_REVIEW
    assert "LINE_ITEMS_SUBTOTAL_MISMATCH" in {f.code for f in result.findings}


def test_validate_invoice_flags_high_value_invoice() -> None:
    extraction = InvoiceExtraction(
        invoice_number="INV-BIG-1",
        vendor="Enterprise Hardware Inc",
        subtotal=Decimal("12000.00"),
        tax=Decimal("1200.00"),
        total=Decimal("13200.00"),
    )
    result = validate_invoice(extraction)
    assert result.decision == JobStatus.NEEDS_REVIEW
    assert "EXCEEDS_AUTO_APPROVE_LIMIT" in {f.code for f in result.findings}


def test_state_machine_enforces_actor_boundaries() -> None:
    assert can_transition(JobStatus.QUEUED, JobStatus.PROCESSING, actor="worker")
    assert can_transition(JobStatus.PROCESSING, JobStatus.APPROVED_AUTO, actor="worker")
    assert can_transition(JobStatus.PROCESSING, JobStatus.NEEDS_REVIEW, actor="worker")
    # Spot interruption release back to queue
    assert can_transition(JobStatus.PROCESSING, JobStatus.QUEUED, actor="worker")
    # Human review decisions
    assert can_transition(JobStatus.NEEDS_REVIEW, JobStatus.APPROVED_HUMAN, actor="human")
    assert can_transition(JobStatus.NEEDS_REVIEW, JobStatus.REJECTED, actor="human")

    # Worker MUST NEVER approve/reject as human
    with pytest.raises(InvalidStateTransitionError):
        assert_transition(JobStatus.NEEDS_REVIEW, JobStatus.APPROVED_HUMAN, actor="worker")

    # Human decisions are terminal
    with pytest.raises(InvalidStateTransitionError):
        assert_transition(JobStatus.APPROVED_HUMAN, JobStatus.PROCESSING, actor="worker")
    with pytest.raises(InvalidStateTransitionError):
        assert_transition(JobStatus.REJECTED, JobStatus.APPROVED_HUMAN, actor="human")
