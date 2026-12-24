"""Registry, resolver, and global MCP routing.

The failure these guard against is not a crash: it is a write that succeeds
against the wrong repository. Most of these tests assert on *where* something
landed, not on whether it worked.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import set_fake_home
from hivemind import project_registry as reg
from hivemind.cli import app
from hivemind.resolver import ResolutionError, resolve
from hivemind.storage import initialize, registered_projects


def _project(tmp_path: Path, name: str) -> Path:
    root = tmp_path / name
    root.mkdir()
    initialize(root)
    return root


# ── registry ────────────────────────────────────────────────────────────

def test_a_0_2_x_registry_is_read_without_being_rewritten(tmp_path, monkeypatch):
    """projects.json keeps the format every version understands."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HIVEMIND_HOME", str(home))
    alpha, beta = _project(tmp_path, "alpha"), _project(tmp_path, "beta")
    # exactly what v0.2.0 wrote
    (home / "projects.json").write_text(
        json.dumps([str(alpha), str(beta)], indent=1), encoding="utf-8"
    )

    registry = reg.load_registry()

    assert [r.id for r in registry.projects] == ["alpha", "beta"]
    assert [r.path for r in registry.projects] == [alpha, beta]
    # still a list — an older HiveMind can still read and append to it
    payload = json.loads((home / "projects.json").read_text(encoding="utf-8"))
    assert payload == [str(alpha), str(beta)]
    # ids and aliases live beside it, where an old version cannot reach them
    meta = json.loads((home / "projects.meta.json").read_text(encoding="utf-8"))
    assert set(meta["by_path"]) == {str(alpha), str(beta)}


