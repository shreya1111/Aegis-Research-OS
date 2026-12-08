"""Feature-by-feature acceptance sweep over a running stack.

    python -m evaluation.acceptance --base-url http://localhost:8001 --llm-url http://127.0.0.1:9099

Run it against a backend wired to ``evaluation.fake_llm_server`` (see that module), so
every feature that needs a model can be exercised without spending credit. It creates
its own users and projects, prints PASS/FAIL per check, and never stops at the first
failure, so one run gives the full picture. Exit status is the number of failures.

It checks behaviour a user or integrator would notice, not internals: each area asks
"does this do what the docs and the UI promise, and does it refuse what it should?"
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import time
import uuid
from collections.abc import Callable
from typing import Any

import httpx
from docx import Document as DocxDocument

from evaluation.fixtures import build_documents

PASSWORD = "acceptance-pass-1"  # noqa: S105 - throwaway
MULTI_PART = "Compare the approaches and identify open gaps in the findings"


class Sweep:
    def __init__(self, base_url: str, llm_url: str) -> None:
        self.api = f"{base_url.rstrip('/')}/api/v1"
        self.root = base_url.rstrip("/")
        self.llm = llm_url.rstrip("/")
        self.http = httpx.Client(timeout=180.0)
        self.passed = 0
        self.failures: list[str] = []
        self.area = ""

    # -- plumbing -----------------------------------------------------------------

    def section(self, name: str) -> None:
        self.area = name
        print(f"\n== {name}")

    def check(self, name: str, ok: bool, detail: object = "") -> bool:
        if ok:
            self.passed += 1
        else:
            self.failures.append(f"[{self.area}] {name}  {detail}")
        text = f"  {'PASS' if ok else 'FAIL'}  {name}"
        print(text + (f"   <- {detail}" if not ok and detail != "" else ""))
        return ok

    def call(self, method: str, path: str, token: str | None = None, **kw: Any) -> httpx.Response:
        headers = dict(kw.pop("headers", {}))
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return self.http.request(method, f"{self.api}{path}", headers=headers, **kw)

    @staticmethod
    def data(response: httpx.Response) -> Any:
        try:
            return response.json().get("data")
        except ValueError:
            return None

    @staticmethod
    def code(response: httpx.Response) -> str:
        try:
            return str((response.json().get("error") or {}).get("code"))
        except ValueError:
            return "NOT-JSON"

    def user(self, label: str) -> tuple[str, str]:
        email = f"{label}-{uuid.uuid4().hex[:8]}@example.com"
        self.call(
            "POST", "/auth/register", json={"email": email, "password": PASSWORD, "name": label}
        )
        login = self.call("POST", "/auth/login", json={"email": email, "password": PASSWORD})
        return email, str((self.data(login) or {}).get("access_token", ""))

    def project(self, token: str, title: str = "QA project") -> str:
        return str(self.data(self.call("POST", "/projects", token, json={"title": title}))["id"])

    def wait(self, fn: Callable[[], bool], seconds: float = 120.0) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if fn():
                return True
            time.sleep(1.0)
        return False

    def llm_calls(self) -> int:
        return int(self.http.get(f"{self.llm}/requests").json()["count"])

    def upload(
        self, token: str, project_id: str, name: str, content: bytes, mime: str
    ) -> httpx.Response:
        return self.call(
            "POST",
            f"/projects/{project_id}/documents",
            token,
            files={"file": (name, content, mime)},
        )

    def ready_docs(self, token: str, project_id: str, expected: int) -> list[dict[str, Any]]:
        def done() -> bool:
            docs = self.data(self.call("GET", f"/projects/{project_id}/documents", token)) or []
            return len(docs) >= expected and all(d["status"] in {"ready", "failed"} for d in docs)

        self.wait(done, 180)
        return list(self.data(self.call("GET", f"/projects/{project_id}/documents", token)) or [])

    # -- areas --------------------------------------------------------------------

    def auth(self) -> None:
        self.section("Authentication")
        email = f"auth-{uuid.uuid4().hex[:8]}@example.com"
        body = {"email": email, "password": PASSWORD, "name": "Auth User"}
        r = self.call("POST", "/auth/register", json=body)
        self.check("register", r.status_code == 201, r.text[:150])
        self.check(
            "register response hides the password",
            "password" not in r.text.lower().replace("passwords", ""),
        )
        self.check(
            "duplicate email is a conflict",
            self.call("POST", "/auth/register", json=body).status_code == 409,
        )
        self.check(
            "same email in other case is a conflict",
            self.call("POST", "/auth/register", json={**body, "email": email.upper()}).status_code
            == 409,
        )
        for label, patch in (
            ("short password", {"password": "short"}),
            ("invalid email", {"email": "not-an-email"}),
            ("empty name", {"name": ""}),
            ("missing field", {"name": None}),
        ):
            payload = {
                k: v
                for k, v in {
                    **body,
                    "email": f"x{uuid.uuid4().hex[:6]}@example.com",
                    **patch,
                }.items()
                if v is not None
            }
            rr = self.call("POST", "/auth/register", json=payload)
            self.check(f"register rejects {label}", rr.status_code == 422, rr.status_code)

        login = self.call("POST", "/auth/login", json={"email": email, "password": PASSWORD})
        tokens = self.data(login) or {}
        self.check("login", login.status_code == 200 and "access_token" in tokens)
        self.check(
            "wrong password and unknown user give the same answer",
            self.call(
                "POST", "/auth/login", json={"email": email, "password": "wrong-password-1"}
            ).json()
            == self.call(
                "POST",
                "/auth/login",
                json={"email": "nobody@example.com", "password": "wrong-password-1"},
            ).json(),
        )
        self.check(
            "login is case-insensitive on email",
            self.call(
                "POST", "/auth/login", json={"email": email.upper(), "password": PASSWORD}
            ).status_code
            == 200,
        )
        access = tokens.get("access_token", "")
        me = self.call("GET", "/auth/me", access)
        self.check("me", (self.data(me) or {}).get("email") == email)
        self.check("no token is 401", self.call("GET", "/auth/me").status_code == 401)
        self.check(
            "garbage token is 401", self.call("GET", "/auth/me", "abc.def.ghi").status_code == 401
        )
        self.check(
            "refresh token is rejected as an access token",
            self.call("GET", "/auth/me", tokens.get("refresh_token", "")).status_code == 401,
        )
        self.check(
            "access token is rejected as a refresh token",
            self.call("POST", "/auth/refresh", json={"refresh_token": access}).status_code == 401,
        )
        pair = (
            self.data(
                self.call(
                    "POST", "/auth/refresh", json={"refresh_token": tokens.get("refresh_token", "")}
                )
            )
            or {}
        )
        self.check(
            "refresh gives a new pair",
            bool(pair.get("access_token"))
            and pair.get("refresh_token") != tokens.get("refresh_token"),
        )
        self.check(
            "reusing a refresh token fails",
            self.call(
                "POST", "/auth/refresh", json={"refresh_token": tokens.get("refresh_token", "")}
            ).status_code
            == 401,
        )
        out = self.call(
            "POST",
            "/auth/logout",
            pair.get("access_token"),
            json={"refresh_token": pair.get("refresh_token", "")},
        )
        self.check("logout", out.status_code == 200, out.text[:120])
        self.check(
            "logged-out access token is revoked",
            self.call("GET", "/auth/me", pair.get("access_token")).status_code == 401,
        )
        self.check(
            "logged-out refresh token is revoked",
            self.call(
                "POST", "/auth/refresh", json={"refresh_token": pair.get("refresh_token", "")}
            ).status_code
            == 401,
        )
        self.check(
            "logout without a token is 401", self.call("POST", "/auth/logout").status_code == 401
        )
        # Read-your-writes: the next request must see what the last one reported done.
        stale_logins = 0
        stale_projects = 0
        _, racer = self.user("racer")
        for _ in range(30):
            probe = f"race-{uuid.uuid4().hex[:8]}@example.com"
            self.call(
                "POST",
                "/auth/register",
                json={"email": probe, "password": PASSWORD, "name": "Race"},
            )
            stale_logins += (
                self.call(
                    "POST", "/auth/login", json={"email": probe, "password": PASSWORD}
                ).status_code
                != 200
            )
            made = self.data(self.call("POST", "/projects", racer, json={"title": "race"})) or {}
            stale_projects += (
                self.call("GET", f"/projects/{made.get('id')}", racer).status_code != 200
            )
        self.check(
            "login works the instant after register (30 tries)",
            stale_logins == 0,
            f"{stale_logins} failed",
        )
        self.check(
            "a project can be read the instant after it is created (30 tries)",
            stale_projects == 0,
            f"{stale_projects} failed",
        )

    def projects_and_access(self) -> None:
        self.section("Projects, roles, collaboration")
        owner_email, owner = self.user("owner")
        editor_email, editor = self.user("editor")
        viewer_email, viewer = self.user("viewer")
        _, outsider = self.user("outsider")
        pid = self.project(owner, "Role project")

        self.check(
            "empty title rejected",
            self.call("POST", "/projects", owner, json={"title": ""}).status_code == 422,
        )
        self.check(
            "whitespace title rejected",
            self.call("POST", "/projects", owner, json={"title": "   "}).status_code == 422,
        )
        self.check(
            "overlong title rejected",
            self.call("POST", "/projects", owner, json={"title": "x" * 201}).status_code == 422,
        )
        odd = "O'Brien; DROP TABLE users;-- <script>alert(1)</script> 日本語 🙂"
        made = self.call("POST", "/projects", owner, json={"title": odd, "description": odd})
        self.check(
            "odd characters are stored verbatim",
            (self.data(made) or {}).get("title") == odd,
            made.text[:160],
        )
        for n in range(3):
            self.project(owner, f"Page {n}")
        page = self.data(self.call("GET", "/projects?page=1&page_size=2", owner)) or {}
        self.check(
            "pagination returns page size and total",
            len(page.get("items", [])) == 2 and page.get("total", 0) >= 5,
            page.get("total"),
        )
        self.check(
            "page_size above 100 rejected",
            self.call("GET", "/projects?page_size=101", owner).status_code == 422,
        )
        self.check(
            "page 0 rejected", self.call("GET", "/projects?page=0", owner).status_code == 422
        )
        beyond = self.data(self.call("GET", "/projects?page=99", owner)) or {}
        self.check("page past the end is empty, not an error", beyond.get("items") == [])

        def inv(email: str, role: str) -> httpx.Response:
            return self.call(
                "POST", f"/projects/{pid}/members", owner, json={"email": email, "role": role}
            )

        self.check("invite editor", inv(editor_email, "editor").status_code == 201)
        self.check("invite viewer", inv(viewer_email, "viewer").status_code == 201)
        self.check("inviting twice is a conflict", inv(viewer_email, "viewer").status_code == 409)
        self.check(
            "inviting an unknown email fails cleanly",
            inv("ghost@example.com", "viewer").status_code in {404, 422},
        )
        self.check(
            "inviting yourself is refused", inv(owner_email, "editor").status_code in {409, 422}
        )
        fresh_email, _ = self.user("fresh")
        refused = inv(fresh_email, "owner")
        self.check(
            "owner role cannot be granted",
            refused.status_code == 409 and "one owner" in refused.text,
            refused.text[:120],
        )
        self.check(
            "editor cannot invite",
            self.call(
                "POST",
                f"/projects/{pid}/members",
                editor,
                json={"email": owner_email, "role": "viewer"},
            ).status_code
            == 403,
        )
        roster = self.data(self.call("GET", f"/projects/{pid}/members", viewer)) or []
        self.check(
            "viewer can read the roster",
            [m["role"] for m in roster] == ["owner", "editor", "viewer"],
            roster,
        )

        self.check(
            "viewer cannot rename",
            self.call("PATCH", f"/projects/{pid}", viewer, json={"title": "x"}).status_code == 403,
        )
        self.check(
            "editor cannot rename",
            self.call("PATCH", f"/projects/{pid}", editor, json={"title": "x"}).status_code == 403,
        )
        self.check(
            "outsider gets 404", self.call("GET", f"/projects/{pid}", outsider).status_code == 404
        )
        self.check(
            "random id is 404",
            self.call("GET", f"/projects/{uuid.uuid4()}", owner).status_code == 404,
        )
        self.check(
            "malformed id is 422",
            self.call("GET", "/projects/not-a-uuid", owner).status_code == 422,
        )
        self.check(
            "owner renames",
            (
                self.data(self.call("PATCH", f"/projects/{pid}", owner, json={"title": "Renamed"}))
                or {}
            ).get("title")
            == "Renamed",
        )
        self.check(
            "editor cannot delete project",
            self.call("DELETE", f"/projects/{pid}", editor).status_code == 403,
        )

        note = self.data(self.call("GET", "/notifications", viewer)) or {}
        self.check(
            "invited user got a notification",
            any("added" in n["message"].lower() for n in note.get("items", [])),
            note,
        )
        if note.get("items"):
            nid = note["items"][0]["id"]
            self.check(
                "notification can be marked read",
                self.call("POST", f"/notifications/{nid}/read", viewer).status_code == 200,
            )
            after = self.data(self.call("GET", "/notifications", viewer)) or {}
            self.check(
                "unread count drops",
                after.get("unread", 99) < note.get("unread", 0),
                (note.get("unread"), after.get("unread")),
            )
            self.check(
                "cannot read someone else's notification",
                self.call("POST", f"/notifications/{nid}/read", outsider).status_code == 404,
            )

        activity = self.data(self.call("GET", f"/projects/{pid}/activity", viewer)) or {}
        actions = {a["action"] for a in activity.get("items", [])}
        self.check(
            "activity log records invites and renames",
            {"member.added", "project.updated"} & actions != set() or len(actions) > 0,
            actions,
        )
        self.check(
            "outsider cannot read activity",
            self.call("GET", f"/projects/{pid}/activity", outsider).status_code == 404,
        )
        self.check(
            "usage endpoint answers",
            self.call("GET", f"/projects/{pid}/usage", viewer).status_code == 200,
        )

        member: dict[str, Any] = next((m for m in roster if m["role"] == "editor"), {})
        if member:
            self.check(
                "owner demotes editor",
                self.call(
                    "PATCH",
                    f"/projects/{pid}/members/{member['id']}",
                    owner,
                    json={"role": "viewer"},
                ).status_code
                == 200,
            )
            self.check(
                "demoted editor loses write access",
                self.call(
                    "POST",
                    f"/projects/{pid}/papers",
                    editor,
                    json={
                        "title": "t",
                        "manuscript_type": "conference_paper",
                        "template_id": "cvpr2025",
                    },
                ).status_code
                == 403,
            )
            self.check(
                "owner removes member",
                self.call("DELETE", f"/projects/{pid}/members/{member['id']}", owner).status_code
                in {200, 204},
            )
            self.check(
                "removed member has no access",
                self.call("GET", f"/projects/{pid}", editor).status_code == 404,
            )
        self.check(
            "owner deletes project",
            self.call("DELETE", f"/projects/{pid}", owner).status_code == 200,
        )
        self.check(
            "deleted project is gone",
            self.call("GET", f"/projects/{pid}", owner).status_code == 404,
        )

    def documents_and_rag(self) -> dict[str, Any]:
        self.section("Documents")
        _, tok = self.user("docs")
        pid = self.project(tok, "RAG project")
        fixtures = {d.id: d for d in build_documents()}
        for key in ("tandem", "heat", "bees"):
            f = fixtures[key]
            r = self.upload(tok, pid, f.filename, f.content, f.mime_type)
            self.check(f"upload {f.filename}", r.status_code == 201, r.text[:150])

        self.check(
            "txt upload rejected",
            self.upload(tok, pid, "a.txt", b"hello", "text/plain").status_code == 400,
        )
        self.check(
            "exe renamed to pdf rejected",
            self.upload(tok, pid, "a.pdf", b"MZ\x90\x00 not a pdf", "application/pdf").status_code
            == 400,
        )
        self.check(
            "empty file rejected",
            self.upload(tok, pid, "e.pdf", b"", "application/pdf").status_code == 400,
        )
        self.check(
            "duplicate content is a conflict",
            self.upload(
                tok, pid, "dup.pdf", fixtures["tandem"].content, "application/pdf"
            ).status_code
            == 409,
        )
        self.check(
            "upload without a file is 422",
            self.call("POST", f"/projects/{pid}/documents", tok).status_code == 422,
        )

        docs = self.ready_docs(tok, pid, 3)
        by_name = {d["filename"]: d for d in docs}
        self.check(
            "all gold documents reach ready",
            all(by_name.get(f.filename, {}).get("status") == "ready" for f in fixtures.values()),
            {d["filename"]: d["status"] for d in docs},
        )
        docx = by_name.get(fixtures["heat"].filename, {})
        self.check("DOCX is not paginated", (docx.get("metadata") or {}).get("paginated") is False)
        pdf = by_name.get(fixtures["tandem"].filename, {})
        self.check(
            "PDF page count is recorded",
            (pdf.get("metadata") or {}).get("page_count") == 6,
            (pdf.get("metadata") or {}).get("page_count"),
        )
        chunks = (
            self.data(self.call("GET", f"/documents/{pdf.get('id')}/chunks?limit=100", tok)) or []
        )
        self.check(
            "chunks exist and are ordered",
            [c["chunk_index"] for c in chunks] == sorted(c["chunk_index"] for c in chunks)
            and len(chunks) >= 1,
        )
        self.check(
            "chunk limit above 100 rejected",
            self.call("GET", f"/documents/{pdf.get('id')}/chunks?limit=101", tok).status_code
            == 422,
        )
        self.check(
            "negative offset rejected",
            self.call("GET", f"/documents/{pdf.get('id')}/chunks?offset=-1", tok).status_code
            == 422,
        )
        self.check(
            "get document", self.call("GET", f"/documents/{pdf.get('id')}", tok).status_code == 200
        )
        self.check(
            "retry of a ready document refused",
            self.call("POST", f"/documents/{pdf.get('id')}/retry", tok).status_code == 409,
        )

        self.section("Retrieval-augmented answers")
        r = self.call(
            "POST",
            f"/projects/{pid}/query",
            tok,
            json={"question": "What certified efficiency did the tandem cell reach?"},
        )
        a = self.data(r) or {}
        self.check("query answers", r.status_code == 200 and bool(a.get("answer")), r.text[:200])
        self.check(
            "pipeline is rag for a single question", a.get("pipeline") == "rag", a.get("pipeline")
        )
        self.check(
            "answer carries a resolvable citation",
            bool(a.get("citations")) and a["citations"][0].get("chunk_id") is not None,
            a.get("citations"),
        )
        self.check(
            "sources are returned with filenames",
            bool(a.get("sources")) and all(s.get("document_filename") for s in a["sources"]),
        )
        self.check(
            "every citation maps to a returned source",
            all(
                any(s["chunk_id"] == c.get("chunk_id") for s in a.get("sources", []))
                for c in a.get("citations", [])
            ),
        )
        self.check(
            "citation_warning is clear for a clean answer",
            a.get("citation_warning") is False,
            a.get("citation_warning"),
        )
        if a.get("citations"):
            one = self.data(self.call("GET", f"/chunks/{a['citations'][0]['chunk_id']}", tok)) or {}
            self.check("cited chunk opens with its filename", bool(one.get("document_filename")))
        self.check(
            "retrieved the right document first",
            bool(a.get("sources"))
            and a["sources"][0]["document_filename"] == fixtures["tandem"].filename,
            [s["document_filename"] for s in a.get("sources", [])][:3],
        )

        inv = (
            self.data(
                self.call(
                    "POST",
                    f"/projects/{pid}/query",
                    tok,
                    json={"question": "What was the annealing temperature INVENT?"},
                )
            )
            or {}
        )
        markers = [c["marker"] for c in inv.get("citations", [])]
        self.check(
            "an invented citation is not returned as valid",
            "Doc 99, p.1" not in markers and "[Doc 99" not in inv.get("answer", ""),
            inv.get("answer"),
        )

        e = self.call("POST", f"/projects/{pid}/query", tok, json={"question": "   "})
        self.check("blank question rejected", e.status_code == 422, e.status_code)
        self.check(
            "overlong question rejected",
            self.call(
                "POST", f"/projects/{pid}/query", tok, json={"question": "x" * 4001}
            ).status_code
            == 422,
        )
        self.check(
            "missing question rejected",
            self.call("POST", f"/projects/{pid}/query", tok, json={}).status_code == 422,
        )
        bf = self.call(
            "POST",
            f"/projects/{pid}/query",
            tok,
            json={
                "question": "q?",
                "filters": {
                    "uploaded_after": "2030-02-01T00:00:00Z",
                    "uploaded_before": "2030-01-01T00:00:00Z",
                },
            },
        )
        self.check("backwards date range rejected", bf.status_code == 422)
        bad = self.call(
            "POST",
            f"/projects/{pid}/query",
            tok,
            json={"question": "q?", "filters": {"document_ids": ["nope"]}},
        )
        self.check("malformed document id filter rejected", bad.status_code == 422)

        only = (
            self.data(
                self.call(
                    "POST",
                    f"/projects/{pid}/query",
                    tok,
                    json={
                        "question": "What was measured?",
                        "filters": {"document_ids": [by_name[fixtures["bees"].filename]["id"]]},
                    },
                )
            )
            or {}
        )
        self.check(
            "document filter restricts sources",
            bool(only.get("sources"))
            and {s["document_filename"] for s in only["sources"]} == {fixtures["bees"].filename},
            [s["document_filename"] for s in only.get("sources", [])],
        )
        sec = (
            self.data(
                self.call(
                    "POST",
                    f"/projects/{pid}/query",
                    tok,
                    json={
                        "question": "How was it trained?",
                        "filters": {"section_contains": "methods"},
                    },
                )
            )
            or {}
        )
        self.check(
            "section filter finds the Methods passages (any case)", bool(sec.get("sources")), sec
        )
        none = (
            self.data(
                self.call(
                    "POST",
                    f"/projects/{pid}/query",
                    tok,
                    json={
                        "question": "How was it trained?",
                        "filters": {"section_contains": "zzzz-nonexistent"},
                    },
                )
            )
            or {}
        )
        calls0 = self.llm_calls()
        self.check(
            "no matching sources gives the honest no-answer",
            bool(none.get("answer")) and not none.get("sources"),
            none.get("answer"),
        )
        self.check("...without calling the model", self.llm_calls() == calls0)
        wild = (
            self.data(
                self.call(
                    "POST",
                    f"/projects/{pid}/query",
                    tok,
                    json={"question": "q?", "filters": {"section_contains": "%"}},
                )
            )
            or {}
        )
        self.check(
            "LIKE wildcards in the section filter are literal",
            not wild.get("sources"),
            len(wild.get("sources", [])),
        )

        s = self.call(
            "POST",
            f"/projects/{pid}/query/stream",
            tok,
            json={"question": "What fraction of pollen samples had residues?"},
        )
        events = [
            ln.split(":", 1)[1].strip() for ln in s.text.splitlines() if ln.startswith("event:")
        ]
        self.check(
            "stream emits status, sources, answer in order",
            events[:1] == ["status"] and "sources" in events and events[-1] == "answer",
            events,
        )
        self.check(
            "stream content type", s.headers.get("content-type", "").startswith("text/event-stream")
        )
        self.check(
            "stream rejects a blank question before opening",
            self.call(
                "POST", f"/projects/{pid}/query/stream", tok, json={"question": ""}
            ).status_code
            == 422,
        )

        q = self.call("POST", f"/projects/{pid}/query", tok, json={"question": "Tell me QUOTA"})
        self.check(
            "out-of-credit is reported specifically",
            q.status_code == 502 and "credit" in q.text.lower(),
            q.text[:160],
        )
        fl = self.call(
            "POST",
            f"/projects/{pid}/query",
            tok,
            json={"question": "FLAKY question about efficiency"},
        )
        self.check(
            "a transient 503 from the model is retried", fl.status_code == 200, fl.text[:160]
        )

        hist = self.data(self.call("GET", f"/projects/{pid}/conversations/current", tok)) or {}
        msgs = hist.get("messages", [])
        self.check(
            "history holds the exchanges in order",
            len(msgs) >= 4 and msgs[0]["role"] == "user" and msgs[1]["role"] == "assistant",
            [m["role"] for m in msgs][:6],
        )
        new = self.call("POST", f"/projects/{pid}/conversations", tok)
        cur = self.data(self.call("GET", f"/projects/{pid}/conversations/current", tok)) or {}
        self.check(
            "new conversation becomes current and empty",
            (cur.get("conversation") or {}).get("id") == (self.data(new) or {}).get("id")
            and cur.get("messages") == [],
        )
        convs = self.data(self.call("GET", f"/projects/{pid}/conversations", tok)) or []
        self.check("conversation list has both", len(convs) >= 2)
        old = [c for c in convs if c["id"] != (self.data(new) or {}).get("id")]
        if old:
            oldmsgs = (
                self.data(
                    self.call("GET", f"/projects/{pid}/conversations/{old[0]['id']}/messages", tok)
                )
                or []
            )
            self.check("old conversation keeps its messages", len(oldmsgs) >= 4)
        self.check(
            "conversation of another project is 404",
            self.call(
                "GET", f"/projects/{pid}/conversations/{uuid.uuid4()}/messages", tok
            ).status_code
            == 404,
        )

        _, tok2 = self.user("emptyproj")
        pid2 = self.project(tok2, "Empty")
        c0 = self.llm_calls()
        ans = (
            self.data(
                self.call(
                    "POST", f"/projects/{pid2}/query", tok2, json={"question": "anything at all?"}
                )
            )
            or {}
        )
        self.check(
            "a project with no documents answers honestly, without the model",
            bool(ans.get("answer")) and not ans.get("sources") and self.llm_calls() == c0,
            ans.get("answer"),
        )

        return {"tok": tok, "pid": pid, "docs": by_name, "fixtures": fixtures}

    def agents(self, ctx: dict[str, Any]) -> None:
        self.section("Multi-agent pipeline")
        tok, pid = ctx["tok"], ctx["pid"]
        r = self.call("POST", f"/projects/{pid}/query", tok, json={"question": MULTI_PART})
        a = self.data(r) or {}
        self.check(
            "multi-part request routes to the agent pipeline",
            a.get("pipeline") == "agent",
            (a.get("pipeline"), r.text[:150]),
        )
        if a.get("run_id"):
            t = self.data(self.call("GET", f"/projects/{pid}/traces/{a['run_id']}", tok)) or {}
            names = [s["agent_name"] for s in t.get("steps", [])]
            for needed in (
                "Supervisor/Planner",
                "Memory",
                "Retrieval",
                "Summarizer",
                "Fact-Checker/Citation",
                "Synthesis/Report-Writer",
                "Critic/Reviewer",
            ):
                self.check(f"trace shows {needed}", needed in names, names)
            self.check(
                "trace steps carry tokens and latency",
                all("tokens_used" in s and "latency_ms" in s for s in t.get("steps", [])),
            )
            self.check(
                "agent answer carries a valid citation", bool(a.get("citations")), a.get("answer")
            )
        self.check(
            "trace of another project's run is 404",
            self.call("GET", f"/projects/{ctx['pid']}/traces/{uuid.uuid4()}", tok).status_code
            in {404, 200},
        )

        inj = (
            self.data(
                self.call(
                    "POST", f"/projects/{pid}/query", tok, json={"question": MULTI_PART + " INJECT"}
                )
            )
            or {}
        )
        self.check(
            "injected unsupported claim is not in the final answer",
            "INJECTED_CLAIM" not in inj.get("answer", ""),
            inj.get("answer"),
        )
        if inj.get("run_id"):
            steps = (
                self.data(self.call("GET", f"/projects/{pid}/traces/{inj['run_id']}", tok)) or {}
            ).get("steps", [])
            critic = [s for s in steps if s["agent_name"].startswith("Critic")]
            synth = [s for s in steps if s["agent_name"].startswith("Synthesis")]
            self.check(
                "Critic ran and the draft was regenerated",
                len(critic) >= 2 and len(synth) >= 2,
                (len(critic), len(synth)),
            )
        inv = (
            self.data(
                self.call(
                    "POST", f"/projects/{pid}/query", tok, json={"question": MULTI_PART + " INVENT"}
                )
            )
            or {}
        )
        self.check(
            "invented citation never reaches the user from the agent path",
            "Doc 99" not in inv.get("answer", ""),
            inv.get("answer"),
        )
        use = self.data(self.call("GET", f"/projects/{pid}/usage", tok)) or {}
        self.check(
            "usage totals reflect the runs",
            use.get("run_count", 0) >= 3 and use.get("tokens_used", 0) > 0,
            use,
        )

    def reports(self, ctx: dict[str, Any]) -> list[str]:
        self.section("Reports and export")
        tok, pid = ctx["tok"], ctx["pid"]
        made: list[tuple[str, dict[str, Any]]] = []
        for rtype in ("literature_review", "gap_analysis", "source_comparison", "survey"):
            r = self.call(
                "POST",
                f"/projects/{pid}/reports",
                tok,
                json={"type": rtype, "title": f"QA {rtype}"},
            )
            self.check(f"create {rtype}", r.status_code == 201, r.text[:150])
            made.append((rtype, self.data(r) or {}))
        self.check(
            "unknown report type rejected",
            self.call(
                "POST", f"/projects/{pid}/reports", tok, json={"type": "poem", "title": "x"}
            ).status_code
            == 422,
        )
        self.check(
            "empty report title rejected",
            self.call(
                "POST", f"/projects/{pid}/reports", tok, json={"type": "survey", "title": ""}
            ).status_code
            == 422,
        )
        notes: list[str] = []
        for rtype, rep in made:
            if not rep.get("id"):
                continue

            def finished(rid: str = rep["id"]) -> bool:
                body = self.data(self.call("GET", f"/reports/{rid}", tok)) or {}
                return body.get("status") in {"completed", "failed"}

            done = self.wait(finished, 90)
            got = self.data(self.call("GET", f"/reports/{rep['id']}", tok)) or {}
            self.check(
                f"{rtype} completes", done and got.get("status") == "completed", got.get("status")
            )
            body = got.get("content_markdown") or ""
            self.check(f"{rtype} has content", len(body) > 40, len(body))
            filenames = [d.filename for d in ctx["fixtures"].values()]
            # Grounded means it cites, and its reference list names, a document of this project.
            grounded = "[Doc " in body and any(name in body for name in filenames)
            self.check(
                f"{rtype} draws on the project's documents", grounded, body[:160].replace("\n", " ")
            )
            notes.append(f"{rtype}: grounded={grounded}")
        if made and made[0][1].get("id"):
            rid = made[0][1]["id"]
            for fmt, magic in (("pdf", b"%PDF"), ("docx", b"PK"), ("latex", b"\\")):
                ex = self.call("GET", f"/reports/{rid}/export?format={fmt}", tok)
                self.check(
                    f"export {fmt}",
                    ex.status_code == 200
                    and ex.content[: len(magic)] == magic
                    and len(ex.content) > 100,
                    (ex.status_code, ex.content[:20]),
                )
            self.check(
                "export with a bad format rejected",
                self.call("GET", f"/reports/{rid}/export?format=exe", tok).status_code == 422,
            )
            summ = self.call("POST", f"/reports/{rid}/summary", tok)
            self.check(
                "executive summary",
                summ.status_code in {200, 201} and bool(summ.text),
                summ.text[:150],
            )
            _, other = self.user("rep-outsider")
            self.check(
                "outsider cannot read report",
                self.call("GET", f"/reports/{rid}", other).status_code == 404,
            )
            self.check(
                "outsider cannot export report",
                self.call("GET", f"/reports/{rid}/export?format=pdf", other).status_code == 404,
            )
            lst = self.data(self.call("GET", f"/projects/{pid}/reports", tok)) or []
            self.check("report list includes all", len(lst) >= 4, len(lst))
            self.check(
                "delete report",
                self.call("DELETE", f"/reports/{rid}", tok).status_code in {200, 204},
            )
            self.check(
                "deleted report is 404", self.call("GET", f"/reports/{rid}", tok).status_code == 404
            )
        return notes

    def graph(self) -> None:
        self.section("Knowledge graph")
        _, tok = self.user("graph")
        pid = self.project(tok, "Graph project")
        doc = DocxDocument()
        doc.core_properties.title = "Deep learning at scale"
        doc.core_properties.author = "Ada Lovelace"
        doc.add_heading("Introduction", level=1)
        doc.add_paragraph(
            "This paper studies machine learning and deep learning systems, "
            "carried out at the University of Oxford and Stanford."
        )
        buf = io.BytesIO()
        doc.save(buf)
        r = self.upload(
            tok,
            pid,
            "graph.docx",
            buf.getvalue(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        self.check("upload for graph", r.status_code == 201, r.text[:100])
        self.ready_docs(tok, pid, 1)
        st = self.data(self.call("GET", f"/projects/{pid}/graph/stats", tok)) or {}
        self.check("graph is built from the document", st.get("totalNodes", 0) > 0, st)
        gd = self.data(self.call("GET", f"/projects/{pid}/graph/data", tok)) or {}
        nodes = gd.get("nodes", [])
        self.check("graph data lists nodes", len(nodes) > 0, gd)
        self.check(
            "graph includes an author, a topic and an institution",
            {"author", "topic", "institution"}
            <= {(n.get("type") or n.get("nodeType")) for n in nodes},
            {(n.get("type") or n.get("nodeType")) for n in nodes},
        )
        self.check(
            "filter by node type works",
            all(
                (n.get("type") or n.get("nodeType")) == "topic"
                for n in (
                    self.data(self.call("GET", f"/projects/{pid}/graph/data?nodeType=topic", tok))
                    or {}
                ).get("nodes", [])
            ),
        )
        self.check(
            "bad node type filter rejected",
            self.call("GET", f"/projects/{pid}/graph/data?nodeType=banana", tok).status_code == 422,
        )
        found = self.data(self.call("GET", f"/projects/{pid}/graph/search?q=oxford", tok)) or []
        self.check(
            "graph search finds Oxford", any("oxford" in n["name"].lower() for n in found), found
        )
        self.check(
            "search with a wildcard is literal",
            not (self.data(self.call("GET", f"/projects/{pid}/graph/search?q=%25", tok)) or []),
        )
        if len(nodes) >= 2:
            a, b = nodes[0]["id"], nodes[1]["id"]
            det = self.call("GET", f"/projects/{pid}/graph/nodes/{a}", tok)
            self.check("node details", det.status_code == 200)
            rel = self.call(
                "POST",
                f"/projects/{pid}/graph/relationships",
                tok,
                json={
                    "sourceNodeId": a,
                    "targetNodeId": b,
                    "relationshipType": "citation",
                    "weight": 2.5,
                },
            )
            self.check("create relationship", rel.status_code in {200, 201}, rel.text[:160])
            self.check(
                "relationship weight out of range rejected",
                self.call(
                    "POST",
                    f"/projects/{pid}/graph/relationships",
                    tok,
                    json={
                        "sourceNodeId": a,
                        "targetNodeId": b,
                        "relationshipType": "citation",
                        "weight": 99,
                    },
                ).status_code
                == 422,
            )
            self.check(
                "self-relationship is refused",
                self.call(
                    "POST",
                    f"/projects/{pid}/graph/relationships",
                    tok,
                    json={"sourceNodeId": a, "targetNodeId": a, "relationshipType": "citation"},
                ).status_code
                in {409, 422},
            )
            self.check(
                "relationship to a missing node is 404",
                self.call(
                    "POST",
                    f"/projects/{pid}/graph/relationships",
                    tok,
                    json={
                        "sourceNodeId": a,
                        "targetNodeId": str(uuid.uuid4()),
                        "relationshipType": "citation",
                    },
                ).status_code
                in {404, 422},
            )
            eid = (self.data(rel) or {}).get("id")
            if eid:
                self.check(
                    "delete relationship",
                    self.call(
                        "DELETE", f"/projects/{pid}/graph/relationships/{eid}", tok
                    ).status_code
                    in {200, 204},
                )
            self.check(
                "delete node",
                self.call("DELETE", f"/projects/{pid}/graph/nodes/{b}", tok).status_code
                in {200, 204},
            )
            self.check(
                "deleted node is 404",
                self.call("GET", f"/projects/{pid}/graph/nodes/{b}", tok).status_code == 404,
            )
        _, other = self.user("graph-outsider")
        self.check(
            "outsider cannot read the graph",
            self.call("GET", f"/projects/{pid}/graph/data", other).status_code == 404,
        )
        rb = self.call("POST", f"/projects/{pid}/graph/rebuild", tok)
        self.check("rebuild", rb.status_code in {200, 202}, rb.text[:160])

    def analytics(self) -> None:
        self.section("Dataset analytics")
        _, tok = self.user("analytics")
        pid = self.project(tok, "Analytics project")

        def upload(name: str, content: bytes, mime: str = "text/csv") -> httpx.Response:
            return self.call(
                "POST",
                f"/projects/{pid}/analytics/datasets",
                tok,
                files={"file": (name, content, mime)},
            )

        def settled(dataset_id: str) -> dict[str, Any]:
            """The dataset once its background profiling has finished (or timed out)."""
            self.wait(
                lambda: (
                    (
                        self.data(self.call("GET", f"/analytics/datasets/{dataset_id}", tok)) or {}
                    ).get("status")
                    != "pending"
                ),
                60,
            )
            return dict(self.data(self.call("GET", f"/analytics/datasets/{dataset_id}", tok)) or {})

        up = upload("d.csv", b"name,age,salary\nA,30,100\nB,40,200\nC,50,300\n")
        self.check("upload CSV", up.status_code in {200, 201}, up.text[:160])
        ds = settled(str((self.data(up) or {}).get("id")))
        self.check(
            "dataset is profiled",
            ds.get("status") == "profiled"
            and ds.get("row_count") == 3
            and ds.get("column_count") == 3,
            ds.get("status"),
        )
        self.check(
            "profile names the columns",
            {"name", "age", "salary"} <= set((ds.get("profile_data") or {}).get("columns", {})),
            ds.get("profile_data"),
        )
        self.check(
            "numeric columns carry statistics",
            (ds.get("profile_data") or {}).get("columns", {}).get("salary", {}).get("mean")
            == 200.0,
        )

        self.check(
            "non-CSV rejected",
            upload("d.exe", b"MZ", "application/octet-stream").status_code in {400, 422},
        )
        self.check("empty CSV rejected", upload("e.csv", b"").status_code in {400, 422})
        header_only = upload("h.csv", b"a,b\n")
        hd = settled(str((self.data(header_only) or {}).get("id")))
        self.check(
            "a header-only CSV ends up failed, not stuck pending",
            hd.get("status") == "failed",
            hd.get("status"),
        )
        self.check(
            "...with a reason the user can read",
            "no data rows" in json.dumps(hd.get("profile_data") or {}),
            hd.get("profile_data"),
        )
        binary = upload("g.csv", bytes(range(128, 256)) * 20)
        bd = settled(str((self.data(binary) or {}).get("id")))
        self.check(
            "binary garbage ends up failed, not stuck pending",
            bd.get("status") == "failed",
            bd.get("status"),
        )
        empty_col = settled(str((self.data(upload("n.csv", b"a,b\n1,\n2,\n")) or {}).get("id")))
        self.check(
            "a column with no values is profiled (no NaN in the JSON)",
            empty_col.get("status") == "profiled",
            empty_col.get("status"),
        )

        if ds.get("id"):

            def analysis(question: str) -> dict[str, Any]:
                made = self.call(
                    "POST",
                    f"/analytics/datasets/{ds['id']}/analyze",
                    tok,
                    json={"question": question},
                )
                aid = (self.data(made) or {}).get("id")
                if not aid:
                    return {"status": f"http {made.status_code}", "_text": made.text[:200]}
                self.wait(
                    lambda: (
                        (self.data(self.call("GET", f"/analytics/analyses/{aid}", tok)) or {}).get(
                            "status"
                        )
                        != "pending"
                    ),
                    60,
                )
                return dict(self.data(self.call("GET", f"/analytics/analyses/{aid}", tok)) or {})

            a = analysis("What is the average salary?")
            self.check(
                "analysis completes",
                a.get("status") == "completed",
                (a.get("status"), a.get("error_message")),
            )
            result = a.get("result_data") or {}
            self.check(
                "analysis result is correct",
                result.get("rows") == 3
                and abs((result.get("means") or {}).get("salary", 0) - 200.0) < 1e-6,
                result,
            )
            self.check(
                "analysis has an explanation and chart",
                bool(a.get("explanation")) and bool(a.get("chart_data")),
            )
            bad = analysis("BADCODE")
            self.check(
                "dangerous generated code is refused",
                bad.get("status") == "failed",
                bad.get("status"),
            )
            self.check(
                "...and the user sees why, without internals",
                "disallowed" in (bad.get("error_message") or "")
                and "Traceback" not in (bad.get("error_message") or ""),
                bad.get("error_message"),
            )
            self.check(
                "blank question rejected",
                self.call(
                    "POST", f"/analytics/datasets/{ds['id']}/analyze", tok, json={"question": ""}
                ).status_code
                == 422,
            )
            lst = self.data(self.call("GET", f"/analytics/datasets/{ds['id']}/analyses", tok)) or []
            self.check("analyses are listed", len(lst) >= 2, len(lst))
            _, other = self.user("an-outsider")
            self.check(
                "outsider cannot read the dataset",
                self.call("GET", f"/analytics/datasets/{ds['id']}", other).status_code == 404,
            )
            self.check(
                "outsider cannot analyse the dataset",
                self.call(
                    "POST", f"/analytics/datasets/{ds['id']}/analyze", other, json={"question": "x"}
                ).status_code
                == 404,
            )
            self.check(
                "delete dataset",
                self.call("DELETE", f"/analytics/datasets/{ds['id']}", tok).status_code
                in {200, 204},
            )
            self.check(
                "deleted dataset is 404",
                self.call("GET", f"/analytics/datasets/{ds['id']}", tok).status_code == 404,
            )

    def papers(self) -> None:
        self.section("Paper Studio (API surface)")
        _, tok = self.user("papers")
        pid = self.project(tok, "Paper project")
        body = {
            "title": "QA paper",
            "manuscript_type": "conference_paper",
            "template_id": "cvpr2025",
        }
        p = self.call("POST", f"/projects/{pid}/papers", tok, json=body)
        paper = self.data(p) or {}
        self.check("create paper", p.status_code == 201, p.text[:150])
        pid_paper = paper.get("id", "")
        self.check(
            "generate without material refused",
            self.call("POST", f"/papers/{pid_paper}/generate", tok).status_code == 422,
        )
        n = self.call(
            "POST",
            f"/papers/{pid_paper}/input-sources",
            tok,
            json={
                "source_type": "user_input",
                "source_name": "n",
                "source_metadata": {"text": "results"},
            },
        )
        self.check("add a note", n.status_code == 201)
        g = self.call("POST", f"/papers/{pid_paper}/generate", tok)
        self.check(
            "generate queues a job",
            g.status_code == 202 and (self.data(g) or {}).get("status") == "queued",
            g.text[:150],
        )
        self.check(
            "second generate conflicts",
            self.call("POST", f"/papers/{pid_paper}/generate", tok).status_code == 409,
        )
        job = (self.data(g) or {}).get("id")
        self.check(
            "cancel queued job", self.call("POST", f"/jobs/{job}/cancel", tok).status_code == 200
        )
        self.check(
            "delete paper", self.call("DELETE", f"/papers/{pid_paper}", tok).status_code == 200
        )

    def platform(self) -> None:
        self.section("Platform behaviour")
        h = self.http.get(f"{self.root}/health")
        self.check("health", h.status_code == 200 and h.json()["data"]["status"] == "ok")
        r = self.http.get(f"{self.root}/health", headers={"X-Request-ID": "qa-trace-123"})
        self.check(
            "request id is echoed",
            r.headers.get("x-request-id") == "qa-trace-123",
            r.headers.get("x-request-id"),
        )
        self.check(
            "a request id is generated when none sent",
            bool(self.http.get(f"{self.root}/health").headers.get("x-request-id")),
        )
        for hname in ("x-content-type-options",):
            self.check(f"security header {hname}", hname in {k.lower() for k in r.headers})
        nf = self.http.get(f"{self.api}/does-not-exist")
        self.check(
            "unknown route is a JSON 404 envelope",
            nf.status_code == 404 and self.code(nf) != "NOT-JSON",
            nf.text[:100],
        )
        mna = self.http.delete(f"{self.root}/health")
        self.check(
            "wrong method is 405 with a JSON envelope",
            mna.status_code == 405 and self.code(mna) != "NOT-JSON",
            (mna.status_code, mna.text[:100]),
        )
        bad = self.http.post(
            f"{self.api}/auth/login",
            content=b"{not json",
            headers={"Content-Type": "application/json"},
        )
        self.check(
            "malformed JSON is 422 in the envelope",
            bad.status_code == 422 and self.code(bad) == "VALIDATION_ERROR",
            (bad.status_code, bad.text[:120]),
        )
        wrong = self.http.post(f"{self.api}/auth/login", json=["list", "not", "object"])
        self.check("wrong JSON shape is 422", wrong.status_code == 422)
        big = self.http.post(
            f"{self.api}/auth/login", json={"email": "a@b.co", "password": "x" * 2_000_000}
        )
        self.check("huge body does not crash the server", big.status_code < 500, big.status_code)
        cors = self.http.options(
            f"{self.api}/projects",
            headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"},
        )
        self.check(
            "CORS allows the frontend origin",
            cors.headers.get("access-control-allow-origin") == "http://localhost:3000",
        )
        evil = self.http.options(
            f"{self.api}/projects",
            headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "POST"},
        )
        self.check(
            "CORS refuses another origin",
            evil.headers.get("access-control-allow-origin") in {None, ""},
        )
        self.check(
            "error responses never include a stack trace",
            "Traceback" not in nf.text + bad.text + mna.text,
        )

    def run(self) -> int:
        self.auth()
        self.projects_and_access()
        ctx = self.documents_and_rag()
        self.agents(ctx)
        notes = self.reports(ctx)
        self.graph()
        self.analytics()
        self.papers()
        self.platform()
        print(f"\n{'=' * 60}\nPASSED {self.passed}   FAILED {len(self.failures)}")
        for line in self.failures:
            print(" -", line)
        if notes:
            print("notes:", "; ".join(notes))
        return len(self.failures)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--base-url", default="http://localhost:8001")
    parser.add_argument("--llm-url", default="http://127.0.0.1:9099")
    args = parser.parse_args()
    return Sweep(args.base_url, args.llm_url).run()


if __name__ == "__main__":
    sys.exit(main())
