"""The lock on Claude Code's usual memory folders (memory_lock).

While HiveMind keeps Claude Code's memory (projects in `.hivemind/claude-memory`,
everything else in scratch memory), `hm setup` writes deny rules for
`~/.claude/projects/**/memory/**` and `~/.claude/agent-memory/**` in Claude
Code's user settings, and the hook refuses shell commands that would write
there. These tests pin: the user's settings keep everything of their own; the
lock follows the scratch redirect on and off; a project pinned to Claude Code's
own folder keeps the projects rule out and may still write its own folder; and
shell commands that only read get through.

conftest gives every test its own $HIVEMIND_HOME and $CLAUDE_CONFIG_DIR; the
`home` fixture puts Claude Code's folder at ~/.claude in a fake home, where
claude_redirect pins a project.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from hivemind import checklist, claude_redirect, edit_hook, hook_config, memory_lock, session_marker
from hivemind.commands import agent_hooks, setup
from hivemind.storage import initialize


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    from tests.conftest import set_fake_home

    folder = tmp_path / "home"
    (folder / ".claude").mkdir(parents=True)
    set_fake_home(monkeypatch, folder)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(folder / ".claude"))
    return folder


@pytest.fixture
def redirected(home) -> Path:
    """Claude Code's memory outside projects goes to scratch memory."""
    assert claude_redirect.ensure_user().status == claude_redirect.CHANGED
    return home


def _settings() -> dict:
    return json.loads(claude_redirect.user_settings_path().read_text(encoding="utf-8"))


def _write_settings(data: dict | str) -> None:
    path = claude_redirect.user_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _deny() -> list:
    return _settings().get("permissions", {}).get("deny", [])


def _project(parent: Path, name: str) -> Path:
    root = parent / name
    root.mkdir(parents=True)
    initialize(root)
    return root


def _pin(root: Path) -> None:
    """HiveMind's memory handling off for the project: claude_redirect pins it
    to Claude Code's own folder, ~/.claude/projects/<folder>/memory."""
    hook_config.write_setting(hook_config.project_config(root), claude_redirect.TOGGLE, False)
    claude_redirect.ensure(root, copy_old=False, verify_git=False)
    assert claude_redirect.read_state(root).kind == claude_redirect.PINNED


# ── the rules ───────────────────────────────────────────────────────────


def test_rules_are_written_from_the_home_folder(redirected: Path) -> None:
    assert memory_lock.all_rules() == [
        "Edit(~/.claude/projects/**/memory/**)",
        "Edit(~/.claude/agent-memory/**)",
    ]


def test_a_claude_folder_outside_home_is_written_as_an_absolute_rule(tmp_path, monkeypatch) -> None:
    from tests.conftest import set_fake_home

    set_fake_home(monkeypatch, tmp_path / "home")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "elsewhere" / "cc"))

    rule = memory_lock.agent_rule()

    assert rule.startswith("Edit(//") and rule.endswith("/elsewhere/cc/agent-memory/**)")
    assert ":" not in rule and "\\" not in rule


def test_setup_locks_both_folders_and_keeps_the_users_own_rules(redirected: Path) -> None:
    data = _settings()
    data["permissions"] = {"allow": ["Bash(ls *)"], "deny": ["Read(./.env)"]}
    data["theme"] = "dark"
    _write_settings(data)

    outcome = memory_lock.ensure()

    assert outcome.status == claude_redirect.CHANGED
    assert _deny() == ["Read(./.env)", *memory_lock.all_rules()]
    assert _settings()["permissions"]["allow"] == ["Bash(ls *)"]
    assert _settings()["theme"] == "dark"
    assert memory_lock.ensure().status == claude_redirect.OK  # once only


def test_no_lock_while_claudes_memory_outside_projects_is_not_hiveminds(home: Path) -> None:
    _write_settings({"autoMemoryDirectory": "D:/my-notes", "permissions": {"deny": memory_lock.all_rules()}})

    outcome = memory_lock.ensure()

    assert outcome.status == claude_redirect.SKIPPED and "removed" in outcome.message
    assert "permissions" not in _settings()  # emptied, then dropped
    assert _settings()["autoMemoryDirectory"] == "D:/my-notes"


def test_turned_off_on_the_machine_takes_the_lock_out(redirected: Path) -> None:
    memory_lock.ensure()
    hook_config.write_setting(hook_config.machine_config(), claude_redirect.TOGGLE, False)

    claude_redirect.ensure_user()
    memory_lock.ensure()

    assert _deny() == []


@pytest.mark.parametrize("text", ["{ not json", json.dumps({"permissions": {"deny": "Edit(x)"}})])
def test_a_settings_file_it_cannot_read_is_left_alone(redirected: Path, text: str) -> None:
    _write_settings(text)

    assert memory_lock.ensure().status == claude_redirect.FAILED
    assert claude_redirect.user_settings_path().read_text(encoding="utf-8") == text


