"""PDF parsing with OCR fallback (design §8.2, FR-C3, FR-C4).

Digital PDFs are parsed with ``pdfplumber`` (good layout/page fidelity). Pages
with negligible extractable text are treated as scanned and rasterised with
PyMuPDF, then OCR'd with ``pytesseract`` — this avoids a dependency on the
poppler system binary that ``pdf2image`` would otherwise require, keeping the
Docker image smaller and the local dev setup simpler.
"""

from __future__ import annotations

import io
import re
from typing import Any

import fitz  # PyMuPDF
import pdfplumber
import pytesseract
from PIL import Image

from app.core.logging import get_logger
from app.services.ingestion.errors import ExtractionError
from app.services.ingestion.types import ExtractedDocument, ExtractedPage

logger = get_logger(__name__)

#: PyMuPDF render resolution for OCR rasterisation. 300 DPI is the commonly
#: recommended floor for Tesseract accuracy on standard document text.
_OCR_RENDER_DPI = 300


#: A first-page line is only trusted as a title within these bounds; anything
#: shorter is a page header and anything longer is body text.
_TITLE_MIN_CHARS = 8
_TITLE_MAX_CHARS = 200
_AUTHOR_SEPARATORS = re.compile(r"\s*;\s*|\s+and\s+|\s*&\s*", re.IGNORECASE)


def _split_authors(author_field: str) -> list[str]:
    """Split a PDF ``Author`` field into names (``;``, ``and`` and ``&``).

    Commas are left alone: they separate "Surname, Given" far more often than
    they separate people, and guessing wrong would split one author in two.
    """
    return [name.strip() for name in _AUTHOR_SEPARATORS.split(author_field) if name.strip()]


def _title_from_first_page(text: str) -> str | None:
    """Fallback title: the first plausible line of page 1 (best-effort)."""
    for line in text.splitlines():
        candidate = " ".join(line.split())
        if _TITLE_MIN_CHARS <= len(candidate) <= _TITLE_MAX_CHARS:
            return candidate
    return None


def _extract_pdf_metadata(pdf: Any) -> tuple[str | None, list[str]]:
    """Best-effort title/authors from PDF document metadata (design §8.4)."""
    info = pdf.metadata or {}
    title = (info.get("Title") or "").strip() or None
    authors = _split_authors(info.get("Author") or "")
    return title, authors


def _ocr_page(doc: fitz.Document, page_index: int) -> tuple[str, float]:
    """Rasterise one page of an already-open document and OCR it, returning
    text and mean confidence.

    ``page_index`` is 0-indexed, matching both PyMuPDF and pdfplumber. The
    document is opened once by the caller; reopening it per page made OCR cost
    grow quadratically with the page count.
    """
    page = doc[page_index]
    zoom = _OCR_RENDER_DPI / 72  # PDF points are 72 DPI native.
    pixmap = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom))
    image = Image.open(io.BytesIO(pixmap.tobytes("png")))

    ocr_data = pytesseract.image_to_data(image, output_type=pytesseract.Output.DICT)
    text = pytesseract.image_to_string(image)

    confidences = [float(c) for c in ocr_data.get("conf", []) if c not in ("-1", -1)]
    mean_confidence = sum(confidences) / len(confidences) if confidences else 0.0

    return text, mean_confidence


def parse_pdf(
    content: bytes,
    *,
    ocr_enabled: bool,
    ocr_trigger_char_threshold: int,
    max_pages: int | None = None,
) -> ExtractedDocument:
    """Extract text, page structure, and best-effort metadata from a PDF.

    Pages whose extractable text is shorter than ``ocr_trigger_char_threshold``
    characters are treated as scanned and OCR'd instead, when ``ocr_enabled``
    (design §8.2 detection heuristic). A page where OCR was attempted and failed
    is kept (with whatever sparse text it had) but marked ``ocr_failed`` so the
    pipeline can flag the document instead of presenting it as fully read.

    ``max_pages`` is checked before any OCR starts, so an oversized scan is
    rejected in seconds rather than after minutes of rasterising.

    Raises
    ------
    ExtractionError
        If the file cannot be opened as a PDF at all, or exceeds ``max_pages``
        (design: "recorded, not raised to the user" — the pipeline catches this
        and marks the document failed).
    """
    try:
        with pdfplumber.open(io.BytesIO(content)) as pdf:
            title, authors = _extract_pdf_metadata(pdf)
            digital_pages = [(page.page_number, page.extract_text() or "") for page in pdf.pages]
    except Exception as exc:
        raise ExtractionError(
            "This file could not be read as a PDF. It may be corrupted or password-protected."
        ) from exc

    if not digital_pages:
        raise ExtractionError("This PDF has no pages.")

    if max_pages is not None and len(digital_pages) > max_pages:
        raise ExtractionError(
            f"This document has {len(digital_pages)} pages, which exceeds the "
            f"{max_pages}-page limit."
        )

    if title is None:
        title = _title_from_first_page(digital_pages[0][1])

    pages: list[ExtractedPage] = []
    ocr_doc: fitz.Document | None = None
    try:
        for page_number, text in digital_pages:
            needs_ocr = len(text.strip()) < ocr_trigger_char_threshold

            if needs_ocr and ocr_enabled:
                try:
                    if ocr_doc is None:
                        ocr_doc = fitz.open(stream=content, filetype="pdf")
                    ocr_text, confidence = _ocr_page(ocr_doc, page_number - 1)
                    pages.append(
                        ExtractedPage(
                            page_number=page_number,
                            text=ocr_text,
                            used_ocr=True,
                            ocr_confidence=confidence,
                        )
                    )
                    continue
                except Exception:
                    logger.warning(
                        "ingestion.ocr_page_failed",
                        extra={"event": "ingestion.ocr_page_failed", "page_number": page_number},
                    )
                    # Keep whatever digital text exists, but say OCR failed.
                    pages.append(ExtractedPage(page_number=page_number, text=text, ocr_failed=True))
                    continue

            pages.append(ExtractedPage(page_number=page_number, text=text))
    finally:
        if ocr_doc is not None:
            ocr_doc.close()

    return ExtractedDocument(pages=pages, title=title, authors=authors)
