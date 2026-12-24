"""Reading memory across the line, with the user's yes every time (cross_read).

A conversation reads its own kind of memory only: its project's, or scratch
memory when it has no project. `read_across` reads the other side: scratch
memory or another project from a project's conversation, a project from a
conversation outside any project. Claude Code asks the user before each call,
because `hm setup` adds an ask rule for the tool; the server refuses the tool
when that rule is missing or the client is not Claude Code.

These tests pin: no rule or no Claude Code, no read; a read never binds the
conversation, moves nothing and writes nothing; the conversation's writes stay
where they were; and the reply says whose memory it is.

conftest isolates $HIVEMIND_HOME and $CLAUDE_CONFIG_DIR per test.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from hivemind import checklist, claude_redirect, cross_read, scratch, session_marker
from hivemind.commands import note, setup
from hivemind.storage import initialize

CLAUDE_PID = 535353


@pytest.fixture
def server(tmp_path, monkeypatch):
    """An unpinned server in a folder that is no project, serving conversation
    s1 for Claude Code, with alpha and beta registered beside it, each with a
    note of its own, and a scratch session s9 with a note."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    for name in ("alpha", "beta"):
        (tmp_path / name).mkdir()
        initialize(tmp_path / name)
        note.run(f"{name} widget secret", root=tmp_path / name)
    note.run("scratch widget tip", root=scratch.ensure("s9"))
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    import hivemind.mcp_server as module

    monkeypatch.setattr(module, "_ANCESTORS", [CLAUDE_PID])
    monkeypatch.setattr(module, "_STARTED", time.time() - 5)
    monkeypatch.setattr(module, "_ENV_SESSION", "s1")
    monkeypatch.setattr(module, "_MARKER_SEEN", False)
    return module


@pytest.fixture
def asked(server):
    """`hm setup` has added the ask rule."""
    assert cross_read.ensure().status == claude_redirect.CHANGED
    return server


def _settings() -> dict:
    return json.loads(claude_redirect.user_settings_path().read_text(encoding="utf-8"))


def _logs(tmp_path: Path) -> dict[Path, str]:
    """Every event log on disk, to see that a read wrote none."""
    found = {}
    for path in list(tmp_path.rglob("events.jsonl")) + list(scratch.scratch_dir().rglob("events.jsonl")):
        found[path] = path.read_text(encoding="utf-8")
    return found


# ── the yes ─────────────────────────────────────────────────────────────


def test_without_the_ask_rule_nothing_is_read(server):
    reply = server.read_across(source="alpha")

    assert "hm setup" in reply
    assert "secret" not in reply


def test_a_client_that_is_not_claude_code_is_refused(asked, monkeypatch):
    monkeypatch.setattr(asked, "_ENV_SESSION", None)
    monkeypatch.setattr(asked, "_ANCESTORS", [])

    reply = asked.read_across(source="alpha")

    assert "only in Claude Code" in reply
    assert "secret" not in reply


def test_setup_adds_the_ask_rule_and_keeps_the_users_own(server):
    path = claude_redirect.user_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"permissions": {"ask": ["Bash(git push *)"], "allow": ["mcp__hivemind"]}}))

    assert cross_read.ensure().status == claude_redirect.CHANGED
    assert _settings()["permissions"]["ask"] == ["Bash(git push *)", "mcp__hivemind__read_across"]
    assert _settings()["permissions"]["allow"] == ["mcp__hivemind"]  # an ask rule outranks it
    assert cross_read.ensure().status == claude_redirect.OK
    assert cross_read.remove().status == claude_redirect.CHANGED
    assert _settings()["permissions"]["ask"] == ["Bash(git push *)"]


def test_a_server_registered_under_another_name_gets_its_rule(server, monkeypatch):
    monkeypatch.setattr(cross_read, "server_name", lambda: "memory")

    cross_read.ensure()

    assert _settings()["permissions"]["ask"] == ["mcp__memory__read_across"]
    assert cross_read.asked()


