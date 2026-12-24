"""The dashboard's page for each project, which replaced `hm visualize`.

`hm visualize` wrote a standalone viz.html that loaded fonts and d3 from the
internet. Its useful views now live on the dashboard's project page, served
from 127.0.0.1 with everything inlined. These tests cover what that page
reads, that memory text stays text, that nothing loads from the network,
that the server only reads, and that the layout uses the whole window.

The HIVEMIND_HOME registry is isolated per test by conftest.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import threading
import urllib.error
import urllib.request
from html.parser import HTMLParser
from importlib import resources
from pathlib import Path

import pytest
from typer.testing import CliRunner

from hivemind import project_registry
from hivemind.cli import app
from hivemind.dashboard import data, pages
from hivemind.dashboard.server import host_is_local, make_server
from hivemind.models import Event
from hivemind.storage import initialize

ASSET_DIR = resources.files("hivemind.dashboard") / "assets"


def asset_texts(folder=ASSET_DIR, prefix: str = "") -> dict[str, str]:
    """Every file in assets/, its subfolders included, by its name there
    (`simple/core.js`)."""
    out: dict[str, str] = {}
    for item in folder.iterdir():
        if item.is_dir():
            out.update(asset_texts(item, prefix + item.name + "/"))
        elif item.is_file():
            out[prefix + item.name] = item.read_text(encoding="utf-8")
    return out


def scripts() -> list[str]:
    """Every script the pages are made of, in both views."""
    return sorted(name for name in asset_texts() if name.endswith(".js"))
HOSTILE = '</script><script>window.pwned=1</script><img src=x onerror="alert(1)">'


def _make(root: Path, name: str, events: list[dict], files: dict[str, str] | None = None) -> Path:
    """A registered project with these events (and these files on disk)."""
    proj = root / name
    proj.mkdir()
    for rel, body in (files or {}).items():
        path = proj / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    initialize(proj)
    (proj / ".hivemind" / "events.jsonl").write_text(
        "\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    return proj


def _event(n: int, type_: str = "note", **extra) -> dict:
    return {"id": f"e{n}", "type": type_, "summary": f"event {n}",
            "timestamp": f"2026-06-{n + 1:02d}T10:00:00Z", **extra}


def _data(page: str) -> dict:
    """The page's DATA; it sits on a line of its own."""
    return json.loads(re.search(r"^var DATA=(.*);$", page, re.M).group(1))


