"""Claude Code's own memory outside projects goes into scratch memory.

`hm setup` sets `autoMemoryDirectory` in Claude Code's user settings to
~/.hivemind/claude-memory, one folder for every session outside a project.
These tests pin what must hold around it: the user's settings keep everything
of their own; each project keeps Claude's memory of it apart (a project's
local setting wins over the user's, so a project with HiveMind's memory
handling off is pinned to Claude Code's own folder); a file a session saves
there becomes a note of that session only; a conversation that has a project
is sent to the project's folder; and the shared index stays short.

conftest gives every test its own $HIVEMIND_HOME and $CLAUDE_CONFIG_DIR.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from hivemind import checklist, claude_memory, claude_redirect, edit_hook, hook_config, scratch, session_marker
from hivemind.commands import setup
from hivemind.storage import initialize


def _user_settings() -> dict:
    return json.loads(claude_redirect.user_settings_path().read_text(encoding="utf-8"))


def _write_user_settings(data: dict | str) -> Path:
    path = claude_redirect.user_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


def _events(root: Path) -> str:
    path = root / ".hivemind" / "events.jsonl"
    return path.read_text(encoding="utf-8") if path.exists() else ""


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    """Claude Code's default folders (~/.claude/projects) in a fake home."""
    from tests.conftest import set_fake_home

    home = tmp_path / "home"
    home.mkdir()
    set_fake_home(monkeypatch, home)
    return home


def _off(root: Path) -> None:
    hook_config.write_setting(hook_config.project_config(root), claude_redirect.TOGGLE, False)


# ── Claude Code's user settings ─────────────────────────────────────────

def test_setup_points_memory_outside_projects_at_scratch_and_keeps_the_rest():
    _write_user_settings({"theme": "dark", "hooks": {"Stop": []}})

    outcome = claude_redirect.ensure_user()

    assert outcome.status == claude_redirect.CHANGED
    data = _user_settings()
    assert data["theme"] == "dark" and data["hooks"] == {"Stop": []}
    assert Path(data["autoMemoryDirectory"]) == scratch.claude_folder().resolve()
    assert scratch.claude_folder().is_dir()
    assert claude_redirect.ensure_user().status == claude_redirect.OK  # once only
    assert claude_redirect.scratch_redirect_on()


def test_a_setting_of_the_users_own_stays():
    _write_user_settings({"autoMemoryDirectory": "D:/my-notes"})

    assert claude_redirect.ensure_user().status == claude_redirect.SKIPPED
    assert claude_redirect.remove_user().status == claude_redirect.SKIPPED
    assert _user_settings()["autoMemoryDirectory"] == "D:/my-notes"


def test_memory_turned_off_by_the_user_is_left_alone():
    _write_user_settings({"autoMemoryEnabled": False})

    assert claude_redirect.ensure_user().status == claude_redirect.SKIPPED
    assert "autoMemoryDirectory" not in _user_settings()


def test_a_broken_settings_file_is_never_rewritten():
    path = _write_user_settings("{ not json")

    assert claude_redirect.ensure_user().status == claude_redirect.FAILED
    assert path.read_text(encoding="utf-8") == "{ not json"


def test_turned_off_on_the_machine_the_setting_comes_out():
    _write_user_settings({"theme": "dark"})
    claude_redirect.ensure_user()
    hook_config.write_setting(hook_config.machine_config(), claude_redirect.TOGGLE, False)

    outcome = claude_redirect.ensure_user()

    assert outcome.status == claude_redirect.SKIPPED
    assert _user_settings() == {"theme": "dark"}  # the file and the user's keys stay


# ── projects never fall into scratch memory ─────────────────────────────

def test_a_project_with_claude_memory_off_is_pinned_to_claudes_own_folder(tmp_path, fake_home):
    project = tmp_path / "client"
    project.mkdir()
    initialize(project)
    _off(project)
    claude_redirect.ensure_user()

    outcome = claude_redirect.ensure(project, copy_old=False, verify_git=False)

    assert outcome.status == claude_redirect.CHANGED
    value = json.loads(claude_redirect.settings_path(project).read_text(encoding="utf-8"))["autoMemoryDirectory"]
    assert Path(value) == claude_redirect.default_folder(project)
    assert fake_home.as_posix() in value  # ~/.claude/projects/<folder>/memory
    assert claude_redirect.read_state(project).kind == claude_redirect.PINNED


def test_without_the_scratch_setting_off_still_means_no_setting(tmp_path, fake_home):
    project = tmp_path / "client"
    project.mkdir()
    initialize(project)
    claude_redirect.ensure(project, copy_old=False, verify_git=False)
    _off(project)

    claude_redirect.ensure(project, copy_old=False, verify_git=False)

    assert claude_redirect.read_state(project).kind == claude_redirect.MISSING


def test_turned_back_on_a_pinned_project_keeps_its_memory_in_the_project(tmp_path, fake_home):
    project = tmp_path / "client"
    project.mkdir()
    initialize(project)
    _off(project)
    claude_redirect.ensure_user()
    claude_redirect.ensure(project, copy_old=False, verify_git=False)
    hook_config.write_setting(hook_config.project_config(project), claude_redirect.TOGGLE, True)

    claude_redirect.ensure(project, copy_old=False, verify_git=False)

    assert claude_redirect.read_state(project).kind == claude_redirect.OURS


def test_undo_removes_a_pin_too(tmp_path, fake_home):
    project = tmp_path / "client"
    project.mkdir()
    initialize(project)
    _off(project)
    claude_redirect.ensure_user()
    claude_redirect.ensure(project, copy_old=False, verify_git=False)

    assert claude_redirect.remove(project).status == claude_redirect.CHANGED
    assert not claude_redirect.settings_path(project).exists()


