"""The commit-before-response guarantee (found by acceptance testing).

A client that registers and immediately logs in used to fail about one time in three,
because the registration was committed only after its response had been sent. These
tests pin the ordering directly: the commit must happen before the response starts.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import Message, Receive, Scope, Send

from app.db.commit_middleware import HOLDER_KEY, CommitBeforeResponseMiddleware

pytestmark = pytest.mark.unit

App = Callable[[Scope, Receive, Send], Awaitable[None]]


def _session(events: list[str], *, fail: bool = False) -> MagicMock:
    session = MagicMock(spec=AsyncSession)

    async def commit() -> None:
        events.append("commit")
        if fail:
            raise RuntimeError("database went away")

    session.commit = AsyncMock(side_effect=commit)
    session.rollback = AsyncMock(side_effect=lambda: events.append("rollback"))
    return session


def _responder(status: int, *, session: Any = None, deferred: bool = False) -> App:
    """An app that, like a route, registers its session then answers."""

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        holder = scope[HOLDER_KEY]
        if session is not None:
            holder["session"] = session
        if deferred:
            holder["deferred"] = True
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    return app


async def _run(app: App, events: list[str]) -> list[Message]:
    sent: list[Message] = []

    async def send(message: Message) -> None:
        events.append(f"send:{message['type']}")
        sent.append(message)

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    await CommitBeforeResponseMiddleware(app)({"type": "http", "headers": []}, receive, send)
    return sent


async def test_the_commit_happens_before_the_response_starts() -> None:
    events: list[str] = []

    await _run(_responder(201, session=_session(events)), events)

    assert events == ["commit", "send:http.response.start", "send:http.response.body"]


@pytest.mark.parametrize("status", [200, 201, 202, 204, 302])
async def test_every_success_status_commits_first(status: int) -> None:
    events: list[str] = []

    await _run(_responder(status, session=_session(events)), events)

    assert events[0] == "commit"


@pytest.mark.parametrize("status", [400, 401, 403, 404, 409, 422, 429, 500, 502])
async def test_an_error_response_commits_nothing(status: int) -> None:
    """The dependency rolls back on errors; an early commit would defeat that."""
    events: list[str] = []
    session = _session(events)

    await _run(_responder(status, session=session), events)

    assert "commit" not in events
    session.commit.assert_not_called()


async def test_a_route_that_defers_is_left_to_commit_for_itself() -> None:
    events: list[str] = []
    session = _session(events)

    await _run(_responder(200, session=session, deferred=True), events)

    session.commit.assert_not_called()


async def test_a_request_that_never_touched_the_database_is_passed_through() -> None:
    events: list[str] = []

    sent = await _run(_responder(200), events)

    assert [m["type"] for m in sent] == ["http.response.start", "http.response.body"]
    assert "commit" not in events


async def test_a_failed_commit_is_never_reported_as_success() -> None:
    events: list[str] = []

    sent = await _run(_responder(201, session=_session(events, fail=True)), events)

    assert sent[0]["status"] == 500
    body = json.loads(
        b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    )
    assert body["success"] is False
    assert body["error"]["code"] == "INTERNAL_ERROR"
    assert "database went away" not in json.dumps(body), "internal detail must not leak"
    assert "rollback" in events
    # Only the replacement response is sent: not the original 201 or its body.
    assert [m["type"] for m in sent] == ["http.response.start", "http.response.body"]
    assert b"ok" not in b"".join(m.get("body", b"") for m in sent)


async def test_a_non_http_scope_is_untouched() -> None:
    called: list[str] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        called.append(scope["type"])

    async def receive() -> Message:
        return {"type": "lifespan.startup"}

    async def send(message: Message) -> None:
        return None

    await CommitBeforeResponseMiddleware(app)({"type": "lifespan"}, receive, send)

    assert called == ["lifespan"]


async def test_each_request_gets_its_own_holder() -> None:
    holders: list[dict[str, Any]] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        holders.append(scope[HOLDER_KEY])
        await send({"type": "http.response.start", "status": 200, "headers": []})

    events: list[str] = []
    await _run(app, events)
    await _run(app, events)

    assert len(holders) == 2 and holders[0] is not holders[1]
