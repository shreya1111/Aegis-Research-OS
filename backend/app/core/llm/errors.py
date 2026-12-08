"""Typed provider-call outcomes, internal to the LLM layer."""

from __future__ import annotations


class TransientProviderError(Exception):
    """A provider call failed in a way worth retrying (timeout, 5xx, 429)."""


class QuotaExceededError(Exception):
    """The provider refused the call because the account has no credit or quota left.

    Not retryable and not an outage: retrying only burns time, and the operator
    needs to be told to top up the account, not that the service is down.
    """


class FatalProviderError(Exception):
    """A provider call failed in a way retrying cannot fix (4xx other than 429)."""
