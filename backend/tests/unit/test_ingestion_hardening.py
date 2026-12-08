"""Regression tests for the Phase 3 hardening pass.

Each class pins one defect found in the audit: a filename/signature gap, a
chunking loop that never ended, OCR failures that were silent, DOCX tables that
were dropped, and originals that were never kept.
"""

from __future__ import annotations

import io
import uuid
from pathlib import Path

import fitz
import pytest
from docx import Document as DocxDocument

from app.core.errors import UnsupportedFileTypeError
from app.services.ingestion import chunking
from app.services.ingestion.chunking import chunk_document
from app.services.ingestion.errors import ExtractionError
from app.services.ingestion.metadata import build_failure_metadata, build_metadata
from app.services.ingestion.parsers import pdf as pdf_parser
from app.services.ingestion.parsers.docx import parse_docx
from app.services.ingestion.parsers.pdf import (
    _split_authors,
    _title_from_first_page,
    parse_pdf,
)
from app.services.ingestion.storage import DocumentStorage
from app.services.ingestion.types import ExtractedDocument, ExtractedPage
from app.services.ingestion.validation import (
    MAX_FILENAME_LENGTH,
    check_signature,
    sanitise_filename,
)

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _pdf(pages: list[str]) -> bytes:
    doc = fitz.open()
    for text in pages:
        page = doc.new_page()
        if text:
            page.insert_text((72, 72), text, fontsize=12)
    data = bytes(doc.tobytes())
    doc.close()
    return data


def _docx_with_table() -> bytes:
    document = DocxDocument()
    document.add_heading("Results", level=1)
    document.add_paragraph("The table below reports accuracy.")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Model"
    table.cell(0, 1).text = "Accuracy"
    table.cell(1, 0).text = "Baseline"
    table.cell(1, 1).text = "91.5"
    document.add_paragraph("Closing remarks follow the table.")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


@pytest.mark.unit
class TestFilenameSanitising:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("C:\\Users\\a\\..\\..\\evil.pdf", "evil.pdf"),
            ("../../etc/passwd", "passwd"),
            ("/abs/path/report.pdf", "report.pdf"),
            ("a\\b/c\\d.docx", "d.docx"),
            ("..", "upload"),
            (".", "upload"),
            ("   ", "upload"),
            ("paper.pdf", "paper.pdf"),
        ],
    )
    def test_directory_components_are_stripped(self, raw: str, expected: str) -> None:
        assert sanitise_filename(raw) == expected

    def test_control_characters_are_removed(self) -> None:
        assert sanitise_filename("pa\x00per\n.pdf") == "paper.pdf"

    def test_overlong_names_are_capped_but_keep_their_extension(self) -> None:
        name = sanitise_filename("x" * 900 + ".pdf")

        assert len(name) == MAX_FILENAME_LENGTH
        assert name.endswith(".pdf")


@pytest.mark.unit
class TestSignatureCheck:
    def test_accepts_real_files(self) -> None:
        check_signature(PDF_MIME, _pdf(["hello"]))
        check_signature(DOCX_MIME, _docx_with_table())

    def test_pdf_header_may_follow_a_little_junk(self) -> None:
        check_signature(PDF_MIME, b"\x00\x00junk\n%PDF-1.7\n...")

    @pytest.mark.parametrize(
        "content", [b"plain text pretending to be a pdf", b"", b"PK\x03\x04zip"]
    )
    def test_rejects_a_pdf_that_is_not_one(self, content: bytes) -> None:
        with pytest.raises(UnsupportedFileTypeError):
            check_signature(PDF_MIME, content)

    @pytest.mark.parametrize("content", [b"%PDF-1.4 not a docx", b"hello world", b""])
    def test_rejects_a_docx_that_is_not_one(self, content: bytes) -> None:
        with pytest.raises(UnsupportedFileTypeError):
            check_signature(DOCX_MIME, content)


