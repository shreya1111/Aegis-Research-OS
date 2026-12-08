"""A small OpenAI-compatible server for testing the whole stack without a paid model.

    python -m evaluation.fake_llm_server --port 9099

Point a backend at it with ``LLM_BASE_URL=http://127.0.0.1:9099/v1``. It answers by
recognising which part of the system is asking (RAG, each agent, memory, analytics)
from the system prompt, and replies in the format that part parses. It is
deterministic and says nothing intelligent: it exists so every code path that needs a
model can run, over real HTTP, through the real provider client.

Switches, set by putting the word in the question or request text:

* ``INVENT`` makes the first RAG or synthesis reply cite a source that was never
  supplied, to exercise citation validation and its retry.
* ``INJECT`` makes the first synthesis draft contain an unsupported claim, which the
  stand-in Critic and Fact-Checker flag, to exercise the review loop.
* ``QUOTA`` answers HTTP 429 ``insufficient_quota``; ``FLAKY`` answers 503 once.
* ``BADCODE`` makes the analytics reply contain a forbidden operation.
"""

from __future__ import annotations

import argparse
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

_MARKER = re.compile(r"\[(Doc \d+[^\]]*|[A-Za-z]+ \d+)\]")
_seen: set[str] = set()
_lock = threading.Lock()
requests: list[dict[str, Any]] = []


def _first_marker(text: str) -> str:
    match = _MARKER.search(text)
    return f"[{match.group(1)}]" if match else ""


def _once(key: str) -> bool:
    """True the first time ``key`` is seen, so a retry can behave differently."""
    with _lock:
        first = key not in _seen
        _seen.add(key)
        return first


def reply_for(system: str, user: str) -> str:
    s = system.lower()
    marker = _first_marker(user)

    if "research supervisor" in s:
        return "1. Summarise the main findings\n2. Compare the approaches\nEXTERNAL: no"
    if "summarise the following retrieved material" in s:
        return f"The material reports its main findings {marker}.".strip()
    if "fact-checking" in s:
        return "UNSUPPORTED: the invented claim" if "INJECT" in user else "ALL SUPPORTED"
    if "composing the final research answer" in s:
        if "INJECT" in user and "do not restate" not in user and _once("inject-synthesis"):
            return f"Findings are strong {marker}. INJECTED_CLAIM: it cures everything."
        if "INVENT" in user and _once("invent-synthesis"):
            return f"Findings {marker} and also [Doc 99, p.1]."
        return f"The sources show the main findings {marker}."
    if "reviewing a synthesised research answer" in s:
        return "REVISE: contains an unsupported claim" if "INJECTED_CLAIM" in user else "APPROVED"
    if "previously established facts" in s:
        return "- A fact established earlier."
    if "distilling durable facts" in s:
        return "- The study found a measurable effect."
    if "data analysis assistant" in s and "generate python code" in s:
        if "BADCODE" in user:
            return "import os\nresult = {'x': os.listdir('.')}"
        return (
            "```python\n"
            "result = {'rows': int(len(df)), 'columns': list(df.columns), "
            "'means': {c: float(df[c].mean()) for c in df.select_dtypes('number').columns}}\n"
            "chart = {'type': 'bar', 'data': {'x': list(df.columns), "
            "'y': [1] * len(df.columns)}, 'layout': {'title': 'Columns'}}\n"
            "```"
        )
    if "explain the analysis results" in s:
        return "The dataset was summarised: row count, columns and the mean of each numeric column."
    # RAG answer, report summary and anything unrecognised: cite the first source.
    if "research assistant" in s and "numbered sources" in s:
        if "INVENT" in user and _once("invent-rag"):
            return f"It is so {marker} and also [Doc 99, p.1]."
        if not marker:
            return "The sources do not contain enough information to answer."
        return f"According to the sources, the finding holds {marker}."
    return f"Generated text. {marker}".strip()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args: object) -> None:  # keep the console quiet
        return

    def _send(self, status: int, body: dict[str, Any]) -> None:
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:
        if self.path == "/requests":
            self._send(200, {"count": len(requests), "requests": requests[-200:]})
        else:
            self._send(200, {"ok": True})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length) or b"{}")
        messages = body.get("messages", [])
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        user = "\n".join(m["content"] for m in messages if m["role"] != "system")
        requests.append({"model": body.get("model"), "system": system[:80], "user": user[:200]})

        if "QUOTA" in user:
            self._send(
                429,
                {
                    "error": {
                        "type": "insufficient_quota",
                        "code": "credit_balance_exhausted",
                        "message": "You have no credits remaining.",
                    }
                },
            )
            return
        if "FLAKY" in user and _once("flaky:" + user[:120]):
            self._send(503, {"error": {"message": "temporarily unavailable"}})
            return

        text = reply_for(system, user)
        self._send(
            200,
            {
                "choices": [
                    {"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}
                ],
                "usage": {
                    "prompt_tokens": max(1, len(user) // 4),
                    "completion_tokens": max(1, len(text) // 4),
                },
            },
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--port", type=int, default=9099)
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"fake LLM listening on {args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
