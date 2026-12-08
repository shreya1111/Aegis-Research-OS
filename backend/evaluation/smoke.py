"""End-to-end smoke test of Phases 1-4 against a running server.

    python -m evaluation.smoke --base-url http://localhost:8000 [--data-dir /var/lib/aegis/data]

Registers a throwaway user, walks the main flows over real HTTP, prints PASS/FAIL per
check, and deletes the project it created. Unlike ``run_eval`` it does not start the
application itself, so it exercises the deployed containers, volumes and configuration.

It does not need a working LLM: when the provider is unusable it checks that the failure
is reported plainly. With a working LLM it also checks the answer and its history.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from evaluation.fixtures import build_documents

PASSWORD = "smoke-test-password-1"  # noqa: S105 - throwaway account


class Checks:
    def __init__(self) -> None:
        self.failures = 0

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        if not ok:
            self.failures += 1
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))


def parse_sse(body: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in body.split("\n\n"):
        name, data = "message", ""
        for line in block.split("\n"):
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data += line[5:].strip()
        if data:
            events.append((name, json.loads(data)))
    return events


def run(base_url: str, data_dir: Path | None) -> int:
    checks = Checks()
    api = f"{base_url.rstrip('/')}/api/v1"
    client = httpx.Client(timeout=120.0)

    def call(method: str, path: str, **kwargs: Any) -> httpx.Response:
        return client.request(method, f"{api}{path}", **kwargs)

    def data(response: httpx.Response) -> Any:
        return response.json().get("data")

    # ---- Phase 1: auth and projects -------------------------------------------------
    email = f"smoke-{uuid.uuid4().hex[:8]}@example.com"
    registered = call(
        "POST", "/auth/register", json={"email": email, "password": PASSWORD, "name": "Smoke"}
    )
    checks.check("register", registered.status_code == 201, str(registered.status_code))

    login = call("POST", "/auth/login", json={"email": email, "password": PASSWORD})
    tokens = data(login) or {}
    checks.check("login returns a token pair", "refresh_token" in tokens)
    headers = {"Authorization": f"Bearer {tokens.get('access_token', '')}"}

    rotated = call("POST", "/auth/refresh", json={"refresh_token": tokens.get("refresh_token", "")})
    pair = data(rotated) or {}
    checks.check(
        "refresh returns a new pair",
        rotated.status_code == 200
        and pair.get("refresh_token") not in {None, tokens["refresh_token"]},
    )
    reused = call("POST", "/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    checks.check(
        "a used refresh token is rejected", reused.status_code == 401, str(reused.status_code)
    )

    # Sign out with the rotated pair and confirm the refresh token is revoked too.
    out_headers = {"Authorization": f"Bearer {pair.get('access_token', '')}"}
    call(
        "POST",
        "/auth/logout",
        json={"refresh_token": pair.get("refresh_token", "")},
        headers=out_headers,
    )
    revoked = call("POST", "/auth/refresh", json={"refresh_token": pair.get("refresh_token", "")})
    checks.check(
        "logout revokes the refresh token", revoked.status_code == 401, str(revoked.status_code)
    )

    login2 = call("POST", "/auth/login", json={"email": email, "password": PASSWORD})
    headers = {"Authorization": f"Bearer {(data(login2) or {}).get('access_token', '')}"}

    created = call(
        "POST", "/projects", json={"title": "Smoke test", "description": "first"}, headers=headers
    )
    project = data(created) or {}
    project_id = project.get("id", "")
    checks.check("create project", created.status_code == 201 and project.get("role") == "owner")

    renamed = call(
        "PATCH", f"/projects/{project_id}", json={"title": "Smoke renamed"}, headers=headers
    )
    checks.check("rename project", (data(renamed) or {}).get("title") == "Smoke renamed")
    cleared = call("PATCH", f"/projects/{project_id}", json={"description": None}, headers=headers)
    checks.check("null clears the description", (data(cleared) or {}).get("description") is None)
    empty = call("PATCH", f"/projects/{project_id}", json={}, headers=headers)
    checks.check("an empty update is rejected", empty.status_code == 422, str(empty.status_code))

    listed = call("GET", "/projects?page=1&page_size=24", headers=headers)
    checks.check("list projects shows the total", (data(listed) or {}).get("total") == 1)

    try:
        # ---- Phase 3: documents -----------------------------------------------------
        fixtures = {doc.id: doc for doc in build_documents()}
        uploaded: dict[str, dict[str, Any]] = {}
        for key in ("tandem", "heat"):
            fixture = fixtures[key]
            response = call(
                "POST",
                f"/projects/{project_id}/documents",
                files={"file": (fixture.filename, fixture.content, fixture.mime_type)},
                headers=headers,
            )
            uploaded[key] = data(response) or {}
            checks.check(
                f"upload {fixture.filename}", response.status_code == 201, str(response.status_code)
            )

        duplicate = call(
            "POST",
            f"/projects/{project_id}/documents",
            files={"file": ("copy.pdf", fixtures["tandem"].content, "application/pdf")},
            headers=headers,
        )
        checks.check(
            "a duplicate upload is a conflict",
            duplicate.status_code == 409,
            str(duplicate.status_code),
        )

        fake = call(
            "POST",
            f"/projects/{project_id}/documents",
            files={"file": ("fake.pdf", b"not really a pdf", "application/pdf")},
            headers=headers,
        )
        checks.check(
            "a file that is not a PDF is rejected", fake.status_code == 400, str(fake.status_code)
        )

        deadline = time.monotonic() + 180
        documents: list[dict[str, Any]] = []
        while time.monotonic() < deadline:
            documents = (
                data(call("GET", f"/projects/{project_id}/documents", headers=headers)) or []
            )
            if documents and all(d["status"] in {"ready", "failed"} for d in documents):
                break
            time.sleep(2)
        by_name = {d["filename"]: d for d in documents}
        checks.check(
            "both documents reach ready",
            len(documents) == 2 and all(d["status"] == "ready" for d in documents),
            ", ".join(f"{d['filename']}={d['status']}" for d in documents),
        )

        docx = by_name.get(fixtures["heat"].filename, {})
        checks.check(
            "a DOCX is marked non-paginated",
            (docx.get("metadata") or {}).get("paginated") is False,
        )

        if data_dir is not None:
            stored = data_dir / "documents" / project_id
            files = sorted(p.name for p in stored.glob("*")) if stored.exists() else []
            checks.check("originals are stored on the data volume", len(files) == 2, f"{files}")

        pdf = by_name.get(fixtures["tandem"].filename, {})
        chunks = (
            data(call("GET", f"/documents/{pdf.get('id', '')}/chunks?limit=100", headers=headers))
            or []
        )
        checks.check(
            "chunk viewer lists the extracted text", len(chunks) >= 1, f"{len(chunks)} chunks"
        )
        if chunks:
            one = data(call("GET", f"/chunks/{chunks[0]['id']}", headers=headers)) or {}
            checks.check(
                "a chunk resolves with its filename",
                one.get("document_filename") == pdf.get("filename"),
            )
        retry = call("POST", f"/documents/{pdf.get('id', '')}/retry", headers=headers)
        checks.check(
            "retrying a ready document is refused", retry.status_code == 409, str(retry.status_code)
        )

        # ---- Phase 4: query, streaming, history ------------------------------------
        question = {"question": "What certified efficiency did the tandem cell reach?"}
        stream = call(
            "POST", f"/projects/{project_id}/query/stream", json=question, headers=headers
        )
        events = parse_sse(stream.text) if stream.status_code == 200 else []
        names = [name for name, _ in events]
        checks.check(
            "the stream reports progress first", names[:2] == ["status", "sources"], f"{names}"
        )
        final = events[-1] if events else ("", {})
        if final[0] == "answer":
            answer = final[1]
            checks.check("the stream ends with an answer", bool(answer.get("answer")))
            checks.check("the answer cites retrieved sources", bool(answer.get("citations")))
            history = (
                data(call("GET", f"/projects/{project_id}/conversations/current", headers=headers))
                or {}
            )
            checks.check("the exchange is in history", len(history.get("messages", [])) >= 2)
        else:
            message = final[1].get("message", "")
            checks.check(
                "an unusable LLM is reported as an error event", final[0] == "error", f"{final}"
            )
            checks.check("the error says what is wrong", len(message) > 20, message)
            print(f"INFO  LLM unavailable, so answer checks were skipped: {message}")

        filtered = call(
            "POST",
            f"/projects/{project_id}/query",
            json={
                **question,
                "filters": {
                    "section_contains": "Introduction",
                    "document_ids": [pdf.get("id", "")],
                },
            },
            headers=headers,
        )
        checks.check(
            "filters are accepted", filtered.status_code in {200, 502}, str(filtered.status_code)
        )

        backwards = call(
            "POST",
            f"/projects/{project_id}/query",
            json={
                **question,
                "filters": {
                    "uploaded_after": "2030-01-02T00:00:00Z",
                    "uploaded_before": "2030-01-01T00:00:00Z",
                },
            },
            headers=headers,
        )
        checks.check(
            "a backwards date range is rejected",
            backwards.status_code == 422,
            str(backwards.status_code),
        )

        fresh = call("POST", f"/projects/{project_id}/conversations", headers=headers)
        checks.check("start a new conversation", fresh.status_code == 201)
        current = (
            data(call("GET", f"/projects/{project_id}/conversations/current", headers=headers))
            or {}
        )
        checks.check(
            "the new conversation is the current one, and empty",
            (current.get("conversation") or {}).get("id") == (data(fresh) or {}).get("id")
            and current.get("messages") == [],
        )

        # ---- cleanup behaviour ------------------------------------------------------
        removed = call("DELETE", f"/documents/{pdf.get('id', '')}", headers=headers)
        checks.check(
            "delete a document", removed.status_code in {200, 204}, str(removed.status_code)
        )
        if data_dir is not None:
            left = sorted(p.name for p in (data_dir / "documents" / project_id).glob("*"))
            checks.check(
                "deleting a document removes its stored original", len(left) == 1, f"{left}"
            )
    finally:
        deleted = call("DELETE", f"/projects/{project_id}", headers=headers)
        checks.check(
            "delete the project", deleted.status_code in {200, 204}, str(deleted.status_code)
        )
        if data_dir is not None:
            checks.check(
                "deleting the project removes its stored files",
                not (data_dir / "documents" / project_id).exists(),
            )

    print(
        f"\n{'ALL CHECKS PASSED' if checks.failures == 0 else f'{checks.failures} CHECK(S) FAILED'}"
    )
    return 0 if checks.failures == 0 else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument(
        "--data-dir", type=Path, help="the server's DATA_DIR, if readable from here"
    )
    args = parser.parse_args(argv)
    return run(args.base_url, args.data_dir)


if __name__ == "__main__":
    sys.exit(main())
