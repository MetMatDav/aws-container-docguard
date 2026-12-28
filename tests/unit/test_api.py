"""Unit tests for the FastAPI ingestion, listing, UI, and human review endpoints."""

from __future__ import annotations

import io
from decimal import Decimal

from fastapi.testclient import TestClient
from pypdf import PdfWriter

from services.api.main import create_app
from services.shared import (
    InvoiceExtraction,
    JobStatus,
    ValidationFinding,
    ValidationResult,
)
from services.shared.storage import InMemoryBlobStore, InMemoryJobQueue, InMemoryJobStore


def _make_valid_pdf(num_pages: int = 1) -> bytes:
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _build_test_client() -> tuple[
    TestClient, InMemoryJobStore, InMemoryBlobStore, InMemoryJobQueue
]:
    store = InMemoryJobStore()
    blobs = InMemoryBlobStore()
    queue = InMemoryJobQueue()
    app = create_app(store=store, blobs=blobs, queue=queue)
    return TestClient(app), store, blobs, queue


def test_healthz_and_static_ui() -> None:
    client, _, _, _ = _build_test_client()
    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "service": "docguard-api"}

    ui = client.get("/")
    assert ui.status_code == 200
    assert "aws-container-docguard" in ui.text


def test_upload_valid_pdf_creates_s3_ddb_and_sqs_entries() -> None:
    client, store, blobs, queue = _build_test_client()
    pdf_bytes = _make_valid_pdf(num_pages=2)

    resp = client.post(
        "/jobs",
        files={"file": ("invoice-2026.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 202
    data = resp.json()
    job_id = data["job_id"]
    assert data["status"] == "QUEUED"
    assert data["filename"] == "invoice-2026.pdf"
    assert data["page_count"] == 2
    assert data["size_bytes"] == len(pdf_bytes)

    assert data["s3_key"] in blobs.objects
    assert blobs.objects[data["s3_key"]] == pdf_bytes
    assert store.get_job(job_id) is not None
    assert len(queue.messages) == 1

    fetched = client.get(f"/jobs/{job_id}")
    assert fetched.status_code == 200
    assert fetched.json()["job_id"] == job_id

    listed = client.get("/jobs?status=QUEUED")
    assert listed.status_code == 200
    assert len(listed.json()) == 1


def test_human_review_transitions_needs_review_and_rejects_invalid_state() -> None:
    client, store, _, _ = _build_test_client()
    pdf_bytes = _make_valid_pdf(num_pages=1)
    job_id = client.post(
        "/jobs",
        files={"file": ("inv.pdf", pdf_bytes, "application/pdf")},
    ).json()["job_id"]

    # Cannot review a QUEUED job directly -> 409 Conflict
    early = client.post(f"/jobs/{job_id}/review", json={"decision": "APPROVED_HUMAN"})
    assert early.status_code == 409

    # Move job through worker lifecycle into NEEDS_REVIEW
    assert store.transition_to_processing(job_id) is True
    store.record_worker_result(
        job_id,
        status=JobStatus.NEEDS_REVIEW,
        extraction=InvoiceExtraction(
            invoice_number="INV-9",
            vendor="Vendor X",
            subtotal=Decimal("100.00"),
            tax=Decimal("10.00"),
            total=Decimal("120.00"),
        ),
        validation=ValidationResult(
            decision=JobStatus.NEEDS_REVIEW,
            passed=False,
            findings=[
                ValidationFinding(
                    code="TOTAL_MATH_MISMATCH",
                    severity="ERROR",
                    message="math mismatch",
                )
            ],
        ),
    )

    reviewed = client.post(
        f"/jobs/{job_id}/review",
        json={"decision": "APPROVED_HUMAN", "notes": "Verified manual credit memo"},
    )
    assert reviewed.status_code == 200
    body = reviewed.json()
    assert body["status"] == "APPROVED_HUMAN"
    assert body["reviewer_notes"] == "Verified manual credit memo"
    assert body["reviewed_at"] is not None

    # Second review attempt on terminal APPROVED_HUMAN -> 409 Conflict
    repeat = client.post(f"/jobs/{job_id}/review", json={"decision": "REJECTED"})
    assert repeat.status_code == 409


def test_get_and_review_missing_job_return_404() -> None:
    client, _, _, _ = _build_test_client()
    assert client.get("/jobs/does-not-exist").status_code == 404
    assert (
        client.post("/jobs/does-not-exist/review", json={"decision": "REJECTED"}).status_code == 404
    )
