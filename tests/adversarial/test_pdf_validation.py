"""Adversarial pre-AI PDF ingestion tests pinning failure mode #1."""

from __future__ import annotations

import io

from fastapi.testclient import TestClient
from pypdf import PdfWriter

from services.api.main import create_app
from services.api.pdf_guard import sanitize_filename
from services.shared.storage import InMemoryBlobStore, InMemoryJobQueue, InMemoryJobStore


def _make_pdf_with_pages(num_pages: int) -> bytes:
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _client_and_backends(
    *,
    max_pdf_bytes: int = 4_718_592,
    max_pdf_pages: int = 20,
) -> tuple[TestClient, InMemoryJobStore, InMemoryBlobStore, InMemoryJobQueue]:
    store = InMemoryJobStore()
    blobs = InMemoryBlobStore()
    queue = InMemoryJobQueue()
    app = create_app(
        store=store,
        blobs=blobs,
        queue=queue,
        max_pdf_bytes=max_pdf_bytes,
        max_pdf_pages=max_pdf_pages,
    )
    return TestClient(app), store, blobs, queue


def test_spoofed_non_pdf_file_rejected_before_touching_s3_ddb_sqs() -> None:
    client, store, blobs, queue = _client_and_backends()
    spoofed = b"<html><script>alert('xss')</script></html>"

    resp = client.post(
        "/jobs",
        files={"file": ("fake-invoice.pdf", spoofed, "application/pdf")},
    )
    assert resp.status_code == 400
    assert "magic bytes" in resp.json()["detail"].lower()
    assert blobs.objects == {}
    assert store.jobs == {}
    assert queue.messages == []


def test_corrupted_pdf_with_valid_header_rejected_before_storage() -> None:
    client, store, blobs, queue = _client_and_backends()
    corrupted = b"%PDF-1.7\nnot-a-real-xref-table-corrupted-bytes"

    resp = client.post(
        "/jobs",
        files={"file": ("corrupt.pdf", corrupted, "application/pdf")},
    )
    assert resp.status_code == 400
    assert blobs.objects == {}
    assert store.jobs == {}
    assert queue.messages == []


def test_empty_upload_rejected_with_400() -> None:
    client, store, blobs, queue = _client_and_backends()
    resp = client.post("/jobs", files={"file": ("empty.pdf", b"", "application/pdf")})
    assert resp.status_code == 400
    assert blobs.objects == {}
    assert store.jobs == {}
    assert queue.messages == []


def test_oversized_pdf_rejected_with_413_before_storage() -> None:
    client, store, blobs, queue = _client_and_backends(max_pdf_bytes=1024)
    pdf = _make_pdf_with_pages(1)
    # Pad valid PDF beyond 1024 bytes
    oversized = pdf + (b"\n%padding" * 200)
    assert len(oversized) > 1024

    resp = client.post(
        "/jobs",
        files={"file": ("huge.pdf", oversized, "application/pdf")},
    )
    assert resp.status_code == 413
    assert blobs.objects == {}
    assert store.jobs == {}
    assert queue.messages == []


def test_excessive_page_count_rejected_with_400() -> None:
    client, store, blobs, queue = _client_and_backends(max_pdf_pages=5)
    too_many_pages = _make_pdf_with_pages(6)

    resp = client.post(
        "/jobs",
        files={"file": ("bomb.pdf", too_many_pages, "application/pdf")},
    )
    assert resp.status_code == 400
    assert "exceeding the limit of 5" in resp.json()["detail"]
    assert blobs.objects == {}
    assert store.jobs == {}
    assert queue.messages == []


def test_path_traversal_filename_is_sanitized() -> None:
    assert sanitize_filename("../../etc/passwd") == "passwd.pdf"
    assert sanitize_filename(r"..\..\..\windows\system32\evil.exe") == "evil.exe.pdf"
    assert sanitize_filename("   ") == "document.pdf"

    client, _, blobs, _ = _client_and_backends()
    pdf = _make_pdf_with_pages(1)
    resp = client.post(
        "/jobs",
        files={"file": ("../../secret/invoice.pdf", pdf, "application/pdf")},
    )
    assert resp.status_code == 202
    body = resp.json()
    assert body["filename"] == "invoice.pdf"
    assert ".." not in body["s3_key"]
    assert body["s3_key"].startswith(f"uploads/{body['job_id']}/invoice.pdf")
    assert body["s3_key"] in blobs.objects
