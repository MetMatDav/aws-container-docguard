"""Local PDF text extraction (pymupdf + tesseract OCR fallback) and PNG rasterization."""

from __future__ import annotations

import io
from dataclasses import dataclass

import pymupdf
import pytesseract
from PIL import Image

MIN_NATIVE_CHARS_PER_PAGE = 20


@dataclass(frozen=True)
class LocalExtractionResult:
    text: str
    used_ocr: bool
    page_count: int


def extract_text_local(
    pdf_bytes: bytes,
    *,
    ocr_fallback: bool = True,
    ocr_dpi: int = 200,
) -> LocalExtractionResult:
    """Extract embedded text via pymupdf; run tesseract OCR on image-only pages."""
    chunks: list[str] = []
    used_ocr = False

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        page_count = len(doc)
        for page in doc:
            native_text = page.get_text("text").strip()
            if len(native_text) >= MIN_NATIVE_CHARS_PER_PAGE or not ocr_fallback:
                chunks.append(native_text)
                continue

            pixmap = page.get_pixmap(dpi=ocr_dpi)
            img = Image.open(io.BytesIO(pixmap.tobytes("png")))
            ocr_text = pytesseract.image_to_string(img, lang="eng+spa").strip()
            used_ocr = True
            chunks.append(ocr_text)

    return LocalExtractionResult(
        text="\n\n".join(part for part in chunks if part),
        used_ocr=used_ocr,
        page_count=page_count,
    )


def render_pdf_pages_to_png(
    pdf_bytes: bytes,
    *,
    dpi: int = 150,
    max_pages: int = 5,
) -> list[bytes]:
    """Rasterize PDF pages into PNG bytes for image-only multimodal Bedrock models."""
    pages: list[bytes] = []
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        for idx, page in enumerate(doc):
            if idx >= max_pages:
                break
            pixmap = page.get_pixmap(dpi=dpi)
            pages.append(pixmap.tobytes("png"))
    return pages