def test_remove_takes_out_only_hiveminds_rules(redirected: Path) -> None:
    memory_lock.ensure()
    data = _settings()
    data["permissions"]["deny"].insert(0, "Bash(rm *)")
    _write_settings(data)

    assert memory_lock.remove().status == claude_redirect.CHANGED
    assert _deny() == ["Bash(rm *)"]
    assert memory_lock.remove().status == claude_redirect.OK


def test_setup_remove_takes_the_lock_out(redirected: Path, monkeypatch) -> None:
    memory_lock.ensure()
    monkeypatch.delenv("HM_NO_CLIENT_SETUP", raising=False)
    monkeypatch.setattr(setup, "remove_old_local_entries", lambda: None)
    monkeypatch.setattr(setup.assistants, "forget", lambda: False)
    monkeypatch.setattr(setup, "disconnect_claude", lambda: setup.Step("Claude Code", setup.OK, ""))
    monkeypatch.setattr(setup, "disconnect_codex", lambda: setup.Step("Codex CLI", setup.OK, ""))
    monkeypatch.setattr(setup, "uninstall_hooks", lambda: setup.Step("Hooks", setup.OK, ""))

    steps = setup.remove_machine_setup()

    assert any(step.label == memory_lock.LABEL for step in steps)
    assert _deny() == []


# ── a project pinned to Claude Code's own folder ────────────────────────


def test_a_pinned_project_keeps_the_projects_rule_out_until_unpinned(redirected: Path, tmp_path: Path) -> None:
    memory_lock.ensure()
    alpha = _project(tmp_path, "alpha")

    _pin(alpha)  # pinning brings the lock up to date by itself

    assert _deny() == [memory_lock.agent_rule()]
    assert "alpha" in memory_lock.ensure().message
    hook_config.write_setting(hook_config.project_config(alpha), claude_redirect.TOGGLE, True)
    claude_redirect.ensure(alpha, copy_old=False, verify_git=False)
    assert sorted(_deny()) == sorted(memory_lock.all_rules())


def test_check_shows_the_lock(redirected: Path, tmp_path: Path) -> None:
    def row() -> checklist.Item:
        return checklist._memory_lock()

    assert row().state == checklist.TODO
    memory_lock.ensure()
    assert row().state == checklist.DONE and "locked" in row().detail
    _pin(_project(tmp_path, "alpha"))
    assert row().state == checklist.DONE and "alpha" in row().detail


# ── the hook ────────────────────────────────────────────────────────────


def _payload(tool: str, tool_input: dict, cwd: Path, session: str = "s1") -> dict:
    return {"session_id": session, "cwd": str(cwd), "hook_event_name": "PreToolUse",
            "permission_mode": "auto", "tool_name": tool, "tool_input": tool_input}


def _write(path: Path, cwd: Path, session: str = "s1") -> dict:
    return _payload("Write", {"file_path": str(path), "content": "x"}, cwd, session)


def _shell(command: str, cwd: Path, tool: str = "Bash", session: str = "s1") -> dict:
    return _payload(tool, {"command": command}, cwd, session)


def _refusal(output: str) -> str:
    assert output, "the hook let it through"
    found = json.loads(output)["hookSpecificOutput"]
    assert found["permissionDecision"] == "deny"
    return found["permissionDecisionReason"]


def test_file_tools_cannot_write_the_usual_memory_folders(redirected: Path, tmp_path: Path) -> None:
    agent = memory_lock.agent_folder() / "reviewer" / "MEMORY.md"
    folder = memory_lock.projects_folder() / "C--work-beta" / "memory" / "notes.md"

    assert "subagents' memory" in _refusal(edit_hook.run(_write(agent, tmp_path)))
    assert "old memory folder" in _refusal(edit_hook.run(_write(folder, tmp_path)))
    # beside them, not in them
    assert edit_hook.run(_write(memory_lock.projects_folder() / "C--work-beta" / "x.jsonl", tmp_path)) == ""
    assert edit_hook.run(_write(tmp_path / "src" / "a.py", tmp_path)) == ""


def test_without_the_redirect_nothing_is_refused(home: Path, tmp_path: Path) -> None:
    agent = memory_lock.agent_folder() / "reviewer" / "MEMORY.md"

    assert edit_hook.run(_write(agent, tmp_path)) == ""
    assert edit_hook.run(_shell(f"echo x > {agent.as_posix()}", tmp_path)) == ""


def test_a_pinned_project_writes_its_own_folder_only(redirected: Path, tmp_path: Path) -> None:
    alpha = _project(tmp_path, "alpha")
    _pin(alpha)
    own = claude_redirect.default_folder(alpha)
    other = memory_lock.projects_folder() / "C--work-beta" / "memory" / "notes.md"

    assert edit_hook.run(_write(own / "MEMORY.md", alpha)) == ""
    assert edit_hook.run(_shell(f"echo x >> '{own.as_posix()}/MEMORY.md'", alpha)) == ""
    assert _refusal(edit_hook.run(_write(other, alpha)))
    # a conversation elsewhere may not write the pinned project's folder
    lobby = tmp_path / "lobby"
    lobby.mkdir()
    assert _refusal(edit_hook.run(_write(own / "MEMORY.md", lobby)))
    session_marker.bind("s2", alpha)  # bound to alpha, wherever it works
    assert edit_hook.run(_write(own / "MEMORY.md", lobby, session="s2")) == ""


