"""LLM provider behaviour for a missing key and an exhausted account."""

from __future__ import annotations

from collections.abc import Mapping

import httpx
import pytest

from app.core.errors import LLMProviderError
from app.core.llm.circuit_breaker import CircuitBreaker
from app.core.llm.errors import QuotaExceededError
from app.core.llm.http_chat_provider import HttpChatCompletionsProvider, _is_quota_error
from app.core.llm.provider import Message


class SpyBreaker(CircuitBreaker):
    def __init__(self) -> None:
        super().__init__(failure_threshold=2, reset_seconds=30, name="spy")
        self.failures = 0

    def on_failure(self) -> None:
        self.failures += 1
        super().on_failure()


def _provider(
    *, api_key: str = "sk-test", breaker: CircuitBreaker | None = None
) -> HttpChatCompletionsProvider:
    return HttpChatCompletionsProvider(
        base_url="https://example.test/v1",
        api_key=api_key,
        model_fast="fast",
        model_strong="strong",
        timeout_seconds=5,
        max_retries=2,
        cost_per_1k_input_tokens=0.0,
        cost_per_1k_output_tokens=0.0,
        circuit_breaker=breaker or SpyBreaker(),
        provider_name="openai",
    )


def _response(status: int, body: Mapping[str, object]) -> httpx.Response:
    return httpx.Response(status, json=body)


@pytest.mark.unit
class TestQuotaDetection:
    def test_insufficient_quota_is_a_quota_error(self) -> None:
        body = {"error": {"code": "insufficient_quota", "message": "You have no credits."}}

        assert _is_quota_error(_response(429, body)) is True

    def test_the_credit_balance_exhausted_code_is_a_quota_error(self) -> None:
        body = {
            "error": {
                "type": "insufficient_quota",
                "code": "credit_balance_exhausted",
                "message": "You have no credits remaining.",
            }
        }

        assert _is_quota_error(_response(429, body)) is True

    def test_the_quota_type_alone_is_enough(self) -> None:
        body = {"error": {"type": "insufficient_quota", "code": None, "message": "x"}}

        assert _is_quota_error(_response(429, body)) is True

    def test_a_plain_rate_limit_is_not(self) -> None:
        body = {"error": {"code": "rate_limit_exceeded", "message": "Slow down."}}

        assert _is_quota_error(_response(429, body)) is False

    def test_a_non_json_body_is_not(self) -> None:
        assert _is_quota_error(httpx.Response(429, text="<html>busy</html>")) is False


@pytest.mark.unit
class TestMissingKey:
    async def test_an_empty_key_fails_with_a_clear_message_and_no_network_call(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        breaker = SpyBreaker()
        provider = _provider(api_key="", breaker=breaker)

        async def must_not_run(_payload: dict[str, object]) -> dict[str, object]:
            raise AssertionError("no request should be sent without a key")

        monkeypatch.setattr(provider, "_call_with_retry", must_not_run)

        with pytest.raises(LLMProviderError, match="not configured"):
            await provider.complete([Message(role="user", content="hi")], "strong", 10)

        assert breaker.failures == 0  # a missing key is not a provider outage


@pytest.mark.unit
class TestExhaustedAccount:
    async def test_quota_is_reported_specifically_and_is_not_an_outage(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        breaker = SpyBreaker()
        provider = _provider(breaker=breaker)

        async def out_of_credit(_payload: dict[str, object]) -> dict[str, object]:
            raise QuotaExceededError("no credit")

        monkeypatch.setattr(provider, "_call_with_retry", out_of_credit)

        with pytest.raises(LLMProviderError, match="credit or quota"):
            await provider.complete([Message(role="user", content="hi")], "strong", 10)

        assert breaker.failures == 0

    async def test_a_quota_response_is_not_retried(self, monkeypatch: pytest.MonkeyPatch) -> None:
        provider = _provider()
        attempts = 0

        async def quota_once(_payload: dict[str, object]) -> dict[str, object]:
            nonlocal attempts
            attempts += 1
            raise QuotaExceededError("no credit")

        monkeypatch.setattr(provider, "_call_once", quota_once)

        with pytest.raises(QuotaExceededError):
            await provider._call_with_retry({})

        assert attempts == 1  # max_retries=2, yet only one attempt