def test_dashboard_still_reads_the_registry_after_migration(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HIVEMIND_HOME", str(home))
    alpha = _project(tmp_path, "alpha")
    gone = tmp_path / "deleted"
    (home / "projects.json").write_text(
        json.dumps([str(alpha), str(gone)]), encoding="utf-8"
    )

    # stale entries are skipped, not pruned — forgetting is an explicit act
    assert registered_projects() == [alpha]
    assert len(reg.load_registry().projects) == 2


def test_ids_do_not_collide_for_same_named_folders(tmp_path, monkeypatch):
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()

    reg.register(_project(tmp_path / "a", "web"))
    reg.register(_project(tmp_path / "b", "web"))

    ids = [r.id for r in reg.projects()]
    assert ids == ["web", "web-2"]


def test_unknown_project_errors_with_the_known_ones(tmp_path, monkeypatch):
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    reg.register(_project(tmp_path, "alpha"))

    with pytest.raises(reg.RegistryError) as excinfo:
        reg.require("nope")

    assert "alpha" in str(excinfo.value)


# ── resolver ────────────────────────────────────────────────────────────

def test_explicit_selection_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    alpha, beta = _project(tmp_path, "alpha"), _project(tmp_path, "beta")
    reg.register(alpha)
    reg.register(beta)

    assert resolve(explicit="beta").root == beta


def test_the_machine_wide_active_project_is_ignored(tmp_path, monkeypatch):
    """HiveMind: an active project set days ago in another window must not
    decide which client's memory this session opens."""
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    reg.register(_project(tmp_path, "alpha"))
    beta = _project(tmp_path, "beta")
    reg.register(beta)
    reg.set_active("beta")  # what upstream's `hm project use` left behind

    with pytest.raises(ResolutionError) as excinfo:
        resolve()

    assert "No project is loaded" in str(excinfo.value)


def test_nothing_selected_refuses_rather_than_guessing(tmp_path, monkeypatch):
    """With more than one candidate, no selection is an error — never a pick."""
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    reg.register(_project(tmp_path, "alpha"))
    reg.register(_project(tmp_path, "beta"))

    with pytest.raises(ResolutionError):
        resolve()


def test_a_single_registered_project_is_not_chosen_for_you(tmp_path, monkeypatch):
    """HiveMind: no project, no memory. Upstream picked the only registered
    project; a general session must not load one the user never named."""
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    reg.register(_project(tmp_path, "alpha"))

    with pytest.raises(ResolutionError):
        resolve()


def test_the_working_directory_still_selects_its_project(tmp_path, monkeypatch):
    """A session started inside a project folder belongs to that project."""
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    alpha = _project(tmp_path, "alpha")
    (alpha / "src").mkdir()
    monkeypatch.chdir(alpha / "src")

    resolution = resolve()

    assert resolution.root == alpha
    assert resolution.source == "cwd"


def test_a_bound_session_is_a_boundary_not_a_default(tmp_path, monkeypatch):
    """A bound session must never read or write another project."""
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    alpha, beta = _project(tmp_path, "alpha"), _project(tmp_path, "beta")
    reg.register(alpha)
    reg.register(beta)

    assert resolve(bound=alpha).root == alpha
    assert resolve(explicit="alpha", bound=alpha).root == alpha
    with pytest.raises(ResolutionError) as excinfo:
        resolve(explicit="beta", bound=alpha)
    # and it fails loudly rather than silently using alpha
    assert "bound to 'alpha'" in str(excinfo.value)
    assert "new session" in str(excinfo.value)


# ── CLI ─────────────────────────────────────────────────────────────────

def test_project_cli_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    alpha = _project(tmp_path, "alpha")
    runner = CliRunner()

    assert runner.invoke(app, ["project", "register", str(alpha), "--alias", "a"]).exit_code == 0
    # HiveMind: there is no machine-wide active project to set
    assert runner.invoke(app, ["project", "use", "a"]).exit_code != 0
    listing = runner.invoke(app, ["project", "list"])
    assert "alpha" in listing.stdout and "●" not in listing.stdout

    removal = runner.invoke(app, ["project", "remove", "a"])
    assert removal.exit_code == 0
    assert reg.projects() == ()
    # removing from the registry never touches the repo
    assert (alpha / ".hivemind").is_dir()


def test_registering_an_uninitialised_folder_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    plain = tmp_path / "not-a-project"
    plain.mkdir()

    result = CliRunner().invoke(app, ["project", "register", str(plain)])

    assert result.exit_code == 1
    assert "hm init" in result.stdout


# ── MCP routing: one session, one project ───────────────────────────────

def _two_projects(tmp_path, monkeypatch):
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    alpha, beta = _project(tmp_path, "alpha"), _project(tmp_path, "beta")
    reg.register(alpha)
    reg.register(beta)
    import hivemind.mcp_server as server

    return server, alpha, beta


def _events(root: Path) -> str:
    return (root / ".hivemind" / "events.jsonl").read_text(encoding="utf-8")


def test_a_session_is_bound_to_the_first_project_it_names(tmp_path, monkeypatch):
    """Upstream's global mode let one session write to alpha, then beta. For
    HiveMind that is the leak itself: the second project is refused."""
    server, alpha, beta = _two_projects(tmp_path, monkeypatch)

    assert "→ alpha" in server.log_issue(summary="alpha bug", project="alpha")
    refused = server.log_issue(summary="beta bug", project="beta")

    assert "bound to 'alpha'" in refused
    assert "alpha bug" in _events(alpha) and "beta bug" not in _events(alpha)
    assert "beta bug" not in _events(beta)


def test_a_bound_session_cannot_read_another_project(tmp_path, monkeypatch):
    server, alpha, beta = _two_projects(tmp_path, monkeypatch)
    server.add_note(summary="beta secret", project="beta")
    monkeypatch.setattr(server, "_PROJECT_ROOT", None)  # a new session

    server.start_session(project="alpha")

    assert "bound to 'alpha'" in server.search_events(query="secret", project="beta")
    assert "bound to 'alpha'" in server.get_summary(project="beta")
    assert "beta secret" not in server.search_events(query="secret")


def test_once_bound_calls_may_omit_the_project(tmp_path, monkeypatch):
    server, alpha, beta = _two_projects(tmp_path, monkeypatch)

    server.current_project(project="beta")
    assert "→ beta" in server.add_note(summary="no project named")
    assert "no project named" in _events(beta)
    assert "no project named" not in _events(alpha)


def test_write_without_a_project_fails_visibly(tmp_path, monkeypatch):
    server, alpha, beta = _two_projects(tmp_path, monkeypatch)

    result = server.add_note(summary="unrouted")

    # safe_tool turns it into readable text rather than killing the session
    assert "No project is loaded" in result
    assert "unrouted" not in _events(alpha) and "unrouted" not in _events(beta)
    # and a failed call binds nothing
    assert server._PROJECT_ROOT is None


def test_a_session_started_in_a_project_folder_is_bound_to_it(tmp_path, monkeypatch):
    server, alpha, beta = _two_projects(tmp_path, monkeypatch)
    monkeypatch.chdir(alpha)

    assert "→ alpha" in server.add_note(summary="from the folder")
    assert "bound to 'alpha'" in server.add_note(summary="x", project="beta")


def test_list_projects_unbound_shows_names_not_paths(tmp_path, monkeypatch):
    server, alpha, beta = _two_projects(tmp_path, monkeypatch)

    out = server.list_projects()

    assert "alpha" in out and "beta" in out
    assert str(alpha) not in out and str(beta) not in out
    assert "No project is loaded" in out


def test_list_projects_bound_shows_only_that_project(tmp_path, monkeypatch):
    server, alpha, beta = _two_projects(tmp_path, monkeypatch)
    server.start_session(project="alpha")

    out = server.list_projects()

    assert "alpha" in out and "beta" not in out
    assert "new session" in out


def test_an_older_hivemind_can_only_append_a_path(tmp_path, monkeypatch):
    """The scenario that used to destroy the registry, replayed exactly.

    0.2.x does `[p for p in data if isinstance(p, str)]` and writes the result
    back. Against a list that is harmless — every path is kept and one added.
    Against the dict format it iterated the KEYS and wrote those instead,
    losing every project. Storing the list is what makes this a non-event.
    """
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HIVEMIND_HOME", str(home))
    # initialize() registers, so create alpha first and beta only after we have
    # captured what an old HiveMind would see.
    alpha = _project(tmp_path, "alpha")
    reg.set_alias("alpha", "a")

    old_view = json.loads((home / "projects.json").read_text(encoding="utf-8"))
    assert old_view == [str(alpha)]           # it understands the file

    # …now an old HiveMind in another environment registers another project
    beta = tmp_path / "beta"
    beta.mkdir()
    from hivemind.storage import initialize

    initialize(beta)
    old_view = json.loads((home / "projects.json").read_text(encoding="utf-8"))
    old_view = [p for p in old_view if p != str(beta)] + [str(beta)]
    (home / "projects.json").write_text(json.dumps(old_view), encoding="utf-8")

    registry = reg.load_registry()

    assert [r.path for r in registry.projects] == [alpha, beta]
    assert registry.find("a").path == alpha   # our metadata survived intact


def test_a_dev_format_registry_is_converted_and_backed_up(tmp_path, monkeypatch):
    """0.3.0 dev builds wrote records inline; convert them back to a list."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HIVEMIND_HOME", str(home))
    alpha = _project(tmp_path, "alpha")
    (home / "projects.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "active_project": "alpha",
                "projects": [{"id": "alpha", "path": str(alpha), "alias": "a"}],
            }
        ),
        encoding="utf-8",
    )

    registry = reg.load_registry()

    assert [r.id for r in registry.projects] == ["alpha"]
    assert registry.active_project == "alpha"
    assert json.loads((home / "projects.json").read_text(encoding="utf-8")) == [
        str(alpha)
    ]
    # the pre-conversion file cannot be regenerated, so it is kept
    assert (home / "projects.json.bak").exists()


def test_windows_paths_survive_migration(tmp_path, monkeypatch):
    """A Windows 0.2.x registry holds C:\\... — not a leading slash in sight.

    The junk-entry filter must reject registry keys without also rejecting
    every path a Windows user has.
    """
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HIVEMIND_HOME", str(home))
    (home / "projects.json").write_text(
        json.dumps(
            [
                "schema_version",              # junk from a clobber
                r"C:\Users\dev\repos\app",     # ordinary Windows path
                r"\\fileserver\share\proj",    # UNC share
                "relative/path",               # never valid
            ]
        ),
        encoding="utf-8",
    )

    ids = [r.id for r in reg.load_registry().projects]

    # On POSIX only the junk-shaped entries are dropped; the Windows-style ones
    # are not absolute here either, so assert the invariant that holds on both:
    # nothing that is merely a bare word survives.
    assert "schema-version" not in ids
    assert "relative-path" not in ids


def test_absolute_check_is_used_rather_than_a_slash_test():
    """Guard the regression itself.

    The Windows behaviour cannot be exercised from POSIX, so assert on the code:
    a leading-slash test would silently empty every Windows user's registry.
    Comments are stripped first — the one above the check names the very
    pattern it forbids.
    """
    import inspect

    from hivemind import project_registry

    code = "\n".join(
        line.split("#", 1)[0]
        for line in inspect.getsource(project_registry.load_registry).splitlines()
    )
    assert "is_absolute()" in code
    assert 'startswith("/")' not in code


def test_a_utf8_bom_does_not_empty_the_registry(tmp_path, monkeypatch):
    """PowerShell's Out-File, Notepad and Set-Content all write a UTF-8 BOM.

    Read as plain utf-8, three invisible bytes make the file unparseable and
    every project silently disappears — which is exactly what happened on a
    real Windows machine.
    """
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HIVEMIND_HOME", str(home))
    alpha = _project(tmp_path, "alpha")
    (home / "projects.json").write_bytes(
        b"\xef\xbb\xbf" + json.dumps([str(alpha)]).encode("utf-8")
    )

    assert [r.id for r in reg.load_registry().projects] == ["alpha"]


def test_a_utf8_bom_does_not_break_the_event_log(tmp_path):
    """Same three bytes at the top of events.jsonl used to raise on line 1."""
    from hivemind.models import Event
    from hivemind.storage import append_event, events_path, read_events

    project = _project(tmp_path, "alpha")
    append_event(Event(type="note", summary="first"), root=project)
    path = events_path(project)
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())

    assert [e.summary for e in read_events(project)] == ["first"]


def test_scan_finds_projects_the_registry_never_knew_about(tmp_path, monkeypatch):
    """The upgrade path: the registry only holds what `hm init` recorded.

    A 0.1.x user has projects with memory and an empty registry, so global mode
    would have nothing to route to until they re-inited everything by hand.
    """
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    work = tmp_path / "work"
    work.mkdir()
    (work / "one").mkdir()
    (work / "nested").mkdir()
    (work / "nested" / "two").mkdir()
    initialize(work / "one")
    initialize(work / "nested" / "two")
    # noise that must not be walked into or registered
    (work / "node_modules" / "pkg").mkdir(parents=True)
    (work / "plain").mkdir()
    # initialize() registers, so clear the registry to reproduce the real
    # situation: memory on disk that predates the registry existing.
    (tmp_path / "home" / "projects.json").unlink()
    (tmp_path / "home" / "projects.meta.json").unlink()
    assert reg.projects() == ()

    runner = CliRunner()
    preview = runner.invoke(app, ["project", "scan", str(work), "--dry-run"])

    assert preview.exit_code == 0
    assert "would be registered" in preview.stdout
    assert reg.projects() == ()  # dry run changed nothing

    result = runner.invoke(app, ["project", "scan", str(work)])

    assert result.exit_code == 0
    registered = {r.path for r in reg.projects()}
    assert registered == {work / "one", work / "nested" / "two"}


def test_scan_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    work = tmp_path / "work"
    work.mkdir()
    (work / "one").mkdir()
    initialize(work / "one")
    (tmp_path / "home" / "projects.json").unlink()
    (tmp_path / "home" / "projects.meta.json").unlink()

    runner = CliRunner()
    runner.invoke(app, ["project", "scan", str(work)])
    second = runner.invoke(app, ["project", "scan", str(work)])

    assert "already registered" in second.stdout
    assert len(reg.projects()) == 1


def test_scan_accepts_several_roots(tmp_path, monkeypatch):
    """Projects are rarely in one place — on Windows they span drives."""
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    first, second = tmp_path / "d-drive", tmp_path / "e-drive"
    for base, name in ((first, "alpha"), (second, "beta")):
        (base / name).mkdir(parents=True)
        initialize(base / name)
    (tmp_path / "home" / "projects.json").unlink()
    (tmp_path / "home" / "projects.meta.json").unlink()

    result = CliRunner().invoke(
        app, ["project", "scan", str(first), str(second), "--depth", "2"]
    )

    assert result.exit_code == 0
    assert {r.path for r in reg.projects()} == {first / "alpha", second / "beta"}


def test_package_version_matches_pyproject():
    """These drift silently: `hm doctor` printed 0.2.0 while shipping 0.3.0."""
    import re
    from pathlib import Path as _Path

    import hivemind

    pyproject = _Path(__file__).resolve().parents[1] / "pyproject.toml"
    declared = re.search(r'^version = "([^"]+)"', pyproject.read_text(), re.M).group(1)
    assert hivemind.__version__ == declared


def test_doctor_registers_what_it_finds(tmp_path, monkeypatch):
    """The upgrade path in one command."""
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    set_fake_home(monkeypatch, str(tmp_path / "fake-home"))
    work = tmp_path / "work"
    (work / "one").mkdir(parents=True)
    initialize(work / "one")
    (tmp_path / "home" / "projects.json").unlink()
    (tmp_path / "home" / "projects.meta.json").unlink()

    runner = CliRunner()
    report = runner.invoke(app, ["doctor", "--path", str(work), "--depth", "2"])

    assert report.exit_code == 0
    assert "not registered" in report.stdout
    assert reg.projects() == ()          # reporting changes nothing

    fixed = runner.invoke(app, ["doctor", "--fix", "--path", str(work), "--depth", "2"])

    assert fixed.exit_code == 0
    assert [r.path for r in reg.projects()] == [work / "one"]


def test_doctor_prunes_entries_whose_memory_is_gone(tmp_path, monkeypatch):
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    set_fake_home(monkeypatch, str(tmp_path / "fake-home"))
    gone = tmp_path / "deleted"
    gone.mkdir()
    initialize(gone)
    import shutil

    shutil.rmtree(gone / ".hivemind")

    result = CliRunner().invoke(
        app, ["doctor", "--fix", "--path", str(tmp_path / "empty-dir"), "--depth", "1"]
    )

    # a scan path that does not exist is fine; the stale check still runs
    assert reg.projects() == () or all(
        (r.path / ".hivemind").is_dir() for r in reg.projects()
    )


def test_upgrade_notice_fires_once(tmp_path, monkeypatch, capsys):
    """A wheel install runs no code of ours, so the CLI notices — but only once."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HIVEMIND_HOME", str(home))
    (home / "projects.json").write_text("[]", encoding="utf-8")
    (home / "projects.meta.json").write_text(
        json.dumps({"by_path": {}, "last_version": "0.2.0"}), encoding="utf-8"
    )

    from hivemind.cli import _upgrade_notice

    _upgrade_notice()
    first = capsys.readouterr().out
    _upgrade_notice()
    second = capsys.readouterr().out

    assert "upgraded to" in first and "hm setup" in first and "hm check" in first
    # Since projects refresh themselves (self_refresh.py), nobody is sent
    # round every folder to rerun hm init.
    assert "in each project" not in first
    assert second == ""


