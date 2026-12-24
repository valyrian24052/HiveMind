"""Seeders other packages add through the `hivemind.seeders` entry point group."""
from __future__ import annotations

import sys
import types
from importlib.metadata import EntryPoint
from pathlib import Path

import pytest
from typer.testing import CliRunner

from hivemind import cold_start
from hivemind.cli import app
from hivemind.models import Event
from hivemind.storage import append_event, read_events

runner = CliRunner()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch) -> Path:
    folder = tmp_path / "client-a"
    folder.mkdir()
    monkeypatch.chdir(folder)
    return folder


@pytest.fixture
def add_ons(monkeypatch):
    """Install fake add-on packages: {entry point name: what it loads}."""
    module = types.ModuleType("fake_seeders")
    monkeypatch.setitem(sys.modules, "fake_seeders", module)
    points: list[EntryPoint] = []

    def add(name: str, target, attribute: str | None = None) -> None:
        attribute = attribute or name.replace("-", "_")
        setattr(module, attribute, target)
        points.append(EntryPoint(name=name, value=f"fake_seeders:{attribute}", group=cold_start.SEEDER_GROUP))

    monkeypatch.setattr(cold_start, "_entry_points", lambda group: list(points) if group == cold_start.SEEDER_GROUP else [])
    return add


def jira_seed(root: Path) -> int:
    append_event(Event(type="note", summary="Jira epics: EXAMPLE-12, EXAMPLE-30", notes="Seeded by hm init (jira)"), root)
    return 1


def init(*args: str):
    return runner.invoke(app, ["init", "--no-hooks", *args])


def test_an_add_on_seeder_runs_and_is_counted(repo, add_ons):
    add_ons("jira", jira_seed)
    result = init()
    assert result.exit_code == 0, result.output
    assert any(e.summary.startswith("Jira epics") for e in read_events(repo))
    assert cold_start.read_setup(repo)["seeded"]["jira"] == 1


def test_its_name_shows_in_the_plan_and_works_with_skip(repo, add_ons):
    add_ons("jira", jira_seed)
    plan = init("--dry-run")
    assert "seed jira" in plan.output
    skipped = init("--skip", "jira")
    assert skipped.exit_code == 0, skipped.output
    assert not any(e.summary.startswith("Jira epics") for e in read_events(repo))
    assert init("--skip", "confluence").exit_code == 1  # unknown names are still refused


def test_a_module_with_seed_and_preview_is_accepted(repo, add_ons):
    module = types.ModuleType("sharepoint_seeder")
    module.seed = lambda root: ["a", "b"]  # anything sized counts as that many events
    module.preview = lambda root: "two pages from SharePoint"
    add_ons("sharepoint", module)
    assert "seed sharepoint  two pages from SharePoint" in init("--dry-run").output
    assert init().exit_code == 0
    assert cold_start.read_setup(repo)["seeded"]["sharepoint"] == 2


def test_a_preview_of_none_means_nothing_to_seed(repo, add_ons):
    calls = []
    module = types.SimpleNamespace(run=lambda root: calls.append(root), preview=lambda root: None)
    add_ons("quiet", module)
    assert init().exit_code == 0
    assert calls == []


def test_an_add_on_that_fails_to_load_is_reported_and_init_goes_on(repo, add_ons, monkeypatch):
    add_ons("jira", jira_seed)
    seeders, problems = cold_start.plugin_seeders()
    broken = EntryPoint(name="broken", value="no_such_module_here:seed", group=cold_start.SEEDER_GROUP)
    good = EntryPoint(name="jira", value="fake_seeders:jira", group=cold_start.SEEDER_GROUP)
    monkeypatch.setattr(cold_start, "_entry_points", lambda group: [broken, good])
    result = init()
    assert result.exit_code == 0, result.output
    assert "add-on seeder 'broken' could not be loaded" in result.output
    assert any(e.summary.startswith("Jira epics") for e in read_events(repo))


def test_an_add_on_that_raises_is_skipped(repo, add_ons):
    def boom(root):
        raise RuntimeError("the API is down")

    add_ons("boom", boom)
    add_ons("jira", jira_seed)
    result = init()
    assert result.exit_code == 0, result.output
    assert "Seeder boom failed and was skipped: the API is down" in result.output
    assert any(e.summary.startswith("Jira epics") for e in read_events(repo))


def test_an_add_on_cannot_take_a_built_in_name_or_an_odd_one(add_ons):
    add_ons("git", jira_seed, "git_copy")
    add_ons("Bad Name!", jira_seed, "bad")
    seeders, problems = cold_start.plugin_seeders()
    assert seeders == []
    assert "add-on seeder 'git' was skipped: that name is taken" in problems
    assert any("Bad Name!" in problem for problem in problems)


def test_built_in_seeders_come_first(add_ons):
    add_ons("jira", jira_seed)
    seeders, problems = cold_start.all_seeders()
    assert [s.name for s in seeders] == [*cold_start.SEEDER_NAMES, "jira"]
    assert problems == []
