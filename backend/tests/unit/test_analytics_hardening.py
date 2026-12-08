"""Dataset profiling and analysis must record failure, never hang in ``pending``.

Found by acceptance testing: a CSV with a header and no rows made the profile contain
``NaN`` (0 divided by 0), PostgreSQL's JSONB refused it, and the handler that was meant
to mark the dataset ``failed`` then ran on the same broken transaction, so the dataset
stayed ``pending`` forever and the UI showed a spinner that never ended. A file that is
not text did the same.
"""

from __future__ import annotations

import math
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.core.errors import ValidationError
from app.services.analytics_service import AnalyticsService, DatasetRejectedError, _json_safe

pytestmark = pytest.mark.unit


def _service() -> tuple[AnalyticsService, AsyncMock]:
    repo = AsyncMock()
    return AnalyticsService(repository=repo, llm_provider=MagicMock()), repo


class TestJsonSafe:
    def test_nan_and_infinity_become_null(self) -> None:
        assert _json_safe({"a": math.nan, "b": math.inf, "c": -math.inf, "d": 1.5}) == {
            "a": None,
            "b": None,
            "c": None,
            "d": 1.5,
        }

    def test_it_reaches_into_lists_and_nested_dicts(self) -> None:
        value = {"rows": [{"mean": math.nan}, {"mean": 2.0}], "t": (math.inf, 1)}

        assert _json_safe(value) == {"rows": [{"mean": None}, {"mean": 2.0}], "t": [None, 1]}

    def test_other_values_are_left_alone(self) -> None:
        assert _json_safe({"s": "text", "i": 3, "n": None, "b": True}) == {
            "s": "text",
            "i": 3,
            "n": None,
            "b": True,
        }


class TestProfiling:
    async def test_a_normal_csv_is_profiled_and_saved(self) -> None:
        service, repo = _service()
        dataset_id = uuid4()

        profile = await service.profile_dataset(dataset_id, b"name,age\nA,30\nB,40\n")

        repo.update_dataset_profile.assert_awaited_once()
        assert profile["summary"]["row_count"] == 2
        assert profile["columns"]["age"]["mean"] == 35.0
        repo.mark_dataset_failed.assert_not_awaited()

    async def test_an_entirely_empty_column_is_saved_with_nulls_not_nan(self) -> None:
        service, repo = _service()

        await service.profile_dataset(uuid4(), b"a,b\n1,\n2,\n")

        saved: dict[str, Any] = repo.update_dataset_profile.await_args.kwargs["profile_data"]
        column = saved["columns"]["b"]
        assert column["null_percentage"] == 100.0
        assert column["mean"] is None and column["median"] is None
        assert not _contains_non_finite(saved), "PostgreSQL JSONB rejects NaN and Infinity"

    @pytest.mark.parametrize(
        ("content", "reason"),
        [
            (b"a,b\n", "header but no data rows"),
            (b"", "could not be read"),
            (b"\x80\x81\x82\xff" * 40, "UTF-8"),
        ],
        ids=["header-only", "empty", "not-text"],
    )
    async def test_an_unusable_file_is_marked_failed_with_a_reason_the_user_can_read(
        self, content: bytes, reason: str
    ) -> None:
        service, repo = _service()
        dataset_id = uuid4()

        with pytest.raises(ValidationError):
            await service.profile_dataset(dataset_id, content)

        repo.rollback.assert_awaited_once()
        repo.mark_dataset_failed.assert_awaited_once()
        recorded = repo.mark_dataset_failed.await_args.args
        assert recorded[0] == dataset_id
        assert reason in recorded[1]
        repo.update_dataset_profile.assert_not_awaited()

    async def test_the_session_is_rolled_back_before_the_failure_is_recorded(self) -> None:
        """A failed save poisons the transaction; recording the failure must start clean."""
        service, repo = _service()
        order: list[str] = []
        repo.update_dataset_profile.side_effect = RuntimeError("db write failed")
        repo.rollback.side_effect = lambda: order.append("rollback")
        repo.mark_dataset_failed.side_effect = lambda *_: order.append("mark")

        with pytest.raises(ValidationError):
            await service.profile_dataset(uuid4(), b"a\n1\n")

        assert order == ["rollback", "mark"]

    async def test_an_internal_error_message_is_not_stored_for_the_user_to_see(self) -> None:
        service, repo = _service()
        repo.update_dataset_profile.side_effect = RuntimeError("password=hunter2 at /srv/db")

        with pytest.raises(ValidationError):
            await service.profile_dataset(uuid4(), b"a\n1\n")

        recorded = repo.mark_dataset_failed.await_args.args[1]
        assert "hunter2" not in recorded and "/srv" not in recorded
        assert recorded == "The file could not be profiled."


class TestAnalysis:
    async def test_a_failed_analysis_is_recorded_after_a_rollback_with_a_safe_message(self) -> None:
        service, repo = _service()
        order: list[str] = []
        repo.rollback.side_effect = lambda: order.append("rollback")
        repo.mark_analysis_failed.side_effect = lambda *_: order.append("mark")
        service._generate_analysis_code = AsyncMock(  # type: ignore[method-assign]
            side_effect=RuntimeError("secret internal detail")
        )

        with pytest.raises(ValidationError):
            await service.analyze_dataset(uuid4(), uuid4(), "q?", b"a\n1\n", {})

        assert order == ["rollback", "mark"]
        message = repo.mark_analysis_failed.await_args.args[1]
        assert "secret" not in message
        assert message == "The analysis could not be completed."

    async def test_a_message_written_for_the_user_is_kept(self) -> None:
        service, repo = _service()
        service._generate_analysis_code = AsyncMock(  # type: ignore[method-assign]
            return_value="import os"
        )

        with pytest.raises(ValidationError):
            await service.analyze_dataset(uuid4(), uuid4(), "q?", b"a\n1\n", {})

        assert "disallowed" in repo.mark_analysis_failed.await_args.args[1]

    async def test_non_finite_numbers_in_a_result_are_saved_as_null(self) -> None:
        service, repo = _service()
        service._generate_analysis_code = AsyncMock(  # type: ignore[method-assign]
            return_value="result['x'] = float('nan')"
        )
        service._execute_analysis_code = AsyncMock(  # type: ignore[method-assign]
            return_value=({"x": math.nan, "ok": 1.0}, {"y": [math.inf]})
        )
        service._generate_explanation = AsyncMock(return_value="done")  # type: ignore[method-assign]

        await service.analyze_dataset(uuid4(), uuid4(), "q?", b"a\n1\n", {})

        kwargs = repo.update_analysis_result.await_args.kwargs
        assert kwargs["result_data"] == {"x": None, "ok": 1.0}
        assert kwargs["chart_data"] == {"y": [None]}


def _contains_non_finite(value: Any) -> bool:
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, dict):
        return any(_contains_non_finite(item) for item in value.values())
    if isinstance(value, list | tuple):
        return any(_contains_non_finite(item) for item in value)
    return False


def test_a_dataset_rejection_is_a_value_error() -> None:
    assert issubclass(DatasetRejectedError, ValueError)
