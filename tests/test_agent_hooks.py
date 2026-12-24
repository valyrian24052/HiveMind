import json

import pytest

from hivemind.commands import agent_hooks

BIN = "/opt/venv/bin/hm-edit-hook"
# Claude Code starts the exe itself (no shell), and a failing hook never
# blocks the edit.
EXEC = {"type": "command", "command": BIN, "args": [], "onFailure": "continue", "timeout": 10}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


CLAUDE_EVENTS = {
    "PreToolUse": "Edit|Write|MultiEdit",
    "PostToolUse": "Edit|Write|MultiEdit|NotebookEdit|ExitPlanMode",
    # No matcher: every SessionStart source, so /clear and /resume reach the
    # hook too, and every prompt, stop and session end.
    "SessionStart": None,
    "UserPromptSubmit": None,
    "Stop": None,
    "SessionEnd": None,
}
# The lock's shell guard: a second PreToolUse group, one handler per filter,
# so Claude Code starts the hook only for commands naming the memory folders.
GUARD_RULES = (
    "Bash(*agent-memory*)", "Bash(*projects*memory*)",
    "PowerShell(*agent-memory*)", "PowerShell(*projects*memory*)",
)
GUARD = {"matcher": "Bash|PowerShell", "hooks": [{**EXEC, "if": rule} for rule in GUARD_RULES]}


def hint(values, rule=None):
    """The mcp_tool hook that points a code search at the code map: Claude
    Code calls the running MCP server, so no process starts."""
    handler = {"type": "mcp_tool", "server": "hivemind", "tool": "code_search_hint",
               "input": values, "onFailure": "continue", "timeout": 5}
    return {**handler, "if": rule} if rule else handler


SEARCH_RULES = (
    "Bash(rg *)", "Bash(grep -r*)", "Bash(grep -R*)", "Bash(git grep *)",
    "PowerShell(Select-String *)", "PowerShell(rg *)",
)
HINTS = [
    {"matcher": "Grep", "hooks": [hint({"kind": "grep", "pattern": "${tool_input.pattern}", "path": "${tool_input.path}"})]},
    {"matcher": "Glob", "hooks": [hint({"kind": "glob", "pattern": "${tool_input.pattern}", "path": "${tool_input.path}"})]},
    {"matcher": "Bash|PowerShell", "hooks": [
        hint({"kind": "shell", "command": "${tool_input.command}"}, rule) for rule in SEARCH_RULES
    ]},
]


def ours(groups, matcher="Edit|Write|MultiEdit"):
    """The groups for `matcher`, leaving the guard out."""
    return [group for group in groups if group.get("matcher") == matcher]


def test_claude_code_install_writes_every_event(tmp_path):
    path = agent_hooks.install("claude-code", tmp_path, binary=BIN)
    assert path == tmp_path / ".claude" / "settings.json"
    hooks = read(path)["hooks"]
    assert set(hooks) == set(CLAUDE_EVENTS)
    for event, matcher in CLAUDE_EVENTS.items():
        group = {"matcher": matcher, "hooks": [EXEC]} if matcher else {"hooks": [EXEC]}
        assert hooks[event] == ([group, GUARD, *HINTS] if event == "PreToolUse" else [group]), event
    assert agent_hooks.missing_events("claude-code", tmp_path) == []


def test_an_older_claude_code_gets_no_mcp_tool_hooks(tmp_path, monkeypatch):
    # mcp_tool hooks with onFailure need Claude Code 2.1.328 or later.
    monkeypatch.setenv("HIVEMIND_CLAUDE_VERSION", "2.1.300 (Claude Code)")
    path = agent_hooks.install("claude-code", tmp_path, binary=BIN)
    assert read(path)["hooks"]["PreToolUse"] == [{"matcher": "Edit|Write|MultiEdit", "hooks": [EXEC]}, GUARD]
    assert agent_hooks.missing_events("claude-code", tmp_path) == []
    # Updated later, it is out of date until `hm setup` adds them.
    monkeypatch.setenv("HIVEMIND_CLAUDE_VERSION", "2.1.328 (Claude Code)")
    assert agent_hooks.missing_events("claude-code", tmp_path) == ["PreToolUse"]
    agent_hooks.install("claude-code", tmp_path, binary=BIN)
    assert read(path)["hooks"]["PreToolUse"][2:] == HINTS


