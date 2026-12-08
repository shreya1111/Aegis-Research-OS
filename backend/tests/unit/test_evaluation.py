"""Unit tests for the gold-standard evaluation (metrics and gold set)."""

from __future__ import annotations

import pytest

from app.services.ingestion.parsers.docx import parse_docx
from app.services.ingestion.parsers.pdf import parse_pdf
from evaluation.fixtures import (
    FixtureDocument,
    build_documents,
    load_gold_set,
    load_questions,
)
from evaluation.metrics import (
    check_citations,
    contains_evidence,
    hit_at_k,
    keyword_recall,
    mean,
    normalise,
    percentile,
    precision_at_k,
    reciprocal_rank,
)
from evaluation.run_eval import render_report, score_question, summarise


@pytest.mark.unit
class TestRankingMetrics:
    def test_precision_is_the_relevant_share_of_the_top_k(self) -> None:
        assert precision_at_k([True, False, True, False, False, True], 5) == pytest.approx(0.4)

    def test_precision_ignores_results_beyond_k(self) -> None:
        assert precision_at_k([False, False, True], 2) == 0.0

    def test_precision_over_a_short_list_uses_the_results_returned(self) -> None:
        assert precision_at_k([True, False], 5) == pytest.approx(0.5)

    def test_precision_of_no_results_is_zero(self) -> None:
        assert precision_at_k([], 5) == 0.0

    def test_k_must_be_positive(self) -> None:
        with pytest.raises(ValueError, match="positive"):
            precision_at_k([True], 0)
        with pytest.raises(ValueError, match="positive"):
            hit_at_k([True], 0)

    def test_hit_rate_is_one_when_any_top_k_result_is_relevant(self) -> None:
        assert hit_at_k([False, False, True], 3) == 1.0
        assert hit_at_k([False, False, True], 2) == 0.0

    def test_reciprocal_rank_is_the_inverse_of_the_first_relevant_rank(self) -> None:
        assert reciprocal_rank([True]) == 1.0
        assert reciprocal_rank([False, False, True, True]) == pytest.approx(1 / 3)
        assert reciprocal_rank([False, False]) == 0.0
        assert reciprocal_rank([]) == 0.0


@pytest.mark.unit
class TestTextMetrics:
    def test_normalise_ignores_case_and_line_breaks(self) -> None:
        assert normalise("  Annealed AT\n 105  degrees ") == "annealed at 105 degrees"

    def test_evidence_matches_across_a_pdf_line_break(self) -> None:
        assert contains_evidence(
            "It was annealed at 105\ndegrees Celsius.", "annealed at 105 degrees"
        )

    def test_evidence_must_be_present_in_full(self) -> None:
        assert not contains_evidence("annealed at 105 degrees", "annealed at 150 degrees")

    def test_keyword_recall_is_the_share_found(self) -> None:
        assert keyword_recall("It rose 38% from 2009.", ["38", "2009", "2021"]) == pytest.approx(
            2 / 3
        )

    def test_keyword_recall_without_keywords_is_full(self) -> None:
        assert keyword_recall("anything", []) == 1.0


@pytest.mark.unit
class TestCitationCheck:
    def test_counts_resolved_and_emitted_markers(self) -> None:
        check = check_citations(
            "Yes [Doc 1, p.2] and also [Doc 9, p.1].", ["Doc 1, p.2", "Doc 3, p.4"]
        )

        assert (check.emitted, check.resolved) == (2, 1)
        assert check.validity == pytest.approx(0.5)

    def test_ignores_brackets_that_are_not_document_citations(self) -> None:
        check = check_citations("See [1] and [Figure 3] but cite [Doc 2, sec.1].", ["Doc 2, sec.1"])

        assert (check.emitted, check.resolved) == (1, 1)

    def test_tolerates_spacing_and_case_differences(self) -> None:
        assert check_citations("[doc 1,  p.2]", ["Doc 1, p.2"]).resolved == 1

    def test_an_answer_with_no_citations_has_no_validity(self) -> None:
        assert check_citations("No sources used.", []).validity is None


@pytest.mark.unit
class TestAggregates:
    def test_mean(self) -> None:
        assert mean([1.0, 2.0, 6.0]) == pytest.approx(3.0)
        assert mean([]) is None

    def test_percentile_uses_the_nearest_rank(self) -> None:
        values = [float(n) for n in range(1, 21)]

        assert percentile(values, 0.95) == 19.0
        assert percentile(values, 1.0) == 20.0
        assert percentile([5.0], 0.5) == 5.0
        assert percentile([], 0.5) is None

    def test_percentile_rejects_a_fraction_outside_zero_to_one(self) -> None:
        with pytest.raises(ValueError, match="between 0 and 1"):
            percentile([1.0], 1.5)


