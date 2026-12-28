"""Pre-AI PDF ingestion guardrails executed before touching S3, SQS, or Bedrock."""

from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from services.shared.models import DEFAULT_MAX_PDF_BYTES, DEFAULT_MAX_PDF_PAGES

PDF_MAGIC = b"%PDF-"
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


class PdfValidationError(Exception):
    """Raised when an uploaded PDF fails pre-AI security or structural checks."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class VerifiedPdf:
    filename: str
    size_bytes: int
    page_count: int
    sha256: str


def sanitize_filename(raw_filename: str | None) -> str:
    """Strip directory components and unsafe characters; force a .pdf suffix."""
    if not raw_filename:
        return "document.pdf"

    # Drop both POSIX and Windows directory components to defeat path traversal.
    leaf = raw_filename.replace("\\", "/").split("/")[-1].strip()
    leaf = leaf.lstrip(".")
    cleaned = SAFE_FILENAME_RE.sub("_", leaf).strip("._")
    if not cleaned:
        cleaned = "document"
    if not cleaned.lower().endswith(".pdf"):
        cleaned = f"{cleaned}.pdf"
    if len(cleaned) > 120:
        stem = cleaned[:-4][:116].rstrip("._") or "document"
        cleaned = f"{stem}.pdf"
    return cleaned


def validate_pdf_upload(
    payload: bytes,
    raw_filename: str | None,
    *,
    max_bytes: int = DEFAULT_MAX_PDF_BYTES,
    max_pages: int = DEFAULT_MAX_PDF_PAGES,
) -> VerifiedPdf:
    """Validate PDF magic bytes, size limit, structural integrity, and page cap."""
    if not payload:
        raise PdfValidationError("Uploaded file is empty.", status_code=400)

    if len(payload) > max_bytes:
        raise PdfValidationError(
            f"PDF exceeds maximum allowed size of {max_bytes} bytes.",
            status_code=413,
        )

    if not payload.startswith(PDF_MAGIC):
        raise PdfValidationError(
            "Invalid file signature: payload must begin with %PDF- magic bytes.",
            status_code=400,
        )

    try:
        reader = PdfReader(io.BytesIO(payload), strict=False)
        if reader.is_encrypted:
            raise PdfValidationError(
                "Encrypted/password-protected PDFs are not supported.",
                status_code=400,
            )
        page_count = len(reader.pages)
    except PdfValidationError:
        raise
    except (PdfReadError, ValueError, TypeError, KeyError, IndexError, EOFError) as exc:
        raise PdfValidationError(f"Malformed or corrupted PDF: {exc}", status_code=400) from exc

    if page_count < 1:
        raise PdfValidationError("PDF contains zero pages.", status_code=400)

    if page_count > max_pages:
        raise PdfValidationError(
            f"PDF has {page_count} pages, exceeding the limit of {max_pages}.",
            status_code=400,
        )

    return VerifiedPdf(
        filename=sanitize_filename(raw_filename),
        size_bytes=len(payload),
        page_count=page_count,
        sha256=hashlib.sha256(payload).hexdigest(),
    )
