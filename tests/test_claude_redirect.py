"""Claude Code's own memory, kept in each project's `.hivemind/claude-memory`.

`hm init` points Claude Code's auto memory into the project, the project's
setup refreshes itself at every session start, what Claude saves becomes
HiveMind notes, and `hm forget` deletes the file behind a note. Every test
runs with a fake home folder: the real ~/.claude is never read or written.
The isolation rules are tested too: a project's setting never points into
another project, absorbing never reads another project's folder, and forget
never deletes anything outside this project.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
from typer.testing import CliRunner

import _audit
from conftest import set_fake_home
from hivemind import claude_memory, claude_redirect, edit_hook, hook_config, self_refresh, session_brief
from hivemind.cli import app
from hivemind.storage import (
    AI_INSTRUCTIONS_FILE,
    INSTRUCTIONS_BACKUP_FILE,
    INSTRUCTIONS_VERSION,
    initialize,
    instructions_version,
    read_events,
)

runner = CliRunner()
GOAL = "---\nname: Pricing goal\ndescription: list prices are computed nightly\ntype: project\n---\n\nThe job runs at 02:00.\n"


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    set_fake_home(monkeypatch, home)
    return home


@pytest.fixture(autouse=True)
def _temp(tmp_path, monkeypatch):
    folder = tmp_path / "tmp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))


@pytest.fixture
def repo(tmp_path, home, monkeypatch):
    root = tmp_path / "work" / "pricing-engine"
    root.mkdir(parents=True)
    monkeypatch.chdir(root)
    return root


def init(*extra: str):
    result = runner.invoke(app, ["init", "--yes", "--no-hooks", "--skip", "git", *extra])
    assert result.exit_code == 0, result.output
    return result


def settings(root: Path) -> dict:
    return json.loads(claude_redirect.settings_path(root).read_text(encoding="utf-8"))


def write_settings(root: Path, data, raw: str | None = None) -> Path:
    path = claude_redirect.settings_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(raw if raw is not None else json.dumps(data), encoding="utf-8")
    return path


def old_memory(home: Path, root: Path) -> Path:
    folder = home / ".claude" / "projects" / claude_memory.encode(str(root.resolve())) / "memory"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def save_memory(root: Path, name: str, text: str) -> Path:
    folder = claude_memory.own_folder(root)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def absorbed(root: Path) -> list:
    return [e for e in read_events(root) if (e.notes or "").startswith(claude_memory.MARKER_PREFIX)]


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, stdin=subprocess.DEVNULL)


needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    assert git(path, "init", "-q").returncode == 0
    return path


def session_start(cwd: Path, session: str = "s1") -> dict:
    return {"session_id": session, "cwd": str(cwd), "hook_event_name": "SessionStart", "source": "startup"}


def post_write(cwd: Path, path: Path, session: str = "s1") -> dict:
    return {"session_id": session, "cwd": str(cwd), "hook_event_name": "PostToolUse", "tool_name": "Write",
            "tool_input": {"file_path": str(path), "content": "x"}, "tool_response": {"success": True}}


# ── 1. hm init writes the setting ─────────────────────────────────────────


def test_init_points_claude_codes_memory_into_the_project(repo):
    result = init()

    value = settings(repo)[claude_redirect.KEY]
    assert value == (repo.resolve() / ".hivemind" / "claude-memory").as_posix()
    assert Path(value).is_absolute() and "\\" not in value
    assert "Claude Code's memory: kept in .hivemind/claude-memory" in result.output
    assert claude_redirect.read_state(repo).kind == claude_redirect.OURS


def test_init_keeps_the_files_other_keys(repo):
    write_settings(repo, {"permissions": {"allow": ["Bash(npm test)"]}, "model": "haiku"})

    init()

    data = settings(repo)
    assert data["permissions"] == {"allow": ["Bash(npm test)"]} and data["model"] == "haiku"
    assert claude_redirect.KEY in data


def test_a_file_that_is_not_json_is_left_alone_and_reported(repo):
    path = write_settings(repo, None, raw="{ not json")

    result = init()

    assert path.read_text(encoding="utf-8") == "{ not json"
    assert "settings.local.json is not valid JSON" in result.output
    assert claude_redirect.ensure(repo).status == claude_redirect.FAILED


def test_a_setting_into_another_folders_memory_is_corrected(repo, tmp_path):
    elsewhere = (tmp_path / "old-place" / "pricing-engine" / ".hivemind" / "claude-memory").as_posix()
    write_settings(repo, {claude_redirect.KEY: elsewhere})
    assert claude_redirect.read_state(repo).kind == claude_redirect.MOVED

    result = init()

    assert settings(repo)[claude_redirect.KEY] == claude_redirect.target(repo)
    assert "pointed into a folder that moved" in result.output


def test_the_users_own_choice_is_left_and_said(repo, tmp_path):
    mine = (tmp_path / "my-notes").as_posix()
    write_settings(repo, {claude_redirect.KEY: mine})

    result = init()

    assert settings(repo)[claude_redirect.KEY] == mine
    assert f"left where your settings keep it ({mine})" in result.output


def test_undo_removes_only_the_key(repo):
    init()
    data = settings(repo)
    data["model"] = "haiku"
    write_settings(repo, data)

    result = runner.invoke(app, ["init", "--undo", "--yes"])

    assert result.exit_code == 0, result.output
    assert settings(repo) == {"model": "haiku"}
    assert "removed HiveMind's setting" in result.output


def test_undo_deletes_the_file_when_nothing_else_is_left(repo):
    init()

    result = runner.invoke(app, ["init", "--undo", "--yes"])

    assert result.exit_code == 0, result.output
    assert not claude_redirect.settings_path(repo).exists()
    assert not (repo / ".claude").exists()


def test_undo_leaves_the_users_own_setting(repo, tmp_path):
    init()
    write_settings(repo, {claude_redirect.KEY: (tmp_path / "mine").as_posix()})

    runner.invoke(app, ["init", "--undo", "--yes"])

    assert claude_redirect.KEY in settings(repo)


def test_skipping_the_redirect_is_remembered(repo):
    result = init("--skip", claude_redirect.SKIP_NAME)

    assert not claude_redirect.settings_path(repo).exists()
    assert "turned off" in result.output
    assert hook_config.enabled(claude_redirect.TOGGLE, repo) is False
    self_refresh.at_session_start(repo, hook=True)  # the next session does not add it back
    assert not claude_redirect.settings_path(repo).exists()


def test_turning_it_off_later_takes_the_setting_back(repo):
    init()
    hook_config.write_setting(hook_config.project_config(repo), claude_redirect.TOGGLE, False)

    self_refresh.at_session_start(repo, hook=True)

    assert not claude_redirect.settings_path(repo).exists()


def test_the_dry_run_plan_names_it(repo):
    result = runner.invoke(app, ["init", "--dry-run"])
    assert "Claude memory" in result.output and ".hivemind/claude-memory" in result.output
    assert not claude_redirect.settings_path(repo).exists()


def test_an_unknown_skip_still_fails(repo):
    result = runner.invoke(app, ["init", "--yes", "--skip", "nope"])
    assert result.exit_code == 1 and claude_redirect.SKIP_NAME in result.output


# ── 2. kept out of git ────────────────────────────────────────────────────


def exclude_file(top: Path) -> Path:
    return top / ".git" / "info" / "exclude"


@needs_git
def test_in_git_the_file_is_kept_out_through_info_exclude(repo):
    git_repo(repo)

    result = init()

    assert "/.claude/settings.local.json" in exclude_file(repo).read_text(encoding="utf-8").splitlines()
    assert git(repo, "check-ignore", "-q", ".claude/settings.local.json").returncode == 0
    assert not (repo / ".gitignore").exists()
    assert "kept out of git" in result.output


@needs_git
def test_a_file_git_already_ignores_needs_no_line(repo):
    git_repo(repo)
    (repo / ".gitignore").write_text(".claude/settings.local.json\n", encoding="utf-8")
    before = exclude_file(repo).read_text(encoding="utf-8")

    init()

    assert exclude_file(repo).read_text(encoding="utf-8") == before
    assert (repo / ".gitignore").read_text(encoding="utf-8") == ".claude/settings.local.json\n"


@needs_git
def test_a_project_in_a_subfolder_gets_a_line_relative_to_the_repo(tmp_path, home, monkeypatch):
    top = git_repo(tmp_path / "mono repo")
    project = top / "services" / "pricing [v2]"
    project.mkdir(parents=True)
    monkeypatch.chdir(project)

    init()

    assert "/services/pricing \\[v2]/.claude/settings.local.json" in exclude_file(top).read_text(encoding="utf-8")
    assert git(project, "check-ignore", "-q", ".claude/settings.local.json").returncode == 0
    assert git(top, "status", "--porcelain").stdout.strip() == ""


@needs_git
def test_a_worktree_uses_the_exclude_file_every_worktree_shares(tmp_path, home, monkeypatch):
    main = git_repo(tmp_path / "main")
    (main / "README.md").write_text("# x\n", encoding="utf-8")
    git(main, "add", "-A")
    assert git(main, "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "x").returncode == 0
    tree = tmp_path / "tree"
    assert git(main, "worktree", "add", "-q", str(tree)).returncode == 0
    monkeypatch.chdir(tree)

    init()

    assert git(tree, "check-ignore", "-q", ".claude/settings.local.json").returncode == 0
    assert "/.claude/settings.local.json" in exclude_file(main).read_text(encoding="utf-8")


@needs_git
def test_a_committed_settings_file_is_never_changed(repo):
    git_repo(repo)
    path = write_settings(repo, {"model": "haiku"})
    git(repo, "add", "-A")
    before = path.read_text(encoding="utf-8")

    result = init()

    assert path.read_text(encoding="utf-8") == before
    assert "is committed to git" in result.output


def test_outside_git_nothing_else_is_written(repo):
    with _audit.watch() as seen:
        init()
    assert not (repo / ".git").exists()
    claude = _audit.norm(repo / ".claude")
    assert all(not p.startswith(claude) or p == claude or "settings.local.json" in p for p in seen.written)


@needs_git
def test_undo_takes_its_exclude_line_back(repo):
    git_repo(repo)
    init()

    runner.invoke(app, ["init", "--undo", "--yes"])

    text = exclude_file(repo).read_text(encoding="utf-8")
    assert "settings.local.json" not in text and claude_redirect.EXCLUDE_COMMENT not in text


# ── 3. absorbing what Claude saves ───────────────────────────────────────


def test_each_memory_file_becomes_one_note_and_changes_update_it(repo):
    init()
    save_memory(repo, "pricing-goal.md", GOAL)

    assert claude_memory.absorb(repo) == 1
    (note,) = absorbed(repo)
    assert note.notes == "Imported from Claude Code memory: pricing-goal.md"

    path = save_memory(repo, "pricing-goal.md", GOAL.replace("02:00", "03:30"))
    os.utime(path, (path.stat().st_atime, path.stat().st_mtime + 5))
    assert claude_memory.absorb(repo) == 1
    (after,) = absorbed(repo)
    assert after.id == note.id and "03:30" in after.summary
    assert claude_memory.absorb(repo) == 0


def test_a_note_changed_in_hivemind_keeps_its_change_until_the_file_changes(repo):
    init()
    path = save_memory(repo, "pricing-goal.md", GOAL)
    os.utime(path, (1_700_000_000, 1_700_000_000))  # written long ago
    claude_memory.absorb(repo)
    (note,) = absorbed(repo)

    assert runner.invoke(app, ["edit", note.id, "--summary", "Prices run nightly at 02:00"]).exit_code == 0
    assert claude_memory.absorb(repo) == 0
    assert absorbed(repo)[0].summary == "Prices run nightly at 02:00"

    path.write_text(GOAL.replace("02:00", "04:00"), encoding="utf-8")  # Claude writes it again
    assert claude_memory.absorb(repo) == 1
    assert "04:00" in absorbed(repo)[0].summary


def test_session_start_absorbs_and_the_hook_absorbs_a_write_at_once(repo):
    init()
    save_memory(repo, "a.md", "# A\nfirst thing learned\n")
    edit_hook.run(session_start(repo))
    assert [n.summary for n in absorbed(repo)] == ["A — first thing learned"]

    path = save_memory(repo, "b.md", "# B\nsecond thing learned\n")
    edit_hook.run(post_write(repo, path))
    assert len(absorbed(repo)) == 2


def test_start_session_absorbs_too(repo, monkeypatch):
    import hivemind.mcp_server as server

    init()
    save_memory(repo, "a.md", "# A\nlearned in a session\n")
    monkeypatch.setattr(server, "_PINNED", True)
    monkeypatch.setattr(server, "_PROJECT_ROOT", repo.resolve())

    reply = server.start_session()

    assert "HiveMind tool error" not in reply
    assert len(absorbed(repo)) == 1
    assert "learned in a session" in reply  # start_session keeps them, in the summary


def test_absorb_never_reads_another_projects_folder(tmp_path, home, monkeypatch):
    alpha = tmp_path / "work" / "alpha"
    beta = tmp_path / "work" / "beta"
    for folder in (alpha, beta):
        folder.mkdir(parents=True)
        initialize(folder)
    save_memory(alpha, "a.md", "# A\nalpha thing\n")
    secret = save_memory(beta, "b.md", "# B\nbeta-only-7f3a\n")

    with _audit.watch() as seen:
        claude_memory.absorb(alpha)
        edit_hook.run(post_write(alpha, secret))  # a write into beta, seen from alpha
        edit_hook.run(session_start(alpha))

    beta_memory = _audit.norm(beta / ".hivemind")
    assert not [p for p in seen.opened + seen.listed + seen.written if p.startswith(beta_memory)]
    assert all("beta-only-7f3a" not in e.summary for e in read_events(alpha))
    assert read_events(beta) == []


def test_a_linked_memory_folder_is_not_read(tmp_path, home):
    alpha = tmp_path / "alpha"
    beta = tmp_path / "beta"
    for folder in (alpha, beta):
        folder.mkdir()
        initialize(folder)
    save_memory(beta, "b.md", "# B\nbeta-only-7f3a\n")
    try:
        if os.name == "nt":  # a junction needs no extra rights, unlike a symbolic link
            import _winapi

            _winapi.CreateJunction(str(claude_memory.own_folder(beta)), str(claude_memory.own_folder(alpha)))
        else:
            os.symlink(claude_memory.own_folder(beta), claude_memory.own_folder(alpha), target_is_directory=True)
    except (OSError, NotImplementedError, AttributeError):
        pytest.skip("links need extra rights here")

    assert claude_memory.absorb(alpha) == 0
    assert claude_memory.locate_own(alpha).problem
    from hivemind.models import Event

    forged = Event(type="note", summary="x", notes=claude_memory.MARKER_PREFIX + "b.md")
    assert claude_memory.forget_sources(alpha, [forged]) == []
    assert (claude_memory.own_folder(beta) / "b.md").is_file()


def test_two_writes_at_once_add_each_memory_once(repo):
    import threading

    init()
    save_memory(repo, "a.md", "# A\none\n")
    save_memory(repo, "b.md", "# B\ntwo\n")
    threads = [threading.Thread(target=claude_memory.absorb, args=(repo,)) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(n.notes for n in absorbed(repo)) == [
        "Imported from Claude Code memory: a.md", "Imported from Claude Code memory: b.md",
    ]
    assert not (repo / ".hivemind" / claude_memory.LOCK_FILE).exists()


def test_import_reads_the_projects_folder_once_claude_uses_it(repo, home):
    write = old_memory(home, repo) / "old.md"
    write.write_text("# Old\nfrom before\n", encoding="utf-8")
    init()
    save_memory(repo, "new.md", "# New\nsaved here\n")

    result = runner.invoke(app, ["import", "claude-memory", "--apply"])

    assert result.exit_code == 0, result.output
    assert ".hivemind/claude-memory" in result.output.replace("\\", "/")
    assert any("saved here" in n.summary for n in absorbed(repo))


# ── the earlier memory, copied in once ──────────────────────────────────


def test_init_copies_the_earlier_memory_and_leaves_the_original(repo, home):
    folder = old_memory(home, repo)
    (folder / "pricing-goal.md").write_text(GOAL, encoding="utf-8")
    (folder / "MEMORY.md").write_text("- [Pricing goal](pricing-goal.md) — nightly\n", encoding="utf-8")

    result = init()

    own = claude_memory.own_folder(repo)
    assert sorted(p.name for p in own.iterdir()) == [".gitignore", "MEMORY.md", "pricing-goal.md"]
    assert (folder / "pricing-goal.md").is_file()  # ~/.claude is only read
    assert "Copied 2 files" in result.output
    assert len(absorbed(repo)) == 1  # the seeder's note, not a second copy
    assert claude_memory.absorb(repo) == 0


def test_skipping_the_seeder_copies_nothing(repo, home):
    (old_memory(home, repo) / "a.md").write_text("# A\nold\n", encoding="utf-8")
    init("--skip", "claude-memory")
    assert not claude_memory.own_folder(repo).exists()


def test_the_copy_happens_once(repo, home):
    folder = old_memory(home, repo)
    (folder / "a.md").write_text("# A\nold\n", encoding="utf-8")
    init()
    (claude_memory.own_folder(repo) / "a.md").unlink()
    (folder / "b.md").write_text("# B\nnewer\n", encoding="utf-8")

    assert claude_memory.adopt(repo) == 0
    init()
    assert [p.name for p in claude_memory.own_folder(repo).iterdir()] == [claude_memory.PRIVATE_IGNORE]


def test_a_session_that_wrote_the_setting_does_not_copy_but_the_next_does(repo, home):
    initialize(repo)  # set up by an older HiveMind: no setting yet
    (old_memory(home, repo) / "a.md").write_text("# A\nold\n", encoding="utf-8")

    edit_hook.run(session_start(repo, "s1"))
    assert claude_redirect.read_state(repo).kind == claude_redirect.OURS
    assert not claude_memory.own_folder(repo).exists()  # this session still writes the old place

    (old_memory(home, repo) / "b.md").write_text("# B\nsaved in that session\n", encoding="utf-8")
    edit_hook.run(session_start(repo, "s2"))
    assert sorted(p.name for p in claude_memory.own_folder(repo).iterdir()) == [".gitignore", "a.md", "b.md"]
    assert len(absorbed(repo)) == 2


# ── 4. hm forget deletes the file behind the note ────────────────────────


def test_forget_deletes_the_file_and_its_index_line(repo):
    init()
    save_memory(repo, "pricing-goal.md", GOAL)
    save_memory(repo, "other.md", "# Other\nkeep me\n")
    index = save_memory(repo, "MEMORY.md", "# Index\n- [Pricing goal](pricing-goal.md) — nightly\n- [Other](other.md) — x\n")
    claude_memory.absorb(repo)
    note = next(n for n in absorbed(repo) if n.notes.endswith("pricing-goal.md"))

    result = runner.invoke(app, ["forget", note.id, "--yes"])

    assert result.exit_code == 0, result.output
    assert not (claude_memory.own_folder(repo) / "pricing-goal.md").exists()
    assert (claude_memory.own_folder(repo) / "other.md").exists()
    assert index.read_text(encoding="utf-8") == "# Index\n- [Other](other.md) — x\n"
    assert "so it does not come back" in result.output
    claude_memory.absorb(repo)
    assert all(not n.notes.endswith("pricing-goal.md") for n in absorbed(repo))


def test_forget_of_memory_md_text_keeps_the_index_links(repo):
    init()
    save_memory(repo, "a.md", "# A\nthing\n")
    index = save_memory(repo, "MEMORY.md", "# Notes\n- [A](a.md) — thing\n- Tests need the DB running\n")
    claude_memory.absorb(repo)
    note = next(n for n in absorbed(repo) if n.notes.endswith("MEMORY.md"))

    assert runner.invoke(app, ["forget", note.id, "--yes"]).exit_code == 0

    assert index.read_text(encoding="utf-8") == "# Notes\n- [A](a.md) — thing\n"
    claude_memory.absorb(repo)
    assert all(not n.notes.endswith("MEMORY.md") for n in absorbed(repo))


def test_forget_never_deletes_outside_the_project(repo, home):
    folder = old_memory(home, repo)
    (folder / "pricing-goal.md").write_text(GOAL, encoding="utf-8")
    runner.invoke(app, ["init", "--yes", "--no-hooks", "--skip", "git", "--skip", claude_redirect.SKIP_NAME])
    (note,) = absorbed(repo)  # seeded from ~/.claude, which stays Claude Code's folder

    with _audit.watch() as seen:
        assert runner.invoke(app, ["forget", note.id, "--yes"]).exit_code == 0

    assert (folder / "pricing-goal.md").is_file()
    assert seen.written_outside(repo / ".hivemind") == []


def test_a_note_naming_a_path_deletes_nothing(repo, tmp_path):
    init()
    victim = tmp_path / "victim.md"
    victim.write_text("keep", encoding="utf-8")
    from hivemind.models import Event

    event = Event(type="note", summary="x", notes=claude_memory.MARKER_PREFIX + "../../../victim.md")
    assert claude_memory.forget_sources(repo, [event]) == []
    assert victim.exists()


# ── 5. the brief leaves them out ─────────────────────────────────────────


def test_the_brief_leaves_absorbed_notes_out_of_where_you_left_off(repo):
    init()
    runner.invoke(app, ["note", "the queue is local"])
    save_memory(repo, "a.md", "# A\nclaude-only-memory-text\n")
    claude_memory.absorb(repo)

    brief = session_brief.build_brief(repo, "pricing-engine")

    assert "the queue is local" in brief
    assert "claude-only-memory-text" not in brief
    assert "claude-only-memory-text" in (repo / ".hivemind" / "summary.md").read_text(encoding="utf-8")


# ── 6. the project refreshes itself at session start ──────────────────────


def stale_rules(root: Path) -> Path:
    path = root / ".hivemind" / AI_INSTRUCTIONS_FILE
    path.write_text("<!-- hivemind-instructions: 1 -->\nold rules\n", encoding="utf-8")
    return path


def test_session_start_writes_a_missing_setting_and_refreshes_old_rules(repo):
    initialize(repo)  # an older HiveMind's project: no setting, old rules
    rules = stale_rules(repo)

    edit_hook.run(session_start(repo))

    assert claude_redirect.read_state(repo).kind == claude_redirect.OURS
    assert instructions_version(rules.read_text(encoding="utf-8")) == INSTRUCTIONS_VERSION
    assert (rules.parent / INSTRUCTIONS_BACKUP_FILE).read_text(encoding="utf-8").endswith("old rules\n")


def test_session_start_corrects_a_moved_folder(repo, tmp_path):
    initialize(repo)
    write_settings(repo, {claude_redirect.KEY: (tmp_path / "was-here" / ".hivemind" / "claude-memory").as_posix()})

    edit_hook.run(session_start(repo))

    assert settings(repo)[claude_redirect.KEY] == claude_redirect.target(repo)


@pytest.mark.parametrize("in_git", [False, pytest.param(True, marks=needs_git)])
def test_when_all_is_current_session_start_starts_nothing_and_writes_nothing(repo, in_git):
    if in_git:
        git_repo(repo)
    init()
    save_memory(repo, "a.md", "# A\nlearned\n")
    edit_hook.run(session_start(repo, "s1"))  # absorbs it

    project = _audit.norm(repo)
    with _audit.watch() as seen:
        out = edit_hook.run(session_start(repo, "s2"))
    assert "HiveMind brief for" in out
    assert seen.processes == []
    assert [p for p in seen.written if p.startswith(project)] == []


def test_a_broken_settings_file_never_breaks_the_session(repo):
    initialize(repo)
    write_settings(repo, None, raw="[1, 2")

    out = edit_hook.run(session_start(repo))

    assert "HiveMind brief for" in out
    assert claude_redirect.settings_path(repo).read_text(encoding="utf-8") == "[1, 2"


def test_a_copied_project_never_points_into_the_original(tmp_path, home, monkeypatch):
    original = tmp_path / "work" / "alpha"
    original.mkdir(parents=True)
    monkeypatch.chdir(original)
    init()
    copy = tmp_path / "work" / "alpha-copy"
    shutil.copytree(original, copy)
    assert claude_redirect.read_state(copy).kind == claude_redirect.MOVED

    edit_hook.run(session_start(copy))

    assert settings(copy)[claude_redirect.KEY] == claude_redirect.target(copy)
    assert settings(original)[claude_redirect.KEY] == claude_redirect.target(original)


# ── 7. hm setup does every project ───────────────────────────────────────


def test_setup_brings_every_registered_project_up_to_date(tmp_path, home, monkeypatch):
    folders = []
    for name in ("alpha", "beta"):
        folder = tmp_path / "work" / name
        folder.mkdir(parents=True)
        initialize(folder)
        stale_rules(folder)
        folders.append(folder)
    gone = tmp_path / "work" / "gone"
    gone.mkdir()
    initialize(gone)
    shutil.rmtree(gone)
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["setup"])

    assert result.exit_code == 0, result.output
    for folder in folders:
        assert claude_redirect.read_state(folder).kind == claude_redirect.OURS
        assert f"{folder.name}: Claude Code's memory kept in .hivemind/claude-memory" in result.output
    assert "rules updated" in result.output
    assert "gone" not in result.output

    again = runner.invoke(app, ["setup"])
    assert "alpha: up to date" in again.output and "beta: up to date" in again.output

    removed = runner.invoke(app, ["setup", "--remove"])
    assert removed.exit_code == 0, removed.output
    assert all(not claude_redirect.settings_path(folder).exists() for folder in folders)
    assert "alpha: Claude Code's memory: removed HiveMind's setting" in removed.output


# ── 8. hm check says where it is ─────────────────────────────────────────


def check_line(root: Path) -> str:
    result = runner.invoke(app, ["check"])
    return next(line for line in result.output.splitlines() if "Claude memory" in line)


def test_check_shows_each_state(repo, tmp_path):
    init()
    assert "in .hivemind/claude-memory" in check_line(repo)

    write_settings(repo, {claude_redirect.KEY: (tmp_path / "x" / ".hivemind" / "claude-memory").as_posix()})
    assert "folder that moved; run hm setup" in check_line(repo)

    write_settings(repo, {claude_redirect.KEY: (tmp_path / "mine").as_posix()})
    assert "kept where your settings say" in check_line(repo)

    write_settings(repo, None, raw="{")
    assert "not valid JSON" in check_line(repo)

    write_settings(repo, {})
    assert "run hm setup" in check_line(repo)

    write_settings(repo, {"autoMemoryEnabled": False})
    line = check_line(repo)
    assert "autoMemoryEnabled: false" in line and claude_redirect.KEY not in settings(repo)


def test_check_reports_the_user_level_switch_as_information(repo, home):
    init()
    (home / ".claude").mkdir(exist_ok=True)
    (home / ".claude" / "settings.json").write_text('{"autoMemoryEnabled": false}', encoding="utf-8")
    assert "turned off (autoMemoryEnabled: false)" in check_line(repo)


# ── Claude's memory folder is never committed, even with --share ──────────


def test_the_memory_folder_ignores_itself_once_claude_saves(repo):
    init()
    save_memory(repo, "pricing-goal.md", GOAL)

    claude_memory.absorb(repo)  # what the session-start and write hooks run

    marker = claude_memory.own_folder(repo) / claude_memory.PRIVATE_IGNORE
    assert marker.read_text(encoding="utf-8") == "*\n"
    assert len(absorbed(repo)) == 1  # the marker is not a memory


def test_session_start_marks_a_folder_claude_made_empty(repo):
    init()
    folder = claude_memory.own_folder(repo)
    folder.mkdir(parents=True, exist_ok=True)  # Claude Code makes it at session start

    claude_redirect.ensure(repo, copy_old=False, verify_git=False)

    assert (folder / claude_memory.PRIVATE_IGNORE).is_file()


def test_an_ignore_file_already_there_is_left_alone(repo):
    init()
    folder = claude_memory.own_folder(repo)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / claude_memory.PRIVATE_IGNORE).write_text("mine\n", encoding="utf-8")
    save_memory(repo, "pricing-goal.md", GOAL)

    claude_memory.absorb(repo)

    assert (folder / claude_memory.PRIVATE_IGNORE).read_text(encoding="utf-8") == "mine\n"


@needs_git
def test_with_share_git_still_ignores_claudes_memory(tmp_path, home, monkeypatch):
    root = git_repo(tmp_path / "work" / "shared-engine")
    monkeypatch.chdir(root)
    init("--share")
    memory = save_memory(root, "about-the-user.md", GOAL)

    claude_memory.absorb(root)

    assert git(root, "check-ignore", "-q", str(memory)).returncode == 0
    status = git(root, "status", "--porcelain", "--untracked-files=all").stdout
    assert "claude-memory" not in status
    assert ".hivemind/" in status  # the shared parts are still offered to git