def _named(sub: str) -> str:
    """The folder as a command would name it, from the home folder."""
    return "~/" + (memory_lock.claude_dir() / sub).relative_to(Path.home()).as_posix()


READS = [
    "cat {agent}/reviewer/MEMORY.md",
    "ls -la {projects}/*/memory 2>/dev/null",
    "grep -rn token {projects}/C--work/memory | head -5",
    "find {agent} -name '*.md'",
    "cd {agent} && ls",
    "wc -l \"{agent}/a.md\" 2>&1",
]
WRITES = [
    "echo hi > {agent}/a.md",
    "cat x.md >> {projects}/C--work/memory/MEMORY.md",
    "cp notes.md {projects}/C--work/memory/",
    "mkdir -p {agent}/reviewer",
    "rm -rf {agent}",
    "find {agent} -name '*.md' -delete",
    "cd {projects}/C--work/memory && echo hi > a.md",
    "cat $(ls {agent})",
    "python -c 'open(\"x\",\"w\")' {agent}",
    "tee {agent}/a.md < x",
    "sed -i s/a/b/ {projects}/C--work/memory/a.md",
]


@pytest.mark.parametrize("command", READS)
def test_shell_commands_that_only_read_get_through(redirected: Path, tmp_path: Path, command: str) -> None:
    text = command.format(agent=_named("agent-memory"), projects=_named("projects"))
    assert edit_hook.run(_shell(text, tmp_path)) == ""


@pytest.mark.parametrize("command", WRITES)
def test_shell_commands_that_could_write_are_refused(redirected: Path, tmp_path: Path, command: str) -> None:
    text = command.format(agent=_named("agent-memory"), projects=_named("projects"))
    assert "shell command" in _refusal(edit_hook.run(_shell(text, tmp_path)))


def test_powershell_with_backslashes_and_any_case(redirected: Path, tmp_path: Path) -> None:
    folder = str(memory_lock.agent_folder()).replace(".claude", ".Claude")

    assert _refusal(edit_hook.run(_shell(f'Set-Content -Path "{folder}\\a.md" -Value hi', tmp_path, "PowerShell")))
    assert _refusal(edit_hook.run(_shell(f'"hi" | Out-File {folder}\\a.md', tmp_path, "PowerShell")))
    assert edit_hook.run(_shell(f'Get-Content "{folder}\\a.md" | Select-String token', tmp_path, "PowerShell")) == ""
    assert edit_hook.run(_shell(f"Get-ChildItem {folder} -ErrorAction SilentlyContinue 2>$null", tmp_path, "PowerShell")) == ""


def test_other_shell_commands_are_not_looked_at(redirected: Path, tmp_path: Path) -> None:
    for command in ("pytest -q", "echo memory > notes.txt", "ls ~/.claude/projects", "rm -rf build"):
        assert edit_hook.run(_shell(command, tmp_path)) == ""


# ── the hook's registration ─────────────────────────────────────────────


def test_hooks_install_the_shell_guard_with_its_filters(home: Path) -> None:
    path = agent_hooks.install("claude-code", binary=str(home / "hm-edit-hook.exe"))

    groups = json.loads(path.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    guard = next(group for group in groups if group["matcher"] == "Bash|PowerShell")
    assert sorted(handler["if"] for handler in guard["hooks"]) == sorted(
        agent_hooks.AGENTS["claude-code"]["guards"]["PreToolUse"][1]
    )
    assert all(handler["onFailure"] == "continue" for handler in guard["hooks"])
    assert agent_hooks.missing_events("claude-code") == []
    agent_hooks.install("claude-code", binary=str(home / "hm-edit-hook.exe"))  # again: no second copy
    groups = json.loads(path.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    # the code map's search hints are mcp_tool groups of their own
    commands = [group["matcher"] for group in groups if group["hooks"][0]["type"] == "command"]
    assert commands == ["Edit|Write|MultiEdit", "Bash|PowerShell"]
    assert len(groups) == 2 + len(agent_hooks.AGENTS["claude-code"]["mcp_hooks"])


def test_an_install_without_the_guard_is_out_of_date(home: Path) -> None:
    path = agent_hooks.install("claude-code", binary=str(home / "hm-edit-hook.exe"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["hooks"]["PreToolUse"] = [g for g in data["hooks"]["PreToolUse"] if g["matcher"] != "Bash|PowerShell"]
    path.write_text(json.dumps(data), encoding="utf-8")

    assert agent_hooks.missing_events("claude-code") == ["PreToolUse"]
    assert agent_hooks.uninstall("claude-code")[1]
    assert "hooks" not in json.loads(path.read_text(encoding="utf-8"))