def test_setup_checks_every_project_and_names_any_it_could_not_keep_apart(tmp_path, fake_home):
    good, broken = tmp_path / "good", tmp_path / "broken"
    for folder in (good, broken):
        folder.mkdir()
        initialize(folder)
    claude_redirect.settings_path(broken).parent.mkdir()
    claude_redirect.settings_path(broken).write_text("{ broken", encoding="utf-8")

    step = setup.outside_projects()

    assert claude_redirect.scratch_redirect_on()
    assert claude_redirect.read_state(good).kind == claude_redirect.OURS
    assert step.status == setup.FAILED
    assert "memory of broken would go there too" in step.message


def test_setup_remove_takes_the_user_setting_out(fake_home, monkeypatch):
    monkeypatch.delenv("HM_NO_CLIENT_SETUP")
    _write_user_settings({"theme": "dark"})
    claude_redirect.ensure_user()

    steps = setup.remove_machine_setup()

    step = next(step for step in steps if step.label == setup.OUTSIDE_LABEL)
    assert step.status == setup.CHANGED
    assert _user_settings() == {"theme": "dark"}


# ── hm check ────────────────────────────────────────────────────────────

def test_check_shows_where_memory_outside_projects_goes():
    assert checklist._outside_projects().state == checklist.TODO
    claude_redirect.ensure_user()
    item = checklist._outside_projects()
    assert item.state == checklist.DONE and "claude-memory" in item.detail


def test_check_flags_a_project_that_would_fall_into_scratch(tmp_path, fake_home):
    project = tmp_path / "client"
    project.mkdir()
    initialize(project)
    _off(project)
    claude_redirect.ensure_user()

    assert checklist._claude_memory(project).state == checklist.TODO
    claude_redirect.ensure(project, copy_old=False, verify_git=False)
    assert checklist._claude_memory(project).state == checklist.NOT_USED


# ── what a session saves there ──────────────────────────────────────────

def _save_memory(name: str, text: str) -> Path:
    folder = scratch.claude_folder()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def _post(session_id: str, path: Path, cwd: Path) -> str:
    return edit_hook.run({
        "hook_event_name": "PostToolUse", "session_id": session_id, "cwd": str(cwd),
        "tool_name": "Write", "tool_input": {"file_path": str(path)},
    })


def _pre(session_id: str, path: Path, cwd: Path) -> str:
    return edit_hook.run({
        "hook_event_name": "PreToolUse", "session_id": session_id, "cwd": str(cwd),
        "tool_name": "Write", "tool_input": {"file_path": str(path), "content": "x"},
    })


def test_a_save_becomes_a_note_of_the_session_that_wrote_it(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    mine = _save_memory("excel_tips.md", "---\nname: Excel tips\n---\nUse Power Query for refreshes.")
    _save_memory("other_session.md", "---\nname: Other\n---\nWritten by another session.")

    _post("s1", mine, work)

    kept = _events(scratch.session_root("s1"))
    assert "Power Query" in kept
    assert "another session" not in kept  # only the file this session wrote
    assert _post("s1", mine, work) == "" and _events(scratch.session_root("s1")).count("Power Query") == 1


def test_a_save_in_a_project_never_lands_in_scratch_memory(tmp_path):
    project = tmp_path / "client"
    project.mkdir()
    initialize(project)
    path = _save_memory("tips.md", "---\nname: Tips\n---\nSomething.")

    _post("s1", path, project)

    assert not scratch.session_root("s1").exists()


def test_a_conversation_with_a_project_is_sent_to_the_projects_folder(tmp_path):
    project = tmp_path / "client"
    project.mkdir()
    initialize(project)
    work = tmp_path / "work"
    work.mkdir()
    session_marker.bind("s1", project)  # #client, after starting outside any project
    target = scratch.claude_folder() / "client_notes.md"

    reply = json.loads(_pre("s1", target, work))["hookSpecificOutput"]

    assert reply["permissionDecision"] == "deny"
    assert claude_redirect.own_folder(project).as_posix() in reply["permissionDecisionReason"]
    assert "client_notes.md" in reply["permissionDecisionReason"]


def test_a_conversation_without_a_project_may_save_there(tmp_path):
    work = tmp_path / "work"
    work.mkdir()

    assert _pre("s1", scratch.claude_folder() / "tips.md", work) == ""


def test_moving_into_a_project_brings_the_saved_memory_along(tmp_path):
    from hivemind import scratch as store

    project = tmp_path / "client"
    project.mkdir()
    initialize(project)
    work = tmp_path / "work"
    work.mkdir()
    _post("s1", _save_memory("tips.md", "---\nname: Tips\n---\nClient wants PDFs."), work)

    assert store.merge_into("s1", project, "client") == 1
    assert "Client wants PDFs" in _events(project)


# ── the shared index stays short ────────────────────────────────────────

def test_the_shared_index_keeps_its_newest_entries(monkeypatch):
    monkeypatch.setattr(claude_memory, "INDEX_LINES", 5)
    lines = ["# Memory", ""] + [f"- [Entry {n}](entry_{n}.md) — note {n}" for n in range(8)]
    index = _save_memory("MEMORY.md", "\n".join(lines) + "\n")

    dropped = claude_memory.cap_index(scratch.claude_folder())

    kept = index.read_text(encoding="utf-8").splitlines()
    assert dropped == 5 and len(kept) == 5
    assert kept[0] == "# Memory" and kept[-1].startswith("- [Entry 7]")
    assert not any("Entry 0" in line for line in kept)


def test_a_short_index_is_left_as_it_is():
    index = _save_memory("MEMORY.md", "# Memory\n- [A](a.md) — a\n")
    before = index.read_bytes()

    assert claude_memory.cap_index(scratch.claude_folder()) == 0
    assert index.read_bytes() == before