def test_mcp_tool_hooks_are_recognised_as_ours(tmp_path):
    path = agent_hooks.install("claude-code", tmp_path, binary=BIN)
    agent_hooks.install("claude-code", tmp_path, binary=BIN)
    assert read(path)["hooks"]["PreToolUse"][2:] == HINTS  # replaced, not doubled
    theirs = {"type": "mcp_tool", "server": "other", "tool": "code_search_hint"}
    assert not agent_hooks.is_ours(theirs)
    _, changed = agent_hooks.uninstall("claude-code", tmp_path)
    assert changed and "hooks" not in read(path)


def test_reinstall_takes_ours_out_of_events_no_longer_used(tmp_path):
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir()
    other = {"type": "command", "command": "/usr/local/bin/notify"}
    path.write_text(json.dumps({"hooks": {
        "Notification": [{"hooks": [other, EXEC]}],
        "PreCompact": [{"hooks": [EXEC]}],
    }}))

    agent_hooks.install("claude-code", tmp_path, binary=BIN)

    hooks = read(path)["hooks"]
    assert hooks["Notification"] == [{"hooks": [other]}]
    assert "PreCompact" not in hooks
    assert set(hooks) == {"Notification", *CLAUDE_EVENTS}


def test_uninstall_takes_ours_out_of_every_event(tmp_path):
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir()
    other = {"type": "command", "command": "/usr/local/bin/lint-guard"}
    path.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [other]}], "PreCompact": [{"hooks": [EXEC]}]}}))
    agent_hooks.install("claude-code", tmp_path, binary=BIN)

    _, changed = agent_hooks.uninstall("claude-code", tmp_path)

    assert changed
    assert read(path)["hooks"] == {"Stop": [{"hooks": [other]}]}


def test_missing_events_finds_an_older_install(tmp_path):
    assert agent_hooks.missing_events("claude-code", tmp_path) == list(CLAUDE_EVENTS)
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"hooks": {
        "PreToolUse": [{"matcher": "Edit|Write|MultiEdit", "hooks": [EXEC]}],
        # shell form, as builds before the exec form wrote it
        "SessionStart": [{"hooks": [{"type": "command", "command": BIN, "timeout": 10}]}],
    }}))

    assert agent_hooks.missing_events("claude-code", tmp_path) == [
        "PostToolUse", "SessionStart", "UserPromptSubmit", "Stop", "SessionEnd",
        "PreToolUse",  # its entry is current, but the guard is not there yet
    ]
    assert not agent_hooks.is_current("claude-code", tmp_path)
    agent_hooks.install("claude-code", tmp_path, binary=BIN)
    assert agent_hooks.is_current("claude-code", tmp_path)


def test_init_offers_the_install_again_when_it_is_out_of_date(tmp_path, monkeypatch):
    from hivemind import cold_start

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": [EXEC]}]}}))
    assert not cold_start.session_hook_installed()

    agent_hooks.install("claude-code", None, binary=BIN)
    assert cold_start.session_hook_installed()


def test_codex_keeps_its_two_events():
    assert agent_hooks.AGENTS["codex"]["events"] == {"PreToolUse": "apply_patch", "PostCompact": None}


def test_codex_install_uses_apply_patch_and_post_compact(tmp_path):
    path = agent_hooks.install("codex", tmp_path, binary=BIN)
    assert path == tmp_path / ".codex" / "hooks.json"
    hooks = read(path)["hooks"]
    assert hooks["PreToolUse"][0]["matcher"] == "apply_patch"
    assert "matcher" not in hooks["PostCompact"][0]
    # Codex has no exec form: its entry stays a shell command
    assert hooks["PreToolUse"][0]["hooks"] == [{"type": "command", "command": BIN, "timeout": 10}]


def test_install_keeps_other_settings_and_hooks(tmp_path):
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir()
    other = {"type": "command", "command": "/usr/local/bin/lint-guard"}
    path.write_text(json.dumps({
        "model": "opus",
        "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [other]}]},
    }))
    agent_hooks.install("claude-code", tmp_path, binary=BIN)
    data = read(path)
    assert data["model"] == "opus"
    assert data["hooks"]["PreToolUse"][0] == {"matcher": "Bash", "hooks": [other]}
    assert len(data["hooks"]["PreToolUse"]) == 6  # theirs, ours, the guard, three hints


def test_reinstall_replaces_instead_of_duplicating(tmp_path):
    agent_hooks.install("claude-code", tmp_path, binary="/old/venv/bin/hm-edit-hook")
    path = agent_hooks.install("claude-code", tmp_path, binary=BIN)
    groups = read(path)["hooks"]["PreToolUse"]
    assert len(groups) == 5 and groups[1] == GUARD and groups[2:] == HINTS
    assert groups[0]["hooks"][0]["command"] == BIN