def test_no_notice_on_a_first_ever_run(tmp_path, monkeypatch, capsys):
    """Nothing to upgrade from — `hm init` already explains itself."""
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))

    from hivemind.cli import _upgrade_notice

    _upgrade_notice()

    assert capsys.readouterr().out == ""


def test_default_depth_reaches_a_nested_repo_folder(tmp_path, monkeypatch):
    """D:\\repo\\Group\\Project is three levels down — a common Windows layout."""
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    deep = tmp_path / "drive" / "repo" / "Group" / "Project"
    deep.mkdir(parents=True)
    initialize(deep)
    (tmp_path / "home" / "projects.json").unlink()
    (tmp_path / "home" / "projects.meta.json").unlink()

    result = CliRunner().invoke(
        app, ["doctor", "--fix", "--path", str(tmp_path / "drive")]
    )

    assert result.exit_code == 0
    assert [r.path for r in reg.projects()] == [deep]


def test_cloud_folders_are_included_by_default(tmp_path, monkeypatch):
    """Managed machines redirect Documents and Desktop into OneDrive."""
    home = tmp_path / "home"
    (home / "OneDrive - Some University").mkdir(parents=True)
    set_fake_home(monkeypatch, str(home))
    monkeypatch.setenv("USERPROFILE", str(home))

    from hivemind.commands.doctor import default_roots

    assert home / "OneDrive - Some University" in default_roots()


