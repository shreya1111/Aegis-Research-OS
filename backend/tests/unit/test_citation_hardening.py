"""Citation matching: what counts as a citation, and how forgiving resolving is."""

from __future__ import annotations

import uuid

import pytest

from app.services.retrieval.citation import (
    build_citation_map,
    citation_markers,
    strip_unresolved_markers,
    to_message_citations,
    validate_citations,
)
from app.services.retrieval.types import CitationMap, RetrievedChunk


def _chunk(*, page: int = 4, unit: str | None = None, end: int | None = None) -> RetrievedChunk:
    source_ref: dict[str, object] = {"page_start": page, "page_end": end if end else page}
    if unit:
        source_ref["unit"] = unit
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        document_filename="paper.pdf",
        content="content",
        source_ref=source_ref,
        rank=1,
    )


def _map(*chunks: RetrievedChunk) -> CitationMap:
    return build_citation_map(list(chunks))


@pytest.mark.unit
class TestMarkerLabels:
    def test_pdf_pages(self) -> None:
        assert list(_map(_chunk(page=4)).entries) == ["Doc 1, p.4"]

    def test_pdf_page_range(self) -> None:
        assert list(_map(_chunk(page=4, end=6)).entries) == ["Doc 1, pp.4-6"]

    def test_docx_sections_are_not_called_pages(self) -> None:
        assert list(_map(_chunk(page=3, unit="section")).entries) == ["Doc 1, sec.3"]

    def test_docx_section_range(self) -> None:
        assert list(_map(_chunk(page=3, end=5, unit="section")).entries) == ["Doc 1, secs.3-5"]


@pytest.mark.unit
class TestWhatCountsAsACitation:
    @pytest.mark.parametrize("bracket", ["[1]", "[sic]", "[see Figure 3]", "[Table 2]", "[x]"])
    def test_ordinary_brackets_are_ignored(self, bracket: str) -> None:
        text = f"A claim {bracket} and more."

        assert citation_markers(text, _map(_chunk())) == []
        assert validate_citations(text, _map(_chunk())) == (True, [])

    def test_a_doc_marker_is_a_citation_even_when_invented(self) -> None:
        all_valid, unresolved = validate_citations("Claim [Doc 9, p.1].", _map(_chunk()))

        assert all_valid is False
        assert unresolved == ["Doc 9, p.1"]

    def test_with_no_sources_a_doc_marker_is_still_flagged(self) -> None:
        all_valid, unresolved = validate_citations("Claim [Doc 1, p.1].", _map())

        assert (all_valid, unresolved) == (False, ["Doc 1, p.1"])


@pytest.mark.unit
class TestResolving:
    def test_exact_marker_resolves(self) -> None:
        assert _map(_chunk(page=4)).resolve("Doc 1, p.4") is not None

    def test_extra_spacing_is_forgiven(self) -> None:
        assert _map(_chunk(page=4)).resolve("Doc  1,  p.4") is not None

    def test_a_bare_doc_number_resolves_when_unambiguous(self) -> None:
        assert _map(_chunk(page=4)).resolve("Doc 1") is not None

    def test_a_wrong_page_does_not_resolve(self) -> None:
        # A citation to the wrong page is a wrong citation, not a typo.
        assert _map(_chunk(page=4)).resolve("Doc 1, p.5") is None

    def test_a_different_document_number_does_not_resolve(self) -> None:
        assert _map(_chunk(page=4)).resolve("Doc 2, p.4") is None

    def test_doc_1_does_not_match_doc_10(self) -> None:
        chunks = [_chunk(page=1) for _ in range(10)]
        citation_map = build_citation_map(chunks)

        entry = citation_map.resolve("Doc 1")

        assert entry is not None
        assert entry.marker == "Doc 1, p.1"  # not "Doc 10, p.1"


@pytest.mark.unit
class TestStripping:
    def test_invented_markers_are_removed_and_real_ones_kept(self) -> None:
        citation_map = _map(_chunk(page=4))

        cleaned = strip_unresolved_markers(
            "First claim [Doc 9, p.1]. Second claim [Doc 1, p.4].", citation_map
        )

        assert "Doc 9" not in cleaned
        assert "[Doc 1, p.4]" in cleaned
        assert "  " not in cleaned

    def test_prose_brackets_are_left_alone(self) -> None:
        citation_map = _map(_chunk())

        assert strip_unresolved_markers("See [1] and [sic].", citation_map) == "See [1] and [sic]."


@pytest.mark.unit
class TestMessageCitations:
    def test_payload_carries_what_the_viewer_needs(self) -> None:
        chunk = _chunk(page=3, unit="section")
        (citation,) = to_message_citations("Claim [Doc 1, sec.3].", _map(chunk))

        assert citation["chunk_id"] == str(chunk.chunk_id)
        assert citation["document_id"] == str(chunk.document_id)
        assert citation["document_filename"] == "paper.pdf"
        assert citation["page"] == 3
        assert citation["unit"] == "section"

    def test_unresolved_markers_are_not_recorded(self) -> None:
        assert to_message_citations("Claim [Doc 9, p.1].", _map(_chunk())) == []
