"""Scratch memory: what a Claude Code session outside any project keeps.

A conversation with no project (nothing named, and a folder that is no
project) used to have its writes refused. Now they go to the conversation's
own scratch memory in HiveMind's folder (scratch.py), and the dashboard lists
it below the projects. These tests pin what scratch must never do: write into
a project, bind the conversation, stand in for a project the user named, or
mix two conversations.

The HIVEMIND_HOME folder is isolated per test by conftest.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest

from hivemind import scratch, session_marker
from hivemind.commands import note
from hivemind.dashboard import data, pages
from hivemind.storage import discover_mem_dir, initialize

CLAUDE_PID = 434343
HOSTILE = '</script><script>window.pwned=1</script><img src=x onerror="alert(1)">'


@pytest.fixture
def claude_dir(tmp_path, monkeypatch):
    """Claude Code's own folder, where it keeps each session's transcript."""
    path = tmp_path / "claude"
    (path / "projects").mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(path))
    return path


def _transcript(claude_dir: Path, session_id: str, *entries: dict) -> Path:
    folder = claude_dir / "projects" / "C--work"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{session_id}.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    return path


@pytest.fixture
def server(tmp_path, monkeypatch, claude_dir):
    """An unpinned server, started in a folder that is no project, serving
    conversation s1, with two registered projects beside it."""
    for name in ("alpha", "beta"):
        (tmp_path / name).mkdir()
        initialize(tmp_path / name)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    import hivemind.mcp_server as module

    monkeypatch.setattr(module, "_ANCESTORS", [CLAUDE_PID])
    monkeypatch.setattr(module, "_STARTED", time.time() - 5)
    monkeypatch.setattr(module, "_ENV_SESSION", "s1")
    return module


def _events(root: Path) -> str:
    return (root / ".hivemind" / "events.jsonl").read_text(encoding="utf-8")


# ── writes with no project ──────────────────────────────────────────────

def test_a_write_with_no_project_goes_to_the_sessions_scratch_memory(server, tmp_path):
    reply = server.add_note(summary="generic idea")

    assert "→ scratch memory" in reply
    assert "shared by all sessions outside a project" in reply  # not "this session's"
    assert "ask the user which one" in reply  # Claude is told how to choose
    assert "generic idea" in _events(scratch.session_root("s1"))
    for name in ("alpha", "beta"):
        assert "generic idea" not in _events(tmp_path / name)


def test_every_write_tool_falls_back_to_scratch(server):
    assert "#0001 → scratch memory" in server.log_issue(summary="button greyed out")
    assert "attempt on #0001 → scratch memory" in server.record_attempt(summary="tried reload")
    assert "Fixed issue #0001 → scratch memory" in server.record_fix(summary="enabled it")
    assert "→ scratch memory" in server.add_decision(summary="send weekly")
    log = _events(scratch.session_root("s1"))
    for text in ("button greyed out", "tried reload", "enabled it", "send weekly"):
        assert text in log


def test_scratch_never_binds_so_a_project_can_still_be_chosen(server, tmp_path):
    server.add_note(summary="before choosing")

    assert server._PROJECT_ROOT is None
    assert session_marker.bound_project("s1") is None
    assert "→ alpha" in server.add_note(summary="after choosing", project="alpha")
    assert "→ alpha" in server.add_note(summary="then unnamed")  # now bound
    alpha = _events(tmp_path / "alpha")
    assert "after choosing" in alpha and "then unnamed" in alpha
    assert "before choosing" not in _events(tmp_path / "beta")


# ── choosing a project moves scratch memory into it ─────────────────────

def test_naming_a_project_moves_scratch_memory_into_it(server, tmp_path):
    server.log_issue(summary="export greyed out")
    server.add_note(summary="client prefers PDFs")

    reply = server.add_note(summary="first in alpha", project="alpha")

    assert "Moved the 2 items this session kept in scratch memory into alpha" in reply
    alpha = _events(tmp_path / "alpha")
    assert "export greyed out" in alpha and "client prefers PDFs" in alpha
    assert "Moved from scratch memory" in alpha  # each item says where it came from
    assert "client prefers PDFs" not in _events(tmp_path / "beta")
    (session,) = scratch.sessions()
    assert session.merged_into == "alpha"  # the scratch copy stays, marked
    assert "Moved" not in server.add_note(summary="later")  # said once


def test_moved_issues_take_the_projects_next_numbers(server, tmp_path):
    from hivemind.commands import log

    log.run("alpha's own first issue", root=tmp_path / "alpha")
    server.log_issue(summary="scratch issue")
    server.record_attempt(summary="tried a reload", outcome="failed")

    server.current_project(project="alpha")

    rows = [json.loads(line) for line in _events(tmp_path / "alpha").splitlines() if line.strip()]
    moved = {row["summary"]: row.get("issue_id") for row in rows}
    assert moved["alpha's own first issue"] == "0001"
    assert moved["scratch issue"] == "0002" and moved["tried a reload"] == "0002"


def test_scratch_moves_only_once(server, tmp_path):
    from hivemind import scratch as store

    server.add_note(summary="kept once")
    server.current_project(project="alpha")

    assert store.merge_into("s1", tmp_path / "alpha", "alpha") == 0
    assert _events(tmp_path / "alpha").count("kept once") == 1


def test_hash_name_moves_scratch_memory_too(server, tmp_path):
    from hivemind import edit_hook

    server.add_note(summary="noted before #alpha")
    out = edit_hook.run({
        "hook_event_name": "UserPromptSubmit", "session_id": "s1",
        "cwd": str(tmp_path / "work"), "prompt": "#alpha carry on",
    })

    assert "moved into alpha" in out
    assert "noted before #alpha" in _events(tmp_path / "alpha")
    assert "Moved" not in server.add_note(summary="after")  # already moved by the hook


def test_a_wrong_project_name_is_an_error_not_scratch(server):
    reply = server.add_note(summary="meant for a project", project="nope")

    assert "No project 'nope'" in reply
    assert not scratch.session_root("s1").exists()


# ── reads with no project: scratch memory, shared ────────────────────────

def _two_scratch_sessions_and_a_project(server, tmp_path):
    """s1 and s2 keep scratch memory; alpha has memory of its own."""
    note.run("alpha's secret plan", root=tmp_path / "alpha")
    server.add_note(summary="widget colours, from the first session")
    session_marker.write_marker(CLAUDE_PID, "s2", "clear")  # /clear: now s2
    server.add_note(summary="widget sizes, from the second session")


def test_search_with_no_project_covers_every_sessions_scratch_memory(server, tmp_path):
    _two_scratch_sessions_and_a_project(server, tmp_path)

    reply = server.search_events(query="widget")

    assert "scratch memory" in reply
    assert "widget sizes" in reply and '(from "this session")' in reply
    assert "widget colours" in reply and "Scratch session," in reply  # the other one, by title
    assert "No events match" in server.search_events(query="secret plan")  # never a project


def test_summary_with_no_project_shows_this_session_first(server, tmp_path):
    _two_scratch_sessions_and_a_project(server, tmp_path)

    reply = server.get_summary()

    assert "# Scratch memory" in reply
    mine, other = reply.index("This session:"), reply.index("widget colours")
    assert mine < reply.index("widget sizes") < other
    assert "secret plan" not in reply


def test_scratch_moved_into_a_project_is_no_longer_read_from_scratch(server, tmp_path):
    server.add_note(summary="widget colours, for alpha")
    server.current_project(project="alpha")  # s1 moves into alpha
    session_marker.write_marker(CLAUDE_PID, "s2", "clear")
    server.add_note(summary="widget sizes, generic")

    assert "widget colours" not in server.search_events(query="widget")
    assert "widget colours" not in server.get_summary()
    assert "widget sizes" in server.search_events(query="widget")


def test_other_reads_still_ask_for_a_project(server):
    server.add_note(summary="kept in scratch")

    assert "No project is loaded" in server.start_session()
    assert "No project is loaded" in server.get_plan()
    assert "No project is loaded" in server.get_issue(issue_id="1")


def test_without_a_session_id_reads_ask_for_a_project(server, monkeypatch):
    note.run("kept by another session", root=scratch.ensure("s9"))
    monkeypatch.setattr(server, "_ENV_SESSION", None)
    monkeypatch.setattr(server, "_ANCESTORS", [])

    assert "No project is loaded" in server.search_events(query="kept")
    assert "No project is loaded" in server.get_summary()


def test_a_long_scratch_summary_is_cut(server, monkeypatch):
    monkeypatch.setattr(scratch, "SUMMARY_CHARS", 600)
    for n in range(6):
        note.run(f"session {n} note " + "x" * 150, root=scratch.ensure(f"s{n + 10}"))
    server.add_note(summary="mine")

    reply = server.get_summary()

    assert "This session:" in reply and "mine" in reply
    assert "more session(s) left out" in reply


def test_each_conversation_keeps_its_own_scratch_memory(server):
    server.add_note(summary="first conversation")
    session_marker.write_marker(CLAUDE_PID, "s2", "clear")  # /clear
    server.add_note(summary="second conversation")

    first, second = _events(scratch.session_root("s1")), _events(scratch.session_root("s2"))
    assert "first conversation" in first and "second conversation" not in first
    assert "second conversation" in second and "first conversation" not in second


def test_without_a_session_id_nothing_is_kept(server, monkeypatch):
    monkeypatch.setattr(server, "_ENV_SESSION", None)
    monkeypatch.setattr(server, "_ANCESTORS", [])

    assert "No project is loaded" in server.add_note(summary="nowhere to keep it")
    assert not scratch.scratch_dir().exists()


def test_a_session_in_a_project_folder_never_uses_scratch(server, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path / "beta")

    assert "→ beta" in server.add_note(summary="in the folder")
    assert not scratch.scratch_dir().exists()


# ── the store ───────────────────────────────────────────────────────────

def test_the_title_is_the_one_claude_code_shows(claude_dir):
    transcript = _transcript(claude_dir, "s1", {"type": "ai-title", "aiTitle": "Draft  the\nbudget email"})
    scratch.ensure("s1")
    assert scratch.sessions()[0].title == "Draft the budget email"

    # A title the user gives in the desktop app wins, also over a later one Claude makes up.
    with transcript.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"type": "custom-title", "customTitle": "Budget"}) + "\n")
        handle.write(json.dumps({"type": "ai-title", "aiTitle": "Something else"}) + "\n")
    scratch.ensure("s1")
    assert scratch.sessions()[0].title == "Budget"


def test_only_title_lines_are_read(claude_dir):
    _transcript(
        claude_dir, "s1",
        {"type": "user", "message": {"content": 'say "ai-title" and "custom-title"'}},
        {"type": "assistant", "aiTitle": "not a title entry"},
    )
    scratch.ensure("s1")
    assert scratch.sessions()[0].title.startswith("Scratch session")


def test_a_session_with_no_transcript_gets_a_dated_title(claude_dir):
    scratch.ensure("s1", Path("C:/work/folder"))

    (only,) = scratch.sessions()
    assert only.title.startswith("Scratch session, ")
    assert only.folder and only.folder.endswith("folder")
    assert only.started and re.match(r"\d{4}-\d\d-\d\dT", only.started)


def test_unsafe_session_ids_get_no_folder():
    for bad in ("../escape", "a/b", "a\\b", "", "x" * 200):
        assert scratch.session_root(bad) is None
        with pytest.raises(ValueError):
            scratch.ensure(bad)


def test_scratch_memory_is_never_taken_for_a_project(claude_dir):
    root = scratch.ensure("s1")

    assert (root / ".hivemind" / "events.jsonl").is_file()
    assert discover_mem_dir(root) is None
    assert discover_mem_dir(root / ".hivemind" / "issues") is None


def test_sessions_are_listed_newest_first(claude_dir):
    old, new = scratch.ensure("old"), scratch.ensure("new")
    note.run("older", root=old)
    time.sleep(0.05)
    note.run("newer", root=new)

    assert [s.session_id for s in scratch.sessions()] == ["new", "old"]


# ── the dashboard ───────────────────────────────────────────────────────

def test_the_dashboard_lists_scratch_apart_from_projects(tmp_path, claude_dir):
    (tmp_path / "alpha").mkdir()
    initialize(tmp_path / "alpha")
    _transcript(claude_dir, "s1", {"type": "custom-title", "customTitle": "Budget email"})
    root = scratch.ensure("s1", tmp_path / "work")
    note.run("the client prefers PDFs", root=root)
    scratch.ensure("empty")  # nothing recorded: not listed

    payload = data.global_payload()

    assert payload["agg"]["projects"] == 1  # scratch is not a project
    (entry,) = payload["scratch"]
    assert entry["name"] == "Budget email" and entry["scratch"] is True
    assert entry["events"] == 1 and entry["href"] is None
    assert entry["path"].endswith("work")
    assert "grade" not in entry and "todos" not in entry
    assert entry["feed"][0]["text"] == "the client prefers PDFs"
    assert entry["merged_into"] is None

    scratch.merge_into("s1", tmp_path / "alpha", "alpha")
    assert data.global_payload()["scratch"][0]["merged_into"] == "alpha"


def test_a_hostile_scratch_title_stays_text(claude_dir):
    _transcript(claude_dir, "s1", {"type": "custom-title", "customTitle": HOSTILE})
    note.run(HOSTILE, root=scratch.ensure("s1"))

    page = pages.global_page(data.global_payload(), "n")

    assert page.count("<script") == pages.asset("index.html").count("<script")
    assert page.count("</script") == pages.asset("index.html").count("</script")
    assert "<img src=x" not in page
    shown = json.loads(re.search(r"^var DATA=(.*);$", page, re.M).group(1))
    assert shown["scratch"][0]["name"] == HOSTILE  # survives as data
