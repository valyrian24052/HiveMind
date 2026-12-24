"""Claude Code's own memory of a folder: `hm import claude-memory` and the seeder.

Every test runs with a fake home folder: Claude Code's real memory is never
read. The rule under test is that HiveMind reads this one folder's memory and
no other folder's, not even one Claude Code itself cannot tell apart.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

import _audit
from conftest import set_fake_home
from hivemind import claude_memory
from hivemind.cli import app
from hivemind.storage import initialize, read_events

runner = CliRunner()


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    set_fake_home(monkeypatch, home)
    return home


@pytest.fixture
def repo(tmp_path, monkeypatch, home):
    root = tmp_path / "work" / "pricing-engine"
    root.mkdir(parents=True)
    initialize(root)
    monkeypatch.chdir(root)
    return root


def memory_folder(home: Path, root: Path) -> Path:
    folder = home / ".claude" / "projects" / claude_memory.encode(str(root.resolve())) / "memory"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def write(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


GOAL = "---\nname: Pricing goal\ndescription: list prices are computed nightly\ntype: project\n---\n\nThe job runs at 02:00.\n- it reads the ERP export\n"


def imported(root: Path) -> list:
    return [e for e in read_events(root) if (e.notes or "").startswith(claude_memory.MARKER_PREFIX)]


# ── the folder name ──────────────────────────────────────────────────────


@pytest.mark.parametrize("path, name", [
    (r"C:\Users\me\Documents\Project Hivemind", "C--Users-me-Documents-Project-Hivemind"),
    (r"c:\Users\me\Documents\Project Hivemind", "c--Users-me-Documents-Project-Hivemind"),
    (r"C:\Users\me\.claude-mem\observer", "C--Users-me--claude-mem-observer"),
    ("/home/me/my_proj.v2", "-home-me-my-proj-v2"),
    (r"\\server\share\Client A", "--server-share-Client-A"),
    ("/home/me/Größe", "-home-me-Gr--e"),
    ("/home/me/x\U0001F600", "-home-me-x--"),
])
def test_folder_names_follow_claude_codes_scheme(path, name):
    assert claude_memory.encode(path) == name


# ── seeding and importing ────────────────────────────────────────────────


def test_each_memory_file_becomes_one_note_with_its_source(repo, home):
    folder = memory_folder(home, repo)
    write(folder, "pricing-goal.md", GOAL)
    write(folder, "MEMORY.md", "- [Pricing goal](pricing-goal.md) — nightly prices\n")

    assert claude_memory.seed(repo) == 1

    (note,) = imported(repo)
    assert note.type == "note"
    assert note.notes == "Imported from Claude Code memory: pricing-goal.md"
    assert note.summary == (
        "Pricing goal — list prices are computed nightly — The job runs at 02:00. it reads the ERP export"
    )
    assert "Pricing goal" in (repo / ".hivemind" / "summary.md").read_text(encoding="utf-8")


def test_seeding_again_adds_nothing(repo, home):
    write(memory_folder(home, repo), "pricing-goal.md", GOAL)

    assert claude_memory.seed(repo) == 1
    assert claude_memory.seed(repo) == 0
    assert len(imported(repo)) == 1


def test_an_old_style_memory_index_with_its_own_notes_is_kept(repo, home):
    folder = memory_folder(home, repo)
    write(folder, "pricing-goal.md", GOAL)
    write(folder, "MEMORY.md", "# Notes\n- [Pricing goal](pricing-goal.md) — nightly\n- Tests need the DB running\n")

    claude_memory.seed(repo)

    summaries = sorted(e.summary for e in imported(repo))
    assert summaries[0] == "Notes — Tests need the DB running"
    assert len(summaries) == 2


def test_the_cli_previews_then_applies(repo, home):
    write(memory_folder(home, repo), "pricing-goal.md", GOAL)

    preview = runner.invoke(app, ["import", "claude-memory"])
    assert preview.exit_code == 0, preview.output
    assert "Would import from Claude Code's memory into 'pricing-engine': 1 note" in preview.output
    assert "Nothing written yet" in preview.output
    assert imported(repo) == []

    applied = runner.invoke(app, ["import", "claude-memory", "--apply"])
    assert applied.exit_code == 0 and "Imported" in applied.output
    assert len(imported(repo)) == 1

    again = runner.invoke(app, ["import", "--from", "claude-memory", "--apply"])
    assert "1 already imported" in again.output
    assert len(imported(repo)) == 1


def test_a_memory_claude_changed_is_updated_in_place(repo, home):
    folder = memory_folder(home, repo)
    write(folder, "pricing-goal.md", GOAL)
    runner.invoke(app, ["import", "claude-memory", "--apply"])
    (before,) = imported(repo)
    write(folder, "pricing-goal.md", GOAL.replace("02:00", "03:30"))

    result = runner.invoke(app, ["import", "claude-memory", "--apply"])

    assert "1 updated" in result.output
    (after,) = imported(repo)
    assert after.id == before.id and after.edited_at
    assert "03:30" in after.summary and "02:00" not in after.summary


def test_text_the_project_already_has_is_not_repeated(repo, home):
    runner.invoke(app, ["note", "Build — uses pnpm, not npm"])
    write(memory_folder(home, repo), "build.md", "# Build\nuses pnpm, not npm\n")

    assert claude_memory.seed(repo) == 0


def test_secrets_in_a_memory_are_redacted_and_not_reimported(repo, home):
    key = "sk-" + "Zx9Yw8Vu" * 6
    write(memory_folder(home, repo), "keys.md", f"# Keys\nThe test key is {key}\n")

    assert claude_memory.seed(repo) == 1
    assert key not in (repo / ".hivemind" / "events.jsonl").read_text(encoding="utf-8")
    assert claude_memory.plan(repo).changed == []  # the redacted copy counts as the same


def test_no_memory_yet_is_said_plainly(repo):
    result = runner.invoke(app, ["import", "claude-memory"])
    assert result.exit_code == 0
    assert "Claude Code has no memory of this folder yet" in result.output
    assert claude_memory.preview(repo) is None


def test_the_seeder_preview_works_before_init(tmp_path, home):
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    write(memory_folder(home, fresh), "a.md", "# A\nsomething learned\n")
    assert claude_memory.preview(fresh) == "1 note from Claude Code's memory of this folder"


def test_hm_init_seeds_this_folders_memory_and_no_other(tmp_path, home, monkeypatch):
    from hivemind import cold_start

    assert "claude-memory" in cold_start.SEEDER_NAMES
    fresh = tmp_path / "work" / "fresh"
    fresh.mkdir(parents=True)
    neighbour = tmp_path / "work" / "neighbour"
    neighbour.mkdir()
    write(memory_folder(home, fresh), "a.md", "# A\nalpha-only learned thing\n")
    write(memory_folder(home, neighbour), "b.md", "# B\nbeta-only-7f3a secret\n")
    monkeypatch.chdir(fresh)

    result = runner.invoke(app, ["init", "--no-hooks", "--yes", "--skip", "git"])

    assert result.exit_code == 0, result.output
    notes = [e.summary for e in imported(fresh)]
    assert len(notes) == 1 and "alpha-only learned thing" in notes[0]
    assert all("beta-only-7f3a" not in e.summary for e in read_events(fresh))
    skipped = runner.invoke(app, ["init", "--no-hooks", "--yes", "--skip", "claude-memory"])
    assert skipped.exit_code == 0, skipped.output
    assert len(imported(fresh)) == 1


def test_source_project_and_missing_arguments_are_refused(repo):
    assert runner.invoke(app, ["import", "claude-memory", "--source-project", "x"]).exit_code == 1
    missing = runner.invoke(app, ["import"])
    assert missing.exit_code == 1 and "hm import claude-memory" in missing.output


# ── never another folder's memory ────────────────────────────────────────


def test_another_folders_memory_is_never_opened(tmp_path, repo, home):
    neighbour = tmp_path / "work" / "other-client"
    neighbour.mkdir()
    initialize(neighbour)
    theirs = memory_folder(home, neighbour)
    write(theirs, "secret.md", "# Other client\nbeta-only-7f3a pricing rule\n")
    mine = memory_folder(home, repo)
    write(mine, "pricing-goal.md", GOAL)

    with _audit.watch() as seen:
        assert claude_memory.seed(repo) == 1
        assert runner.invoke(app, ["import", "claude-memory", "--apply"]).exit_code == 0

    projects = _audit.norm(home / ".claude" / "projects")
    touched = [p for p in seen.opened + seen.listed if p.startswith(projects)]
    assert touched and all(p.startswith(_audit.norm(mine)) for p in touched), touched
    assert "beta-only-7f3a" not in (repo / ".hivemind" / "events.jsonl").read_text(encoding="utf-8")
    assert read_events(neighbour) == []
    assert seen.written_outside(repo / ".hivemind") == []


def test_folders_claude_code_cannot_tell_apart_are_not_imported(tmp_path, home, monkeypatch):
    mine = tmp_path / "work" / "client a"
    look_alike = tmp_path / "work" / "client-a"
    for folder in (mine, look_alike):
        folder.mkdir(parents=True)
    initialize(mine)
    monkeypatch.chdir(mine)
    shared = memory_folder(home, mine)
    assert shared == memory_folder(home, look_alike)  # one memory for both
    write(shared, "rule.md", "# Rule\nwritten in one of the two folders\n")

    result = runner.invoke(app, ["import", "claude-memory", "--apply"])

    assert result.exit_code == 0
    assert "another folder on this computer gets the same memory folder" in result.output
    assert imported(mine) == []
    assert claude_memory.seed(mine) == 0


def test_a_look_alike_across_folder_levels_is_found_too(tmp_path):
    for folder in ("a-b/c", "a/b-c"):
        (tmp_path / folder).mkdir(parents=True)
    own = (tmp_path / "a-b" / "c").resolve()
    assert claude_memory._shares_name(own, claude_memory.encode(str(own)))
    alone = (tmp_path / "alone").resolve()
    alone.mkdir()
    assert not claude_memory._shares_name(alone, claude_memory.encode(str(alone)))


def test_a_path_too_long_for_the_name_is_skipped(repo, home, monkeypatch):
    write(memory_folder(home, repo), "pricing-goal.md", GOAL)
    monkeypatch.setattr(claude_memory, "MAX_NAME_CHARS", 10)

    result = runner.invoke(app, ["import", "claude-memory", "--apply"])

    assert "too long" in result.output
    assert imported(repo) == []


def test_links_inside_the_memory_folder_are_not_followed(repo, home, tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_text("# Outside\nnot claude memory\n", encoding="utf-8")
    try:
        (memory_folder(home, repo) / "link.md").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links need extra rights here")

    assert claude_memory.seed(repo) == 0
    assert claude_memory.plan(repo).skipped["not a plain file"] == 1
