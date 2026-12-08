"""Commit a request's database work *before* its response is sent.

Why this exists. ``get_db_session`` is a ``yield`` dependency that commits after the
handler. FastAPI runs that cleanup only once the response has gone out, so a client
could receive ``201 Created`` and issue its next request while the commit was still
pending. Registering and then logging in straight away failed for about one request in
three. Calling ``session.commit()`` in every route would fix it one route at a time and
leave every new route open to the same bug; doing it here fixes all of them.

How it works. The middleware gives the request a small holder in the ASGI scope;
``get_db_session`` puts its session there. When the app sends ``http.response.start``
with a success status, the middleware commits first, then lets the response go. If the
commit fails the client gets a 500 instead of a success it could not rely on.

What it leaves alone:

* Error responses (4xx/5xx): nothing is committed early, so ``get_db_session`` rolls the
  work back as before.
* Routes that keep using the session after returning (the query stream) call
  :func:`defer_commit` and manage commits themselves.
* Routes that never touch the database: the holder stays empty and this does nothing.
"""

from __future__ import annotations

import json

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import get_logger

logger = get_logger(__name__)

#: Key under which the per-request holder lives in the ASGI scope.
HOLDER_KEY = "aegis.db_holder"


def register_session(request: Request, session: AsyncSession) -> None:
    """Called by ``get_db_session`` so the middleware can find the request's session."""
    holder = request.scope.get(HOLDER_KEY)
    if holder is not None:
        holder["session"] = session


def defer_commit(request: Request) -> None:
    """Opt this request out of the early commit.

    For a route whose work continues after the handler returns (a streaming response):
    committing at response start would run concurrently with that work on the same
    session. Such a route must commit for itself before it reports success.
    """
    holder = request.scope.get(HOLDER_KEY)
    if holder is not None:
        holder["deferred"] = True


_FAILURE_BODY = json.dumps(
    {
        "success": False,
        "data": None,
        "error": {"code": "INTERNAL_ERROR", "message": "An unexpected error occurred."},
    }
).encode()


class CommitBeforeResponseMiddleware:
    """Pure ASGI middleware: see the module docstring."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        holder: dict[str, object] = {}
        scope[HOLDER_KEY] = holder
        replaced = False

        async def guarded_send(message: Message) -> None:
            nonlocal replaced
            if replaced:
                return  # the original response was replaced by a failure; drop the rest

            if message["type"] == "http.response.start" and message["status"] < 400:
                session = holder.get("session")
                if isinstance(session, AsyncSession) and not holder.get("deferred"):
                    try:
                        await session.commit()
                    except Exception:
                        # The work was not saved, so do not report that it was.
                        logger.exception("db.commit_before_response_failed")
                        await session.rollback()
                        replaced = True
                        await send(
                            {
                                "type": "http.response.start",
                                "status": 500,
                                "headers": [
                                    (b"content-type", b"application/json"),
                                    (b"content-length", str(len(_FAILURE_BODY)).encode()),
                                    *[
                                        (name, value)
                                        for name, value in message.get("headers", [])
                                        if name.lower() == b"x-request-id"
                                    ],
                                ],
                            }
                        )
                        await send({"type": "http.response.body", "body": _FAILURE_BODY})
                        return
            await send(message)

        await self.app(scope, receive, guarded_send)
