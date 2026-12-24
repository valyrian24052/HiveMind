"""Changing memory from a project's dashboard page, and the review tab.

The page edits, adds and removes decisions and notes, closes issues, marks
one decision as replaced by another and shows what `hm review` finds. Each
change is a POST to the local server, which must come from the page itself:
these tests cover that check, what each change does to the log, and the
plan's three lanes (worked out by the page's own script, run in Node).

The HIVEMIND_HOME registry is isolated per test by conftest.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from hivemind.dashboard import actions, pages
from hivemind.dashboard.actions import ActionError
from hivemind.dashboard.server import MAX_BODY, TOKEN_HEADER, make_server
from hivemind.storage import initialize, read_events


def _ts(days_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat().replace("+00:00", "Z")


def _make(root: Path, name: str, events: list[dict]) -> Path:
    proj = root / name
    proj.mkdir()
    initialize(proj)
    (proj / ".hivemind" / "events.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    return proj


def _ev(event_id: str, type_: str, summary: str, days: float = 1, **extra) -> dict:
    return {"id": event_id, "type": type_, "summary": summary, "timestamp": _ts(days), **extra}


def _by_id(proj: Path) -> dict:
    return {e.id: e for e in read_events(proj)}


@pytest.fixture
def served():
    """The dashboard on a free port; yields post(path, body, **headers) and get(path)."""
    server = make_server(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    origin = f"http://127.0.0.1:{port}"

    def call(method: str, path: str, body: bytes | None, headers: dict) -> tuple[int, dict | str]:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            text = response.read().decode("utf-8")
            kind = response.getheader("Content-Type", "")
            return response.status, json.loads(text) if kind.startswith("application/json") else text
        finally:
            connection.close()

    def post(path: str, body=None, raw: bytes | None = None, **headers):
        sent = {"Content-Type": "application/json", "Origin": origin, TOKEN_HEADER: server.token,
                "Sec-Fetch-Site": "same-origin"}
        for key, value in headers.items():
            key = key.replace("_", "-")
            if value is None:
                sent.pop(key, None)
            else:
                sent[key] = value
        data = raw if raw is not None else json.dumps(body or {}).encode("utf-8")
        return call("POST", path, data, sent)

    post.get = lambda path: call("GET", path, None, {})
    post.server = server
    post.origin = origin
    yield post
    server.shutdown()
    server.server_close()


# ── only the page itself can make a change ──────────────────────────────

def test_the_page_carries_this_runs_secret(tmp_path, served):
    _make(tmp_path, "alpha", [_ev("d1", "decision", "use sqlite")])
    status, page = served.get("/p/alpha")
    assert status == 200
    data = json.loads(re.search(r"^var DATA=(.*);$", page, re.M).group(1))
    assert data["write"] == served.server.token
    assert len(served.server.token) >= 40
    assert make_server(0).token != served.server.token  # new for every run


def test_a_change_from_the_page_is_made(tmp_path, served):
    proj = _make(tmp_path, "alpha", [])
    status, answer = served("/api/p/alpha/add", {"type": "decision", "text": "keep the queue local"})
    assert (status, answer["ok"]) == (200, True), answer
    assert [e.summary for e in read_events(proj)] == ["keep the queue local"]


@pytest.mark.parametrize("headers, status, says", [
    ({TOKEN_HEADER: None}, 403, "earlier run"),
    ({TOKEN_HEADER: "a-guess"}, 403, "earlier run"),
    ({"Origin": None}, 403, "own pages"),
    ({"Origin": "https://evil.example"}, 403, "own pages"),
    ({"Origin": "null"}, 403, "own pages"),
    ({"Sec-Fetch-Site": "cross-site"}, 403, "own pages"),
    ({"Host": "evil.example"}, 403, "this computer"),
    ({"Content-Type": "text/plain"}, 415, "JSON"),
    ({"Content-Type": "application/x-www-form-urlencoded"}, 415, "JSON"),
])
def test_a_change_from_anywhere_else_is_refused(tmp_path, served, headers, status, says):
    proj = _make(tmp_path, "alpha", [_ev("d1", "decision", "use sqlite")])
    before = (proj / ".hivemind" / "events.jsonl").read_bytes()
    got, answer = served("/api/p/alpha/forget", {"ids": ["d1"]}, **headers)
    assert got == status and answer["ok"] is False and says in answer["error"]
    assert (proj / ".hivemind" / "events.jsonl").read_bytes() == before


def test_localhost_is_this_server_too(tmp_path, served):
    _make(tmp_path, "alpha", [])
    port = served.server.server_address[1]
    status, _ = served("/api/p/alpha/add", {"type": "note", "text": "x"},
                       Origin=f"http://localhost:{port}", Host=f"localhost:{port}")
    assert status == 200


def test_bad_requests_change_nothing(tmp_path, served):
    proj = _make(tmp_path, "alpha", [_ev("d1", "decision", "use sqlite")])
    before = (proj / ".hivemind" / "events.jsonl").read_bytes()
    assert served("/api/p/alpha/forget", raw=b"not json")[0] == 400
    assert served("/api/p/alpha/forget", raw=b"[1, 2]")[0] == 400
    assert served("/api/p/alpha/forget", raw=b"x" * (MAX_BODY + 1))[0] == 413
    assert served("/api/p/nope/forget", {"ids": ["d1"]})[0] == 404
    assert served("/api/p/alpha/delete-everything", {})[0] == 404
    assert served("/api/p/alpha", {})[0] == 404
    assert served.get("/api/p/alpha/review")[0] == 404  # GET reads pages only
    assert (proj / ".hivemind" / "events.jsonl").read_bytes() == before


def test_each_change_is_listed_in_the_terminal(tmp_path, served, capsys):
    _make(tmp_path, "alpha", [])
    served("/api/p/alpha/add", {"type": "note", "text": "the port is 8787"})
    assert "  alpha: Note added." in capsys.readouterr().out


# ── what each change does ───────────────────────────────────────────────

def test_add_a_decision_a_note_and_a_replacement(tmp_path):
    proj = _make(tmp_path, "alpha", [_ev("d1", "decision", "use sqlite"), _ev("n1", "note", "a note")])
    actions.run(proj, "add", {"type": "decision", "text": "use postgres", "location": "db/", "supersedes": "d1"})
    actions.run(proj, "add", {"type": "note", "text": "  the port is 8787  "})
    events = read_events(proj)
    new = next(e for e in events if e.summary == "use postgres")
    assert (new.supersedes, new.location) == ("d1", "db/")
    assert any(e.type == "note" and e.summary == "the port is 8787" for e in events)
    with pytest.raises(ActionError, match="only a decision"):
        actions.run(proj, "add", {"type": "decision", "text": "x", "supersedes": "n1"})
    with pytest.raises(ActionError, match="already replaced"):
        actions.run(proj, "add", {"type": "decision", "text": "x", "supersedes": "d1"})
    with pytest.raises(ActionError, match="decision or a note"):
        actions.run(proj, "add", {"type": "issue", "text": "x"})
    with pytest.raises(ActionError, match="text first"):
        actions.run(proj, "add", {"type": "note", "text": "   "})
    with pytest.raises(ActionError, match="under"):
        actions.run(proj, "add", {"type": "note", "text": "x" * (actions.TEXT_LIMIT + 1)})


def test_edit_keeps_the_id_and_time_and_scrubs_secrets(tmp_path):
    proj = _make(tmp_path, "alpha", [_ev("d1", "decision", "use sqlite", days=5)])
    before = _by_id(proj)["d1"]
    fake_key = "AKIA" + "ABCDEFGHIJKLMNOP"  # Synthetic redaction fixture.
    answer = actions.run(proj, "edit", {"id": "d1", "text": f"use sqlite, key {fake_key}"})
    after = _by_id(proj)["d1"]
    assert answer["message"].startswith("Saved, with 1 secret")
    assert fake_key not in after.summary and after.summary.startswith("use sqlite")
    assert (after.timestamp, after.type) == (before.timestamp, "decision") and after.edited_at
    assert actions.run(proj, "edit", {"id": "d1", "text": after.summary})["message"].startswith("Nothing changed")


def test_edit_can_keep_the_old_wording_as_a_replaced_decision(tmp_path):
    proj = _make(tmp_path, "alpha", [_ev("d1", "decision", "use sqlite", location="db/")])
    actions.run(proj, "edit", {"id": "d1", "text": "use postgres", "keep_old": True})
    events = read_events(proj)
    assert _by_id(proj)["d1"].summary == "use sqlite"  # the old wording stays, replaced
    new = events[-1]
    assert (new.type, new.summary, new.supersedes, new.location) == ("decision", "use postgres", "d1", "db/")


def test_the_page_gets_what_it_edits_whole_and_an_edit_never_saves_a_shortened_copy(tmp_path):
    from hivemind.dashboard.data import TEXT_CHARS, _event_row

    long_note = "n" * 2500                       # longer than an issue shows, within what may be saved
    too_long = "d" * (actions.TEXT_LIMIT + 500)  # written with the CLI: more than the page may save
    proj = _make(tmp_path, "alpha", [_ev("n1", "note", long_note), _ev("d1", "decision", too_long),
                                     _ev("i1", "issue", "i" * 2500, issue_id="0001")])
    rows = {e.id: _event_row(i, e, {}, []) for i, e in enumerate(read_events(proj))}
    assert rows["n1"]["text"] == long_note and "cut" not in rows["n1"]
    assert rows["d1"]["text"] == too_long[:actions.TEXT_LIMIT] and rows["d1"]["cut"] is True
    assert len(rows["i1"]["text"]) == TEXT_CHARS and rows["i1"]["cut"] is True
    # an edit in place would save the start only: refused, and nothing changes
    with pytest.raises(ActionError, match="cut it short"):
        actions.run(proj, "edit", {"id": "d1", "text": rows["d1"]["text"][:-10] + " edited"})
    assert _by_id(proj)["d1"].summary == too_long
    # a new decision that replaces it keeps the long one whole, as replaced
    actions.run(proj, "edit", {"id": "d1", "text": "a shorter decision", "keep_old": True})
    assert _by_id(proj)["d1"].summary == too_long
    # the page had all of the long note, so it edits as usual
    actions.run(proj, "edit", {"id": "n1", "text": long_note + " and more"})
    assert _by_id(proj)["n1"].summary == long_note + " and more"


def test_edit_and_remove_only_decisions_and_notes(tmp_path):
    proj = _make(tmp_path, "alpha", [_ev("i1", "issue", "login fails", issue_id="0001"), _ev("n1", "note", "x")])
    with pytest.raises(ActionError, match="hm edit"):
        actions.run(proj, "edit", {"id": "i1", "text": "changed"})
    with pytest.raises(ActionError, match="hm forget"):
        actions.run(proj, "forget", {"ids": ["n1", "i1"]})
    with pytest.raises(ActionError, match="not in this project") as gone:
        actions.run(proj, "edit", {"id": "n", "text": "a prefix is not an id"})
    assert gone.value.status == 409
    assert set(_by_id(proj)) == {"i1", "n1"}  # a refused batch removes nothing


def test_forget_removes_entries_and_says_what_comes_back(tmp_path):
    proj = _make(tmp_path, "alpha", [
        _ev("d1", "decision", "use sqlite", days=3),
        _ev("d2", "decision", "use postgres", days=2, supersedes="d1"),
        _ev("n1", "note", "a stray note", days=1),
    ])
    answer = actions.run(proj, "forget", {"ids": ["d2", "n1"]})
    assert answer["message"] == "Removed 2 entries. 1 decision they replaced is in force again."
    assert set(_by_id(proj)) == {"d1"}
    with pytest.raises(ActionError, match="Select at least one"):
        actions.run(proj, "forget", {"ids": []})


def test_close_issues_with_one_reason(tmp_path):
    proj = _make(tmp_path, "alpha", [
        _ev("i1", "issue", "login fails", issue_id="0001"),
        _ev("i2", "issue", "login broken", issue_id="0002"),
        _ev("i3", "issue", "old one", issue_id="0003"), _ev("f3", "fix", "done", issue_id="0003"),
    ])
    assert actions.run(proj, "close", {"issues": ["0002", "1"], "text": "Duplicate of #0003"})["message"] == "Closed #0002, #0001."
    fixes = [(e.issue_id, e.summary) for e in read_events(proj) if e.type == "fix"]
    assert ("0002", "Duplicate of #0003") in fixes and ("0001", "Duplicate of #0003") in fixes
    with pytest.raises(ActionError, match="not open"):
        actions.run(proj, "close", {"issues": ["0003"], "text": "again"})


def test_retire_marks_the_older_decision_replaced_by_the_newer(tmp_path):
    proj = _make(tmp_path, "alpha", [
        _ev("d1", "decision", "use sqlite", days=3),
        _ev("d2", "decision", "use postgres", days=2),
        _ev("n1", "note", "a note"),
    ])
    actions.run(proj, "retire", {"id": "d1", "by": "d2"})
    d2 = _by_id(proj)["d2"]
    assert (d2.supersedes, d2.summary) == ("d1", "use postgres") and d2.edited_at
    summary = (proj / ".hivemind" / "summary.md").read_text(encoding="utf-8")
    assert "use postgres" in summary and "use sqlite" not in summary


@pytest.mark.parametrize("old, by, says", [
    ("d1", "d1", "itself"),
    ("n1", "d2", "not a decision"),
    ("d0", "d2", "already replaced"),   # d1 already replaces d0
    ("d2", "d1", "already replaces"),   # d1 already points at d0
    ("d1", "d3", "cannot replace it"),  # d3 is d1's own ancestor: a loop
])
def test_retire_refuses_what_would_not_make_sense(tmp_path, old, by, says):
    proj = _make(tmp_path, "alpha", [
        _ev("d3", "decision", "first", days=5),
        _ev("d0", "decision", "second", days=4, supersedes="d3"),
        _ev("d1", "decision", "third", days=3, supersedes="d0"),
        _ev("d2", "decision", "other", days=2),
        _ev("n1", "note", "a note"),
    ])
    before = (proj / ".hivemind" / "events.jsonl").read_bytes()
    with pytest.raises(ActionError, match=says):
        actions.run(proj, "retire", {"id": old, "by": by})
    assert (proj / ".hivemind" / "events.jsonl").read_bytes() == before


# ── the review tab ──────────────────────────────────────────────────────

def test_review_names_its_entries_and_ticks_the_suggestion(tmp_path):
    proj = _make(tmp_path, "alpha", [
        _ev("n1", "note", "bcrypt truncates passwords longer than 72 bytes", days=40),
        _ev("n2", "note", "gotcha: bcrypt truncates passwords longer than 72 bytes", days=2),
        _ev("i1", "issue", "login double submit", days=20, issue_id="0001"),
        _ev("i2", "issue", "double submit on the login form", days=2, issue_id="0002"),
    ])
    answer = actions.run(proj, "review", {})
    repeats = [f for f in answer["findings"] if f["kind"] == "repeat"]
    notes = next(f for f in repeats if "n1" in f["ids"])
    assert (notes["keep"], notes["act"]) == ("n2", ["n1"])
    issues = next(f for f in repeats if "0001" in f["ids"])
    assert (issues["keep"], issues["act"]) == ("0001", ["0002"])
    assert answer["entries"]["n1"]["text"].startswith("bcrypt") and answer["entries"]["n1"]["type"] == "note"
    assert answer["issues"]["0002"]["status"] == "open"
    assert not any(f["headline"].endswith(":") for f in answer["findings"])


def test_review_is_reused_until_the_log_changes(tmp_path, monkeypatch):
    proj = _make(tmp_path, "alpha", [_ev("n1", "note", "one")])
    calls = []
    from hivemind import review as reviewer

    original = reviewer.review
    monkeypatch.setattr(reviewer, "review", lambda *a, **k: calls.append(1) or original(*a, **k))
    actions.run(proj, "review", {})
    actions.run(proj, "review", {})
    assert len(calls) == 1
    actions.run(proj, "review", {"fresh": True})
    assert len(calls) == 2
    actions.run(proj, "add", {"type": "note", "text": "two"})
    actions.run(proj, "review", {})
    assert len(calls) == 3


def test_review_and_writes_need_the_secret_too(tmp_path, served):
    _make(tmp_path, "alpha", [_ev("n1", "note", "one")])
    assert served("/api/p/alpha/review", {}, **{TOKEN_HEADER: None})[0] == 403
    status, answer = served("/api/p/alpha/review", {})
    assert status == 200 and answer["findings"] == []


# ── the plan's three lanes, as the page's script lays them out ──────────

NODE = shutil.which("node")


def _lanes(plan: str):
    """planLanes(plan) from project.js, run in Node: the titles in each column."""
    script = pages.asset("project.js")
    start = script.index("var LANE_WORDS=")
    end = script.index("/* A plan without lane headings")
    program = script[start:end] + (
        "var r=planLanes(require('fs').readFileSync(0,'utf8'));"
        "process.stdout.write(JSON.stringify(r&&{pre:r.pre,cols:r.cols.map(function(c){"
        "return c.map(function(s){return s.title;});})}));"
    )
    done = subprocess.run([NODE, "-e", program], input=plan, capture_output=True, text=True,
                          encoding="utf-8", timeout=60, check=True)
    return json.loads(done.stdout)


@pytest.mark.skipif(NODE is None, reason="Node is not installed")
def test_the_plan_reads_in_three_lanes():
    plan = (
        "# A plan\n\n> intro\n\n"
        "## Now (code in `dev/`)\n- [x] done\n- [ ] doing\n"
        "## Next\n1. **Scratch memory**\n   - [ ] store\n"
        "## Ideas\n- something\n"
        "## Not planned (decided)\n- a thing\n"
        "## Shipped\n- [x] **wave 1**\n"
    )
    lanes = _lanes(plan)
    assert lanes["cols"] == [["Now (code in `dev/`)"], ["Next", "Ideas"], ["Shipped", "Not planned (decided)"]]
    assert lanes["pre"].strip() == "# A plan\n\n> intro"


@pytest.mark.skipif(NODE is None, reason="Node is not installed")
def test_plan_headings_that_name_no_lane_stay_with_their_neighbour():
    lanes = _lanes("## Goals\n- a\n## In progress\n- b\n## Backlog\n- c\n## Risks\n- d\n"
                   "```\n## Done\n```\n## Released\n- e\n")
    assert lanes["cols"] == [["Goals", "In progress"], ["Backlog", "Risks"], ["Released"]]


@pytest.mark.skipif(NODE is None, reason="Node is not installed")
def test_a_plan_written_another_way_keeps_its_flow():
    assert _lanes("## Tasks\n- [ ] a\n## Notes\n- b\n") is None
    assert _lanes("Just a few lines.\n- [ ] one\n") is None


# ── the page's own controls ─────────────────────────────────────────────

def test_the_review_tab_and_the_edit_controls_are_on_the_page():
    script = pages.asset("project.js")
    assert "['plan','Plan'],['review','Review']];" in script
    for act in ('data-act="edit"', 'data-act="remove"', 'data-act="add"', 'data-act="remove-yes"'):
        assert act in script, act
    for action in ("send('retire'", "send('close'", "send('forget'", "send(action,body)", "send('review'"):
        assert action in script, action
    # every change is sent with this run's secret, in its own header
    assert "'X-HiveMind-Token':WRITE" in script and TOKEN_HEADER == "X-HiveMind-Token"
    assert "1&ndash;8 views" in pages.asset("project.html")
    assert "writes nothing" not in pages.asset("project.html")


def test_serving_pages_still_changes_nothing(tmp_path, served):
    proj = _make(tmp_path, "alpha", [_ev("d1", "decision", "use sqlite")])

    def snapshot():
        return {p: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in (proj / ".hivemind").rglob("*") if p.is_file()}

    before = snapshot()
    for path in ("/", "/p/alpha", "/p/nope"):
        served.get(path)
    served("/api/p/alpha/review", {})
    assert snapshot() == before
    assert not list(Path(os.environ["HIVEMIND_HOME"]).glob("dashboard*"))


# ── the git tab ─────────────────────────────────────────────────────────

GIT = shutil.which("git")


def _git(repo: Path, *args: str) -> None:
    env = {**os.environ, "GIT_AUTHOR_NAME": "Ana", "GIT_AUTHOR_EMAIL": "ana@example.invalid",
           "GIT_COMMITTER_NAME": "Ana", "GIT_COMMITTER_EMAIL": "ana@example.invalid"}
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, stdin=subprocess.DEVNULL, env=env)


def _history(repo: Path) -> None:
    """main: one, two; feature branch off one with a commit; merged; a tag."""
    _git(repo, "init", "-q", "-b", "main")
    for name in ("one", "two"):
        (repo / f"{name}.txt").write_text(name, encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", f"add {name}")
    _git(repo, "checkout", "-q", "-b", "feature", "HEAD~1")
    (repo / "f.txt").write_text("f", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feature work", "-m", "It was needed:\n- for one\n- for two",
         "-m", "Co-Authored-By: Bot <bot@example.invalid>")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", "Merge feature", "feature")
    _git(repo, "tag", "v1", "HEAD~1")


def test_git_repos_are_the_projects_own_or_one_level_down(tmp_path):
    from hivemind.dashboard.data import git_repos

    own = tmp_path / "own"
    (own / ".git").mkdir(parents=True)
    assert git_repos(own) == [{"key": ".", "name": "own"}]
    inside = own / "sub" / "project"
    inside.mkdir(parents=True)
    assert git_repos(inside) == [{"key": ".", "name": "own (the repo it is in)"}]
    holder = tmp_path / "holder"
    for name in ("dev", "docs", ".hidden", "node_modules", "plain"):
        (holder / name).mkdir(parents=True)
    for name in ("dev", "docs", ".hidden", "node_modules"):
        (holder / name / ".git").mkdir()
    assert git_repos(holder) == [{"key": "dev", "name": "dev"}, {"key": "docs", "name": "docs"}]
    (tmp_path / "none").mkdir()
    assert git_repos(tmp_path / "none") == []


def test_git_repos_never_reach_the_home_folder(tmp_path, monkeypatch):
    from hivemind.dashboard.data import git_repos

    home = tmp_path / "home"
    (home / ".git").mkdir(parents=True)  # a home folder kept in git
    (home / "work").mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    assert git_repos(home / "work") == []
    assert git_repos(home) == [{"key": ".", "name": "home"}]


@pytest.mark.skipif(GIT is None, reason="git is not installed")
def test_the_git_tab_reads_commits_branches_and_tags(tmp_path):
    proj = _make(tmp_path, "alpha", [])
    _history(proj)
    answer = actions.run(proj, "git", {})
    commits = answer["commits"]
    assert [c["s"] for c in commits][0] == "Merge feature"
    assert {c["s"] for c in commits} == {"add one", "add two", "feature work", "Merge feature"}
    assert (answer["total"], answer["head"], answer["repo"]) == (4, "main", ".")
    merge = commits[0]
    assert len(merge["p"]) == 2 and ["head", "main"] in merge["r"] and merge["a"] == "Ana"
    assert any(["tag", "v1"] in c["r"] for c in commits)
    assert any(["branch", "feature"] in c["r"] for c in commits)
    assert "ana@example.invalid" not in json.dumps(answer)  # names only, never emails
    feature = next(c for c in commits if c["s"] == "feature work")
    assert feature["b"] == "It was needed:\n- for one\n- for two\n\nCo-Authored-By: Bot"  # the whole message
    assert "bot@example.invalid" not in json.dumps(answer)
    assert next(c for c in commits if c["s"] == "add one")["b"] == ""
    two = actions.run(proj, "git", {"limit": 2})
    assert (len(two["commits"]), two["total"]) == (2, 4)


@pytest.mark.skipif(GIT is None, reason="git is not installed")
def test_the_git_tab_reads_only_a_repo_it_listed(tmp_path):
    proj = _make(tmp_path, "alpha", [])
    (proj / "dev").mkdir()
    _git(proj / "dev", "init", "-q")
    assert actions.run(proj, "git", {"repo": "dev"})["commits"] == []  # no commit yet
    for key in ("..", "../alpha", ".", "dev/..", str(tmp_path), "C:\\", "/"):
        with pytest.raises(ActionError, match="not a git repository"):
            actions.run(proj, "git", {"repo": key})


@pytest.mark.skipif(NODE is None, reason="Node is not installed")
def test_the_graph_puts_a_branch_in_its_own_lane_and_merges_it_back():
    script = pages.asset("project.js")
    start = script.index("function gitLayout(cs){")
    end = script.index("function refBadge(")
    commits = [  # newest first, as git log --date-order gives them
        {"h": "m", "p": ["b", "f"]}, {"h": "f", "p": ["a"]}, {"h": "b", "p": ["a"]}, {"h": "a", "p": ["z"]},
    ]
    program = ("function dict(){return Object.create(null);}" + script[start:end] +
               "var L=gitLayout(JSON.parse(require('fs').readFileSync(0,'utf8')));"
               "process.stdout.write(JSON.stringify({w:L.width,rows:L.rows.map(function(r){"
               "return [r.c.h,r.col,r.into,r.out,r.cut];})}));")
    done = subprocess.run([NODE, "-e", program], input=json.dumps(commits), capture_output=True, text=True,
                          encoding="utf-8", timeout=60, check=True)
    layout = json.loads(done.stdout)
    assert layout["w"] == 2
    assert layout["rows"] == [
        ["m", 0, [], [0, 1], False],  # the merge: first parent below it, the branch beside it
        ["f", 1, [], [1], False],     # the branch's commit, in its own lane
        ["b", 0, [], [0], False],
        ["a", 0, [1], [], True],      # the branch joins back where it started; its parent is not shown
    ]


@pytest.mark.skipif(NODE is None, reason="Node is not installed")
def test_a_commit_message_shows_its_trailers_apart():
    script = pages.asset("project.js")
    start = script.index("function gitMessage(b){")
    end = script.index("function gtSide(){")
    bodies = [
        "Why it changed.\n\nMore detail.\n\nCo-Authored-By: Bot\nSigned-off-by: Ana",
        "Why it changed.\nNote: a colon in the text",
        "Fixes: the build",
        "",
    ]
    program = (script[start:end] + "process.stdout.write(JSON.stringify("
               "JSON.parse(require('fs').readFileSync(0,'utf8')).map(gitMessage)));")
    done = subprocess.run([NODE, "-e", program], input=json.dumps(bodies), capture_output=True, text=True,
                          encoding="utf-8", timeout=60, check=True)
    assert json.loads(done.stdout) == [
        {"text": "Why it changed.\n\nMore detail.", "trailers": [["Co-Authored-By", "Bot"], ["Signed-off-by", "Ana"]]},
        {"text": "Why it changed.\nNote: a colon in the text", "trailers": []},  # prose is no trailer block
        {"text": "", "trailers": [["Fixes", "the build"]]},
        {"text": "", "trailers": []},
    ]


def test_the_git_tab_shows_the_chosen_commits_message_beside_the_graph():
    script = pages.asset("project.js")
    assert 'class="main split gsplit"' in script and 'id="side"' in script
    assert "SIDE.git=gtSide" in script and 'data-toggle="gt"' in script
    for control in ("data-gtsel", "data-gtclose", "data-gtcopy"):
        assert control in script
    css = pages.asset("dashboard.css")
    assert ".gc.on{" in css and ".gdetail{position:fixed" in css
