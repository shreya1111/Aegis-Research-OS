"""Retrieval and answer metrics for the gold-standard set.

Everything here is a pure function over plain values, so the maths can be tested
without a database, a model or a network.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

_WHITESPACE = re.compile(r"\s+")

#: A citation marker as the answer prompt asks for it: ``[Doc 2, p.4]``.
_DOC_MARKER = re.compile(r"\[\s*(Doc\s*\d+[^\]]*)\]", re.IGNORECASE)


def normalise(text: str) -> str:
    """Lower-case and collapse whitespace, so a PDF's line breaks do not hide a match."""
    return _WHITESPACE.sub(" ", text).strip().lower()


def contains_evidence(passage: str, evidence: str) -> bool:
    """Whether ``passage`` holds the exact evidence phrase for a question."""
    return normalise(evidence) in normalise(passage)


def precision_at_k(relevant_flags: Sequence[bool], k: int) -> float:
    """Share of the first ``k`` results that are relevant.

    ``relevant_flags`` is in rank order. When fewer than ``k`` results came back,
    the share is over the ones that did, so a short list is not punished twice;
    an empty list scores 0.
    """
    if k <= 0:
        raise ValueError("k must be positive.")
    top = relevant_flags[:k]
    return sum(top) / len(top) if top else 0.0


def hit_at_k(relevant_flags: Sequence[bool], k: int) -> float:
    """1.0 if any of the first ``k`` results is relevant, else 0.0."""
    if k <= 0:
        raise ValueError("k must be positive.")
    return 1.0 if any(relevant_flags[:k]) else 0.0


def reciprocal_rank(relevant_flags: Sequence[bool]) -> float:
    """1 / rank of the first relevant result (1-based); 0 when none is relevant."""
    for index, flag in enumerate(relevant_flags, start=1):
        if flag:
            return 1.0 / index
    return 0.0


def keyword_recall(answer: str, keywords: Sequence[str]) -> float:
    """Share of the expected keywords that appear in the answer."""
    if not keywords:
        return 1.0
    haystack = normalise(answer)
    return sum(normalise(keyword) in haystack for keyword in keywords) / len(keywords)


@dataclass(frozen=True)
class CitationCheck:
    """How the citations in one answer held up."""

    emitted: int
    resolved: int

    @property
    def validity(self) -> float | None:
        """Share of emitted citations that point at a retrieved source.

        ``None`` for an answer with no citations at all: nothing to be valid.
        """
        return None if self.emitted == 0 else self.resolved / self.emitted


def check_citations(answer: str, resolved_markers: Sequence[str]) -> CitationCheck:
    """Compare the ``[Doc N, ...]`` markers in an answer against those the server
    resolved to a retrieved source."""
    resolved = {normalise(marker) for marker in resolved_markers}
    emitted = [normalise(match) for match in _DOC_MARKER.findall(answer)]
    return CitationCheck(
        emitted=len(emitted),
        resolved=sum(marker in resolved for marker in emitted),
    )


def mean(values: Sequence[float]) -> float | None:
    """Arithmetic mean, or ``None`` for no values."""
    return sum(values) / len(values) if values else None


def percentile(values: Sequence[float], fraction: float) -> float | None:
    """Nearest-rank percentile (``fraction`` in 0..1); ``None`` for no values."""
    if not values:
        return None
    if not 0.0 <= fraction <= 1.0:
        raise ValueError("fraction must be between 0 and 1.")
    ordered = sorted(values)
    rank = max(1, math.ceil(fraction * len(ordered)))
    return ordered[rank - 1]
