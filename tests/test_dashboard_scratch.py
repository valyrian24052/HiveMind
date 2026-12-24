"""Moving a scratch session into a project from the dashboard's main page.

A session outside any project kept some scratch memory; a day later the
person sees on the dashboard that it belonged to a project and moves it
there. The move is a POST to the local server, checked the way a project
page's changes are (actions.py, server.py), and does what `#name` does in a
conversation: the items are copied into the project once, and the scratch
copy stays, marked.

conftest isolates HIVEMIND_HOME (the registry and scratch memory) per test.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from hivemind import scratch, session_marker
from hivemind.commands import log, note
from hivemind.dashboard import data
from hivemind.dashboard.server import TOKEN_HEADER
from hivemind.storage import initialize
from tests.test_dashboard_edit import served  # noqa: F401 - the dashboard on a free port


def _events(root: Path) -> str:
    return (root / ".hivemind" / "events.jsonl").read_text(encoding="utf-8")


@pytest.fixture
def setup(tmp_path):
    """Project alpha, and scratch session s1 with an issue and a note."""
    alpha = tmp_path / "alpha"
    alpha.mkdir()
    initialize(alpha)
    note.run("alpha's own note", root=alpha)
    root = scratch.ensure("s1", tmp_path / "work")
    log.run("export greyed out", root=root)
    note.run("client prefers PDFs", root=root)
    record = next(r for r in data.shown_projects() if Path(r.path).resolve() == alpha.resolve())
    return alpha, record.id


def test_the_main_page_carries_the_secret_and_each_sessions_id(served, setup):
    status, html = served.get("/")

    assert status == 200 and served.server.token in html
    (entry,) = data.global_payload()["scratch"]
    assert entry["session"] == "s1"


def test_a_project_page_counts_the_chats_outside_projects_without_their_text(setup, tmp_path):
    """The simple view's sidebar shows the count on every page; a project page
    counts by the main page's rule and carries none of the sessions' memory."""
    alpha, project_id = setup
    scratch.ensure("s2", tmp_path / "quiet")  # nothing recorded yet: not listed, not counted

    payload = data.project_payload(project_id)

    assert payload["scratch_n"] == len(data.global_payload()["scratch"]) == 1
    assert "client prefers PDFs" not in json.dumps(payload)


def test_moving_copies_the_items_into_the_project_once(served, setup):
    alpha, project_id = setup

    status, reply = served("/api/scratch/s1/move", {"project": project_id})

    assert status == 200 and reply["ok"], reply
    assert "Moved 2 items" in reply["message"] and "into alpha" in reply["message"]
    log_text = _events(alpha)
    assert "export greyed out" in log_text and "client prefers PDFs" in log_text
    assert "alpha's own note" in log_text
    assert scratch.read_meta(scratch.session_root("s1"))["merged_into"] == "alpha"
    # A conversation still open saves to the project from now on.
    assert session_marker.bound_project("s1").resolve() == alpha.resolve()

    again, refused = served("/api/scratch/s1/move", {"project": project_id})
    assert again == 409 and "already moved into alpha" in refused["error"]
    assert _events(alpha).count("client prefers PDFs") == 1


def test_a_move_must_come_from_the_page(served, setup):
    alpha, project_id = setup
    before = _events(alpha)

    no_secret, _ = served("/api/scratch/s1/move", {"project": project_id}, **{TOKEN_HEADER: "guess"})
    elsewhere, _ = served("/api/scratch/s1/move", {"project": project_id}, Origin="https://evil.example")

    assert no_secret == 403 and elsewhere == 403
    assert _events(alpha) == before
    assert not scratch.read_meta(scratch.session_root("s1")).get("merged_into")


@pytest.mark.parametrize("path,body", [
    ("/api/scratch/s1/move", {"project": "no-such-project"}),
    ("/api/scratch/s1/move", {}),
    ("/api/scratch/nobody/move", {"project": "x"}),
    ("/api/scratch/s1/delete", {"project": "x"}),
    ("/api/scratch/..%2F..%2Fetc/move", {"project": "x"}),
])
def test_nothing_moves_on_a_wrong_request(served, setup, path, body):
    alpha, _ = setup
    before = _events(alpha)
    if body.get("project") == "x":
        body = {"project": setup[1]}

    status, reply = served(path, body)

    assert status in (400, 404), (status, reply)
    assert reply["ok"] is False
    assert _events(alpha) == before