@pytest.fixture(scope="module")
def documents() -> list[FixtureDocument]:
    return build_documents()


@pytest.mark.unit
class TestGoldSet:
    def test_has_five_to_ten_questions(self) -> None:
        assert 5 <= len(load_questions()) <= 10

    def test_every_question_points_at_an_existing_document(self) -> None:
        ids = {doc["id"] for doc in load_gold_set()["documents"]}

        assert all(question.document in ids for question in load_questions())

    def test_question_ids_are_unique(self) -> None:
        ids = [question.id for question in load_questions()]

        assert len(ids) == len(set(ids))

    def test_each_evidence_phrase_is_in_its_own_document_and_nowhere_else(
        self, documents: list[FixtureDocument]
    ) -> None:
        by_id = {doc.id: doc for doc in documents}

        for question in load_questions():
            holders = [
                doc.id for doc in documents if contains_evidence(doc.text, question.evidence)
            ]
            assert holders == [question.document], question.id
            assert normalise(by_id[question.document].text).count(normalise(question.evidence)) == 1

    def test_each_keyword_can_be_found_in_the_document(
        self, documents: list[FixtureDocument]
    ) -> None:
        by_id = {doc.id: doc for doc in documents}

        for question in load_questions():
            for keyword in question.keywords:
                assert normalise(keyword) in normalise(by_id[question.document].text), question.id

    def test_built_files_carry_the_text_through_the_real_parsers(
        self, documents: list[FixtureDocument]
    ) -> None:
        by_id = {doc.id: doc for doc in documents}

        for question in load_questions():
            fixture = by_id[question.document]
            if fixture.mime_type == "application/pdf":
                extracted = parse_pdf(
                    fixture.content, ocr_enabled=False, ocr_trigger_char_threshold=20
                )
            else:
                extracted = parse_docx(fixture.content)
            assert contains_evidence(extracted.full_text(), question.evidence), question.id

    def test_the_docx_fixture_has_headings_for_the_section_filter(
        self, documents: list[FixtureDocument]
    ) -> None:
        docx = next(doc for doc in documents if doc.filename.endswith(".docx"))

        sections = {page.section for page in parse_docx(docx.content).pages}

        assert {"Introduction", "Methods", "Results"} <= sections


@pytest.mark.unit
class TestScoring:
    QUESTION = load_questions()[0]

    def _sources(self, *contents: tuple[str, str]) -> list[dict[str, object]]:
        return [
            {"rank": rank, "document_filename": filename, "content": content}
            for rank, (filename, content) in enumerate(contents, start=1)
        ]

    def test_scores_a_relevant_passage_at_rank_two(self) -> None:
        sources = self._sources(
            ("other.pdf", "unrelated text"),
            ("a.pdf", f"... {self.QUESTION.evidence} ..."),
            ("a.pdf", "more text"),
        )

        result = score_question(self.QUESTION, sources, "a.pdf", 5)

        assert result.chunk_relevant == [False, True, False]
        assert result.reciprocal_rank == pytest.approx(0.5)
        assert result.hit_at_k == 1.0
        assert result.precision_at_k == pytest.approx(1 / 3)
        assert result.document_precision_at_k == pytest.approx(2 / 3)

    def test_orders_sources_by_rank_not_by_arrival(self) -> None:
        sources = [
            {"rank": 2, "document_filename": "a.pdf", "content": "later"},
            {"rank": 1, "document_filename": "a.pdf", "content": self.QUESTION.evidence},
        ]

        result = score_question(self.QUESTION, sources, "a.pdf", 5)

        assert result.reciprocal_rank == 1.0

    def test_summary_and_report_cover_failed_questions(self) -> None:
        ok = score_question(
            self.QUESTION,
            self._sources(("a.pdf", self.QUESTION.evidence)),
            "a.pdf",
            5,
        )
        ok.latency_seconds = 2.0
        ok.citations_emitted, ok.citations_resolved = 2, 1
        failed = score_question(self.QUESTION, [], "a.pdf", 5)
        failed.error = "The language model is not configured on this server."

        summary = summarise([ok, failed], live=False, cost=None)
        report = render_report(summary, [ok, failed], 5)

        assert summary["answered"] == 1 and summary["failed"] == 1
        assert summary["citation_validity"] == pytest.approx(0.5)
        assert summary["keyword_recall"] is None
        assert "not configured" in report
        assert "n/a" in report