@pytest.fixture
def served():
    """The dashboard on a free port; yields request(path, method, host)."""
    server = make_server(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never via a proxy

    def request(path: str = "/", method: str = "GET", host: str | None = None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method)
        if host is not None:
            req.add_header("Host", host)
        try:
            with opener.open(req, timeout=30) as response:
                return response.status, response.headers, response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read().decode("utf-8", "replace")

    request.port = port
    yield request
    server.shutdown()
    server.server_close()


# ── the page and what it carries ────────────────────────────────────────

def test_project_page_carries_only_its_own_memory(tmp_path, served):
    _make(tmp_path, "alpha", [_event(1, summary="alpha decided weekly")])
    _make(tmp_path, "beta", [_event(1, summary="beta secret detail")])
    status, _, page = served("/p/alpha")
    assert status == 200
    payload = _data(page)
    assert payload["name"] == "alpha"
    assert [e["text"] for e in payload["events"]] == ["alpha decided weekly"]
    assert "beta secret detail" not in page  # memory never crosses projects
    # The switcher has every project's name, and how each was left (for the
    # simple view's status marks): a count, a time and a record type.
    assert [p["name"] for p in payload["nav"]] == ["alpha", "beta"]
    beta = payload["nav"][1]
    assert set(beta) == {"name", "href", "events", "last_ts", "session"}
    assert beta["events"] == 1 and beta["session"] == {"end_type": "note"}


@pytest.mark.parametrize("path", [
    "/p/beta", "/p/", "/p/alpha/", "/p/alpha/x", "/p/alpha.html", "/p/%FF", "/p/ALPHA",
    "/p0.html", "/p0.htm", "/viz.html", "/assets/project.js",
])
def test_anything_else_is_not_found(tmp_path, served, path):
    _make(tmp_path, "alpha", [_event(1)])
    status, _, page = served(path)
    assert status == 404
    assert "Nothing here." in page and 'href="/"' in page


def test_project_pages_are_addressed_by_id_and_keep_their_address(tmp_path, served):
    """A link to a project page stays right when other projects come and go."""
    _make(tmp_path, "alpha", [_event(1, summary="alpha detail")])
    _make(tmp_path, "beta", [_event(1, summary="beta detail")])
    listed = _data(served("/")[2])["projects"]
    assert {p["id"]: p["href"] for p in listed} == {"alpha": "/p/alpha", "beta": "/p/beta"}

    project_registry.unregister("alpha")

    status, _, page = served("/p/beta")
    assert status == 200 and "beta detail" in page and "alpha detail" not in page
    payload = _data(page)
    assert (payload["id"], payload["href"]) == ("beta", "/p/beta")
    assert [(p["name"], p["href"]) for p in payload["nav"]] == [("beta", "/p/beta")]
    assert served("/p/alpha")[0] == 404


def test_any_id_is_one_safe_path_segment(tmp_path, served):
    """Ids are kebab-case, but a hand-edited registry can hold anything."""
    proj = _make(tmp_path, "alpha", [_event(1, summary="odd one")])
    odd = 'we/ird id?#%&<"x>\u00e9'
    meta = project_registry.meta_path()
    sidecar = json.loads(meta.read_text(encoding="utf-8"))
    sidecar["by_path"][str(proj.resolve())]["id"] = odd
    meta.write_text(json.dumps(sidecar), encoding="utf-8")

    href = _data(served("/")[2])["projects"][0]["href"]
    assert href == "/p/we%2Fird%20id%3F%23%25%26%3C%22x%3E%C3%A9" == data.project_href(odd)
    status, _, page = served(href)
    assert status == 200 and _data(page)["id"] == odd and "odd one" in page
    assert '<"x>' not in page
    for wrong in ("/p/we/ird%20id%3F%23%25%26%3C%22x%3E%C3%A9", "/p/we%2Fird", href[:-6]):
        assert served(wrong)[0] == 404, wrong


def test_unreadable_memory_says_so_on_the_page(tmp_path, served):
    proj = _make(tmp_path, "alpha", [_event(1)])
    (proj / ".hivemind" / "events.jsonl").write_text('{"broken\n', encoding="utf-8")
    status, _, page = served("/p/alpha")
    assert status == 500
    assert "could not be read" in page
    assert served("/")[0] == 200  # the list of projects still opens


class _Balance(HTMLParser):
    """Every element that is opened is closed, in order."""
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if self.stack and self.stack[-1] == tag:
            self.stack.pop()
        else:
            self.errors.append(f"</{tag}> while open: {self.stack[-3:]}")


def test_pages_are_well_formed(tmp_path, served):
    _make(tmp_path, "alpha", [_event(1, "issue", issue_id="0001"), _event(2, "fix", issue_id="0001")])
    for path, host in [("/", None), ("/p/alpha", None), ("/p/nope", None), ("/", "evil.example")]:
        page = served(path, host=host)[2]
        assert page.startswith("<!DOCTYPE html>"), path
        checker = _Balance()
        checker.feed(page)
        checker.close()
        assert checker.errors == [] and checker.stack == [], (path, checker.errors, checker.stack)


def test_every_page_carries_the_logo_and_its_own_tab_icon(tmp_path, served):
    """The logo is inlined and the favicon is a data: address, so no page
    makes the browser ask for /favicon.ico or any other file."""
    import base64

    _make(tmp_path, "alpha", [_event(1)])
    for path in ("/", "/p/alpha", "/p/nope"):
        page = served(path)[2]
        assert page.count('<svg class="logo"') == 1, path
        assert page.count('<link rel="icon" type="image/svg+xml" href="data:image/svg+xml;base64,') == 1, path
        assert "{{LOGO}}" not in page and "{{FAVICON}}" not in page, path
        assert 'hive<span class="mind">mind</span>' in page, path
    icon = base64.b64decode(pages.favicon_href().split(",", 1)[1]).decode("utf-8")
    assert icon.startswith("<svg") and 'xmlns="http://www.w3.org/2000/svg"' in icon
    assert "img-src data:" in pages.content_security_policy("n")  # what lets the icon show


# ── safety: escaping, no network, read only, local only ─────────────────

def test_hostile_memory_text_stays_text(tmp_path, served):
    proj = _make(tmp_path, "alpha", [
        {"id": "h1", "type": "issue", "summary": HOSTILE + " {{DATA}} {{CSS}}", "location": HOSTILE,
         "issue_id": "<b>1</b>", "files": [HOSTILE], "timestamp": "2026-06-01T10:00:00Z"},
        {"id": "h2", "type": "note", "summary": "line separator", "notes": HOSTILE,
         "timestamp": "2026-06-02T10:00:00Z"},
    ])
    (proj / ".hivemind" / "purpose.md").write_text(
        f"# Purpose — alpha\n\n{HOSTILE}\n\n- `{HOSTILE}`\n", encoding="utf-8")
    (proj / ".hivemind" / "plan.md").write_text(f"- [ ] {HOSTILE}\n", encoding="utf-8")

    for path, template in [("/p/alpha", "project.html"), ("/", "index.html")]:
        page = served(path)[2]
        assert page.count("<script") == pages.asset(template).count("<script"), path
        assert page.count("</script") == pages.asset(template).count("</script"), path
        assert "<img src=x" not in page and "<b>1</b>" not in page, path
        assert page.count(":root{--mono") == 1, path  # {{CSS}} in memory is not filled in
    payload = _data(served("/p/alpha")[2])
    assert payload["events"][0]["text"] == HOSTILE + " {{DATA}} {{CSS}}"  # survives as data
    assert payload["events"][1]["text"] == "line separator"
    assert payload["issues"][0]["id"] == "<b>1</b>"


def test_scripts_put_memory_text_through_the_escaper():
    """innerHTML is fed only escaped memory text: E(...) wraps every field."""
    raw = re.compile(r"\+(e|x|f|p|D|v|s|ses|by|c|d|t)\.(text|title|path|loc|more|name|end_text|id|issue|purpose|label)\+")
    assert {"common.js", "index.js", "project.js", "util.js", "markdown.js", "simple/core.js"} <= set(scripts())
    for name in scripts():
        script = pages.asset(name)
        assert not raw.findall(script), name
    assert "'<div class=\"ev-x\">'+E(e.text)+'</div>'" in pages.asset("project.js")


# ── keys on the list of projects ────────────────────────────────────────


def _list_keydown() -> str:
    """The list page's keydown handler, as written in index.js."""
    script = pages.asset("index.js")
    start = script.index("document.addEventListener('keydown'")
    return script[start:script.index("\n});", start)]


def test_o_or_enter_opens_the_selected_project():
    """Also checked in headless Edge with real clicks and key presses: a
    project picked by click or arrows opens on o or Enter, even right after
    a click on a button; Tab to a button and Enter presses that button; o
    typed in the filter stays text."""
    handler = _list_keydown()
    assert "else if(e.key==='Enter'||e.key==='o'){e.preventDefault();openProject();}" in handler
    script = pages.asset("index.js")
    assert "function openProject(){var p=P[sel];if(p&&p.href&&visible().indexOf(sel)>=0)location.href=p.href;}" in script


def test_keys_leave_text_boxes_alone():
    handler = _list_keydown()
    assert "tag==='INPUT'||tag==='TEXTAREA'||tag==='SELECT'||!!(t&&t.isContentEditable)" in pages.asset("index.js")
    text_box = handler.index("if(typing(t)){")
    assert text_box < handler.index("openProject()")
    assert handler.index("return;}", text_box) < handler.index("openProject()")  # a text box returns first


def test_enter_on_a_button_is_kept_only_when_tab_reached_it():
    """Clicking a filter chip leaves focus on it; Enter then opens the
    project instead of toggling the chip again. Tab to it, and Enter is the
    button's own."""
    handler = _list_keydown()
    script = pages.asset("index.js")
    assert "document.addEventListener('pointerdown',function(){clicked=true;},true);" in script
    assert "if(e.key==='Tab')clicked=false;" in handler
    assert "if((tag==='BUTTON'||tag==='A')&&(e.key===' '||(e.key==='Enter'&&!clicked)))return;" in handler


def test_the_open_key_is_shown_where_people_look():
    script = pages.asset("index.js")
    assert 'aria-keyshortcuts="o Enter"' in script and "open ↗<kbd>o</kbd></a>" in script
    assert "o or enter open" in pages.asset("index.html")  # the footer's list of keys


def test_the_other_list_keys_still_work():
    handler = _list_keydown()
    for key in ("'/'", "'ArrowDown'||e.key==='j'", "'ArrowUp'||e.key==='k'", "'r'", "'t'", "'Escape'"):
        assert f"e.key==={key}" in handler, key
    project = pages.asset("project.js")
    for key in ("e.key==='Escape'", "e.key==='['||e.key===']'"):
        assert key in project, key


def test_the_list_remembers_the_selected_project_by_id():
    script = pages.asset("index.js")
    assert "history.replaceState(null,'','#'+encodeURIComponent(P[i].id||P[i].name))" in script
    assert "function backHref(){return '/#'+encodeURIComponent(D.id||D.name);}" in pages.asset("project.js")


def test_project_name_is_escaped_in_the_page_title(tmp_path, served):
    _make(tmp_path, "R&D", [_event(1)])
    page = served("/p/r-d")[2]
    assert "<title>R&amp;D · HiveMind</title>" in page
    built = pages.project_page({"name": "<b>x</b>"}, "n0nce")
    assert "<b>x</b>" not in built and "&lt;b&gt;x&lt;/b&gt;" in built


def test_message_page_escapes_its_text():
    page = pages.message_page("<script>a()</script>", "<img src=x>", "n0nce")
    assert "<script>a()" not in page and "<img src=x>" not in page
    assert "&lt;script&gt;" in page


def test_json_for_script_escapes_tag_characters():
    payload = pages.json_for_script({"s": "</script><script>alert(1)</script>", "u": "a b"})
    assert "<" not in payload and ">" not in payload and " " not in payload
    assert json.loads(payload) == {"s": "</script><script>alert(1)</script>", "u": "a b"}


_URL = re.compile(r"https?://[^\s\"'<>)\]]+", re.I)
_NETWORK_APIS = ("fetch(", "XMLHttpRequest", "WebSocket", "EventSource", "sendBeacon", "importScripts", "import(")


def test_nothing_is_loaded_from_the_network(tmp_path, served):
    _make(tmp_path, "alpha", [_event(1, "decision")])
    texts = asset_texts()
    assert "simple/core.js" in texts  # the simple view's files are checked too
    texts.update({path: served(path)[2] for path in ("/", "/p/alpha", "/p/nope", "/?view=simple", "/p/alpha?view=simple")})
    for name, text in texts.items():
        # The tab icon's SVG namespace is a name the browser never fetches.
        named = text.replace('xmlns="http://www.w3.org/2000/svg"', "")
        stray = [u for u in _URL.findall(named) if not u.startswith("http://127.0.0.1")]
        assert stray == [], name
        # The project page's one request goes back to the server that sent it
        # (a relative /api/ address; its policy allows nothing else).
        if name in ("project.js", "/p/alpha"):
            assert text.count("fetch(") == 1 and "fetch(API+action," in text, name
            assert "var WRITE=D.write||'',API='/api'+(D.href||'')+'/';" in text, name
            text = text.replace("fetch(API+action,", "")
        # The main page's one request, a scratch session moved into a project,
        # goes back to the same server too.
        if name in ("index.js", "/"):
            assert text.count("fetch(") == 1 and "fetch('/api/scratch/'+encodeURIComponent(" in text, name
            text = text.replace("fetch('/api/scratch/'+encodeURIComponent(", "")
        # The simple view's pages send everything through UI.post, one POST
        # back to this same server (its relative addresses are built in
        # UI.send and on the home page).
        if name in ("simple/core.js", "/?view=simple", "/p/alpha?view=simple"):
            assert text.count("fetch(") == 1 and "fetch(url,{method:'POST',credentials:'same-origin'," in text, name
            text = text.replace("fetch(url,", "")
        assert not [api for api in _NETWORK_APIS if api in text], name
        assert "@import" not in text and "url(" not in text, name
        # The one <link> is the tab icon, and its address is inline data.
        for link in re.findall(r"<link\b[^>]*>", text):
            assert re.search(r'\bhref="(?:\{\{FAVICON\}\}|data:image/svg\+xml;base64,)', link), (name, link)
        assert not re.search(r"<(script|img|iframe)[^>]*\ssrc=", text), name


def test_inlined_assets_cannot_close_their_own_tags():
    for name, text in asset_texts().items():
        if name.endswith(".js"):
            assert "</script" not in text.lower(), name
        if name.endswith(".css"):
            assert "</style" not in text.lower(), name


def test_every_script_carries_this_responses_nonce(tmp_path, served):
    _make(tmp_path, "alpha", [_event(1)])
    nonces = set()
    for path in ("/", "/p/alpha"):
        _, headers, page = served(path)
        nonce = re.search(r"script-src 'nonce-([^']+)'", headers["Content-Security-Policy"]).group(1)
        tags = re.findall(r"<script[^>]*>", page)
        assert tags and all(f'nonce="{nonce}"' in tag for tag in tags), path
        nonces.add(nonce)
    assert len(nonces) == 2  # a fresh one for every response


def test_security_headers_on_every_answer(tmp_path, served):
    _make(tmp_path, "alpha", [_event(1)])
    for path in ("/", "/p/alpha", "/p/nope"):
        _, headers, _ = served(path)
        csp = headers["Content-Security-Policy"]
        assert "default-src 'none'" in csp and "frame-ancestors 'none'" in csp, path
        assert "connect-src 'self';" in csp, path  # requests only to this same server
        assert "http" not in csp, path
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["X-Frame-Options"] == "DENY"
        assert headers["Referrer-Policy"] == "no-referrer"
        assert headers["Cache-Control"] == "no-store"


def test_other_host_names_get_nothing(tmp_path, served):
    """A site that points its own name at 127.0.0.1 cannot read memory."""
    _make(tmp_path, "alpha", [_event(1, summary="private detail")])
    for host in ("evil.example", f"evil.example:{served.port}", "127.0.0.1.evil.example"):
        status, _, page = served("/p/alpha", host=host)
        assert status == 403
        assert "private detail" not in page and "var DATA" not in page and "alpha" not in page
    assert served("/p/alpha", host=f"localhost:{served.port}")[0] == 200


@pytest.mark.parametrize("host, local", [
    ("127.0.0.1:8787", True), ("localhost", True), ("LOCALHOST:1", True), ("127.0.0.1", True),
    ("evil.example", False), ("127.0.0.1:abc", False), ("", False), (None, False),
    ("[::1]:8787", False), ("localhost.evil.example", False),
])
def test_host_is_local(host, local):
    assert host_is_local(host) is local


def test_pages_only_read_and_changes_need_the_pages_secret(tmp_path, served):
    """Reading is GET and HEAD. A change is a POST to /api/, and without the
    secret the page carries it is refused (tests/test_dashboard_edit.py has
    the rest)."""
    _make(tmp_path, "alpha", [_event(1)])
    for method in ("PUT", "DELETE", "PATCH", "OPTIONS"):
        assert served("/p/alpha", method=method)[0] == 501, method
    assert served("/p/alpha", method="POST")[0] == 403
    assert served("/api/p/alpha/forget", method="POST")[0] == 403
    status, _, body = served("/p/alpha", method="HEAD")
    assert status == 200 and body == ""


def _snapshot(*folders: Path) -> dict[str, tuple[int, str]]:
    out = {}
    for folder in folders:
        for dirpath, _, names in os.walk(folder):
            for name in names:
                path = Path(dirpath) / name
                out[str(path)] = (path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
    return out


def test_serving_changes_nothing_on_disk(tmp_path, served):
    proj = _make(tmp_path, "alpha", [_event(1, "issue", issue_id="0001", location="src/a.py:3")],
                 files={"src/a.py": "x = 1\n"})
    (proj / ".hivemind" / "plan.md").write_text("- [ ] next\n", encoding="utf-8")
    home = Path(os.environ["HIVEMIND_HOME"])
    before = _snapshot(proj, home)
    for path in ("/", "/p/alpha", "/p/nope"):
        served(path)
    served("/p/alpha", method="HEAD")
    assert _snapshot(proj, home) == before


# ── what the page shows: files, issues, decisions, map ──────────────────

def _resolve(root: Path, location: str) -> str | None:
    return data._FileResolver(root).location(location)


def _touch(root: Path, rel: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# fixture\n", encoding="utf-8")


def test_location_names_a_file_with_or_without_a_line(tmp_path):
    _touch(tmp_path, "src/kit/importers/neutral.py")
    assert _resolve(tmp_path, "src/kit/importers/neutral.py") == "src/kit/importers/neutral.py"
    assert _resolve(tmp_path, "src/kit/importers/neutral.py:42") == "src/kit/importers/neutral.py"
    assert _resolve(tmp_path, "src/kit/importers/neutral.py:42:7") == "src/kit/importers/neutral.py"


def test_location_with_windows_separators_and_absolute_paths(tmp_path):
    _touch(tmp_path, "src/hivemind/cli.py")
    assert _resolve(tmp_path, r".\src\hivemind\cli.py") == "src/hivemind/cli.py"
    assert _resolve(tmp_path, str(tmp_path / "src" / "hivemind" / "cli.py") + ":9") == "src/hivemind/cli.py"


def test_location_naming_a_folder_reads_as_that_folder(tmp_path):
    (tmp_path / "tests").mkdir()
    assert _resolve(tmp_path, "tests") == "tests/"


def test_descriptive_locations_are_not_files(tmp_path):
    for text in ("HiveMind pre-commit hook", "docs current-state", "deploy pipeline", "docs/current-state"):
        assert _resolve(tmp_path, text) is None, text


def test_location_with_trailing_words_names_its_file(tmp_path):
    assert _resolve(tmp_path, "src/a.ts:12 (and the loader)") == "src/a.ts"
    assert _resolve(tmp_path, "src/a.ts, src/b.ts") == "src/a.ts"


def test_memory_folder_paths_are_not_project_files(tmp_path):
    event = Event(id="m1", type="note", summary="s", files=[".hivemind/events.jsonl", ".projectmem/x.md", "src/real.py"])
    assert data._FileResolver(tmp_path).event_files(event) == ["src/real.py"]


def test_same_file_in_files_and_location_counts_once(tmp_path):
    _make(tmp_path, "alpha", [
        _event(1, "attempt", outcome="failed", summary="twice", location="src/hm/viz.py:10",
               files=[r"src\hm\viz.py", r".\src\hm\viz.py", "src/hm/viz.py"]),
    ], files={"src/hm/viz.py": "x = 1\n"})
    files = data.project_payload("alpha")["files"]
    assert [(f["path"], f["n"], f["failed"]) for f in files] == [("src/hm/viz.py", 1, 1)]


def test_files_carry_their_history_and_trouble(tmp_path):
    _make(tmp_path, "alpha", [
        _event(1, "issue", issue_id="0001", location="src/sync.py:88"),
        _event(2, "attempt", issue_id="0001", outcome="failed", location="src/sync.py"),
        _event(3, "attempt", issue_id="0001", outcome="failed", location="src/sync.py:90"),
        _event(4, "attempt", issue_id="0001", outcome="worked", location="src/sync.py"),
        _event(5, "fix", issue_id="0001", files=["README.md", "src/sync.py"]),
        _event(6, "note", location="deploy pipeline"),
    ], files={"src/sync.py": "x = 1\n"})
    files = {f["path"]: f for f in data.project_payload("alpha")["files"]}
    assert set(files) == {"src/sync.py", "README.md"}  # explicit files count even if missing
    sync = files["src/sync.py"]
    assert (sync["n"], sync["failed"], sync["friction"]) == (5, 2, 4)
    assert sync["c"] == {"issue": 1, "attempt": 3, "fix": 1}
    assert sync["last"] == "2026-06-06T10:00:00Z"


def test_issues_group_their_attempts_and_fix(tmp_path):
    _make(tmp_path, "alpha", [
        _event(1, "issue", issue_id="0001", summary="sync drops a week", location="src/sync.py"),
        _event(2, "attempt", issue_id="0001", outcome="failed"),
        _event(3, "attempt", issue_id="0001", outcome="failed"),
        _event(4, "fix", issue_id="0001"),
        _event(5, "issue", issue_id="0002", summary="report totals differ"),
    ])
    payload = data.project_payload("alpha")
    issues = {x["id"]: x for x in payload["issues"]}
    assert [x["id"] for x in payload["issues"]] == ["0002", "0001"]  # newest activity first
    assert issues["0001"]["status"] == "fixed" and issues["0001"]["title"] == "sync drops a week"
    assert (issues["0001"]["tried"], issues["0001"]["failed"]) == (2, 2)
    assert issues["0001"]["loc"] == "src/sync.py"
    assert [payload["events"][i]["type"] for i in issues["0001"]["events"]] == ["issue", "attempt", "attempt", "fix"]
    assert issues["0002"]["status"] == "open" and payload["counts"]["open"] == 1


def test_a_replaced_decision_points_at_its_replacement(tmp_path):
    _make(tmp_path, "alpha", [
        {"id": "d1", "type": "decision", "summary": "use daily", "timestamp": "2026-06-01T10:00:00Z"},
        {"id": "d2", "type": "decision", "summary": "use weekly", "timestamp": "2026-06-02T10:00:00Z", "supersedes": "d1"},
    ])
    payload = data.project_payload("alpha")
    first, second = payload["events"]
    assert first["by"] == "d2" and "by" not in second
    assert payload["counts"]["decisions"] == 1 and payload["counts"]["decision"] == 2


def test_map_files_and_imports_come_from_the_code_map(tmp_path):
    from hivemind import code_map

    proj = _make(tmp_path, "alpha", [_event(1)])
    (proj / "src").mkdir()
    (proj / "src" / "a.py").write_text("import b\nimport c\n", encoding="utf-8")
    (proj / "src" / "b.py").write_text("def f():\n    pass\n", encoding="utf-8")
    (proj / "src" / "c.py").write_text("import c\n", encoding="utf-8")
    (proj / ".hivemind" / "purpose.md").write_text("# Purpose\n\nSells shoes.\n", encoding="utf-8")

    assert data.project_payload("alpha")["map"]["source"] is None  # no map yet: none built here
    assert not code_map.map_path(proj).exists()

    code_map.write(proj)
    found = data.project_payload("alpha")["map"]
    assert found["source"] == "structure"
    assert found["files"] == ["src/a.py", "src/b.py", "src/c.py"]
    assert sorted(found["links"]) == [[0, 1], [0, 2]]  # c importing itself is no link
    assert found["overview"].startswith("Code map of alpha:")
    assert found["text"] == "# Purpose\n\nSells shoes.\n"  # the purpose, for "About this project"


def test_the_newest_events_are_kept_when_there_are_too_many(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "EVENTS_LIMIT", 5)
    _make(tmp_path, "alpha", [_event(n) for n in range(8)])
    payload = data.project_payload("alpha")
    assert [e["text"] for e in payload["events"]] == [f"event {n}" for n in range(3, 8)]
    assert payload["counts"]["events"] == 8 and payload["counts"]["shown"] == 5
    assert [e["i"] for e in payload["events"]] == list(range(5))


# ── `hm visualize` is gone ──────────────────────────────────────────────

def test_visualize_command_is_gone():
    result = CliRunner().invoke(app, ["visualize"])
    assert result.exit_code != 0
    assert importlib.util.find_spec("hivemind.commands.visualize") is None


def test_init_deletes_a_page_visualize_left_behind(tmp_path):
    proj = tmp_path / "alpha"
    (proj / ".hivemind").mkdir(parents=True)
    (proj / ".hivemind" / "viz.html").write_text("<html>old</html>", encoding="utf-8")
    (proj / ".hivemind" / "plan.md").write_text("- [ ] keep me\n", encoding="utf-8")
    initialize(proj)
    assert not (proj / ".hivemind" / "viz.html").exists()
    assert (proj / ".hivemind" / "plan.md").read_text(encoding="utf-8") == "- [ ] keep me\n"


# ── layout: the whole window, more side by side as it widens ────────────

def _css_rules() -> list[tuple[list[str], str]]:
    """(selectors, declarations) for every rule, media queries included."""
    css = re.sub(r"/\*.*?\*/", "", pages.asset("dashboard.css"), flags=re.S)
    return [([s.strip() for s in sel.split(",")], body) for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)]


def _rule(selector: str) -> str:
    bodies = [body for sels, body in _css_rules() if selector in sels]
    assert bodies, selector
    return ";".join(bodies)


CONTAINERS = {"html", "body", ".wrap", ".main", ".main.split", "#view", ".board", ".pair", ".grid2",
              ".cols", ".kpis", ".kpis.pk", ".tabs", ".panel", ".top", ".hero", ".foot", ".detail"}


def test_no_container_caps_the_page_width():
    for sels, body in _css_rules():
        for sel in sels:
            if sel in CONTAINERS:
                assert "max-width" not in body, sel
    assert "auto" not in _rule(".wrap")  # no centred column
    for template in ("index.html", "project.html"):
        assert "max-width" not in pages.asset(template)


def test_panels_reflow_with_auto_fit_grids():
    for selector in (".board", ".pair", "#detail>.d-body"):
        assert "repeat(auto-fit,minmax(" in _rule(selector), selector
    for selector in (".tlcols", ".kn-items", ".md.flow"):
        assert re.search(r"columns:\d+ \d+px", _rule(selector)), selector


def test_long_text_caps_its_own_line_length():
    for selector in (".ev-x", ".k-x", ".lastw", ".md p", ".md li", ".warnbox"):
        assert "max-width:110ch" in _rule(selector), selector


def _min_px(selector: str) -> int:
    return int(re.search(r"minmax\(min\(100%,(\d+)px\)", _rule(selector)).group(1))


@pytest.mark.parametrize("window, cards, timeline", [
    (900, 1, 1), (1280, 2, 2), (1920, 4, 3), (2560, 4, 3), (3440, 4, 3),
])
def test_what_the_grid_rules_give_at_common_window_widths(window, cards, timeline):
    """Overview cards and timeline columns across, worked out from the CSS
    numbers the way the browser does (a 15px scrollbar taken off). The pages
    were also checked in Edge at these widths."""
    assert "padding:18px clamp(16px,2vw,32px) 26px" in _rule(".wrap")
    viewport = window - 15
    content = viewport - 2 * min(32, max(16, 0.02 * viewport))
    gap = 16

    def tracks(width: float, minimum: int, items: int, gap: int = gap) -> int:
        return max(1, min(items, int((width + gap) // (minimum + gap))))

    board = tracks(content, _min_px(".board"), 2)
    pair = tracks((content - (board - 1) * gap) / board, _min_px(".pair"), 2)
    assert board * pair == cards
    count, width = map(int, re.search(r"columns:(\d+) (\d+)px", _rule(".tlcols")).groups())
    column_gap = int(re.search(r"column-gap:(\d+)px", _rule(".tlcols")).group(1))
    assert tracks(content - 2 - 36, width, count, column_gap) == timeline  # panel border and padding
