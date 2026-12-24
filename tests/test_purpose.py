"""The project's purpose in `.hivemind/purpose.md`: the `purpose` seeder, which
fills it from what the repo already says, and the move out of the old
PROJECT_MAP.md."""
from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from hivemind import cold_start, purpose, self_refresh
from hivemind.cli import app
from hivemind.storage import initialize
from hivemind.summary import read_purpose

runner = CliRunner()


def init(repo: Path, monkeypatch, *args: str):
    monkeypatch.chdir(repo)
    result = runner.invoke(app, ["init", "--no-hooks", *args])
    assert result.exit_code == 0, result.output
    return result


def purpose_file(repo: Path) -> Path:
    return repo / ".hivemind" / "purpose.md"


def purpose_text(repo: Path) -> str:
    return purpose_file(repo).read_text(encoding="utf-8")


def old_map(repo: Path) -> Path:
    return repo / ".hivemind" / "PROJECT_MAP.md"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    folder = tmp_path / "client-a"
    folder.mkdir()
    return folder


README = """<p align="center"><img src="docs/logo.png" alt="logo"></p>

# Claims loader

[![build](https://ci.example/badge.svg)](https://ci.example) [![docs](https://docs.example/b.svg)](https://docs.example)

<!-- maintainers: keep this short -->
Loads the weekly claims extracts into the warehouse and checks them against the
[control totals](docs/controls.md) before the forecasting jobs run.

## Installation

Run pip install -r requirements.txt in a fresh virtual environment.
"""


def test_the_readme_opening_is_the_purpose_and_is_marked_as_seeded(repo, monkeypatch):
    (repo / "README.md").write_text(README, encoding="utf-8")
    result = init(repo, monkeypatch)
    text = purpose_text(repo)
    expected = ("Loads the weekly claims extracts into the warehouse and checks them against the "
                "control totals before the forecasting jobs run.")
    assert text.startswith("# Purpose — client-a\n\n")
    assert purpose.body(text).startswith(expected + "\n\n_Seeded by hm init from README.md: ")
    assert purpose.seeded_source(text) == "README.md"
    for noise in ("badge.svg", "<img", "maintainers", "pip install", "docs/controls.md"):
        assert noise not in purpose.body(text)
    assert not old_map(repo).exists()
    assert "Project purpose: taken from README.md" in result.output
    # summary.md picks it up straight away
    summary = (repo / ".hivemind" / "summary.md").read_text(encoding="utf-8")
    assert expected in summary


@pytest.mark.parametrize("name, content, source", [
    ("pyproject.toml", '[project]\nname = "x"\ndescription = "Forecasts weekly demand per brand"\n', "pyproject.toml"),
    ("package.json", '{"name": "x", "description": "Field-force call activity dashboard"}', "package.json"),
    ("setup.cfg", "[metadata]\nname = x\ndescription = Territory alignment optimiser for sales ops\n", "setup.cfg"),
])
def test_a_manifest_description_is_used_without_a_readme(repo, name, content, source):
    (repo / name).write_text(content, encoding="utf-8")
    text, found = purpose.find_purpose(repo)
    assert found == source
    assert text in content


def test_a_setup_cfg_pointing_at_a_file_is_not_a_description(repo):
    (repo / "setup.cfg").write_text("[metadata]\ndescription = file: README.md\n", encoding="utf-8")
    assert purpose.manifest_description(repo) is None


def test_an_overview_page_in_docs_is_used(repo):
    (repo / "docs").mkdir()
    (repo / "docs" / "overview.md").write_text(
        "# Overview\n\nThis repo builds the monthly market-share report for the immunology team.\n",
        encoding="utf-8",
    )
    assert purpose.find_purpose(repo) == (
        "This repo builds the monthly market-share report for the immunology team.", "docs/overview.md"
    )