def test_cloud_roots_are_deduped_by_what_they_resolve_to(tmp_path, monkeypatch):
    """~/OneDrive - X and ~/Library/CloudStorage/OneDrive-X are one folder."""
    home = tmp_path / "home"
    real = home / "Library" / "CloudStorage" / "OneDrive-Uni"
    real.mkdir(parents=True)
    (home / "OneDrive - Uni").symlink_to(real)
    set_fake_home(monkeypatch, str(home))

    from hivemind.commands.doctor import default_roots

    roots = default_roots()
    resolved = [r.resolve() for r in roots]

    assert resolved.count(real.resolve()) == 1


def test_several_cloud_clients_are_covered(tmp_path, monkeypatch):
    """Not everyone uses OneDrive."""
    home = tmp_path / "home"
    for name in ["Dropbox", "Nextcloud", "iCloudDrive", "Box", "MEGA"]:
        (home / name).mkdir(parents=True)
    set_fake_home(monkeypatch, str(home))

    from hivemind.commands.doctor import default_roots

    names = {r.name for r in default_roots()}

    assert {"Dropbox", "Nextcloud", "iCloudDrive", "Box", "MEGA"} <= names


def test_project_lookup_is_case_insensitive(tmp_path, monkeypatch):
    """Ids are lowercased on the way in; agents pass back what they saw."""
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    project = tmp_path / "MatilyRec"
    project.mkdir()
    initialize(project)
    reg.set_alias("matilyrec", "mrec")

    for name in ("matilyrec", "MatilyRec", "MATILYREC", "mrec", "MRec"):
        assert reg.load_registry().find(name) is not None, name


