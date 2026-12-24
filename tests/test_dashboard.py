"""Tests for the cross-project registry + global dashboard (dashboard.py).

The HIVEMIND_HOME registry is isolated per-test by conftest, so these never
touch the real ~/.hivemind/projects.json.
"""
import json
import os
import re
import shutil
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import typer

from hivemind.storage import initialize, register_project, registered_projects
from hivemind.commands import dashboard as dashboard_command


def _resolved(projects):
    return {p.resolve() for p in projects}


def _make(root, name, events):
    """Create a registered project with a known set of events."""
    proj = root / name
    proj.mkdir()
    initialize(proj)  # scaffolds .hivemind AND registers the project
    (proj / ".hivemind" / "events.jsonl").write_text(
        "\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8"
    )
    return proj


def _data_from_html(html):
    return json.loads(re.search(r"var DATA=(\{.*?\});", html, re.S).group(1))


@pytest.fixture
def served():
    """Start the dashboard server on a free port; yield a GET helper."""
    server = dashboard_command.make_server(0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def get(path):
        try:
            with urllib.request.urlopen(base + path, timeout=30) as response:
                return response.status, response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            return error.code, ""

    yield get
    server.shutdown()
    server.server_close()


ISSUE = {"id": "i1", "type": "issue", "summary": "bug",
         "timestamp": "2026-06-01T00:00:00Z", "issue_id": "0001"}
FAIL = {"id": "a1", "type": "attempt", "summary": "try",
        "timestamp": "2026-06-02T00:00:00Z", "outcome": "failed", "issue_id": "0001"}
FIX = {"id": "f1", "type": "fix", "summary": "fixed",
       "timestamp": "2026-06-03T00:00:00Z", "issue_id": "0001"}


# ── registry ────────────────────────────────────────────────────────────

def test_register_project_is_idempotent(tmp_path):
    p = tmp_path / "a"
    p.mkdir()
    initialize(p)
    register_project(p)
    register_project(p)  # again
    matches = [x for x in registered_projects() if x.resolve() == p.resolve()]
    assert len(matches) == 1


def test_init_registers_the_project(tmp_path):
    p = tmp_path / "proj"
    p.mkdir()
    initialize(p)
    assert p.resolve() in _resolved(registered_projects())


def test_registered_projects_skips_deleted_memory(tmp_path):
    p = tmp_path / "gone"
    p.mkdir()
    initialize(p)
    assert p.resolve() in _resolved(registered_projects())
    shutil.rmtree(p / ".hivemind")  # memory removed — path stays in registry
    assert p.resolve() not in _resolved(registered_projects())  # but reader filters it


# ── dashboard: served only, nothing on disk ─────────────────────────────

def test_dashboard_with_no_projects_exits_cleanly():
    with pytest.raises(typer.Exit):
        dashboard_command.run(open_browser=False)


def test_server_serves_the_index_and_each_project(tmp_path, served):
    _make(tmp_path, "alpha", [ISSUE, FAIL, FIX])
    _make(tmp_path, "beta", [ISSUE, FIX])

    status, index = served("/")
    data = _data_from_html(index)
    assert status == 200
    assert data["agg"]["projects"] == 2 and data["live"] is True
    assert all(p["href"] for p in data["projects"])  # every card is clickable
    assert served("/p/alpha")[0] == 200 and served("/p/beta")[0] == 200
    assert served("/p/gamma")[0] == 404 and served("/../events.jsonl")[0] == 404
    assert served("/p0.html")[0] == 404  # the old address, by place in the list, is gone


def test_project_view_links_back_to_all_projects(tmp_path, served):
    _make(tmp_path, "alpha", [ISSUE, FIX])
    page = served("/p/alpha")[1]
    assert 'id="back"' in page and "all projects" in page


def test_dashboard_open_and_fix_totals(tmp_path):
    _make(tmp_path, "alpha", [ISSUE, FIX])   # 1 issue closed by fix → 0 open, 1 fix
    _make(tmp_path, "beta", [ISSUE])         # 1 issue never closed  → 1 open, 0 fix
    data = _data_from_html(dashboard_command._global_html()[0])
    assert data["agg"]["open"] == 1
    assert data["agg"]["fixes"] == 1
    assert data["agg"]["events"] == 3  # 2 in alpha + 1 in beta


def test_dashboard_never_writes_to_the_projects(tmp_path, served):
    """The global view only READS each project — it must not mutate them."""
    proj = _make(tmp_path, "alpha", [ISSUE, FAIL, FIX])
    events_file = proj / ".hivemind" / "events.jsonl"
    before = events_file.read_text(encoding="utf-8")
    served("/")
    served("/p/alpha")
    assert events_file.read_text(encoding="utf-8") == before


def test_dashboard_keeps_nothing_on_disk(tmp_path, served):
    """No snapshot folder: one folder of every client's memory is what an
    agent session could read. The per-project view's temp file is deleted."""
    _make(tmp_path, "alpha", [ISSUE, FIX])
    home = Path(os.environ["HIVEMIND_HOME"])

    def leftovers():
        return set(Path(tempfile.gettempdir()).glob("hm-view-*"))

    before = leftovers()
    served("/")
    served("/p/alpha")
    assert not (home / "dashboard").exists()
    assert leftovers() == before


def test_page_is_always_live(tmp_path):
    _make(tmp_path, "alpha", [ISSUE, FIX])
    html, count = dashboard_command._global_html()
    assert count == 1
    assert _data_from_html(html)["live"] is True
    assert "snapshot" not in html


def test_server_listens_on_localhost_only():
    server = dashboard_command.make_server(0)
    try:
        assert server.server_address[0] == "127.0.0.1"
    finally:
        server.server_close()


# ── HiveMind redesign: purpose, one mixed timeline, no network ──────────

DECISION = {"id": "d1", "type": "decision", "summary": "use weekly forecasts",
            "timestamp": "2026-06-04T00:00:00Z"}
NEWER = {"id": "d2", "type": "decision", "summary": "use daily forecasts",
         "timestamp": "2026-06-05T00:00:00Z", "supersedes": "d1"}


def test_each_project_carries_its_purpose(tmp_path):
    proj = _make(tmp_path, "alpha", [ISSUE])
    (proj / ".hivemind" / "purpose.md").write_text(
        "# Purpose — alpha\n\nForecasts **weekly** demand.\nSecond line.\n\n"
        "More detail.\n", encoding="utf-8")
    html, _ = dashboard_command._global_html()
    project = _data_from_html(html)["projects"][0]
    assert project["purpose"] == "Forecasts weekly demand. Second line."


def test_a_project_without_a_purpose_says_so(tmp_path):
    _make(tmp_path, "alpha", [ISSUE])
    html, _ = dashboard_command._global_html()
    assert _data_from_html(html)["projects"][0]["purpose"] is None


def test_every_unchecked_plan_step_counts_however_its_list_is_written(tmp_path):
    from hivemind.dashboard import data

    proj = _make(tmp_path, "alpha", [ISSUE])
    (proj / ".hivemind" / "plan.md").write_text(
        "# Plan\n\n## Now\n- [ ] dash\n* [ ] star\n+ [ ] plus\n3. [ ] **numbered**\n4) [ ] `paren`\n"
        "  - [ ] nested\n- [x] done\n1. [X] done too\n- [ ]\n- [ ] ** **\n- [ ] ``\n- plain point\n[ ] not a list\n",
        encoding="utf-8")
    assert data._plan_todos(proj) == ["dash", "star", "plus", "numbered", "paren", "nested"]
    html, _ = dashboard_command._global_html()
    project = _data_from_html(html)["projects"][0]
    assert project["todo_n"] == 6 and project["todos"] == ["dash", "star", "plus"]


def test_the_pages_count_plan_steps_by_the_servers_rule():
    """Both views count open and done steps themselves: same rule, same numbers.
    A step needs words once bold and code marks are gone, as _plan_todos says."""
    from hivemind.dashboard import data, pages

    both = "/" + data._TODO.pattern.replace(r"\[ \]", r"\[([ xX])\]") + "/"  # open and done
    words = r".replace(/\*\*|`/g,'').trim()"
    developer = pages.asset("project.js")
    assert "/" + data._TODO.pattern + "/" in developer  # open steps
    assert both in developer and words in developer
    simple = pages.asset("simple/core.js")
    assert "UI.STEP=" + both + ";" in simple and words in simple


def test_timeline_mixes_every_type_newest_first(tmp_path):
    _make(tmp_path, "alpha", [ISSUE, FAIL, FIX, DECISION, NEWER])
    html, _ = dashboard_command._global_html()
    feed = _data_from_html(html)["projects"][0]["feed"]
    assert [e["type"] for e in feed] == ["decision", "decision", "fix", "attempt", "issue"]
    assert feed[0]["text"] == "use daily forecasts" and not feed[0]["retired"]
    assert feed[1]["retired"] is True  # superseded, shown struck through
    assert feed[3]["outcome"] == "failed" and feed[4]["issue"] == "0001"


def test_timeline_is_capped(tmp_path):
    many = [{"id": f"n{i}", "type": "note", "summary": f"note {i}",
             "timestamp": f"2026-06-01T00:{i // 60:02d}:{i % 60:02d}Z"}
            for i in range(dashboard_command.FEED_LIMIT + 15)]
    _make(tmp_path, "alpha", many)
    html, _ = dashboard_command._global_html()
    project = _data_from_html(html)["projects"][0]
    assert len(project["feed"]) == dashboard_command.FEED_LIMIT
    assert project["events"] == dashboard_command.FEED_LIMIT + 15


def test_global_page_loads_nothing_from_the_network(tmp_path):
    """The dashboard loads no remote fonts, scripts, update checks or share links."""
    _make(tmp_path, "alpha", [ISSUE, FIX])
    page = dashboard_command._global_html()[0]
    assert "http://" not in page and "https://" not in page
    # Its one request, moving a scratch session into a project, goes back to
    # the same server, at a relative address.
    assert page.count("fetch(") == 1 and "fetch('/api/scratch/'+encodeURIComponent(" in page


def test_event_text_is_escaped_in_the_page(tmp_path):
    evil = dict(ISSUE, summary="<img src=x onerror=alert(1)>")
    _make(tmp_path, "alpha", [evil])
    html, _ = dashboard_command._global_html()
    assert "<img src=x" not in html
    assert "'<div class=\"ev-x\">'+E(e.text)+'</div>'" in html
