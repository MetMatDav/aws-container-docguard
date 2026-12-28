"""FastAPI ingestion, status, minimal static UI, and human-review service."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, File, HTTPException, Query, UploadFile, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from services.api.pdf_guard import PdfValidationError, validate_pdf_upload
from services.shared.models import (
    DEFAULT_MAX_PDF_BYTES,
    DEFAULT_MAX_PDF_PAGES,
    JobRecord,
    JobStatus,
)
from services.shared.storage import (
    BlobStore,
    JobConflictError,
    JobNotFoundError,
    JobQueue,
    JobStore,
    RuntimeSettings,
    build_aws_backends,
)

STATIC_INDEX_PATH = Path(__file__).resolve().parent / "static" / "index.html"


class ReviewRequest(BaseModel):
    decision: Literal[JobStatus.APPROVED_HUMAN, JobStatus.REJECTED]
    notes: str | None = Field(default=None, max_length=1000)


class _BackendContainer:
    """Lazy backend holder so unit tests can inject fakes without AWS credentials."""

    def __init__(
        self,
        store: JobStore | None = None,
        blobs: BlobStore | None = None,
        queue: JobQueue | None = None,
    ) -> None:
        self._store = store
        self._blobs = blobs
        self._queue = queue

    def resolve(self) -> tuple[JobStore, BlobStore, JobQueue]:
        if self._store is None or self._blobs is None or self._queue is None:
            store, blobs, queue = build_aws_backends()
            self._store = self._store or store
            self._blobs = self._blobs or blobs
            self._queue = self._queue or queue
        return self._store, self._blobs, self._queue


def create_app(
    *,
    store: JobStore | None = None,
    blobs: BlobStore | None = None,
    queue: JobQueue | None = None,
    max_pdf_bytes: int | None = None,
    max_pdf_pages: int | None = None,
) -> FastAPI:
    settings = RuntimeSettings.from_env()
    effective_max_bytes = (
        max_pdf_bytes if max_pdf_bytes is not None else settings.max_pdf_bytes
    ) or DEFAULT_MAX_PDF_BYTES
    effective_max_pages = (
        max_pdf_pages if max_pdf_pages is not None else settings.max_pdf_pages
    ) or DEFAULT_MAX_PDF_PAGES

    backends = _BackendContainer(store=store, blobs=blobs, queue=queue)
    index_html = STATIC_INDEX_PATH.read_text(encoding="utf-8")

    app = FastAPI(
        title="aws-container-docguard API",
        version="0.1.0",
    )

    @app.get("/", response_class=HTMLResponse)
    def root_ui() -> HTMLResponse:
        return HTMLResponse(content=index_html)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "service": "docguard-api"}

    @app.post("/jobs", response_model=JobRecord, status_code=status.HTTP_202_ACCEPTED)
    async def create_job(file: Annotated[UploadFile, File(...)]) -> JobRecord:
        # Read at most max_pdf_bytes + 1 byte to avoid loading huge payloads into RAM.
        payload = await file.read(effective_max_bytes + 1)
        try:
            verified = validate_pdf_upload(
                payload,
                file.filename,
                max_bytes=effective_max_bytes,
                max_pages=effective_max_pages,
            )
        except PdfValidationError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

        job_store, blob_store, job_queue = backends.resolve()
        job_id = str(uuid.uuid4())
        s3_key = f"uploads/{job_id}/{verified.filename}"

        job = JobRecord(
            job_id=job_id,
            status=JobStatus.QUEUED,
            filename=verified.filename,
            s3_key=s3_key,
            sha256=verified.sha256,
            size_bytes=verified.size_bytes,
            page_count=verified.page_count,
        )

        # Write PDF -> DynamoDB QUEUED -> SQS message so worker always sees object & record.
        blob_store.put_pdf(s3_key, payload)
        job_store.create_job(job)
        job_queue.enqueue_job(job_id)
        return job

    @app.get("/jobs", response_model=list[JobRecord])
    def list_jobs(
        job_status: Annotated[JobStatus | None, Query(alias="status")] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> list[JobRecord]:
        job_store, _, _ = backends.resolve()
        return job_store.list_jobs(status=job_status, limit=limit)

    @app.get("/jobs/{job_id}", response_model=JobRecord)
    def get_job(job_id: str) -> JobRecord:
        job_store, _, _ = backends.resolve()
        job = job_store.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
        return job

    @app.post("/jobs/{job_id}/review", response_model=JobRecord)
    def review_job(job_id: str, body: ReviewRequest) -> JobRecord:
        job_store, _, _ = backends.resolve()
        try:
            return job_store.record_human_review(
                job_id,
                decision=body.decision,
                reviewer_notes=body.notes,
            )
        except JobNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except JobConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    return app


app = create_app()
