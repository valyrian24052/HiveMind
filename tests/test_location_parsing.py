"""Turning an event location into a file path.

Two bugs lived in `location.split(":")[0]`, repeated at eleven call sites.

A bare `src/foo.py` has no colon, so score's file-coverage component counted
nothing — while `--at`'s own help text ("file:line, class.method") invites
exactly that form. It cost up to 20 points and weakened precheck's churn
detection, in silence.

And a Windows path carries a drive colon, so `C:\\src\\foo.py:42` split on the
first colon yields `"C"` — a phantom file, in staleness, precheck, brief,
context and export alike.
"""
from __future__ import annotations

import pytest

from hivemind.commands.score import calculate_score
from hivemind.models import location_to_file


@pytest.mark.parametrize(
    "location,expected",
    [
        ("src/foo.py", "src/foo.py"),              # the reported bug
        ("src/foo.py:42", "src/foo.py"),
        ("src/foo.py:42:7", "src/foo.py"),         # line:col
        ("foo.py", "foo.py"),                      # no directory
        ("deep/nested/path/mod.ts:1", "deep/nested/path/mod.ts"),
        (r"C:\src\foo.py", r"C:\src\foo.py"),      # drive colon is not a line
        (r"C:\src\foo.py:42", r"C:\src\foo.py"),
        ("D:/repo/app.tsx:9", "D:/repo/app.tsx"),
        (r"src\windows\rel.py:3", r"src\windows\rel.py"),
        ("AuthService.validate", None),            # a method, not a file
        ("SomeClass", None),
        ("", None),
        (None, None),
        ("   ", None),
    ],
)
def test_location_to_file(location, expected):
    assert location_to_file(location) == expected


def _score_with(location: str):
    return calculate_score([
        {"type": "issue", "summary": "broke", "location": location},
        {"type": "attempt", "outcome": "failed", "summary": "tried", "location": location},
    ])["components"]["files_with_gotchas"]


def test_a_bare_path_counts_the_same_as_one_with_a_line_number():
    """The regression. These two used to score 0 and 1."""
    assert _score_with("src/foo.py") == _score_with("src/foo.py:42") == 1


def test_a_windows_path_is_not_counted_as_a_file_called_c():
    assert _score_with(r"C:\src\payments\stripe.py:12") == 1


def test_a_method_location_is_not_a_file():
    assert _score_with("AuthService.validate") == 0


def test_the_same_file_by_two_spellings_counts_once():
    """`--at foo.py` on Monday and `--at foo.py:9` on Tuesday is one file."""
    result = calculate_score([
        {"type": "issue", "summary": "a", "location": "src/foo.py"},
        {"type": "attempt", "outcome": "failed", "summary": "b", "location": "src/foo.py:42"},
    ])
    assert result["components"]["files_with_gotchas"] == 1


# ── HiveMind: an event never leaves its project ─────────────────────────────

@pytest.mark.parametrize("event_type,extra", [
    ("note", {}),
    ("decision", {}),
    ("attempt", {"outcome": "failed"}),
])
def test_appending_an_event_writes_nothing_outside_the_project(
    tmp_path, monkeypatch, event_type, extra
):
    """Upstream copied library lessons into a store in the home folder on every
    write, tagged with the project's name, for other projects to inherit.
    For HiveMind that is a cross-client leak: a write must touch only the
    project's own folder. Watch both homes for any new file."""
    from pathlib import Path

    from hivemind.models import Event
    from hivemind.storage import append_event, initialize

    pm_home = tmp_path / "pm-home"
    real_home = tmp_path / "real-home"
    pm_home.mkdir()
    real_home.mkdir()
    monkeypatch.setenv("HIVEMIND_HOME", str(pm_home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: real_home))

    project = tmp_path / "proj"
    project.mkdir()
    (project / "requirements.txt").write_text("stripe\nrequests\n", encoding="utf-8")
    initialize(project)
    before = {p for p in tmp_path.rglob("*") if project not in p.parents}

    append_event(
        Event(type=event_type, summary="gotcha: stripe needs an idempotency key",
              location="stripe", **extra),
        root=project,
    )

    after = {p for p in tmp_path.rglob("*") if project not in p.parents}
    assert after == before, f"wrote outside the project: {sorted(after - before)}"
    assert not (pm_home / "global").exists()
    assert not (real_home / ".hivemind" / "global").exists()
