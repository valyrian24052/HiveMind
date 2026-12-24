"""Hook toggles: `[hooks]` in a project's config.toml or the machine's settings.toml,
`hm hooks status` and `hm hooks set`."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import set_fake_home
from hivemind import edit_hook, hook_config
from hivemind.cli import app
from hivemind.commands import agent_hooks
from hivemind.storage import discover_mem_dir, initialize

runner = CliRunner()
NAMES = ("session_brief", "edit_lessons", "prompt_select", "activity", "stop_reminder", "plan_prompt", "claude_memory", "code_map")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "alpha"
    root.mkdir()
    initialize(root)
    return root


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    set_fake_home(monkeypatch, home)
    return home


def hm(*args: str):
    return runner.invoke(app, ["hooks", *args])


# ── reading ─────────────────────────────────────────────────────────────


def test_every_hook_is_on_by_default(project: Path) -> None:
    assert tuple(hook_config.TOGGLES) == NAMES
    assert hook_config.settings(project) == {name: (True, "default") for name in NAMES}
    assert all(hook_config.enabled(name, project) for name in NAMES)
    assert all(hook_config.enabled(name, None) for name in NAMES)


def test_a_project_setting_wins_over_the_machine(project: Path, tmp_path: Path) -> None:
    other = tmp_path / "beta"
    other.mkdir()
    initialize(other)
    hook_config.write_setting(hook_config.machine_config(), "stop_reminder", False)
    hook_config.write_setting(hook_config.project_config(project), "stop_reminder", True)

    assert hook_config.enabled("stop_reminder", project)
    assert not hook_config.enabled("stop_reminder", other)
    assert not hook_config.enabled("stop_reminder", None)
    assert hook_config.settings(project)["stop_reminder"] == (True, "project")
    assert hook_config.settings(other)["stop_reminder"] == (False, "machine")


def test_unknown_keys_other_tables_and_non_booleans_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        'recent_days = 30\nstop_reminder = false\n\n[hooks]\nactivity = "no"\n'
        "edit_lessons = false\nbogus = false\n\n[other]\nsession_brief = false\n",
        encoding="utf-8",
    )

    assert hook_config.read_settings(path) == {"edit_lessons": False}
    assert hook_config._scan(path.read_text(encoding="utf-8")) == {"edit_lessons": False, "bogus": False}


def test_a_broken_file_reads_as_no_settings(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text("[hooks\nstop_reminder = false\n", encoding="utf-8")

    assert hook_config.read_settings(path) == {}
    assert hook_config.enabled("stop_reminder", None)
    if sys.version_info >= (3, 11):
        assert hook_config.problem(path)
    assert hook_config.problem(tmp_path / "missing.toml") == ""


# ── writing ─────────────────────────────────────────────────────────────


def test_writing_keeps_the_rest_of_the_file(project: Path) -> None:
    path = hook_config.project_config(project)
    before = path.read_text(encoding="utf-8")

    hook_config.write_setting(path, "stop_reminder", False)
    hook_config.write_setting(path, "activity", False)
    hook_config.write_setting(path, "stop_reminder", True)

    text = path.read_text(encoding="utf-8")
    assert text.startswith(before)
    assert text[len(before):] == "\n[hooks]\nstop_reminder = true\nactivity = false\n"


def test_writing_into_a_table_followed_by_another(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_bytes(b"# mine\r\n[hooks]\r\nedit_lessons = true # keep\r\n\r\n[later]\r\nx = 1\r\n")

    hook_config.write_setting(path, "session_brief", False)
    hook_config.write_setting(path, "edit_lessons", False)

    assert path.read_bytes() == (
        b"# mine\r\n[hooks]\r\nedit_lessons = false\r\nsession_brief = false\r\n\r\n[later]\r\nx = 1\r\n"
    )
    assert hook_config.read_settings(path) == {"edit_lessons": False, "session_brief": False}


def test_writing_creates_the_machine_file(tmp_path: Path) -> None:
    path = hook_config.machine_config()
    assert not path.exists()

    hook_config.write_setting(path, "prompt_select", False)

    assert path.read_text(encoding="utf-8") == "[hooks]\nprompt_select = false\n"


@pytest.mark.skipif(sys.version_info < (3, 11), reason="validation needs tomllib")
def test_a_form_it_cannot_edit_is_left_untouched(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text("hooks = { activity = false }\n", encoding="utf-8")

    with pytest.raises(hook_config.SettingsError):
        hook_config.write_setting(path, "stop_reminder", False)

    assert path.read_text(encoding="utf-8") == "hooks = { activity = false }\n"


def test_an_unknown_name_is_refused(tmp_path: Path) -> None:
    with pytest.raises(hook_config.SettingsError):
        hook_config.write_setting(tmp_path / "config.toml", "telemetry", True)
    assert not (tmp_path / "config.toml").exists()


# ── the machine file never makes the home folder a project ──────────────


def test_the_machine_config_never_makes_home_a_project(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HIVEMIND_HOME")  # HiveMind's own folder in the (fake) home
    hook_config.write_setting(hook_config.machine_config(), "stop_reminder", False)
    # Machine defaults go in settings.toml, never a config.toml: that name in
    # a `.hivemind/` marks a project's memory.
    assert (home / ".hivemind" / "settings.toml").is_file()
    assert not (home / ".hivemind" / "config.toml").exists()
    work = home / "Documents" / "notes"
    work.mkdir(parents=True)

    assert discover_mem_dir(work) is None
    (home / ".hivemind" / "events.jsonl").write_text("", encoding="utf-8")
    assert edit_hook.folder_project(work) is None


def test_machine_hooks_share_settings_toml_with_the_assistants_choice(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hivemind import assistants

    monkeypatch.delenv("HIVEMIND_HOME")
    assert hook_config.machine_config() == assistants.settings_path()
    hook_config.write_setting(hook_config.machine_config(), "activity", False)
    assistants.remember(["codex"])
    hook_config.write_setting(hook_config.machine_config(), "stop_reminder", False)

    assert assistants.remembered() == ["codex"]
    assert hook_config.read_settings(hook_config.machine_config()) == {"activity": False, "stop_reminder": False}
    if sys.version_info >= (3, 11):
        import tomllib

        data = tomllib.loads(hook_config.machine_config().read_text(encoding="utf-8"))
        assert data["assistants"] == ["codex"]  # top level, not inside [hooks]
        assert data["hooks"] == {"activity": False, "stop_reminder": False}
    assert assistants.forget()
    assert hook_config.read_settings(hook_config.machine_config()) == {"activity": False, "stop_reminder": False}


def test_hivemind_s_own_folder_is_known_by_its_project_list(tmp_path: Path) -> None:
    """Even where HOME points elsewhere (a script, a test), the folder that
    keeps the project list is not a project."""
    stray = tmp_path / "old-home"
    (stray / ".hivemind").mkdir(parents=True)
    (stray / ".hivemind" / "projects.json").write_text("[]", encoding="utf-8")
    (stray / ".hivemind" / "config.toml").write_text("[hooks]\n", encoding="utf-8")
    (stray / "work").mkdir()

    assert discover_mem_dir(stray / "work") is None


def test_the_home_folder_is_never_opened_as_a_project(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import hivemind.mcp_server as server

    monkeypatch.delenv("HIVEMIND_HOME")
    hook_config.write_setting(hook_config.machine_config(), "stop_reminder", False)

    reply = server.add_note(summary="written into the home folder", project=str(home))

    assert "HiveMind tool error" in reply
    assert not (home / ".hivemind" / "events.jsonl").exists()
    assert server._PROJECT_ROOT is None


# ── hm hooks status / set ───────────────────────────────────────────────


def test_status_lists_every_hook_and_the_install(project: Path, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(project)
    hook_config.write_setting(hook_config.project_config(project), "stop_reminder", False)

    result = hm("status")

    assert result.exit_code == 0, result.output
    assert "HiveMind hooks for alpha" in result.output
    for name in NAMES:
        assert name in result.output
    assert "stop_reminder  off" in result.output
    assert "(set for this project)" in result.output
    assert "the hooks are not installed" in result.output

    agent_hooks.install("claude-code", None, binary="/opt/hm/bin/hm-edit-hook")
    assert "the hooks are installed" in hm("status").output


def test_status_says_when_an_install_is_out_of_date(home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    monkeypatch.chdir(tmp_path)
    settings = home / ".claude" / "settings.json"
    settings.parent.mkdir()
    handler = {"type": "command", "command": "/opt/hm/bin/hm-edit-hook", "args": [], "timeout": 10}
    settings.write_text(json.dumps({"hooks": {
        "PreToolUse": [{"matcher": "Edit|Write|MultiEdit", "hooks": [handler]}],
        "SessionStart": [{"hooks": [handler]}],
    }}), encoding="utf-8")

    result = hm("status")

    assert "this folder is not part of a project" in result.output
    assert "the hooks need an update" in result.output


def test_set_changes_the_projects_setting(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(project)

    result = hm("set", "stop-reminder", "off")

    assert result.exit_code == 0, result.output
    assert "stop_reminder is now off for alpha." in result.output
    assert hook_config.read_settings(hook_config.project_config(project)) == {"stop_reminder": False}
    assert not hook_config.machine_config().exists()


def test_set_machine_changes_every_project(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(project)
    hook_config.write_setting(hook_config.project_config(project), "activity", True)

    result = hm("set", "activity", "off", "--machine")

    assert result.exit_code == 0, result.output
    assert "every project on this computer" in result.output
    assert "alpha sets it on itself" in result.output
    assert hook_config.read_settings(hook_config.machine_config()) == {"activity": False}


@pytest.mark.parametrize(("args", "message"), [
    (("set", "stop_reminder", "off"), "not part of a HiveMind project"),
    (("set", "stop_remindr", "off", "--machine"), "Did you mean stop_reminder?"),
    (("set", "activity", "maybe", "--machine"), "Use on or off"),
    (("set",), "Usage: hm hooks set"),
])
def test_set_refuses_what_it_cannot_do(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                       args: tuple[str, ...], message: str) -> None:
    monkeypatch.chdir(tmp_path)

    result = hm(*args)

    assert result.exit_code == 1
    assert message in result.output
    assert not hook_config.machine_config().exists()
