"""Upgrading from the names HiveMind had before 0.4.0 (see hivemind/legacy.py).

The only test file, with legacy.py, that may spell the older names: the
fixtures below are what an older version left on disk.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from conftest import set_fake_home
from hivemind import legacy
from hivemind.cli import app
from hivemind.commands import agent_hooks
from hivemind.commands.hooks import HOOK_MARKER_START, install_hooks, uninstall_hooks
from hivemind.commands.init import _CLAUDE_MD_BRIDGE_START, _ensure_bridge_file
from hivemind.commands.init import run as init_run
from hivemind.models import Event
from hivemind.project_registry import load_registry, register, registry_path
from hivemind.resolver import ResolutionError, resolve
from hivemind.storage import (
    INSTRUCTIONS_VERSION,
    LOCAL_GITIGNORE,
    HiveMindError,
    discover_mem_dir,
    initialize,
    instructions_version,
    refresh_ai_instructions,
    require_mem_dir,
)

OLD_BRIDGE = (
    "<!-- >>> projectmem bridge >>> -->\n"
    "## projectmem (MANDATORY)\n\n"
    "This project uses projectmem for persistent memory + workflow rules.\n"
    "<!-- <<< projectmem bridge <<< -->\n"
)
# The hook text 0.3.2 wrote, byte for byte, with the hm of another install.
OLD_SHEBANG = "#!/usr/bin/env bash\n"
OLD_POST_COMMIT = (
    '# >>> projectmem auto-capture >>>\n'
    '# Automatically captures development events into projectmem.\n'
    '# Installed by: hm hooks install (or hm init)\n'
    '# Remove with:  hm hooks uninstall\n'
    'HM_BIN="/opt/anaconda3/bin/hm"\n'
    'if [ ! -x "$HM_BIN" ]; then\n'
    '    HM_BIN="$(command -v hm 2>/dev/null || command -v projectmem 2>/dev/null)"\n'
    'fi\n'
    'if [ -d ".projectmem" ] && [ -n "$HM_BIN" ]; then\n'
    '    "$HM_BIN" _auto-capture "commit" >/dev/null 2>&1 &\n'
    'fi\n'
    '# <<< projectmem auto-capture <<<\n'
)
OLD_GITIGNORE = "node_modules/\n.projectmem/events.jsonl\n.projectmem/watch.pid\n"


def old_project(root: Path) -> Path:
    """A project as an older version left it: memory in .projectmem/."""
    mem = root / ".projectmem"
    (mem / "issues").mkdir(parents=True)
    (mem / "config.toml").write_text('recent_days = 30\nproject_description = ""\n', encoding="utf-8")
    event = Event(type="decision", summary="Use SQLite for the cache", files=[".projectmem/summary.md"])
    (mem / "events.jsonl").write_text(json.dumps(event.to_dict()) + "\n", encoding="utf-8")
    (mem / "summary.md").write_text("# projectmem - app\n", encoding="utf-8")
    (mem / "AI_INSTRUCTIONS.md").write_text(
        "# projectmem AI Instructions\n\n<!-- projectmem-instructions: 3 -->\n\nold guidance\n",
        encoding="utf-8",
    )
    (mem / ".gitignore").write_text(LOCAL_GITIGNORE, encoding="utf-8")
    for stale in legacy.STALE_RUNTIME_FILES:
        (mem / stale).write_text("stale", encoding="utf-8")
    return root


def old_registry(home: Path, root: Path, entry: dict) -> Path:
    """The older registry in the (fake) home folder: a list plus its sidecar."""
    base = home / ".projectmem"
    base.mkdir(parents=True, exist_ok=True)
    path = str(root.resolve())
    (base / "projects.json").write_text(json.dumps([path], indent=1), encoding="utf-8")
    (base / "projects.meta.json").write_text(
        json.dumps({"schema_version": 1, "active_project": None, "by_path": {path: entry}}, indent=1),
        encoding="utf-8",
    )
    return base


def snapshot(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    set_fake_home(monkeypatch, home)
    return home


@pytest.fixture
def project(tmp_path, home, monkeypatch) -> Path:
    root = tmp_path / "app"
    root.mkdir()
    monkeypatch.chdir(root)
    return old_project(root)


# ── finding older memory ────────────────────────────────────────────────


def test_a_folder_with_older_memory_needs_an_upgrade(project):
    assert legacy.has_legacy_memory(project)
    assert legacy.needs_upgrade(project)
    assert legacy.nearest_legacy_project(project / "src") == project.resolve()


def test_the_older_machine_wide_folder_is_never_project_memory(home):
    (home / ".projectmem").mkdir()
    (home / ".projectmem" / "config.toml").write_text("", encoding="utf-8")

    assert not legacy.has_legacy_memory(home)
    assert legacy.migrate_project(home) is False
    assert (home / ".projectmem" / "config.toml").is_file()


def test_commands_ask_for_an_upgrade(project):
    with pytest.raises(HiveMindError) as error:
        require_mem_dir()
    assert str(error.value) == legacy.UPGRADE_MESSAGE

    with pytest.raises(HiveMindError) as error:
        require_mem_dir(project)
    assert str(error.value) == legacy.UPGRADE_MESSAGE

    result = CliRunner().invoke(app, ["show"])
    assert result.exit_code != 0
    assert str(result.exception) == legacy.UPGRADE_MESSAGE


def test_from_a_subfolder_the_message_names_the_folder(project, monkeypatch):
    (project / "src").mkdir()
    monkeypatch.chdir(project / "src")

    with pytest.raises(HiveMindError) as error:
        require_mem_dir()
    expected = f"{project.resolve()} has memory from an older version. Run `hm init` there to upgrade it."
    assert str(error.value) == expected


def test_an_outer_projects_memory_does_not_reach_into_an_older_project(tmp_path, home, monkeypatch):
    outer = tmp_path / "outer"
    outer.mkdir()
    initialize(outer)
    inner = old_project(outer / "inner")
    monkeypatch.chdir(inner)

    assert discover_mem_dir() is None
    with pytest.raises(HiveMindError, match="older version"):
        require_mem_dir()


def test_the_resolver_asks_for_an_upgrade(project, monkeypatch):
    with pytest.raises(ResolutionError) as error:
        resolve()
    assert str(error.value) == legacy.UPGRADE_MESSAGE

    for kwargs in ({"explicit": str(project)}, {"bound": project}):
        with pytest.raises(ResolutionError) as error:
            resolve(**kwargs)
        assert str(error.value) == legacy.UPGRADE_MESSAGE

    # The name the older version gave the folder is not registered yet.
    with pytest.raises(ResolutionError) as error:
        resolve(explicit="project-hivemind")
    assert str(error.value) == f"No project 'project-hivemind' is registered. {legacy.UPGRADE_MESSAGE}"


def test_the_mcp_server_asks_for_an_upgrade(project):
    import hivemind.mcp_server as server

    assert legacy.UPGRADE_MESSAGE in server.get_summary()
    assert server._PROJECT_ROOT is None  # a failed call binds nothing


def test_the_session_hook_asks_for_an_upgrade(project):
    from hivemind import edit_hook

    out = json.loads(edit_hook.run({"hook_event_name": "SessionStart", "cwd": str(project)}))
    assert legacy.UPGRADE_MESSAGE in out["hookSpecificOutput"]["additionalContext"]


def test_the_session_hook_says_nothing_in_a_folder_without_memory(tmp_path, home):
    from hivemind import edit_hook

    assert edit_hook.run({"hook_event_name": "SessionStart", "cwd": str(tmp_path)}) == ""


def test_an_older_hook_calling_precheck_points_at_the_upgrade(project, capsys):
    from hivemind.commands import precheck

    precheck.run(root=project)

    assert legacy.UPGRADE_MESSAGE in capsys.readouterr().out


def test_project_register_asks_for_an_upgrade(project):
    result = CliRunner().invoke(app, ["project", "register", str(project)])

    assert result.exit_code == 1
    assert "older version" in result.output
    assert not registry_path().exists()


# ── moving the memory ───────────────────────────────────────────────────


def test_migrate_moves_the_memory_and_drops_stale_runtime_files(project):
    assert legacy.migrate_project(project) is True

    mem = project / ".hivemind"
    assert not (project / ".projectmem").exists()
    assert "Use SQLite for the cache" in (mem / "events.jsonl").read_text(encoding="utf-8")
    assert (mem / "config.toml").is_file()
    for stale in legacy.STALE_RUNTIME_FILES:
        assert not (mem / stale).exists()
    assert require_mem_dir() == mem


def test_migrate_does_nothing_when_current_memory_exists(project):
    initialize(project)
    before = snapshot(project / ".projectmem")

    assert legacy.migrate_project(project) is False
    assert snapshot(project / ".projectmem") == before


def test_migrate_does_nothing_without_older_memory(tmp_path):
    (tmp_path / ".projectmem").mkdir()  # no config.toml: never a project

    assert legacy.migrate_project(tmp_path) is False
    assert (tmp_path / ".projectmem").is_dir()


# ── keeping the project's name ──────────────────────────────────────────


def test_the_project_keeps_its_name_from_the_older_registry(project, home):
    base = old_registry(home, project, {
        "id": "project-hivemind", "alias": "hive", "default_brain": "coding",
        "tags": ["internal"], "created_at": "2026-12-16T22:16:29Z", "updated_at": "2026-12-16T22:16:29Z",
    })
    before = snapshot(base)

    record = legacy.import_registry_entry(project)

    assert (record.id, record.alias, record.tags) == ("project-hivemind", "hive", ("internal",))
    assert record.created_at == "2026-12-16T22:16:29Z"
    assert load_registry().find("project-hivemind").path == project.resolve()
    assert snapshot(base) == before  # the older registry is only read


def test_a_development_build_registry_is_read_without_converting_it(project, home):
    base = home / ".projectmem"
    base.mkdir()
    payload = {"projects": [{"id": "old-app", "path": str(project.resolve()), "alias": None}],
               "active_project": "old-app"}
    (base / "projects.json").write_text(json.dumps(payload), encoding="utf-8")
    before = snapshot(base)

    assert legacy.import_registry_entry(project).id == "old-app"
    assert snapshot(base) == before  # no conversion and no backup written there


def test_a_name_taken_here_is_not_taken_over(project, home, tmp_path):
    other = tmp_path / "project-hivemind"
    other.mkdir()
    register(other)  # already uses the id
    register(tmp_path, alias="hive")
    old_registry(home, project, {"id": "project-hivemind", "alias": "hive"})

    record = legacy.import_registry_entry(project)

    assert record.id == "project-hivemind-2"
    assert record.alias is None


def test_a_folder_registered_here_keeps_its_record(project, home):
    register(project, alias="mine")
    old_registry(home, project, {"id": "project-hivemind"})

    assert legacy.import_registry_entry(project).name == "mine"


def test_a_folder_the_older_registry_does_not_know_gets_nothing(project, home):
    assert legacy.import_registry_entry(project) is None
    assert not registry_path().exists()


# ── older blocks in the project's files ─────────────────────────────────


def _hooks_dir(project: Path) -> Path:
    hooks_dir = project / ".git" / "hooks"
    hooks_dir.mkdir(parents=True)
    return hooks_dir


def test_leftovers_are_found_and_removed_leaving_the_rest(project):
    (project / "CLAUDE.md").write_text("# CLAUDE.md\n\n" + OLD_BRIDGE, encoding="utf-8")
    (project / "AGENTS.md").write_text("# AGENTS.md\n\nTeam rules.\n\n" + OLD_BRIDGE, encoding="utf-8")
    (project / ".gitignore").write_text(OLD_GITIGNORE, encoding="utf-8")
    hooks_dir = _hooks_dir(project)
    (hooks_dir / "post-commit").write_text(OLD_SHEBANG + OLD_POST_COMMIT, encoding="utf-8")
    (hooks_dir / "pre-commit").write_text("#!/bin/sh\necho mine\n" + OLD_POST_COMMIT, encoding="utf-8")

    expected = ["CLAUDE.md", "AGENTS.md", ".gitignore", ".git/hooks/post-commit", ".git/hooks/pre-commit"]
    assert legacy.legacy_leftovers(project) == expected
    assert legacy.remove_legacy_leftovers(project) == expected

    assert not (project / "CLAUDE.md").exists()  # held nothing else
    assert (project / "AGENTS.md").read_text(encoding="utf-8") == "# AGENTS.md\n\nTeam rules.\n"
    assert (project / ".gitignore").read_text(encoding="utf-8") == "node_modules/\n"
    assert not (hooks_dir / "post-commit").exists()  # nothing but its shebang left
    assert (hooks_dir / "pre-commit").read_text(encoding="utf-8") == "#!/bin/sh\necho mine\n"
    assert legacy.legacy_leftovers(project) == []


def test_current_blocks_are_not_leftovers(project):
    bridge = f"{_CLAUDE_MD_BRIDGE_START}\nCall start_session.\n<!-- <<< hivemind bridge <<< -->\n"
    (project / "CLAUDE.md").write_text("# CLAUDE.md\n\n" + bridge, encoding="utf-8")

    assert legacy.legacy_leftovers(project) == []
    assert legacy.remove_legacy_leftovers(project) == []
    assert (project / "CLAUDE.md").is_file()


def test_install_replaces_an_older_hook_block_in_place(tmp_path, capsys):
    hooks_dir = _hooks_dir(tmp_path)
    (hooks_dir / "post-commit").write_text("#!/bin/sh\necho mine\n" + OLD_POST_COMMIT, encoding="utf-8")

    install_hooks(hooks_dir)

    text = (hooks_dir / "post-commit").read_text(encoding="utf-8")
    assert text.startswith("#!/bin/sh\necho mine\n")
    assert legacy.LEGACY_HOOK_MARKER_START not in text
    assert text.count(HOOK_MARKER_START) == 1
    assert "refreshed: post-commit" in capsys.readouterr().out


def test_install_keeps_one_block_when_both_kinds_are_there(tmp_path):
    hooks_dir = _hooks_dir(tmp_path)
    install_hooks(hooks_dir)
    current = (hooks_dir / "post-commit").read_text(encoding="utf-8")
    (hooks_dir / "post-commit").write_text(current + "\n" + OLD_POST_COMMIT, encoding="utf-8")

    install_hooks(hooks_dir)

    text = (hooks_dir / "post-commit").read_text(encoding="utf-8")
    assert legacy.LEGACY_HOOK_MARKER_START not in text
    assert text.count(HOOK_MARKER_START) == 1


def test_uninstall_removes_an_older_hook_block(tmp_path):
    hooks_dir = _hooks_dir(tmp_path)
    (hooks_dir / "post-commit").write_text(OLD_SHEBANG + OLD_POST_COMMIT, encoding="utf-8")

    uninstall_hooks(hooks_dir)

    assert not (hooks_dir / "post-commit").exists()


def test_the_bridge_refresh_replaces_an_older_block_in_place(tmp_path, capsys):
    path = tmp_path / "CLAUDE.md"
    path.write_text("# CLAUDE.md\n\nTeam notes.\n\n" + OLD_BRIDGE + "\nMore notes.\n", encoding="utf-8")

    _ensure_bridge_file(path, "CLAUDE.md", "app")

    text = path.read_text(encoding="utf-8")
    assert legacy.LEGACY_BRIDGE_START not in text
    assert text.count(_CLAUDE_MD_BRIDGE_START) == 1
    assert text.startswith("# CLAUDE.md\n\nTeam notes.\n\n")
    assert text.endswith("\nMore notes.\n")
    assert "bridge refreshed" in capsys.readouterr().out


def test_export_replaces_an_older_memory_block(tmp_path):
    from hivemind.commands.export import MEMORY_END, MEMORY_START, _write_block

    target = tmp_path / "CLAUDE.md"
    target.write_text(
        f"# CLAUDE.md\n\n{legacy.LEGACY_EXPORT_START}\nstale entry\n{legacy.LEGACY_EXPORT_END}\n\nmine\n",
        encoding="utf-8",
    )

    _write_block(target, f"{MEMORY_START}\nfresh entry\n{MEMORY_END}")

    text = target.read_text(encoding="utf-8")
    assert "stale entry" not in text and legacy.LEGACY_EXPORT_START not in text
    assert text.count(MEMORY_START) == 1 and "fresh entry" in text
    assert text.endswith("\n\nmine\n")


def test_wrap_drops_an_older_context_block(tmp_path, capsys):
    from hivemind.commands.wrap import CONTEXT_MARKER_START, _inject_claude_md

    target = tmp_path / "CLAUDE.md"
    target.write_text(
        f"# CLAUDE.md\n\nmine\n{legacy.LEGACY_CONTEXT_START}\nstale context\n{legacy.LEGACY_CONTEXT_END}\n",
        encoding="utf-8",
    )

    _inject_claude_md(tmp_path, "fresh context")

    text = target.read_text(encoding="utf-8")
    assert "stale context" not in text and legacy.LEGACY_CONTEXT_START not in text
    assert text.count(CONTEXT_MARKER_START) == 1 and "fresh context" in text
    assert text.startswith("# CLAUDE.md\n\nmine\n")


def test_instructions_an_older_version_wrote_are_refreshed(tmp_path):
    initialize(tmp_path)
    path = tmp_path / ".hivemind" / "AI_INSTRUCTIONS.md"
    path.write_text("<!-- projectmem-instructions: 3 -->\nold\n", encoding="utf-8")

    assert instructions_version(path.read_text(encoding="utf-8")) == 3
    assert refresh_ai_instructions(tmp_path) is True
    assert instructions_version(path.read_text(encoding="utf-8")) == INSTRUCTIONS_VERSION


# ── what else the older version left ────────────────────────────────────


@pytest.mark.parametrize("entry", [
    {"command": "/usr/local/bin/pjm-mcp"},
    {"command": "C:/venv/Scripts/pjm-mcp.exe"},
    {"command": "python", "args": ["-m", "projectmem.mcp_server"]},
])
def test_the_older_servers_commands_are_not_ours(entry):
    from hivemind.commands.agent_setup import is_hivemind_server

    # The upstream release still answers to these names.
    assert not is_hivemind_server(entry)


BIN = "/opt/venv/bin/hm-edit-hook"
EXEC = {"type": "command", "command": BIN, "args": [], "onFailure": "continue", "timeout": 10}


def test_an_edit_hook_from_before_the_rename_is_replaced(tmp_path):
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir()
    handler = {"type": "command", "timeout": 10,
               "command": '"C:\\Project Hivemind\\dev\\.venv\\Scripts\\pjm-edit-hook.exe"'}
    path.write_text(json.dumps({"hooks": {
        "PreToolUse": [{"matcher": "Edit|Write|MultiEdit", "hooks": [handler]}],
        "SessionStart": [{"hooks": [handler]}],
    }}), encoding="utf-8")

    agent_hooks.install("claude-code", tmp_path, binary=BIN)

    hooks = json.loads(path.read_text(encoding="utf-8"))["hooks"]
    for event in ("PreToolUse", "SessionStart"):
        # PreToolUse also gets the lock's shell guard and the code map's
        # search hints (mcp_tool handlers), groups of their own
        entries = [
            group for group in hooks[event]
            if group.get("matcher") != "Bash|PowerShell"
            and all(handler["type"] == "command" for handler in group["hooks"])
        ]
        assert len(entries) == 1
        assert entries[0]["hooks"] == [EXEC]
    assert "pjm-edit-hook" not in path.read_text(encoding="utf-8")


def test_uninstall_removes_the_edit_hook_from_before_the_rename(tmp_path):
    agent_hooks.install("claude-code", tmp_path, binary="/old/venv/bin/pjm-edit-hook")

    path, changed = agent_hooks.uninstall("claude-code", tmp_path)

    assert changed
    assert "hooks" not in json.loads(path.read_text(encoding="utf-8"))


def test_paths_in_the_older_memory_folder_are_memory(tmp_path):
    from hivemind.staleness import is_memory_path
    from hivemind.summary import collect_files

    assert is_memory_path(".projectmem/summary.md", tmp_path)
    assert not is_memory_path("src/.projectmem/summary.md", tmp_path)
    event = Event(type="note", summary="x", files=[".projectmem/summary.md", "src/app.py"])
    assert collect_files([event]) == ["src/app.py"]


# ── hm init upgrades the folder ─────────────────────────────────────────


@pytest.fixture
def full_old_setup(project, home) -> Path:
    old_registry(home, project, {"id": "project-hivemind", "alias": None, "tags": []})
    (project / "CLAUDE.md").write_text("# CLAUDE.md\n\n" + OLD_BRIDGE, encoding="utf-8")
    (project / ".gitignore").write_text(OLD_GITIGNORE, encoding="utf-8")
    hooks_dir = _hooks_dir(project)
    (hooks_dir / "post-commit").write_text(OLD_SHEBANG + OLD_POST_COMMIT, encoding="utf-8")
    return project


def test_init_dry_run_shows_the_upgrade_and_writes_nothing(full_old_setup, capsys):
    before = snapshot(full_old_setup)

    init_run(root=full_old_setup, dry_run=True)

    out = capsys.readouterr().out
    assert "upgrade older memory: move .projectmem/ to .hivemind/" in out
    assert "remove what the older version added to CLAUDE.md, .gitignore, .git/hooks/post-commit" in out
    assert snapshot(full_old_setup) == before


def test_init_upgrades_the_folder(full_old_setup, home, capsys):
    project = full_old_setup
    old_home = snapshot(home / ".projectmem")
    claude_json = {"projects": {str(project.resolve()): {"mcpServers": {
        "projectmem": {"command": "python", "args": ["-m", "projectmem.mcp_server"]},
    }}}}
    (home / ".claude.json").write_text(json.dumps(claude_json), encoding="utf-8")

    init_run(root=project)

    out = capsys.readouterr().out
    mem = project / ".hivemind"
    assert not (project / ".projectmem").exists()
    assert "Use SQLite for the cache" in (mem / "events.jsonl").read_text(encoding="utf-8")
    assert not (mem / "watch.pid").exists()
    assert "Upgraded older memory: moved .projectmem/ to .hivemind/." in out
    assert "Kept its project name 'project-hivemind'." in out
    assert load_registry().find(str(project)).id == "project-hivemind"
    # the older blocks are gone and the current hook block is in once
    assert not (project / "CLAUDE.md").exists()
    assert (project / ".gitignore").read_text(encoding="utf-8") == "node_modules/\n"
    hook = (project / ".git" / "hooks" / "post-commit").read_text(encoding="utf-8")
    assert legacy.LEGACY_HOOK_MARKER_START not in hook
    assert hook.count(HOOK_MARKER_START) == 1
    # the instructions are rewritten under the current name, the old copy kept
    instructions = (mem / "AI_INSTRUCTIONS.md").read_text(encoding="utf-8")
    assert instructions_version(instructions) == INSTRUCTIONS_VERSION
    assert "projectmem" not in instructions
    assert (mem / "AI_INSTRUCTIONS.md.bak").is_file()
    # the older Claude Code entry is left for the user, with how to remove it
    assert "claude mcp remove --scope local projectmem" in out
    assert snapshot(home / ".projectmem") == old_home

    init_run(root=project)
    assert "Upgraded" not in capsys.readouterr().out


def test_init_with_both_folders_leaves_the_older_one_alone(project, capsys):
    initialize(project)
    (project / ".gitignore").write_text(OLD_GITIGNORE, encoding="utf-8")
    (project / "CLAUDE.md").write_text("# CLAUDE.md\n\n" + OLD_BRIDGE, encoding="utf-8")

    init_run(root=project)

    assert "Upgraded" not in capsys.readouterr().out
    assert (project / ".projectmem" / "events.jsonl").is_file()
    # its lines keep its raw log out of git while it is there
    assert (project / ".gitignore").read_text(encoding="utf-8") == OLD_GITIGNORE
    assert legacy.LEGACY_BRIDGE_START in (project / "CLAUDE.md").read_text(encoding="utf-8")


def test_a_failed_move_stops_init_before_anything_is_written(full_old_setup, monkeypatch, capsys):
    def locked(root):
        raise PermissionError(13, "The process cannot access the file")

    monkeypatch.setattr(legacy, "migrate_project", locked)
    before = snapshot(full_old_setup)

    with pytest.raises(typer.Exit) as stop:
        init_run(root=full_old_setup)

    assert stop.value.exit_code == 1
    assert "could not move .projectmem/ to .hivemind/" in capsys.readouterr().err
    assert snapshot(full_old_setup) == before
    assert not registry_path().exists()


def test_undo_removes_older_blocks_but_never_the_older_memory(project):
    initialize(project)
    (project / ".gitignore").write_text(".hivemind/events.jsonl\n" + OLD_GITIGNORE, encoding="utf-8")
    (project / "CLAUDE.md").write_text("# CLAUDE.md\n\n" + OLD_BRIDGE, encoding="utf-8")
    hooks_dir = _hooks_dir(project)
    (hooks_dir / "post-commit").write_text(OLD_SHEBANG + OLD_POST_COMMIT, encoding="utf-8")

    init_run(root=project, undo=True, yes=True)

    assert not (project / ".hivemind").exists()
    assert (project / ".projectmem" / "events.jsonl").is_file()
    assert not (project / "CLAUDE.md").exists()
    assert not (hooks_dir / "post-commit").exists()
    assert (project / ".gitignore").read_text(encoding="utf-8") == OLD_GITIGNORE