@pytest.mark.unit
class TestChunkingAlwaysTerminates:
    def test_a_single_oversized_word_does_not_loop_forever(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A word that alone fills a chunk made the overlap walk-back land on the
        same start index, so the loop re-emitted one chunk until memory ran out."""
        calls = 0

        def bounded_count(text: str, _encoding: object) -> int:
            nonlocal calls
            calls += 1
            if calls > 50_000:  # turns a hang into a failure
                raise RuntimeError("chunking did not terminate")
            return 500 if text == "HUGE" else 1

        monkeypatch.setattr(chunking, "_count_tokens", bounded_count)
        extracted = ExtractedDocument(
            pages=[ExtractedPage(page_number=1, text="HUGE " + " ".join(["w"] * 80))]
        )

        chunks = chunk_document(extracted, chunk_tokens=50, chunk_overlap_tokens=10)

        assert len(chunks) >= 2
        assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
        covered = " ".join(c.content for c in chunks)
        assert "HUGE" in covered
        assert covered.count("w") >= 80  # nothing after the huge word was lost

    def test_a_realistic_long_token_still_chunks(self) -> None:
        extracted = ExtractedDocument(
            pages=[ExtractedPage(page_number=1, text="A" * 4000 + " tail words here and there")]
        )

        chunks = chunk_document(extracted, chunk_tokens=100, chunk_overlap_tokens=20)

        assert chunks
        assert "tail" in chunks[-1].content

    def test_docx_chunks_are_labelled_as_sections(self) -> None:
        extracted = ExtractedDocument(
            pages=[ExtractedPage(page_number=1, text="alpha beta gamma", section="Intro")],
            paginated=False,
        )

        (chunk,) = chunk_document(extracted, chunk_tokens=50, chunk_overlap_tokens=5)

        assert chunk.source_ref["unit"] == "section"
        assert chunk.source_ref["section"] == "Intro"

    def test_pdf_chunks_carry_no_section_unit(self) -> None:
        extracted = ExtractedDocument(pages=[ExtractedPage(page_number=3, text="alpha beta")])

        (chunk,) = chunk_document(extracted, chunk_tokens=50, chunk_overlap_tokens=5)

        assert "unit" not in chunk.source_ref
        assert chunk.source_ref["page_start"] == 3


@pytest.mark.unit
class TestPdfParsing:
    def test_page_limit_is_enforced_before_any_ocr(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def explode(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("OCR must not start for an over-limit document")

        monkeypatch.setattr(pdf_parser, "_ocr_page", explode)

        with pytest.raises(ExtractionError, match="exceeds"):
            parse_pdf(
                _pdf(["", "", ""]),
                ocr_enabled=True,
                ocr_trigger_char_threshold=20,
                max_pages=2,
            )

    def test_a_failed_ocr_page_is_flagged_not_hidden(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def broken(*_args: object, **_kwargs: object) -> tuple[str, float]:
            raise RuntimeError("tesseract is not installed")

        monkeypatch.setattr(pdf_parser, "_ocr_page", broken)

        extracted = parse_pdf(_pdf([""]), ocr_enabled=True, ocr_trigger_char_threshold=20)

        assert extracted.ocr_failed_pages == 1
        assert not extracted.has_text()

    def test_ocr_that_is_switched_off_does_not_claim_failure(self) -> None:
        extracted = parse_pdf(_pdf([""]), ocr_enabled=False, ocr_trigger_char_threshold=20)

        assert extracted.ocr_failed_pages == 0

    def test_ocr_opens_the_document_once_not_per_page(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        content = _pdf(["", "", ""])  # built before patching: ``_pdf`` uses fitz.open too
        opened = 0
        real_open = fitz.open

        def counting_open(*args: object, **kwargs: object) -> fitz.Document:
            nonlocal opened
            opened += 1
            return real_open(*args, **kwargs)

        monkeypatch.setattr(fitz, "open", counting_open)
        monkeypatch.setattr(pdf_parser, "_ocr_page", lambda _doc, _index: ("text", 95.0))

        parse_pdf(content, ocr_enabled=True, ocr_trigger_char_threshold=20)

        assert opened == 1

    def test_title_falls_back_to_the_first_plausible_line(self) -> None:
        pdf = _pdf(["Attention Is All You Need Revisited\nSome body text follows here."])

        extracted = parse_pdf(pdf, ocr_enabled=False, ocr_trigger_char_threshold=20)

        assert extracted.title == "Attention Is All You Need Revisited"

    @pytest.mark.parametrize(
        ("field", "expected"),
        [
            ("Ada Lovelace; Alan Turing", ["Ada Lovelace", "Alan Turing"]),
            ("Ada Lovelace and Alan Turing", ["Ada Lovelace", "Alan Turing"]),
            ("Ada Lovelace & Alan Turing", ["Ada Lovelace", "Alan Turing"]),
            ("Lovelace, Ada", ["Lovelace, Ada"]),  # a comma is not a separator
            ("", []),
        ],
    )
    def test_author_splitting(self, field: str, expected: list[str]) -> None:
        assert _split_authors(field) == expected

    def test_title_fallback_ignores_short_headers(self) -> None:
        assert _title_from_first_page("p. 1\nA Genuinely Descriptive Title\n") == (
            "A Genuinely Descriptive Title"
        )
        assert _title_from_first_page("\n\n") is None


@pytest.mark.unit
class TestDocxParsing:
    def test_tables_are_extracted_in_place(self) -> None:
        extracted = parse_docx(_docx_with_table())

        text = extracted.full_text()
        assert "Model | Accuracy" in text
        assert "Baseline | 91.5" in text
        # The table sits between the paragraph that introduces it and the next one.
        assert text.index("accuracy.") < text.index("Baseline | 91.5") < text.index("Closing")

    def test_a_docx_is_not_paginated(self) -> None:
        assert parse_docx(_docx_with_table()).paginated is False

    def test_a_pdf_is_paginated(self) -> None:
        extracted = parse_pdf(
            _pdf(["hello there"]), ocr_enabled=False, ocr_trigger_char_threshold=1
        )

        assert extracted.paginated is True


@pytest.mark.unit
class TestMetadata:
    def _extracted(self, *pages: ExtractedPage) -> ExtractedDocument:
        return ExtractedDocument(pages=list(pages))

    def test_failed_ocr_pages_raise_the_low_confidence_flag(self) -> None:
        extracted = self._extracted(ExtractedPage(page_number=1, text="x", ocr_failed=True))

        metadata = build_metadata(
            extracted, mime_type=PDF_MIME, size_bytes=1, ocr_confidence_threshold=60.0
        )

        assert metadata["ocr_failed_pages"] == 1
        assert metadata["ocr_low_confidence"] is True

    def test_clean_digital_text_is_not_flagged(self) -> None:
        extracted = self._extracted(ExtractedPage(page_number=1, text="fine"))

        metadata = build_metadata(
            extracted, mime_type=PDF_MIME, size_bytes=1, ocr_confidence_threshold=60.0
        )

        assert metadata["ocr_failed_pages"] == 0
        assert metadata["ocr_low_confidence"] is False

    def test_content_hash_survives_success_and_failure_metadata(self) -> None:
        extracted = self._extracted(ExtractedPage(page_number=1, text="fine"))

        ok = build_metadata(
            extracted,
            mime_type=PDF_MIME,
            size_bytes=1,
            ocr_confidence_threshold=60.0,
            content_sha256="abc",
        )
        failed = build_failure_metadata(
            mime_type=PDF_MIME, size_bytes=1, failure_reason="boom", content_sha256="abc"
        )

        assert ok["content_sha256"] == failed["content_sha256"] == "abc"

    def test_paginated_flag_is_recorded(self) -> None:
        extracted = ExtractedDocument(
            pages=[ExtractedPage(page_number=1, text="x")], paginated=False
        )

        metadata = build_metadata(
            extracted, mime_type=DOCX_MIME, size_bytes=1, ocr_confidence_threshold=60.0
        )

        assert metadata["paginated"] is False


@pytest.mark.unit
class TestDocumentStorage:
    async def test_round_trip(self, tmp_path: Path) -> None:
        storage = DocumentStorage(tmp_path)
        project_id, document_id = uuid.uuid4(), uuid.uuid4()

        assert await storage.save(project_id, document_id, b"original bytes") is True

        assert await storage.load(project_id, document_id) == b"original bytes"

    async def test_load_of_a_missing_file_is_none(self, tmp_path: Path) -> None:
        assert await DocumentStorage(tmp_path).load(uuid.uuid4(), uuid.uuid4()) is None

    async def test_delete_removes_the_file_and_tolerates_absence(self, tmp_path: Path) -> None:
        storage = DocumentStorage(tmp_path)
        project_id, document_id = uuid.uuid4(), uuid.uuid4()
        await storage.save(project_id, document_id, b"x")

        await storage.delete(project_id, document_id)
        await storage.delete(project_id, document_id)  # second time: nothing to remove

        assert await storage.load(project_id, document_id) is None

    async def test_deleting_a_project_removes_all_its_files(self, tmp_path: Path) -> None:
        storage = DocumentStorage(tmp_path)
        project_id = uuid.uuid4()
        first, second = uuid.uuid4(), uuid.uuid4()
        await storage.save(project_id, first, b"1")
        await storage.save(project_id, second, b"2")
        other_project, other_document = uuid.uuid4(), uuid.uuid4()
        await storage.save(other_project, other_document, b"keep")

        await storage.delete_project(project_id)

        assert await storage.load(project_id, first) is None
        assert await storage.load(project_id, second) is None
        assert await storage.load(other_project, other_document) == b"keep"

    async def test_a_write_failure_is_reported_not_raised(self, tmp_path: Path) -> None:
        blocker = tmp_path / "documents"
        blocker.write_bytes(b"a file where the directory should be")

        assert await DocumentStorage(tmp_path).save(uuid.uuid4(), uuid.uuid4(), b"x") is False
