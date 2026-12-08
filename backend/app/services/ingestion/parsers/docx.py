"""DOCX parsing (design §8.2, FR-C3).

``python-docx`` exposes paragraphs and their styles, which lets heading
structure be preserved (design: "with heading structure retained") for use as
the ``section`` field in citation provenance. DOCX has no native page concept,
so each heading-delimited section is treated as one logical page and the
extraction is marked ``paginated=False``, which makes citations read "sec.N"
rather than claiming a page number.
"""

from __future__ import annotations

import io

from docx import Document as DocxDocument
from docx.opc.exceptions import PackageNotFoundError
from docx.table import Table

from app.services.ingestion.errors import ExtractionError
from app.services.ingestion.types import ExtractedDocument, ExtractedPage

#: python-docx style names used for Word's built-in heading styles.
_HEADING_STYLE_PREFIX = "Heading"


def _is_heading(style_name: str | None) -> bool:
    return style_name is not None and style_name.startswith(_HEADING_STYLE_PREFIX)


def _table_rows(table: Table) -> list[str]:
    """Render a table as ``cell | cell | cell`` lines, skipping empty rows and
    collapsing the repeated cells that merged cells produce."""
    rows: list[str] = []
    for row in table.rows:
        cells: list[str] = []
        for cell in row.cells:
            text = " ".join(cell.text.split())
            if text and (not cells or cells[-1] != text):
                cells.append(text)
        if cells:
            rows.append(" | ".join(cells))
    return rows


def parse_docx(content: bytes) -> ExtractedDocument:
    """Extract text and heading structure from a DOCX file.

    Raises
    ------
    ExtractionError
        If the file is not a valid DOCX package (design: "recorded, not raised
        to the user" — caught by the pipeline and marked failed).
    """
    try:
        document = DocxDocument(io.BytesIO(content))
    except PackageNotFoundError as exc:
        raise ExtractionError(
            "This file could not be read as a DOCX document. It may be corrupted "
            "or in an unsupported format."
        ) from exc
    except Exception as exc:
        raise ExtractionError("This DOCX document could not be read.") from exc

    core_properties = document.core_properties
    title = core_properties.title or None
    authors = [core_properties.author] if core_properties.author else []

    pages: list[ExtractedPage] = []
    current_section: str | None = None
    buffer: list[str] = []
    page_number = 1

    def flush() -> None:
        nonlocal buffer, page_number
        text = "\n".join(buffer).strip()
        if text:
            pages.append(ExtractedPage(page_number=page_number, text=text, section=current_section))
            page_number += 1
        buffer = []

    # ``iter_inner_content`` yields paragraphs and tables in document order, so
    # a table stays next to the text that introduces it (tables hold results,
    # which is exactly what a research reader asks about).
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            rows = _table_rows(block)
            if rows:
                buffer.append("\n".join(rows))
            continue
        text = block.text.strip()
        if not text:
            continue
        if _is_heading(block.style.name if block.style else None):
            flush()
            current_section = text
        buffer.append(text)
    flush()

    if not pages:
        raise ExtractionError("This DOCX document has no readable text content.")

    # A DOCX has no pages: each "page" here is a heading-delimited section, so
    # citations must say "section", not "p.N".
    return ExtractedDocument(pages=pages, title=title, authors=authors, paginated=False)