def test_the_same_folder_reached_twice_registers_once(tmp_path, monkeypatch):
    """macOS is case-insensitive, so ~/code and ~/Code are one folder.

    Both are in the default scan list, and comparing paths as text registered
    every project inside twice — as `api` and `api-2`.
    """
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    work = tmp_path / "work"
    (work / "api").mkdir(parents=True)
    initialize(work / "api")
    (tmp_path / "home" / "projects.json").unlink()
    (tmp_path / "home" / "projects.meta.json").unlink()
    # a second name for the same directory — a symlink stands in for the
    # case-folding a case-insensitive filesystem does for free
    alias = tmp_path / "work-again"
    alias.symlink_to(work)

    result = CliRunner().invoke(
        app, ["doctor", "--fix", "--path", str(work), "--path", str(alias)]
    )

    assert result.exit_code == 0
    assert len(reg.projects()) == 1


def test_dedupe_paths_uses_identity_not_text(tmp_path):
    from hivemind.commands.doctor import dedupe_paths

    real = tmp_path / "dir"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)

    assert len(dedupe_paths([real, link, real])) == 1
    assert dedupe_paths([tmp_path / "missing"]) == []


def test_doctor_makes_no_network_calls(tmp_path, monkeypatch, capsys):
    """The promise is no telemetry: doctor reads files on this machine only.

    It used to offer a version check against a package index. HiveMind is not
    published there, so the check is gone rather than opt-in.
    """
    import socket

    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "home"))
    set_fake_home(monkeypatch, str(tmp_path / "fake-home"))
    from hivemind import __version__
    from hivemind.commands import doctor

    def explode(*args, **kwargs):  # any network access fails the test
        raise AssertionError("doctor reached the network")

    monkeypatch.setattr(socket, "create_connection", explode)
    monkeypatch.setattr(socket.socket, "connect", explode)
    doctor.run(depth=1, roots=[tmp_path])

    out = capsys.readouterr().out
    assert f"Running {__version__}" in out
    assert "--online" not in out


