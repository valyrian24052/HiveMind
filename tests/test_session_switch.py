"""/clear and /resume move the project binding with the conversation.

Claude Code keeps one MCP server per session process, but /clear and /resume
start another conversation in it. The SessionStart hook writes the current
session id to a marker named after the Claude process; the server reads it
before each call (session_marker.py).
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hivemind import session_marker
from hivemind.storage import initialize

CLAUDE_PID = 424242


@pytest.fixture
def server(tmp_path, monkeypatch):
    """An unpinned server whose parent is a fake Claude process."""
    monkeypatch.chdir(tmp_path)
    for name in ("alpha", "beta"):
        (tmp_path / name).mkdir()
        initialize(tmp_path / name)  # scaffolds and registers
    import hivemind.mcp_server as module

    monkeypatch.setattr(module, "_ANCESTORS", [CLAUDE_PID])
    monkeypatch.setattr(module, "_STARTED", time.time() - 5)
    monkeypatch.setattr(module, "_ENV_SESSION", "s1")
    return module


def _clear(session_id: str) -> None:
    """What the SessionStart hook does on /clear or /resume."""
    session_marker.write_marker(CLAUDE_PID, session_id, "clear")


def _events(project: Path) -> str:
    return (project / ".hivemind" / "events.jsonl").read_text(encoding="utf-8")


# ── the server ──────────────────────────────────────────────────────────

def test_clear_lets_the_new_conversation_choose_another_project(server, tmp_path):
    assert "→ alpha" in server.add_note(summary="alpha note", project="alpha")
    assert "bound to 'alpha'" in server.add_note(summary="x", project="beta")

    _clear("s2")

    assert "→ beta" in server.add_note(summary="beta note", project="beta")
    assert "beta note" in _events(tmp_path / "beta")
    assert "beta note" not in _events(tmp_path / "alpha")


def test_the_new_conversation_is_bound_in_turn(server):
    server.add_note(summary="a", project="alpha")
    _clear("s2")
    server.add_note(summary="b", project="beta")

    assert "bound to 'beta'" in server.add_note(summary="x", project="alpha")


def test_a_cleared_conversation_starts_with_no_project(server, tmp_path):
    server.add_note(summary="a", project="alpha")
    _clear("s2")

    # Its writes go to its own scratch memory, never to the earlier project.
    assert "scratch memory" in server.add_note(summary="unrouted")
    assert "unrouted" not in _events(tmp_path / "alpha")
    assert "unrouted" not in _events(tmp_path / "beta")
    assert "No project is loaded" in server.list_projects()
    summary = server.get_summary()  # scratch memory, never the earlier project's
    assert "unrouted" in summary and "# Scratch memory" in summary
    assert "No project is loaded" in server.get_plan()


def test_resume_brings_back_the_conversations_own_project(server):
    server.add_note(summary="a", project="alpha")
    _clear("s2")
    server.add_note(summary="b", project="beta")

    session_marker.write_marker(CLAUDE_PID, "s1", "resume")

    assert "bound to 'alpha'" in server.add_note(summary="x", project="beta")
    assert "→ alpha" in server.add_note(summary="no project named")


def test_a_binding_survives_a_server_restart(server, monkeypatch):
    """A later server (a reconnect, or `claude --resume` in a new process)
    serving the same conversation gets the same project."""
    server.add_note(summary="a", project="alpha")
    monkeypatch.setattr(server, "_PROJECT_ROOT", None)
    monkeypatch.setattr(server, "_BOUND_SESSION", None)

    assert "bound to 'alpha'" in server.add_note(summary="x", project="beta")


def test_a_marker_older_than_the_server_is_ignored(server, monkeypatch):
    """Process ids are reused: an old marker belongs to an earlier Claude."""
    _clear("stale")
    monkeypatch.setattr(server, "_STARTED", time.time() + 60)
    server.add_note(summary="a", project="alpha")

    assert server._BOUND_SESSION == "s1"
    assert session_marker.bound_project("s1") is not None
    assert session_marker.bound_project("stale") is None


def test_without_session_information_the_binding_stays_per_process(server, monkeypatch):
    """Another client (or Claude without the hook and env) gives no session
    id: one binding for the whole process, as before."""
    monkeypatch.setattr(server, "_ENV_SESSION", None)
    monkeypatch.setattr(server, "_ANCESTORS", [])
    server.add_note(summary="a", project="alpha")

    assert "bound to 'alpha'" in server.add_note(summary="x", project="beta")
    assert server._BOUND_SESSION is None


def test_a_pinned_server_ignores_conversations(server, monkeypatch, tmp_path):
    """A server started in a project folder serves that project in every
    conversation, as before."""
    monkeypatch.setattr(server, "_PINNED", True)
    monkeypatch.setattr(server, "_PROJECT_ROOT", tmp_path / "alpha")
    _clear("s2")

    assert "bound to 'alpha'" in server.add_note(summary="x", project="beta")


def test_the_refusal_mentions_clear_only_once_the_hook_is_seen(server):
    server.add_note(summary="a", project="alpha")
    assert "Start a new session" in server.add_note(summary="x", project="beta")

    _clear("s1")  # same conversation, but now the hook has spoken
    refused = server.add_note(summary="x", project="beta")
    assert "Run /clear or start a new session" in refused


# ── the marker store ────────────────────────────────────────────────────

def test_marker_round_trip_and_unsafe_ids():
    assert session_marker.write_marker(7, "abc-123", "startup") is not None
    assert session_marker.read_marker(7, not_before=0) == "abc-123"
    assert session_marker.write_marker(7, "../../evil") is None
    assert session_marker.binding_path("../x") is None
    assert session_marker.read_marker(8, not_before=0) is None


def test_prune_removes_old_files():
    session_marker.bind("old", Path("/somewhere"))
    old = session_marker.binding_path("old")
    past = time.time() - session_marker.KEEP_SECONDS - 10
    os.utime(old, (past, past))
    session_marker.bind("new", Path("/elsewhere"))

    assert not old.exists()
    assert session_marker.bound_project("new") == Path("/elsewhere")


def test_ancestors_start_with_the_parent():
    assert session_marker.ancestor_pids()[0] == os.getppid()


# ── the hook ────────────────────────────────────────────────────────────

def _run_hook(payload: dict, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", "from hivemind.edit_hook import main; main()"],
        input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=60,
    )


@pytest.mark.parametrize("source", ["startup", "clear", "resume", "compact"])
def test_session_start_writes_the_marker(source, tmp_path):
    env = dict(os.environ, CLAUDE_PID=str(CLAUDE_PID))
    # A working folder outside any project, so the hook has nothing to say.
    payload = {"hook_event_name": "SessionStart", "source": source, "session_id": "s9", "cwd": str(tmp_path)}
    done = _run_hook(payload, env)

    assert done.returncode == 0 and done.stdout == ""
    assert session_marker.read_marker(CLAUDE_PID, not_before=0) == "s9"


def test_no_marker_without_claude_pid():
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PID"}
    _run_hook({"hook_event_name": "SessionStart", "source": "clear", "session_id": "s9"}, env)

    assert not session_marker.state_dir().exists() or not list(session_marker.state_dir().glob("claude-*"))


# ── the edit hook shows one project's lessons only ──────────────────────

LESSON = {"id": "evt_l1", "type": "issue", "issue_id": "0001", "summary": "watch this file",
          "location": "src/a.py", "timestamp": "2026-06-01T00:00:00Z"}


@pytest.fixture
def two_repos(tmp_path):
    repos = {}
    for name in ("alpha", "beta"):
        root = tmp_path / name
        (root / "src").mkdir(parents=True)
        (root / "src" / "a.py").write_text("x = 1\n")
        (root / ".hivemind").mkdir()
        (root / ".hivemind" / "events.jsonl").write_text(json.dumps(LESSON) + "\n", encoding="utf-8")
        repos[name] = root
    return repos


def _edit(path: Path, cwd: Path, session: str) -> str:
    from hivemind import edit_hook

    return edit_hook.run({"session_id": session, "cwd": str(cwd), "tool_name": "Edit",
                          "tool_input": {"file_path": str(path)}})


def test_a_bound_conversation_gets_no_lessons_from_another_project(two_repos, tmp_path):
    session_marker.bind("s1", two_repos["alpha"])

    assert "watch this file" in _edit(two_repos["alpha"] / "src" / "a.py", tmp_path, "s1")
    assert _edit(two_repos["beta"] / "src" / "a.py", tmp_path, "s1") == ""


def test_a_conversation_with_no_project_gets_no_lessons(two_repos, tmp_path):
    assert _edit(two_repos["beta"] / "src" / "a.py", tmp_path, "s-none") == ""


def test_a_folder_session_gets_its_own_projects_lessons_only(two_repos):
    alpha = two_repos["alpha"]
    assert "watch this file" in _edit(alpha / "src" / "a.py", alpha, "s2")
    assert _edit(two_repos["beta"] / "src" / "a.py", alpha, "s2") == ""
