"""Pre-AI PDF ingestion guardrails executed before touching S3, SQS, or Bedrock."""

from __future__ import annotations

import hashlib
import io
import math
import re
import zlib
from dataclasses import dataclass

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from services.shared.models import DEFAULT_MAX_PDF_BYTES, DEFAULT_MAX_PDF_PAGES

PDF_MAGIC = b"%PDF-"
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
MAX_PAGE_DIM_PT = 1584.0
MAX_USER_UNIT = 2.5
MAX_CONTENTS_REFS_PER_PAGE = 16
MAX_TOTAL_UNCOMPRESSED_BYTES = 5 * 1024 * 1024
MAX_XOBJECT_DEPTH = 4
MAX_XOBJECT_INVOCATIONS = 64
_DO_OP_RE = re.compile(rb"/([A-Za-z0-9_.+-]+)\s+Do\b")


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


def _resolve(obj: object) -> object:
    return obj.get_object() if hasattr(obj, "get_object") else obj


def _bounded_stream_bytes(stream_obj: object, remaining: int) -> bytes:
    """Decompress a PDF content stream with a strict byte ceiling (never calls pypdf get_data())."""
    raw = getattr(stream_obj, "_data", b"")
    if not isinstance(raw, (bytes, bytearray)):
        raw = b""
    flt = _resolve(stream_obj.get("/Filter")) if hasattr(stream_obj, "get") else None
    if flt is None:
        if len(raw) > remaining:
            raise PdfValidationError("PDF content stream exceeds byte budget.", status_code=400)
        return bytes(raw)
    if isinstance(flt, list):
        if len(flt) != 1:
            raise PdfValidationError("Chained stream filters are not allowed.", status_code=400)
        flt = _resolve(flt[0])
    if str(flt) != "/FlateDecode" or (
        hasattr(stream_obj, "get") and stream_obj.get("/DecodeParms") is not None
    ):
        raise PdfValidationError("Unsupported content stream filter.", status_code=400)

    decomp = zlib.decompressobj()
    out = decomp.decompress(bytes(raw), remaining + 1)
    if len(out) > remaining or decomp.unconsumed_tail:
        raise PdfValidationError("PDF decompressed content exceeds limit.", status_code=400)
    tail = decomp.flush(remaining + 1 - len(out))
    if len(out) + len(tail) > remaining:
        raise PdfValidationError("PDF decompressed content exceeds limit.", status_code=400)
    return out + tail


def _validate_pages_and_streams(reader: PdfReader) -> None:
    """Enforce effective /UserUnit page bounds, /Contents caps, and bounded Form XObject DAGs."""
    remaining = MAX_TOTAL_UNCOMPRESSED_BYTES
    invocations = 0

    def _walk_stream(stream_obj: object, resources: object, depth: int) -> None:
        nonlocal remaining, invocations
        if stream_obj is None:
            return
        data = _bounded_stream_bytes(stream_obj, remaining)
        remaining -= len(data)
        res_dict = _resolve(resources) if resources is not None else None
        xobjs = _resolve(res_dict.get("/XObject")) if hasattr(res_dict, "get") else None
        if not hasattr(xobjs, "get"):
            return
        for match in _DO_OP_RE.finditer(data):
            name = "/" + match.group(1).decode("latin1")
            target = _resolve(xobjs.get(name))
            if not hasattr(target, "get") or str(_resolve(target.get("/Subtype"))) != "/Form":
                continue
            invocations += 1
            if depth >= MAX_XOBJECT_DEPTH or invocations > MAX_XOBJECT_INVOCATIONS:
                raise PdfValidationError(
                    "PDF Form XObject nesting or invocation limit exceeded.",
                    status_code=400,
                )
            _walk_stream(target, target.get("/Resources") or resources, depth + 1)

    for page in reader.pages:
        raw_user_unit = _resolve(page.get("/UserUnit", 1.0))
        user_unit = float(raw_user_unit)
        if not math.isfinite(user_unit) or user_unit <= 0 or user_unit > MAX_USER_UNIT:
            raise PdfValidationError("PDF /UserUnit exceeds allowed scale.", status_code=400)

        for box in (page.mediabox, page.cropbox):
            w = float(box.width) * user_unit
            h = float(box.height) * user_unit
            if (
                not (math.isfinite(w) and math.isfinite(h))
                or w <= 0
                or h <= 0
                or w > MAX_PAGE_DIM_PT
                or h > MAX_PAGE_DIM_PT
            ):
                raise PdfValidationError(
                    "PDF effective page dimensions exceed maximum allowed size.",
                    status_code=400,
                )

        contents = _resolve(page.get("/Contents"))
        if isinstance(contents, list):
            streams = list(contents)
        elif contents is not None:
            streams = [contents]
        else:
            streams = []

        if len(streams) > MAX_CONTENTS_REFS_PER_PAGE:
            raise PdfValidationError(
                "PDF page contains excessive /Contents references.",
                status_code=400,
            )

        page_resources = page.get("/Resources")
        for ref in streams:
            _walk_stream(_resolve(ref), page_resources, depth=0)


def validate_pdf_upload(
    payload: bytes,
    raw_filename: str | None,
    *,
    max_bytes: int = DEFAULT_MAX_PDF_BYTES,
    max_pages: int = DEFAULT_MAX_PDF_PAGES,
) -> VerifiedPdf:
    """Validate PDF magic bytes, size limit, structural integrity, dimensions, and stream caps."""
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
        if page_count < 1:
            raise PdfValidationError("PDF contains zero pages.", status_code=400)
        if page_count > max_pages:
            raise PdfValidationError(
                f"PDF has {page_count} pages, exceeding the limit of {max_pages}.",
                status_code=400,
            )
        _validate_pages_and_streams(reader)
    except PdfValidationError:
        raise
    except (PyPdfError, zlib.error, ValueError, TypeError, KeyError, IndexError, EOFError) as exc:
        raise PdfValidationError(f"Malformed or corrupted PDF: {exc}", status_code=400) from exc

    return VerifiedPdf(
        filename=sanitize_filename(raw_filename),
        size_bytes=len(payload),
        page_count=page_count,
        sha256=hashlib.sha256(payload).hexdigest(),
    )