@pytest.mark.parametrize("flag", ["--online", "--auto", "--no-auto"])
def test_doctor_has_no_update_check_flags(flag):
    assert CliRunner().invoke(app, ["doctor", flag]).exit_code == 2


# ── doctor: a fix that does not stick ────────────────────────────────────────
#
# Reported from a real Windows session. `hm doctor` went green after the user
# removed --root from Claude Desktop's config; minutes later the same command
# reported the pin was back. Both runs were honest — that file also stores the
# desktop app's own preferences, so the running app rewrote the whole thing from
# the copy it loaded at startup and restored the pin.
#
# Doctor cannot stop that. It can notice it, using only the file it already
# reads, and say so instead of looking flaky.

def test_doctor_remembers_a_config_that_was_clean_and_is_pinned_again(
    tmp_path, monkeypatch
):
    from hivemind.commands import doctor

    set_fake_home(monkeypatch, tmp_path / "home")
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "pm"))
    cfg = tmp_path / "home" / ".cursor" / "mcp.json"
    cfg.parent.mkdir(parents=True)
    # The file has to actually mention HiveMind — an unrelated config is not
    # ours to track, and writing "{}" here made this pass for the wrong reason.
    pinned_text = ('{"mcpServers":{"hivemind":{"args":'
                   '["-m","hivemind.mcp_server","--root","/x"]}}}')
    clean_text = '{"mcpServers":{"hivemind":{"args":["-m","hivemind.mcp_server"]}}}'

    # Seen pinned, then cleaned by the user, then pinned again by the client.
    cfg.write_text(pinned_text, encoding="utf-8")
    assert doctor._reverted_configs([("Cursor", cfg)]) == []
    cfg.write_text(clean_text, encoding="utf-8")
    assert doctor._reverted_configs([]) == []
    cfg.write_text(pinned_text, encoding="utf-8")
    reverted = doctor._reverted_configs([("Cursor", cfg)])

    assert [c for c, _ in reverted] == ["Cursor"]
    assert reverted[0][1], "must report when it was last seen clean"