def _write_shell_form(tmp_path, command):
    """A settings file as earlier builds wrote it: a quoted shell command."""
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir(exist_ok=True)
    handler = {"type": "command", "command": command, "timeout": 10}
    path.write_text(json.dumps({"hooks": {
        "PreToolUse": [{"matcher": "Edit|Write|MultiEdit", "hooks": [handler]}],
        "SessionStart": [{"hooks": [handler]}],
    }}))
    return path


@pytest.mark.parametrize("old", [
    # Builds before the exec form: PowerShell ran this as a string, so a
    # session without Git Bash blocked every edit
    '"C:\\Project Hivemind\\dev\\.venv\\Scripts\\hm-edit-hook.exe"',
])
def test_install_replaces_an_old_shell_form_hook(tmp_path, old):
    _write_shell_form(tmp_path, old)
    path = agent_hooks.install("claude-code", tmp_path, binary=BIN)
    for event, matcher in (("PreToolUse", "Edit|Write|MultiEdit"), ("SessionStart", None)):
        groups = ours(read(path)["hooks"][event], matcher)
        assert len(groups) == 1
        assert groups[0]["hooks"] == [EXEC]


def test_a_path_with_spaces_is_quoted_for_a_shell_and_still_recognised(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_hooks.os, "name", "posix")
    spaced = "/Users/me/my tools/bin/hm-edit-hook"
    path = agent_hooks.install("codex", tmp_path, binary=spaced)
    command = read(path)["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    assert command == "'/Users/me/my tools/bin/hm-edit-hook'"
    agent_hooks.install("codex", tmp_path, binary=spaced)
    assert len(read(path)["hooks"]["PreToolUse"]) == 1


def test_exec_form_keeps_a_spaced_path_unquoted_and_still_recognised(tmp_path):
    # No shell parses it, so quotes would become part of the file name.
    spaced = "C:\\Users\\me\\Project Hivemind\\dev\\.venv\\Scripts\\hm-edit-hook.exe"
    path = agent_hooks.install("claude-code", tmp_path, binary=spaced)
    handler = read(path)["hooks"]["PreToolUse"][0]["hooks"][0]
    assert handler["command"] == spaced
    assert handler["args"] == []
    agent_hooks.install("claude-code", tmp_path, binary=spaced)
    assert len(read(path)["hooks"]["PreToolUse"]) == 5  # the entry, the guard, three hints
    _, changed = agent_hooks.uninstall("claude-code", tmp_path)
    assert changed and "hooks" not in read(path)


def test_uninstall_removes_only_ours(tmp_path):
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir()
    other = {"type": "command", "command": "/usr/local/bin/lint-guard"}
    path.write_text(json.dumps({"hooks": {"PreToolUse": [
        {"matcher": "Edit|Write|MultiEdit", "hooks": [other]},
    ]}}))
    agent_hooks.install("claude-code", tmp_path, binary=BIN)
    _, changed = agent_hooks.uninstall("claude-code", tmp_path)
    assert changed
    assert read(path)["hooks"] == {"PreToolUse": [
        {"matcher": "Edit|Write|MultiEdit", "hooks": [other]},
    ]}


def test_uninstall_without_our_hook_leaves_the_file_alone(tmp_path):
    path = tmp_path / ".codex" / "hooks.json"
    path.parent.mkdir()
    path.write_text('{"hooks": {}}  ')
    _, changed = agent_hooks.uninstall("codex", tmp_path)
    assert not changed
    assert path.read_text() == '{"hooks": {}}  '


def test_invalid_json_is_never_overwritten(tmp_path):
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir()
    path.write_text("{ not json")
    with pytest.raises(agent_hooks.AgentHookError):
        agent_hooks.install("claude-code", tmp_path, binary=BIN)
    assert path.read_text() == "{ not json"


def test_user_level_install_goes_to_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    path = agent_hooks.install("codex", None, binary=BIN)
    assert path == tmp_path / ".codex" / "hooks.json"


def test_cli_rejects_an_unknown_agent(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from hivemind.cli import app

    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["hooks", "install", "--agent", "vim", "--project"])
    assert result.exit_code == 1
    assert not (tmp_path / ".claude").exists()


def test_cli_installs_into_the_project(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from hivemind.cli import app

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(agent_hooks, "resolve_hook_binary", lambda: BIN)
    result = CliRunner().invoke(app, ["hooks", "install", "--agent", "claude-code", "--project"])
    assert result.exit_code == 0, result.output
    assert "new Claude Code session" in result.output
    assert (tmp_path / ".claude" / "settings.json").exists()
