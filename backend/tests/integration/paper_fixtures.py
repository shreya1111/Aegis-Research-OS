"""Fixtures shared by the Paper Studio integration tests.

Loaded with ``pytest_plugins = ["paper_fixtures"]`` in each test module that needs
them, rather than as a second ``conftest.py``, so the module name stays unique
for mypy.

The real upstream (PaperOrchestra) needs a Gemini key, TeX Live and several GB of
dependencies, so these tests stand a small script in for its CLI. Everything on
our side of that boundary is real: the API, the service, the adapter (which
really spawns a subprocess with the scrubbed environment), the worker and
Postgres.
"""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

import pytest
from fastapi import FastAPI
from paper_support import FakeUpstream

from app.core.config import Settings, get_settings

#: Behaves like ``paper_writing_cli.py``: reads its arguments, writes the files the
#: upstream writes (see ``locate_outputs``), and takes its mode from ``mode.txt``
#: next to it, because the adapter deliberately gives the child a scrubbed
#: environment, so a variable cannot carry the mode in.
_FAKE_CLI = textwrap.dedent(
    """\
    import json, os, pathlib, sys, time

    here = pathlib.Path(__file__).parent
    args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
    (here / "argv.json").write_text(json.dumps(sys.argv[1:]))
    (here / "pid.txt").write_text(str(os.getpid()))
    (here / "env.json").write_text(json.dumps(sorted(os.environ)))

    mode_file = here / "mode.txt"
    mode = mode_file.read_text().strip() if mode_file.exists() else "ok"
    raw = pathlib.Path(args["--raw_materials_dir"])
    out = pathlib.Path(args["--output_dir"])
    (here / "idea.md").write_text((raw / "idea_sparse.md").read_text())
    (here / "log.md").write_text((raw / "experimental_log.md").read_text())

    if mode == "fail":
        sys.stderr.write("sk-secret-token in /srv/private/path")
        sys.exit(1)
    if mode == "slow":
        (here / "started").write_text("1")
        time.sleep(120)

    (out / "latex_writeup").mkdir(parents=True, exist_ok=True)
    (out / "content_refinement_workdir").mkdir(parents=True, exist_ok=True)
    (out / "latex_writeup" / "references.bib").write_text("@article{a, title={A}}")
    (out / "content_refinement_workdir" / "final_refined_paper.tex").write_text(
        "\\\\documentclass{article}\\\\begin{document}Generated.\\\\end{document}"
    )
    if mode != "no_pdf":
        (out / "final_paper.pdf").write_bytes(b"%PDF-1.4 fake pdf")
    """
)


@pytest.fixture
def fake_upstream(tmp_path: Path) -> FakeUpstream:
    path = tmp_path / "upstream"
    path.mkdir()
    (path / "paper_writing_cli.py").write_text(_FAKE_CLI)
    (tmp_path / "templates" / "cvpr2025").mkdir(parents=True)

    def set_mode(mode: str) -> None:
        (path / "mode.txt").write_text(mode)

    return FakeUpstream(path=path, set_mode=set_mode)


@pytest.fixture
def paper_settings(
    app: FastAPI,
    settings: Settings,
    fake_upstream: FakeUpstream,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Settings:
    """Settings that point the paper code at the fake upstream and a temp store.

    ``papers.py`` and the worker read the process-wide settings directly rather
    than through the request dependency, so both lookups are redirected.
    """
    configured = settings.model_copy(
        update={
            "paper_orchestra_path": str(fake_upstream.path),
            "paper_templates_path": str(tmp_path / "templates"),
            "paper_orchestra_python": sys.executable,
            "paper_generation_timeout_seconds": 60,
            "paper_storage_path": str(tmp_path / "papers"),
        }
    )
    # Request-level lookups (`SettingsDep`) must agree with the direct ones below;
    # otherwise an environment variable such as PAPER_STORAGE_PATH, set in the dev
    # containers, would send the two code paths to different directories.
    app.dependency_overrides[get_settings] = lambda: configured
    monkeypatch.setattr("app.api.v1.papers.get_settings", lambda: configured)
    monkeypatch.setattr("app.workers.paper_worker.get_settings", lambda: configured)
    # The adapter refuses to start a run without credentials; any value will do
    # because nothing calls a real model.
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    return configured