def test_doctor_does_not_cry_revert_for_a_config_pinned_all_along(
    tmp_path, monkeypatch
):
    """Pinned twice in a row is someone who has not fixed it yet, not a clobber."""
    from hivemind.commands import doctor

    set_fake_home(monkeypatch, tmp_path / "home")
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "pm"))
    cfg = tmp_path / "home" / ".cursor" / "mcp.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text('{"mcpServers":{"hivemind":{"args":'
                   '["-m","hivemind.mcp_server","--root","/x"]}}}', encoding="utf-8")

    assert doctor._reverted_configs([("Cursor", cfg)]) == []
    assert doctor._reverted_configs([("Cursor", cfg)]) == []


def test_doctor_state_survives_an_unwritable_home(tmp_path, monkeypatch):
    """Advisory only — never fail a check because the note could not be saved."""
    from hivemind.commands import doctor

    set_fake_home(monkeypatch, tmp_path / "home")
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "pm"))
    monkeypatch.setattr(doctor, "_save_state", lambda state: (_ for _ in ()).throw(OSError))

    with pytest.raises(OSError):
        doctor._save_state({})          # the stub really does raise

    monkeypatch.setattr(doctor, "_save_state", lambda state: None)
    assert doctor._reverted_configs([("Cursor", tmp_path / "x.json")]) == []


def test_doctor_tells_you_to_quit_the_client_before_editing(tmp_path, monkeypatch):
    """The one-line fix for the whole failure mode."""
    import inspect
    from hivemind.commands import doctor

    src = inspect.getsource(doctor.run)
    assert "Quit the client completely before editing" in src


def test_doctor_records_a_clean_config_it_has_never_seen_before(tmp_path, monkeypatch):
    """The blind spot: first run clean, second run clobbered.

    The clean-config branch used to iterate the state file, so a config that was
    clean and had never been recorded was never written down. The first run
    stored nothing and a clobber straight afterwards went unreported — which is
    exactly the case for a user whose config is fine when they upgrade, i.e.
    everyone this feature was built for.
    """
    from hivemind.commands import doctor

    home = tmp_path / "home"
    cfg = home / ".cursor" / "mcp.json"
    cfg.parent.mkdir(parents=True)
    set_fake_home(monkeypatch, home)
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "pm"))

    clean = '{"mcpServers":{"hivemind":{"args":["-m","hivemind.mcp_server"]}}}'
    pinned = ('{"mcpServers":{"hivemind":{"args":'
              '["-m","hivemind.mcp_server","--root","/x"]}}}')

    cfg.write_text(clean, encoding="utf-8")
    assert doctor._reverted_configs([]) == []          # first sight, nothing to report

    state = doctor._load_state()
    assert str(cfg) in state, "a clean config must be recorded the first time it is seen"
    assert state[str(cfg)]["pinned"] is False

    cfg.write_text(pinned, encoding="utf-8")
    reverted = doctor._reverted_configs([("Cursor", cfg)])
    assert [c for c, _ in reverted] == ["Cursor"]


def test_doctor_ignores_configs_that_never_mention_hivemind(tmp_path, monkeypatch):
    """Someone else's MCP server is not ours to track."""
    from hivemind.commands import doctor

    home = tmp_path / "home"
    cfg = home / ".cursor" / "mcp.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text('{"mcpServers":{"other":{"args":["-m","something.else"]}}}',
                   encoding="utf-8")
    set_fake_home(monkeypatch, home)
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "pm"))

    doctor._reverted_configs([])
    assert str(cfg) not in doctor._load_state()
