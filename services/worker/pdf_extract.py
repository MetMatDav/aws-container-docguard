"""Local PDF text extraction (pymupdf + tesseract OCR fallback) and PNG rasterization.

Enforces pre-rasterization page dimension and pixel budgets, extracted text caps,
and bounded subprocess isolation so malformed or bomb PDFs deterministically raise
ValueError (JobStatus.FAILED) instead of OOMKilling the worker container.
"""

from __future__ import annotations

import io
import math
import multiprocessing
from dataclasses import dataclass
from typing import Any

import pymupdf
import pytesseract
from PIL import Image

MIN_NATIVE_CHARS_PER_PAGE = 20
MAX_PAGE_DIM_PT = 1584.0
MAX_PIXMAP_PIXELS = 16_000_000
MAX_EXTRACTED_CHARS = 100_000
EXTRACT_SUBPROCESS_TIMEOUT_SEC = 15
OCR_PAGE_TIMEOUT_SEC = 10


@dataclass(frozen=True)
class LocalExtractionResult:
    text: str
    used_ocr: bool
    page_count: int


def _safe_pixmap(page: pymupdf.Page, dpi: int) -> pymupdf.Pixmap:
    """Validate effective MuPDF page rect (/UserUnit included) and pixel cap before rasterizing."""
    rect = page.rect
    if (
        not (math.isfinite(rect.width) and math.isfinite(rect.height))
        or rect.width <= 0
        or rect.height <= 0
        or rect.width > MAX_PAGE_DIM_PT
        or rect.height > MAX_PAGE_DIM_PT
    ):
        raise ValueError(f"PDF page dimensions {rect.width:.1f}x{rect.height:.1f}pt exceed limit")
    scale = dpi / 72.0
    if (rect.width * scale) * (rect.height * scale) > MAX_PIXMAP_PIXELS:
        raise ValueError("PDF page rasterization exceeds maximum pixel budget")
    return page.get_pixmap(dpi=dpi)


def _extract_text_in_process(
    pdf_bytes: bytes,
    ocr_fallback: bool,
    ocr_dpi: int,
) -> LocalExtractionResult:
    chunks: list[str] = []
    total_chars = 0
    used_ocr = False

    try:
        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
            page_count = len(doc)
            for page in doc:
                native_text = page.get_text("text").strip()
                annot_text = "\n".join(
                    (annot.info.get("content") or "").strip()
                    for annot in (page.annots() or ())
                    if annot.info
                ).strip()
                has_visual_layers = bool(page.get_images()) or bool(page.get_drawings())

                for part in (native_text, annot_text):
                    if part:
                        total_chars += len(part)
                        if total_chars > MAX_EXTRACTED_CHARS:
                            raise ValueError("Extracted PDF text exceeds maximum character budget")
                        chunks.append(part)

                if ocr_fallback and (
                    len(native_text) < MIN_NATIVE_CHARS_PER_PAGE or has_visual_layers
                ):
                    pixmap = _safe_pixmap(page, dpi=ocr_dpi)
                    with Image.open(io.BytesIO(pixmap.tobytes("png"))) as img:
                        ocr_text = pytesseract.image_to_string(
                            img,
                            lang="eng+spa",
                            timeout=OCR_PAGE_TIMEOUT_SEC,
                        ).strip()
                    used_ocr = True
                    if ocr_text:
                        total_chars += len(ocr_text)
                        if total_chars > MAX_EXTRACTED_CHARS:
                            raise ValueError("Extracted PDF text exceeds maximum character budget")
                        chunks.append(ocr_text)
    except ValueError:
        raise
    except (Image.DecompressionBombError, pymupdf.FileDataError, RuntimeError) as exc:
        raise ValueError(f"PDF text extraction failed safety checks: {exc}") from exc

    return LocalExtractionResult(
        text="\n\n".join(part for part in chunks if part),
        used_ocr=used_ocr,
        page_count=page_count,
    )


def _render_pngs_in_process(
    pdf_bytes: bytes,
    dpi: int,
    max_pages: int,
) -> list[bytes]:
    pages: list[bytes] = []
    try:
        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
            for idx, page in enumerate(doc):
                if idx >= max_pages:
                    break
                pixmap = _safe_pixmap(page, dpi=dpi)
                pages.append(pixmap.tobytes("png"))
    except ValueError:
        raise
    except (Image.DecompressionBombError, pymupdf.FileDataError, RuntimeError) as exc:
        raise ValueError(f"PDF PNG rasterization failed safety checks: {exc}") from exc
    return pages


def _subprocess_worker(
    conn: Any,
    op: str,
    args: tuple[Any, ...],
) -> None:
    try:
        if op == "extract":
            res = _extract_text_in_process(*args)
        elif op == "render":
            res = _render_pngs_in_process(*args)
        else:
            raise ValueError(f"Unknown PDF operation: {op}")
        conn.send(("ok", res))
    except Exception as exc:
        conn.send(("err", f"{type(exc).__name__}: {exc}"))
    finally:
        conn.close()


def _run_isolated(op: str, args: tuple[Any, ...], timeout_sec: int) -> Any:
    ctx = multiprocessing.get_context("spawn")
    parent_conn, child_conn = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=_subprocess_worker, args=(child_conn, op, args))
    proc.start()
    child_conn.close()
    try:
        if parent_conn.poll(timeout_sec):
            status_tag, payload = parent_conn.recv()
        else:
            proc.terminate()
            proc.join(timeout=2)
            if proc.is_alive():
                proc.kill()
                proc.join(timeout=2)
            raise ValueError(f"PDF {op} exceeded {timeout_sec}s wall-clock safety limit")
        proc.join(timeout=2)
        if proc.exitcode not in (0, None):
            raise ValueError(f"PDF {op} subprocess terminated abnormally (exit={proc.exitcode})")
        if status_tag == "err":
            raise ValueError(str(payload))
        return payload
    except EOFError as exc:
        proc.join(timeout=2)
        raise ValueError(
            f"PDF {op} subprocess terminated unexpectedly (exit={proc.exitcode})"
        ) from exc
    finally:
        parent_conn.close()


def extract_text_local(
    pdf_bytes: bytes,
    *,
    ocr_fallback: bool = True,
    ocr_dpi: int = 200,
    isolate_subprocess: bool = True,
) -> LocalExtractionResult:
    """Extract embedded text, annotations, and OCR text for visual/image-bearing pages."""
    if isolate_subprocess:
        return _run_isolated(
            "extract",
            (pdf_bytes, ocr_fallback, ocr_dpi),
            timeout_sec=EXTRACT_SUBPROCESS_TIMEOUT_SEC,
        )
    return _extract_text_in_process(pdf_bytes, ocr_fallback, ocr_dpi)


def render_pdf_pages_to_png(
    pdf_bytes: bytes,
    *,
    dpi: int = 150,
    max_pages: int = 5,
    isolate_subprocess: bool = True,
) -> list[bytes]:
    """Rasterize PDF pages into PNG bytes with pre-render dimension and pixel caps."""
    if isolate_subprocess:
        return _run_isolated(
            "render",
            (pdf_bytes, dpi, max_pages),
            timeout_sec=EXTRACT_SUBPROCESS_TIMEOUT_SEC,
        )
    return _render_pngs_in_process(pdf_bytes, dpi, max_pages)
