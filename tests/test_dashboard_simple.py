"""The dashboard's simple view: the same pages in plain words.

Every page comes in two views. The developer view (index.html, project.html)
is the dense, keyboard-led one; the simple view (assets/simple/) shows the
same memory to people who only read and tidy it. A request gets the view
its address asks for (`?view=`), else the one the person last switched to
(the hm-view cookie the pages set), else the server's default
(`hm dashboard --simple` makes that the simple view).

These tests cover choosing the view, that both views carry the same data,
and that the simple view keeps every rule the developer view keeps: memory
text stays text, nothing loads from the network, every script carries the
response's nonce. conftest isolates HIVEMIND_HOME per test.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from typer.testing import CliRunner

from hivemind.cli import app
from hivemind.dashboard import pages, server as server_module
from hivemind.dashboard.server import make_server, view_of
from tests.test_dashboard_project import ASSET_DIR, HOSTILE, _Balance, _data, _event, _make, asset_texts


@pytest.fixture
def serve():
    """Start a dashboard; yields start(view) -> request(path, cookie=None)."""
    running = []

    def start(view: str = "developer"):
        srv = make_server(0, view=view)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        running.append(srv)
        port = srv.server_address[1]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def request(path: str = "/", cookie: str | None = None):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
            if cookie is not None:
                req.add_header("Cookie", cookie)
            try:
                with opener.open(req, timeout=30) as response:
                    return response.status, response.headers, response.read().decode("utf-8")
            except urllib.error.HTTPError as error:
                return error.code, error.headers, error.read().decode("utf-8", "replace")

        return request

    yield start
    for srv in running:
        srv.shutdown()
        srv.server_close()


def _view(page: str) -> str:
    return "simple" if '<html lang="en" data-view="simple">' in page else "developer"


# ── which view a request gets ───────────────────────────────────────────

@pytest.mark.parametrize("target, cookie, default, expected", [
    ("/", None, "developer", "developer"),
    ("/", None, "simple", "simple"),
    ("/?view=simple", None, "developer", "simple"),
    ("/p/a?view=developer", "hm-view=simple", "simple", "developer"),  # the address wins
    ("/", "hm-view=simple", "developer", "simple"),
    ("/", "other=1; hm-view=developer", "simple", "developer"),
    ("/?view=bogus", "hm-view=simple", "developer", "simple"),        # unknown values are ignored
    ("/", "hm-view=<script>", "developer", "developer"),
    ("/", 'hm-view="simple', "developer", "developer"),               # a broken cookie header
    ("/?view=simple&view=developer", None, "simple", "developer"),     # the last one counts
])
def test_view_of(target, cookie, default, expected):
    assert view_of(target, cookie, default) == expected


def test_both_views_of_both_pages_carry_the_same_data(tmp_path, serve):
    _make(tmp_path, "alpha", [_event(1, "decision", summary="alpha decided weekly")])
    request = serve()
    for path in ("/", "/p/alpha"):
        _, _, developer = request(path)
        _, _, simple = request(path + "?view=simple")
        assert (_view(developer), _view(simple)) == ("developer", "simple"), path
        dev_data, simple_data = _data(developer), _data(simple)
        for payload in (dev_data, simple_data):
            payload.pop("generated", None)  # read a moment apart
            for project in payload.get("projects", []):
                project.pop("last", None)
        assert dev_data == simple_data, path


def test_the_cookie_and_the_servers_default_pick_the_view(tmp_path, serve):
    _make(tmp_path, "alpha", [_event(1)])
    request = serve()
    assert _view(request("/")[2]) == "developer"
    assert _view(request("/p/alpha", cookie="hm-view=simple")[2]) == "simple"
    simple_first = serve("simple")  # hm dashboard --simple
    assert _view(simple_first("/")[2]) == "simple"
    assert _view(simple_first("/p/alpha", cookie="hm-view=developer")[2]) == "developer"
    assert serve("nonsense")("/")[0] == 200 and _view(serve("nonsense")("/")[2]) == "developer"


def test_messages_and_refusals_are_the_same_in_both_views(tmp_path, serve):
    _make(tmp_path, "alpha", [_event(1)])
    request = serve("simple")
    status, _, page = request("/p/nope")
    assert status == 404 and "Nothing here." in page
    assert request("/assets/simple/core.js")[0] == 404  # assets are never served as files


def test_every_page_can_switch_views_and_keep_the_choice():
    for template in ("index.html", "project.html", "simple/page.html"):
        assert "{{VIEW_JS}}" in pages.asset(template), template
    assert "document.cookie='hm-view='+v+';path=/;max-age=31536000;samesite=strict'" in pages.VIEW_SYNC_JS
    assert "history.replaceState" in pages.VIEW_SYNC_JS  # the address is left without ?view=
    common = pages.asset("common.js")
    assert "document.getElementById('to-simple').onclick=function(){setView('simple');};" in common
    for name in ("index.js", "project.js"):
        assert "else if(e.key==='v'){setView('simple');}" in pages.asset(name), name
    assert "UI.view=function(v){document.cookie='hm-view='+v+" in pages.asset("simple/core.js")


# ── the simple view keeps the developer view's rules ────────────────────

def test_simple_pages_are_well_formed_and_carry_the_brand(tmp_path, serve):
    _make(tmp_path, "alpha", [_event(1, "issue", issue_id="0001"), _event(2, "fix", issue_id="0001")])
    request = serve("simple")
    for path in ("/", "/p/alpha"):
        status, _, page = request(path)
        assert status == 200 and page.startswith("<!DOCTYPE html>"), path
        checker = _Balance()
        checker.feed(page)
        checker.close()
        assert checker.errors == [] and checker.stack == [], (path, checker.errors, checker.stack)
        assert page.count('<svg class="logo"') == 1, path
        assert page.count('<link rel="icon" type="image/svg+xml" href="data:image/svg+xml;base64,') == 1, path
        assert not re.search(r"\{\{[A-Z_]+\}\}", page.split("var DATA=")[0]), path  # every slot filled


def test_every_simple_script_carries_this_responses_nonce(tmp_path, serve):
    _make(tmp_path, "alpha", [_event(1)])
    request = serve("simple")
    for path in ("/", "/p/alpha"):
        _, headers, page = request(path)
        nonce = re.search(r"script-src 'nonce-([^']+)'", headers["Content-Security-Policy"]).group(1)
        tags = re.findall(r"<script[^>]*>", page)
        assert tags and all(f'nonce="{nonce}"' in tag for tag in tags), path


def test_hostile_memory_text_stays_text_in_the_simple_view(tmp_path, serve):
    proj = _make(tmp_path, "alpha", [
        {"id": "h1", "type": "issue", "summary": HOSTILE + " {{DATA}} {{CSS}} {{SCRIPTS}}", "location": HOSTILE,
         "issue_id": "<b>1</b>", "files": [HOSTILE], "timestamp": "2026-06-01T10:00:00Z"},
        {"id": "h2", "type": "note", "summary": "a note", "notes": HOSTILE, "timestamp": "2026-06-02T10:00:00Z"},
    ])
    (proj / ".hivemind" / "purpose.md").write_text(
        f"# Purpose — alpha\n\n{HOSTILE}\n\n- `{HOSTILE}`\n", encoding="utf-8")
    (proj / ".hivemind" / "plan.md").write_text(f"- [ ] {HOSTILE}\n", encoding="utf-8")
    request = serve("simple")
    template = pages.asset("simple/page.html")
    for path, files in (("/", pages.SIMPLE_HOME_JS), ("/p/alpha", pages.SIMPLE_PROJECT_JS)):
        page = request(path)[2]
        # The template's scripts and one for each file: none from memory.
        assert page.count("<script") == template.count("<script") + len(files), path
        assert page.count("</script") == template.count("</script") + len(files), path
        assert "<img src=x" not in page and "<b>1</b>" not in page, path
        assert page.count("var DATA=") == 1, path  # {{DATA}} in memory is not filled in again
    assert _data(request("/p/alpha")[2])["events"][0]["text"].startswith(HOSTILE)


def test_each_simple_file_runs_in_a_script_of_its_own(tmp_path, serve):
    """A mistake in one part stops only that part: a section that fails never
    registers, and simple/project.js, last, draws every section that did."""
    _make(tmp_path, "alpha", [_event(1)])
    request = serve("simple")
    for path, files in (("/", pages.SIMPLE_HOME_JS), ("/p/alpha", pages.SIMPLE_PROJECT_JS)):
        _, headers, page = request(path)
        nonce = re.search(r"script-src 'nonce-([^']+)'", headers["Content-Security-Policy"]).group(1)
        places = [page.find(f'<script nonce="{nonce}">\n{pages.asset(name)}\n//# sourceURL={name}\n</script>')
                  for name in files]
        assert all(p > page.find("var DATA=") for p in places), path
        assert places == sorted(places), path  # in the listed order: util.js first, the page's own last


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_every_script_parses():
    """Pages inline their scripts, so a syntax error would show only in a
    browser. Node reads each file without running it."""
    names = [name for name in asset_texts() if name.endswith(".js")]
    assert "simple/core.js" in names and "project.js" in names
    for name in names:
        path = Path(str(ASSET_DIR.joinpath(*name.split("/"))))
        result = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, (name, result.stderr)


def test_the_simple_view_is_made_of_files_that_exist():
    texts = asset_texts()
    for name in pages.simple_assets():
        assert name in texts, name
    listed = set(pages.simple_assets())
    for name in texts:
        if name.startswith("simple/"):
            assert name in listed, f"{name} is in assets/simple/ but no page uses it"


# ── hm dashboard --simple ───────────────────────────────────────────────

def test_dashboard_simple_opens_the_simple_view(tmp_path, monkeypatch):
    _make(tmp_path, "alpha", [_event(1)])
    opened, made = [], []

    class FakeServer:
        server_address = ("127.0.0.1", 8799)

        def serve_forever(self):
            raise KeyboardInterrupt

        def shutdown(self):
            pass

        def server_close(self):
            pass

    def fake_make_server(port, view="developer"):
        made.append(view)
        return FakeServer()

    from hivemind.commands import dashboard as command
    monkeypatch.setattr(command, "make_server", fake_make_server)
    monkeypatch.setattr(command.webbrowser, "open", opened.append)
    result = CliRunner().invoke(app, ["dashboard", "--simple"])
    assert result.exit_code == 0, result.output
    assert made == ["simple"]
    assert opened == ["http://127.0.0.1:8799/?view=simple"]
    result = CliRunner().invoke(app, ["dashboard"])
    assert made[-1] == "developer" and opened[-1] == "http://127.0.0.1:8799"


def test_server_module_still_answers_the_old_signature():
    """global_html() is called by tests and the CLI without a view."""
    html, count = server_module.global_html()
    assert _view(html) == "developer" and count == 0