def test_machine_setup_and_removal_include_the_rule(server, monkeypatch):
    monkeypatch.delenv("HM_NO_CLIENT_SETUP", raising=False)
    for name in ("connect_claude", "disconnect_claude", "disconnect_codex", "uninstall_hooks", "outside_projects", "memory_lock_step"):
        monkeypatch.setattr(setup, name, lambda name=name: setup.Step(name, setup.OK, ""))
    monkeypatch.setattr(setup, "install_hooks", lambda keys: setup.Step("Hooks", setup.OK, ""))
    monkeypatch.setattr(setup, "remove_old_local_entries", lambda: None)
    monkeypatch.setattr(setup.assistants, "forget", lambda: False)

    assert any(step.label == cross_read.LABEL for step in setup.machine_setup([setup.CLAUDE]))
    assert cross_read.asked()
    setup.remove_machine_setup()
    assert not cross_read.asked()


def test_check_shows_whether_claude_code_asks(server):
    assert checklist._cross_read().state == checklist.TODO
    cross_read.ensure()
    assert checklist._cross_read().state == checklist.DONE


# ── from a conversation outside any project ─────────────────────────────


def test_a_scratch_conversation_reads_a_project_without_choosing_it(asked, tmp_path):
    asked.add_note(summary="kept in scratch first")
    before = _logs(tmp_path)

    summary = asked.read_across(source="alpha")
    found = asked.read_across(source="beta", query="widget")

    assert summary.startswith("From alpha's memory (read across, approved by the user)")
    assert "alpha widget secret" in summary and "beta" not in summary
    assert "beta widget secret" in found and "alpha" not in found
    assert _logs(tmp_path) == before  # nothing written, nothing moved
    assert "No project is loaded" in asked.list_projects()  # still unbound
    assert "→ scratch memory" in asked.add_note(summary="still scratch")
    assert "kept in scratch first" not in (tmp_path / "alpha" / ".hivemind" / "events.jsonl").read_text(encoding="utf-8")


def test_a_scratch_conversation_reads_scratch_with_the_usual_tools(asked):
    assert "search_events or get_summary" in asked.read_across(source="scratch")


# ── from a project's conversation ───────────────────────────────────────


def test_a_project_conversation_reads_scratch_memory(asked, tmp_path):
    asked.current_project(project="alpha")
    before = _logs(tmp_path)

    summary = asked.read_across(source="scratch")
    found = asked.read_across(source="Scratch memory", query="widget")

    assert summary.startswith("From scratch memory (read across")
    assert "scratch widget tip" in summary and "secret" not in summary
    assert "scratch widget tip" in found and "secret" not in found
    assert _logs(tmp_path) == before


def test_a_project_conversation_reads_another_project_and_stays_put(asked, tmp_path):
    asked.current_project(project="alpha")

    reply = asked.read_across(source="beta", query="widget")

    assert "beta widget secret" in reply and "alpha widget secret" not in reply
    assert "→ alpha" in asked.add_note(summary="written after reading beta")
    assert "written after reading beta" not in (tmp_path / "beta" / ".hivemind" / "events.jsonl").read_text(encoding="utf-8")
    assert "bound to one project: alpha" in asked.list_projects()


def test_a_project_folder_counts_as_the_conversations_project(asked, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path / "beta")

    assert "own project" in asked.read_across(source="beta")
    assert "alpha widget secret" in asked.read_across(source="alpha")


def test_the_conversations_own_project_is_read_with_the_usual_tools(asked):
    asked.current_project(project="alpha")

    assert "own project: use the usual tools" in asked.read_across(source="alpha")


def test_an_unknown_source_is_an_error(asked):
    reply = asked.read_across(source="gamma")

    assert "No project 'gamma'" in reply and "alpha" in reply


def test_naming_another_project_points_to_read_across(asked):
    asked.current_project(project="alpha")

    assert 'read_across(source="beta")' in asked.get_summary(project="beta")
