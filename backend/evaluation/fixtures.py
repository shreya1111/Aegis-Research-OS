"""Builds the gold-set documents as real PDF and DOCX files.

The files are generated from ``gold_set.json`` rather than checked in as binaries,
so the text, the questions and the evidence phrases cannot drift apart.
"""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import fitz
from docx import Document as DocxDocument

GOLD_SET_PATH = Path(__file__).with_name("gold_set.json")

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

_PAGE_RECT = fitz.Rect(54, 54, 541, 788)


@dataclass(frozen=True)
class FixtureDocument:
    """One gold-set document, ready to upload."""

    id: str
    filename: str
    mime_type: str
    content: bytes
    text: str


@dataclass(frozen=True)
class GoldQuestion:
    id: str
    question: str
    document: str
    evidence: str
    keywords: tuple[str, ...]


def load_gold_set(path: Path = GOLD_SET_PATH) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        data: dict[str, Any] = json.load(handle)
    return data


def load_questions(gold: dict[str, Any] | None = None) -> list[GoldQuestion]:
    gold = gold or load_gold_set()
    return [
        GoldQuestion(
            id=item["id"],
            question=item["question"],
            document=item["document"],
            evidence=item["evidence"],
            keywords=tuple(item.get("keywords", [])),
        )
        for item in gold["questions"]
    ]


def _section_text(section: dict[str, Any]) -> str:
    return "\n\n".join([section["heading"], *section["paragraphs"]])


def build_pdf(sections: list[dict[str, Any]]) -> bytes:
    """One section per page: the heading, then its paragraphs."""
    document = fitz.open()
    try:
        for section in sections:
            page = document.new_page()
            # insert_textbox wraps; a negative return means the text overflowed.
            shortfall = page.insert_textbox(_PAGE_RECT, _section_text(section), fontsize=10)
            if shortfall < 0:
                raise ValueError(f"Section {section['heading']!r} does not fit on one page.")
        return bytes(document.tobytes())
    finally:
        document.close()


def build_docx(sections: list[dict[str, Any]]) -> bytes:
    """Each section as a heading followed by its paragraphs."""
    document = DocxDocument()
    for section in sections:
        document.add_heading(section["heading"], level=1)
        for paragraph in section["paragraphs"]:
            document.add_paragraph(paragraph)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def build_documents(gold: dict[str, Any] | None = None) -> list[FixtureDocument]:
    gold = gold or load_gold_set()
    documents: list[FixtureDocument] = []
    for item in gold["documents"]:
        sections = item["sections"]
        if item["format"] == "pdf":
            content, mime = build_pdf(sections), PDF_MIME
        elif item["format"] == "docx":
            content, mime = build_docx(sections), DOCX_MIME
        else:
            raise ValueError(f"Unsupported fixture format: {item['format']!r}")
        documents.append(
            FixtureDocument(
                id=item["id"],
                filename=item["filename"],
                mime_type=mime,
                content=content,
                text="\n\n".join(_section_text(section) for section in sections),
            )
        )
    return documents