def test_the_repos_own_claude_md_is_read_without_hivemind_blocks(repo):
    (repo / "CLAUDE.md").write_text(
        "# CLAUDE.md\n\n"
        "This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.\n\n"
        f"{cold_start.BRIDGE_START}\nThis project uses HiveMind for persistent memory and workflow rules.\n"
        f"{cold_start.BRIDGE_END}\n\n"
        "## Project Overview\n\nA Streamlit app that lets brand teams compare launch curves across markets.\n",
        encoding="utf-8",
    )
    assert purpose.find_purpose(repo) == (
        "A Streamlit app that lets brand teams compare launch curves across markets.", "CLAUDE.md"
    )


def test_with_nothing_written_the_folders_scripts_and_languages_are_described(repo):
    for folder in ("etl", "notebooks", "sql"):
        (repo / folder).mkdir()
    (repo / "main.py").write_text("print(1)\n", encoding="utf-8")
    (repo / "etl" / "load.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "sql" / "a.sql").write_text("select 1;\n", encoding="utf-8")
    (repo / "notebooks" / "explore.ipynb").write_text("{}", encoding="utf-8")
    text, source = purpose.find_purpose(repo)
    assert source == "the folder layout"
    assert text.startswith("A project written mostly in Python")
    assert "SQL" in text and "Jupyter notebooks" in text
    assert "Main folders: `etl/`, `notebooks/`, `sql/`." in text
    assert "Main scripts: `main.py`." in text


def test_an_empty_folder_keeps_the_placeholder(repo, monkeypatch):
    init(repo, monkeypatch)
    assert purpose_text(repo) == "# Purpose — client-a\n\nNot described yet.\n"
    assert read_purpose(repo) is None
    assert purpose.preview(repo) is None


def test_a_written_purpose_is_never_changed(repo, monkeypatch):
    (repo / "README.md").write_text(README, encoding="utf-8")
    initialize(repo)
    mine = "# Purpose — client-a\n\nOur own words.\n"
    purpose_file(repo).write_text(mine, encoding="utf-8")
    plan_before = (repo / ".hivemind" / "plan.md").read_text(encoding="utf-8")
    init(repo, monkeypatch)
    assert purpose_text(repo) == mine
    assert read_purpose(repo) == "Our own words."
    assert (repo / ".hivemind" / "plan.md").read_text(encoding="utf-8") == plan_before


def test_a_missing_purpose_file_is_written_with_the_usual_heading(repo):
    initialize(repo)
    purpose_file(repo).unlink()
    (repo / "README.md").write_text(README, encoding="utf-8")
    purpose.run(repo)
    text = purpose_text(repo)
    assert text.startswith("# Purpose — client-a\n\nLoads the weekly claims")
    assert purpose.seeded_source(text) == "README.md"


def test_the_files_own_heading_is_kept(repo):
    initialize(repo)
    purpose_file(repo).write_text("# What client-a is for\n\nNot described yet.\n", encoding="utf-8")
    (repo / "README.md").write_text(README, encoding="utf-8")
    purpose.run(repo)
    assert purpose_text(repo).startswith("# What client-a is for\n\nLoads the weekly claims")


def test_a_seeded_purpose_is_not_seeded_again(repo, monkeypatch):
    (repo / "README.md").write_text(README, encoding="utf-8")
    init(repo, monkeypatch)
    first = purpose_text(repo)
    (repo / "README.md").write_text("# X\n\nSomething else entirely, described at some length here.\n", encoding="utf-8")
    init(repo, monkeypatch)
    assert purpose_text(repo) == first


def test_skip_purpose_leaves_the_placeholder(repo, monkeypatch):
    (repo / "README.md").write_text(README, encoding="utf-8")
    result = init(repo, monkeypatch, "--skip", "purpose")
    assert purpose.seeded_source(purpose_text(repo)) is None
    assert read_purpose(repo) is None
    assert "Project purpose: taken from" not in result.output


def test_the_retired_map_seeder_is_still_accepted(repo, monkeypatch):
    (repo / "pyproject.toml").write_text('[project]\nname = "loader"\ndescription = "Claims loader"\n', encoding="utf-8")
    init(repo, monkeypatch, "--skip", "map")
    init(repo, monkeypatch, "--no-stack-detect")
    assert not old_map(repo).exists()
    assert read_purpose(repo).startswith("Claims loader")


@pytest.mark.parametrize("text, expected", [
    ("# Purpose — x\n\nOne line.\n", "One line."),
    ("\ufeff# Purpose — x\r\n\r\nFirst.\r\n\r\nSecond.\r\n", "First.\n\nSecond."),
    ("No heading at all.\n", "No heading at all."),
    ("# Purpose\n\n<!-- a note to self -->\nKept.\n", "Kept."),
    ("# Map\n\n## Project purpose\nPasted from the old map.\n\n## Structure\n- `etl/`\n", "Pasted from the old map."),
    ("# Purpose — x\n", ""),
])
def test_the_body_is_everything_after_the_heading(text, expected):
    assert purpose.body(text) == expected


# ── the move out of PROJECT_MAP.md ──────────────────────────────────────


OLD_MAP = (
    "# Project Map - client-a\n\nStatus: written by hand.\n\n"
    "## Project purpose\nLoads claims into the warehouse.\n\nSecond paragraph.\n\n"
    "## Structure\n- `etl/` loads claims\n\n## Relationships\netl feeds models.\n"
)


def an_older_project(repo: Path, map_text: str = OLD_MAP, *, with_purpose: str | None = None) -> None:
    """A project an earlier version set up: PROJECT_MAP.md, no purpose.md."""
    initialize(repo)
    if with_purpose is None:
        purpose_file(repo).unlink()
    else:
        purpose_file(repo).write_text(with_purpose, encoding="utf-8")
    old_map(repo).write_text(map_text, encoding="utf-8")


def test_the_purpose_moves_out_of_the_old_map_and_the_map_is_deleted(repo):
    an_older_project(repo)
    assert purpose.migrate_map(repo) is True
    assert purpose_text(repo) == (
        "# Purpose — client-a\n\nLoads claims into the warehouse.\n\nSecond paragraph.\n"
    )
    assert not old_map(repo).exists()
    assert read_purpose(repo) == "Loads claims into the warehouse.\n\nSecond paragraph."


def test_a_placeholder_purpose_is_not_copied(repo):
    an_older_project(
        repo,
        "# Project Map - client-a\n\nStatus: not created yet. Fill the sections.\n\n"
        "## Project purpose\nNot described yet.\n\n## Structure\n\n## Relationships\n",
    )
    assert purpose.migrate_map(repo) is True
    assert purpose_text(repo) == "# Purpose — client-a\n\nNot described yet.\n"
    assert not old_map(repo).exists()


def test_a_map_without_a_purpose_leaves_the_placeholder(repo):
    an_older_project(repo, "# Map\n\n## Structure\n- `etl/`\n", with_purpose="# Purpose — client-a\n\nNot described yet.\n")
    assert purpose.migrate_map(repo) is True
    assert purpose_text(repo) == "# Purpose — client-a\n\nNot described yet.\n"
    assert not old_map(repo).exists()


def test_the_old_purpose_replaces_the_placeholder(repo):
    an_older_project(repo, with_purpose="# Purpose — client-a\n\nNot described yet.\n")
    purpose.migrate_map(repo)
    assert read_purpose(repo) == "Loads claims into the warehouse.\n\nSecond paragraph."


def test_a_written_purpose_file_is_never_overwritten(repo):
    mine = "# Purpose — client-a\n\nThe newer words.\n"
    an_older_project(repo, with_purpose=mine)
    assert purpose.migrate_map(repo) is True
    assert purpose_text(repo) == mine
    assert not old_map(repo).exists()


def test_a_seeded_line_comes_along(repo):
    an_older_project(
        repo,
        "# Map\n\n## Project purpose\nLoads claims.\n\n"
        "_Seeded by hm init from README.md: the first AI session checks it and deletes this line._\n",
    )
    purpose.migrate_map(repo)
    assert purpose.seeded_source(purpose_text(repo)) == "README.md"


def test_the_old_structure_cache_is_removed(repo):
    an_older_project(repo)
    (repo / ".hivemind" / "structure.json").write_text("{}", encoding="utf-8")
    purpose.migrate_map(repo)
    assert not (repo / ".hivemind" / "structure.json").exists()


def test_a_second_run_changes_nothing(repo):
    an_older_project(repo)
    (repo / ".hivemind" / "structure.json").write_text("{}", encoding="utf-8")
    assert purpose.migrate_map(repo) is True
    before = purpose_text(repo)
    assert purpose.migrate_map(repo) is False
    assert purpose_text(repo) == before


def test_a_folder_without_memory_is_left_alone(repo):
    assert purpose.migrate_map(repo) is False
    assert not (repo / ".hivemind").exists()


def test_an_unreadable_purpose_file_keeps_the_old_map(repo, monkeypatch):
    an_older_project(repo, with_purpose="# Purpose — client-a\n\nNot described yet.\n")
    real = Path.read_text

    def refuse(self, *args, **kwargs):
        if self.name == "purpose.md":
            raise PermissionError("locked")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", refuse)
    assert purpose.migrate_map(repo) is False
    monkeypatch.undo()
    assert old_map(repo).exists()


def test_each_session_start_moves_it(repo):
    an_older_project(repo)
    result = self_refresh.refresh(repo, copy_old=False, verify_git=False)
    assert result.purpose and result.changed
    assert not old_map(repo).exists()
    assert "purpose moved to purpose.md" in self_refresh.line("client-a", result)
    again = self_refresh.refresh(repo, copy_old=False, verify_git=False)
    assert not again.purpose
    assert "purpose moved" not in self_refresh.line("client-a", again)


def test_hm_init_dry_run_says_the_old_map_goes_and_keeps_it(repo, monkeypatch):
    an_older_project(repo)
    result = init(repo, monkeypatch, "--dry-run")
    assert "move its purpose to purpose.md, then delete PROJECT_MAP.md" in result.output
    assert old_map(repo).exists()


def test_hm_init_moves_it_before_seeding(repo, monkeypatch):
    (repo / "README.md").write_text(README, encoding="utf-8")
    an_older_project(repo)
    init(repo, monkeypatch)
    assert not old_map(repo).exists()
    # the old map's own words win over the README
    assert read_purpose(repo) == "Loads claims into the warehouse.\n\nSecond paragraph."


@pytest.mark.parametrize("text, expected", [
    ("Title\n=====\n\nAn rst intro paragraph that describes the tool well.\n\nUsage\n-----\n\nRun it.\n",
     "An rst intro paragraph that describes the tool well."),
    ("## Installation\n\nRun the installer from the share drive first please.\n\n## About\n\n"
     "Builds patient-level journeys from the claims data.\n",
     "Builds patient-level journeys from the claims data."),
    ("# Test data generator\n\nGenerates synthetic patient journeys for testing the models.\n",
     "Generates synthetic patient journeys for testing the models."),
    ("# Tool\n\n```bash\npip install tool and other words here\n```\n\n- a list item that is long enough\n", None),
])
def test_describe(text, expected):
    assert purpose.describe(text) == expected


def test_the_context_block_carries_the_purpose(repo):
    from hivemind.commands.context import generate_context

    initialize(repo)
    purpose_file(repo).write_text("# Purpose — client-a\n\nLoads claims.\n\nMore detail.\n", encoding="utf-8")
    text = generate_context([], token_budget=2000, root=repo)["markdown"]
    assert "### Project Purpose\nLoads claims." in text
    assert "More detail." not in text


def test_the_export_carries_purpose_md(repo, monkeypatch):
    import json

    initialize(repo)
    purpose_file(repo).write_text("# Purpose — client-a\n\nLoads claims.\n", encoding="utf-8")
    monkeypatch.chdir(repo)
    result = runner.invoke(app, ["export", "--format", "json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["purpose"] == "# Purpose — client-a\n\nLoads claims.\n"
