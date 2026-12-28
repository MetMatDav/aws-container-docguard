"""Hypothesis property-based tests for financial and state-machine invariants."""

from __future__ import annotations

from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from services.shared import (
    HUMAN_ONLY_TARGET_STATES,
    InvoiceExtraction,
    JobStatus,
    can_transition,
    validate_invoice,
)

cents = st.integers(min_value=1, max_value=400_000).map(lambda n: Decimal(n) / Decimal("100"))
non_neg_cents = st.integers(min_value=0, max_value=200_000).map(
    lambda n: Decimal(n) / Decimal("100")
)
tamper_deltas = st.integers(min_value=2, max_value=50_000).map(
    lambda n: Decimal(n) / Decimal("100")
)


@given(subtotal=cents, tax=non_neg_cents)
def test_property_clean_arithmetic_within_cap_always_auto_approves(
    subtotal: Decimal,
    tax: Decimal,
) -> None:
    total = subtotal + tax
    extraction = InvoiceExtraction(
        invoice_number="INV-PROP-1",
        vendor="Hypothesis Vendor LLC",
        currency="USD",
        subtotal=subtotal,
        tax=tax,
        total=total,
    )
    result = validate_invoice(extraction, max_auto_approve_total=Decimal("10000.00"))
    if total <= Decimal("10000.00"):
        assert result.passed is True
        assert result.decision == JobStatus.APPROVED_AUTO
    else:
        assert result.passed is False
        assert result.decision == JobStatus.NEEDS_REVIEW


@given(subtotal=cents, tax=non_neg_cents, delta=tamper_deltas, sign=st.sampled_from([-1, 1]))
def test_property_mismatched_total_never_auto_approves(
    subtotal: Decimal,
    tax: Decimal,
    delta: Decimal,
    sign: int,
) -> None:
    tampered_total = subtotal + tax + (delta * sign)
    extraction = InvoiceExtraction(
        invoice_number="INV-PROP-2",
        vendor="Hypothesis Vendor LLC",
        currency="USD",
        subtotal=subtotal,
        tax=tax,
        total=tampered_total,
    )
    result = validate_invoice(extraction)
    assert result.passed is False
    assert result.decision == JobStatus.NEEDS_REVIEW


@given(
    current=st.sampled_from(list(JobStatus)),
    target=st.sampled_from(list(HUMAN_ONLY_TARGET_STATES)),
)
def test_property_worker_can_never_transition_to_human_decision_states(
    current: JobStatus,
    target: JobStatus,
) -> None:
    assert can_transition(current, target, actor="worker") is False


@given(
    terminal=st.sampled_from(
        [JobStatus.APPROVED_AUTO, JobStatus.APPROVED_HUMAN, JobStatus.REJECTED]
    ),
    target=st.sampled_from(list(JobStatus)),
    actor=st.sampled_from(["api", "worker", "human"]),
)
def test_property_terminal_states_are_irreversible(
    terminal: JobStatus,
    target: JobStatus,
    actor: str,
) -> None:
    assert can_transition(terminal, target, actor=actor) is False  # type: ignore[arg-type]
