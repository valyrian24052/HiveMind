"""HiveMind cold start: `hm init` on an existing project, and `--undo`."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import set_fake_home
from hivemind import cold_start, session_marker
from hivemind.cli import app
from hivemind.edit_hook import run as hook_run
from hivemind.project_registry import load_registry
from hivemind.session_start import build_session_start
from hivemind.storage import LOCAL_GITIGNORE, read_events

runner = CliRunner()


def init(repo: Path, monkeypatch, *args: str):
    monkeypatch.chdir(repo)
    return runner.invoke(app, ["init", "--no-hooks", *args])


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    project = tmp_path / "client-repo"
    project.mkdir()
    (project / "README.md").write_text("# Pricing engine\n\nComputes list prices.\n", encoding="utf-8")
    (project / "pyproject.toml").write_text(
        '[project]\nname = "pricing"\ndescription = "Computes list prices."\n', encoding="utf-8"
    )
    return project


def write_adr(repo: Path, name: str, title: str, status: str) -> None:
    folder = repo / "docs" / "adr"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(f"# {title}\n\n## Status\n\n{status}\n\n## Context\n\nWhy.\n", encoding="utf-8")


# ── folders ─────────────────────────────────────────────────────────────


def test_folders_that_hold_other_projects_are_refused(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True)
    set_fake_home(monkeypatch, home)
    assert cold_start.unsafe_reason(home) == "your home folder"
    assert cold_start.unsafe_reason(home / "Documents") == "your Documents folder"
    assert cold_start.unsafe_reason(Path(tmp_path.anchor)) == "a drive root"
    assert cold_start.unsafe_reason(home / "Documents" / "client-a") is None


def test_init_refuses_the_home_folder_and_writes_nothing(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    set_fake_home(monkeypatch, home)
    result = init(home, monkeypatch)
    assert result.exit_code == 1
    assert "your home folder" in result.output
    assert not (home / ".hivemind").exists()


def test_a_folder_holding_registered_projects_needs_a_yes(tmp_path, monkeypatch):
    inner = tmp_path / "outer" / "client-a"
    inner.mkdir(parents=True)
    assert init(inner, monkeypatch).exit_code == 0
    outer = tmp_path / "outer"
    refused = init(outer, monkeypatch)
    assert refused.exit_code == 1
    assert "client-a" in refused.output
    assert not (outer / ".hivemind").exists()
    assert init(outer, monkeypatch, "--yes").exit_code == 0


# ── what init writes ────────────────────────────────────────────────────


def test_init_keeps_memory_local_and_leaves_the_clients_files_alone(repo, monkeypatch):
    (repo / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    result = init(repo, monkeypatch)
    assert result.exit_code == 0, result.output
    assert (repo / ".hivemind" / ".gitignore").read_text(encoding="utf-8") == LOCAL_GITIGNORE
    assert (repo / ".gitignore").read_text(encoding="utf-8") == "node_modules/\n"
    assert not (repo / "CLAUDE.md").exists()
    assert not (repo / "AGENTS.md").exists()
    assert "Memory stays on this machine" in result.output


def test_share_commits_the_shared_parts_like_upstream(repo, monkeypatch):
    assert init(repo, monkeypatch, "--share").exit_code == 0
    assert not (repo / ".hivemind" / ".gitignore").exists()
    assert ".hivemind/events.jsonl" in (repo / ".gitignore").read_text(encoding="utf-8")


def test_bridge_is_opt_in(repo, monkeypatch):
    assert init(repo, monkeypatch, "--bridge").exit_code == 0
    assert cold_start.BRIDGE_START in (repo / "CLAUDE.md").read_text(encoding="utf-8")
    assert cold_start.BRIDGE_START in (repo / "AGENTS.md").read_text(encoding="utf-8")


def test_dry_run_shows_the_plan_and_writes_nothing(repo, monkeypatch):
    write_adr(repo, "0001-use-postgres.md", "Use Postgres", "Accepted")
    result = init(repo, monkeypatch, "--dry-run")
    assert result.exit_code == 0
    assert "seed adr" in result.output and "1 decision records from docs/adr" in result.output
    assert "seed purpose" in result.output and "the purpose from pyproject.toml" in result.output
    assert "AI assistants" in result.output  # the machine setup (tests turn it off)
    assert "Dry run: nothing was written." in result.output
    assert not (repo / ".hivemind").exists()


def test_an_unknown_seeder_stops_before_writing(repo, monkeypatch):
    result = init(repo, monkeypatch, "--skip", "jira")
    assert result.exit_code == 1
    assert "Unknown seeder: jira" in result.output
    assert not (repo / ".hivemind").exists()


def test_a_new_project_starts_with_setup_pending(repo, monkeypatch):
    assert init(repo, monkeypatch).exit_code == 0
    state = cold_start.read_setup(repo)
    assert state["status"] == "pending"
    assert state["assistants"] == ["claude-code"]  # nothing found here, so the default
    assert set(state["seeded"]) <= set(cold_start.SEEDER_NAMES)


def test_an_adopted_project_with_a_real_purpose_is_not_sent_through_setup(repo, monkeypatch):
    assert init(repo, monkeypatch).exit_code == 0
    (repo / ".hivemind" / "setup.json").unlink()  # as if made by upstream
    (repo / ".hivemind" / "purpose.md").write_text("# Purpose — repo\n\nPrices.\n", encoding="utf-8")
    assert init(repo, monkeypatch).exit_code == 0
    assert cold_start.read_setup(repo)["status"] == "done"


def test_an_adopted_project_with_a_real_old_map_is_not_sent_through_setup(repo, monkeypatch):
    assert init(repo, monkeypatch).exit_code == 0
    memory = repo / ".hivemind"
    (memory / "setup.json").unlink()  # as if made by an earlier version
    (memory / "purpose.md").unlink()
    (memory / "PROJECT_MAP.md").write_text("# Map\n\n## Project purpose\nPrices.\n", encoding="utf-8")
    assert init(repo, monkeypatch).exit_code == 0
    assert cold_start.read_setup(repo)["status"] == "done"
    assert not (memory / "PROJECT_MAP.md").exists()
    assert (memory / "purpose.md").read_text(encoding="utf-8").endswith("\n\nPrices.\n")


# ── seeders ─────────────────────────────────────────────────────────────


def test_decision_records_become_decisions_once(repo, monkeypatch):
    write_adr(repo, "0001-use-postgres.md", "Use Postgres", "Accepted")
    write_adr(repo, "0002-use-mysql.md", "Use MySQL", "Superseded by 0001")
    write_adr(repo, "0003-event-sourcing.md", "Event sourcing", "Proposed")
    assert init(repo, monkeypatch).exit_code == 0
    decisions = [e for e in read_events(repo) if e.type == "decision"]
    assert sorted(e.summary.split(" — ")[0] for e in decisions) == ["Event sourcing (proposed)", "Use Postgres"]
    assert all(e.notes.startswith(cold_start.SEED_NOTE) for e in decisions)
    assert {e.location for e in decisions} == {"docs/adr/0001-use-postgres.md", "docs/adr/0003-event-sourcing.md"}
    assert init(repo, monkeypatch).exit_code == 0
    assert len([e for e in read_events(repo) if e.type == "decision"]) == 2


def test_status_written_inline_is_read_too(tmp_path):
    record = tmp_path / "0004.md"
    record.write_text("# Cache prices\n\nStatus: Deprecated\n", encoding="utf-8")
    assert cold_start.read_adr(record) == ("Cache prices", "Deprecated")


def test_agent_rule_files_get_one_note_and_are_not_copied(repo, monkeypatch):
    (repo / "CLAUDE.md").write_text("# Rules\n\n- Use black for formatting.\n", encoding="utf-8")
    (repo / ".github").mkdir()
    (repo / ".github" / "copilot-instructions.md").write_text("Prefer pytest.\n", encoding="utf-8")
    assert init(repo, monkeypatch).exit_code == 0
    notes = [e for e in read_events(repo) if e.type == "note" and e.notes and e.notes.startswith(cold_start.SEED_NOTE)]
    assert len(notes) == 1
    assert "CLAUDE.md, .github/copilot-instructions.md" in notes[0].summary
    assert "black" not in notes[0].summary
    assert (repo / "CLAUDE.md").read_text(encoding="utf-8") == "# Rules\n\n- Use black for formatting.\n"


def test_a_rule_file_holding_only_the_bridge_is_not_reported(repo):
    (repo / "CLAUDE.md").write_text(
        f"# CLAUDE.md\n\n{cold_start.BRIDGE_START}\nCall start_session.\n{cold_start.BRIDGE_END}\n", encoding="utf-8"
    )
    assert cold_start.agent_rule_files(repo) == []


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_git_history_is_seeded(repo, monkeypatch):
    def git(*args):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    git("init", "-q")
    git("-c", "user.name=t", "-c", "user.email=t@example.com", "add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "First commit")
    assert init(repo, monkeypatch).exit_code == 0
    assert any(e.git_commit and e.summary == "First commit" for e in read_events(repo))
    assert cold_start.read_setup(repo)["seeded"]["git"] >= 1


# ── Claude Code ─────────────────────────────────────────────────────────
#
# `hm init` connects Claude Code once for every project through `hm setup`;
# test_onboarding.py covers that. What stays here is the per-folder entry
# older versions added, which `hm init --undo` takes out of its folder.


class FakeClaude:
    def __init__(self, monkeypatch, home: Path):
        self.calls: list[tuple[tuple[str, ...], Path]] = []
        self.home = home
        monkeypatch.setattr(cold_start, "find_claude", lambda: "claude")
        monkeypatch.setattr(cold_start, "_claude", self.run)

    def run(self, claude, root, *args):
        self.calls.append((args, root))
        config = self.home / ".claude.json"
        if args[:1] == ("remove",) and config.exists():  # like claude: the key spelled as its folder
            data = json.loads(config.read_text(encoding="utf-8"))
            data.get("projects", {}).get(Path(root).as_posix(), {}).get("mcpServers", {}).pop(args[-1], None)
            config.write_text(json.dumps(data), encoding="utf-8")
        return subprocess.CompletedProcess(args, 0, "", "")

    def registered(self, root: Path, command: str, args: list[str]) -> None:
        config = {"projects": {root.as_posix(): {"mcpServers": {"hivemind": {"type": "stdio", "command": command, "args": args}}}}}
        (self.home / ".claude.json").write_text(json.dumps(config), encoding="utf-8")


@pytest.fixture
def claude(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    set_fake_home(monkeypatch, home)
    return FakeClaude(monkeypatch, home)


def test_init_adds_no_per_folder_entry(repo, claude, monkeypatch):
    result = init(repo, monkeypatch)
    assert result.exit_code == 0, result.output
    assert claude.calls == []
    assert not (claude.home / ".claude.json").exists()


# ── first session ───────────────────────────────────────────────────────


def test_the_first_session_gets_the_checklist_until_setup_is_completed(repo, monkeypatch):
    write_adr(repo, "0001-use-postgres.md", "Use Postgres", "Accepted")
    assert init(repo, monkeypatch).exit_code == 0
    start = build_session_start(repo)
    assert "HiveMind setup is not finished" in start
    assert "seeded 1 decision records" in start
    cold_start.complete_setup(repo, "Filled purpose, structure and two decisions.")
    assert "HiveMind setup is not finished" not in build_session_start(repo)
    assert any(e.summary.startswith("Setup done: Filled purpose") for e in read_events(repo))


def test_session_start_tells_claude_the_folders_project(repo, monkeypatch):
    assert init(repo, monkeypatch).exit_code == 0
    output = hook_run({"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup", "cwd": str(repo)})
    context = json.loads(output)["hookSpecificOutput"]
    assert context["hookEventName"] == "SessionStart"
    assert context["additionalContext"].startswith("HiveMind brief for client-repo")


def test_session_start_says_nothing_outside_a_project_or_with_the_bridge_and_no_brief(repo, tmp_path, monkeypatch):
    from hivemind import hook_config

    outside = tmp_path / "elsewhere"
    outside.mkdir()
    payload = {"hook_event_name": "SessionStart", "session_id": "s2", "source": "startup"}
    assert hook_run({**payload, "cwd": str(outside)}) == ""
    assert init(repo, monkeypatch, "--bridge").exit_code == 0
    # The brief is memory, not a pointer: it comes with or without the bridge.
    assert "HiveMind brief for client-repo" in hook_run({**payload, "cwd": str(repo)})
    # With the brief off, the one-line pointer would repeat the bridge.
    hook_config.write_setting(hook_config.project_config(repo), "session_brief", False)
    assert hook_run({**payload, "cwd": str(repo)}) == ""


# ── undo ────────────────────────────────────────────────────────────────


def test_undo_takes_back_everything_init_did(repo, monkeypatch):
    (repo / "CLAUDE.md").write_text("# Team rules\n\n- Be kind.\n", encoding="utf-8")
    assert init(repo, monkeypatch, "--bridge", "--share").exit_code == 0
    session_marker.bind("conv-1", repo)
    result = init(repo, monkeypatch, "--undo", "--yes")
    assert result.exit_code == 0, result.output
    assert not (repo / ".hivemind").exists()
    assert (repo / "CLAUDE.md").read_text(encoding="utf-8") == "# Team rules\n\n- Be kind.\n"
    assert not (repo / "AGENTS.md").exists()
    assert ".hivemind/" not in (repo / ".gitignore").read_text(encoding="utf-8")
    assert load_registry().find(str(repo)) is None
    assert session_marker.bound_project("conv-1") is None


def test_undo_needs_a_yes_outside_a_terminal(repo, monkeypatch):
    assert init(repo, monkeypatch).exit_code == 0
    result = init(repo, monkeypatch, "--undo")
    assert result.exit_code == 1
    assert "--yes" in result.output
    assert (repo / ".hivemind").is_dir()


def test_undo_dry_run_changes_nothing(repo, monkeypatch):
    assert init(repo, monkeypatch).exit_code == 0
    result = init(repo, monkeypatch, "--undo", "--dry-run")
    assert result.exit_code == 0
    assert "delete .hivemind/" in result.output
    assert (repo / ".hivemind").is_dir()


def test_undo_disconnects_claude_code(repo, claude, monkeypatch):
    claude.registered(repo, sys.executable, ["-m", "hivemind.mcp_server"])
    assert init(repo, monkeypatch).exit_code == 0
    claude.calls.clear()
    result = init(repo, monkeypatch, "--undo", "--yes")
    assert result.exit_code == 0
    assert [args[:3] for args, _ in claude.calls] == [("remove", "--scope", "local")]
    assert "Claude Code: disconnected from this folder." in result.output
