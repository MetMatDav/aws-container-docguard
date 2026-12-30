"""FastAPI ingestion, status, minimal static UI, and human-review service."""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Annotated, Literal

from fastapi import (
    Depends,
    FastAPI,
    File,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from services.api.auth import (
    ROLE_REVIEWER,
    ROLE_UPLOADER,
    TokenVerifier,
    VerifiedPrincipal,
    build_auth_verifier_from_env,
)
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
logger = logging.getLogger("docguard.api")
MULTIPART_OVERHEAD_BYTES = 65_536
REVIEW_MAX_BODY_BYTES = 16_384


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
    require_auth: bool | None = None,
    auth_verifier: TokenVerifier | None = None,
) -> FastAPI:
    settings = RuntimeSettings.from_env()
    effective_max_bytes = (
        max_pdf_bytes if max_pdf_bytes is not None else settings.max_pdf_bytes
    ) or DEFAULT_MAX_PDF_BYTES
    effective_max_pages = (
        max_pdf_pages if max_pdf_pages is not None else settings.max_pdf_pages
    ) or DEFAULT_MAX_PDF_PAGES

    if require_auth is None and auth_verifier is None:
        auth_enabled, effective_verifier = build_auth_verifier_from_env()
    elif auth_verifier is not None:
        auth_enabled = True if require_auth is None else require_auth
        effective_verifier = auth_verifier
    else:
        auth_enabled = bool(require_auth)
        effective_verifier = None
        if auth_enabled:
            raise RuntimeError("require_auth=True requires a configured auth_verifier")

    backends = _BackendContainer(store=store, blobs=blobs, queue=queue)
    index_html = STATIC_INDEX_PATH.read_text(encoding="utf-8")

    app = FastAPI(
        title="aws-container-docguard API",
        version="0.1.0",
        max_body_size=effective_max_bytes + MULTIPART_OVERHEAD_BYTES,
        form_limits={"max_files": 1, "max_fields": 0, "max_part_size": 4096},
    )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next: object) -> Response:
        response: Response = await call_next(request)  # type: ignore[operator]
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'",
        )
        return response

    def _require_authenticated(
        authorization: str | None = Header(default=None),
    ) -> VerifiedPrincipal | None:
        if not auth_enabled:
            return None
        if effective_verifier is None:
            raise HTTPException(status_code=500, detail="Auth verifier not configured")
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing Bearer authorization token",
            )
        token = authorization.removeprefix("Bearer ").strip()
        if not token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Empty Bearer authorization token",
            )
        return effective_verifier.verify_bearer_token(token)

    auth_dep = Depends(_require_authenticated)

    def _require_role(required_role: str):
        def _dependency(
            principal: VerifiedPrincipal | None = auth_dep,
        ) -> VerifiedPrincipal | None:
            if not auth_enabled:
                return None
            assert principal is not None
            if required_role not in principal.roles:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Missing required role '{required_role}'",
                )
            return principal

        return _dependency

    uploader_dep = Depends(_require_role(ROLE_UPLOADER))
    reviewer_dep = Depends(_require_role(ROLE_REVIEWER))

    @app.get("/", response_class=HTMLResponse)
    def root_ui() -> HTMLResponse:
        return HTMLResponse(content=index_html)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "service": "docguard-api"}

    @app.post("/jobs", response_model=JobRecord, status_code=status.HTTP_202_ACCEPTED)
    async def create_job(
        file: Annotated[UploadFile, File(...)],
        principal: VerifiedPrincipal | None = uploader_dep,
    ) -> JobRecord:
        # FastAPI max_body_size/form_limits cap body before MultiPartParser runs.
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
            submitted_by=principal.subject if principal is not None else None,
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
        principal: VerifiedPrincipal | None = auth_dep,
    ) -> list[JobRecord]:
        job_store, _, _ = backends.resolve()
        records = job_store.list_jobs(status=job_status, limit=limit)
        if principal is not None and ROLE_REVIEWER not in principal.roles:
            return [r for r in records if r.submitted_by == principal.subject]
        return records

    @app.get("/jobs/{job_id}", response_model=JobRecord)
    def get_job(
        job_id: str,
        principal: VerifiedPrincipal | None = auth_dep,
    ) -> JobRecord:
        job_store, _, _ = backends.resolve()
        job = job_store.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
        if (
            principal is not None
            and ROLE_REVIEWER not in principal.roles
            and job.submitted_by != principal.subject
        ):
            raise HTTPException(status_code=403, detail="Forbidden")
        return job

    @app.post(
        "/jobs/{job_id}/review",
        response_model=JobRecord,
        max_body_size=REVIEW_MAX_BODY_BYTES,
    )
    def review_job(
        job_id: str,
        body: ReviewRequest,
        principal: VerifiedPrincipal | None = reviewer_dep,
    ) -> JobRecord:
        job_store, _, _ = backends.resolve()
        reviewed_by = principal.subject if principal is not None else None
        try:
            updated = job_store.record_human_review(
                job_id,
                decision=body.decision,
                reviewer_notes=body.notes,
                reviewed_by=reviewed_by,
            )
        except JobNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except JobConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        logger.info(
            "Human review recorded job_id=%s decision=%s reviewed_by=%s has_notes=%s",
            job_id,
            updated.status.value,
            reviewed_by or "unauthenticated-local",
            bool(body.notes),
        )
        return updated

    return app


app = create_app()
