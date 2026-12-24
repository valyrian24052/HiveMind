"""Ranked search, the search index, semantic mode and token budgets."""
from __future__ import annotations

import shutil
import sqlite3
import subprocess
from datetime import datetime, timedelta, timezone

import pytest
from typer.testing import CliRunner

from hivemind import budget, mcp_server, retrieval, search_index, semantic
from hivemind.cli import app
from hivemind.models import Event
from hivemind.storage import (
    ai_instructions_path,
    append_event,
    events_path,
    initialize,
    plan_path,
    purpose_path,
    read_events,
    summary_path,
)

runner = CliRunner()
NOW = datetime.now(timezone.utc)


def stamp(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def add(root, **fields) -> Event:
    fields.setdefault("timestamp", stamp(1))
    return append_event(Event(**fields), root)


def ids(results) -> list[str]:
    return [hit.event.id for hit in results.hits]


def index_file(root):
    return root / ".hivemind" / search_index.INDEX_FILE


def index_meta(root) -> dict[str, str]:
    conn = sqlite3.connect(index_file(root))
    try:
        return dict(conn.execute("SELECT key, value FROM meta"))
    finally:
        conn.close()


def indexed_ids(root) -> list[str]:
    conn = sqlite3.connect(index_file(root))
    try:
        return [eid for (eid,) in conn.execute("SELECT eid FROM events ORDER BY rowid")]
    finally:
        conn.close()


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    initialize(root)
    monkeypatch.chdir(root)
    monkeypatch.setattr(mcp_server, "_PROJECT_ROOT", root)
    return root


# ── ranking ──────────────────────────────────────────────────────────────


def test_open_issues_and_current_decisions_rank_above_notes(project):
    note = add(project, type="note", summary="cache layer gotcha")
    issue = add(project, type="issue", issue_id="0001", summary="cache layer returns stale data")
    decision = add(project, type="decision", summary="cache layer lives in memory")
    closed = add(project, type="issue", issue_id="0002", summary="cache layer crashed at start")
    add(project, type="fix", issue_id="0002", summary="start it after the config loads")

    order = ids(retrieval.search("cache layer", root=project))

    assert order.index(issue.id) < order.index(note.id)
    assert order.index(decision.id) < order.index(note.id)
    assert order.index(issue.id) < order.index(closed.id)


def test_a_match_in_the_summary_ranks_above_one_in_the_notes(project):
    in_notes = add(project, type="note", summary="queue tuning", notes="retry storm after the argon2 upgrade")
    in_summary = add(project, type="note", summary="argon2 upgrade broke the retry guard")

    assert ids(retrieval.search("argon2", root=project)) == [in_summary.id, in_notes.id]


def test_newer_ranks_above_older_when_they_match_alike(project):
    old = add(project, type="note", summary="flaky upload test", timestamp=stamp(90))
    new = add(project, type="note", summary="flaky upload test", timestamp=stamp(1))

    assert ids(retrieval.search("flaky upload", root=project)) == [new.id, old.id]


def test_words_match_in_any_order_and_as_word_starts(project):
    event = add(project, type="note", summary="authentication tokens expire too early")

    assert ids(retrieval.search("expire auth", root=project)) == [event.id]


def test_superseded_decisions_are_left_out_unless_asked_for(project):
    old = add(project, type="decision", summary="hash passwords with bcrypt", id="evt_old")
    new = add(project, type="decision", summary="hash passwords with argon2", supersedes="evt_old")

    results = retrieval.search("hash passwords", root=project)
    both = retrieval.search("hash passwords", root=project, include_superseded=True)

    assert ids(results) == [new.id] and results.hidden == 1
    assert ids(both) == [new.id, old.id]
    assert [hit.superseded for hit in both.hits] == [False, True]


def test_hm_search_ranks_and_says_what_it_left_out(project):
    add(project, type="decision", summary="ship builds nightly", id="evt_old")
    add(project, type="decision", summary="ship builds hourly", supersedes="evt_old")
    for i in range(3):
        add(project, type="note", summary=f"ship builds note {i}", timestamp=stamp(20))
    issue = add(project, type="issue", issue_id="0001", summary="ship builds fail on Windows")

    result = runner.invoke(app, ["search", "ship builds", "--limit", "2"], catch_exceptions=False)
    lines = result.output.splitlines()

    assert issue.id in lines[0]
    assert "Showing the best 2 of 5. Add --limit 5" in result.output
    assert "1 replaced decision not shown. Add --superseded" in result.output
    assert "evt_old" not in result.output


def test_regex_search_still_works_and_a_bad_pattern_falls_back(project):
    carousel = add(project, type="note", summary="carousel jumps on load")
    favicon = add(project, type="note", summary="favicon missing in production")

    assert set(ids(retrieval.search("carousel|favicon", root=project, regex=True))) == {
        carousel.id, favicon.id,
    }
    assert ids(retrieval.search("carousel (", root=project, regex=True)) == [carousel.id]


# ── the index ────────────────────────────────────────────────────────────


def test_the_index_follows_the_log_as_it_grows(project, monkeypatch):
    add(project, type="note", summary="first lantern note")
    retrieval.search("lantern", root=project)
    assert index_meta(project)["count"] == "1"

    def no_rebuild(*args, **kwargs):
        raise AssertionError("an append must not rebuild the index")

    monkeypatch.setattr(search_index, "_wipe", no_rebuild)
    monkeypatch.setattr(search_index, "_reset", no_rebuild)
    second = add(project, type="note", summary="second lantern note")

    assert second.id in ids(retrieval.search("lantern", root=project))
    meta = index_meta(project)
    assert (meta["count"], meta["rebuilds"]) == ("2", "0")
    assert indexed_ids(project) == [event.id for event in read_events(project)]


def test_the_index_is_rebuilt_when_the_log_shrinks(project):
    keep = add(project, type="note", summary="keep this walrus")
    gone = add(project, type="note", summary="forget this walrus pinecone")
    retrieval.search("walrus", root=project)

    path = events_path(project)
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    path.write_text("".join(line for line in lines if gone.id not in line), encoding="utf-8")

    assert ids(retrieval.search("walrus", root=project)) == [keep.id]
    meta = index_meta(project)
    assert (meta["count"], meta["rebuilds"]) == ("1", "1")
    # Forgotten means gone from the cache too, not just unreachable.
    assert b"pinecone" not in index_file(project).read_bytes()


def test_the_index_is_rebuilt_when_the_log_is_rewritten_longer(project):
    first = add(project, type="note", summary="the otter sleeps")
    retrieval.search("otter", root=project)

    path = events_path(project)
    path.write_text(
        path.read_text(encoding="utf-8").replace("otter sleeps", "otter dances all night"),
        encoding="utf-8",
    )
    add(project, type="note", summary="another otter")

    hits = search_index.keyword_hits(project / ".hivemind", "dances")
    assert {seq: eid for seq, (eid, _) in hits.items()} == {0: first.id}
    assert index_meta(project)["rebuilds"] == "1"
    assert search_index.keyword_hits(project / ".hivemind", "sleeps") == {}


def test_a_schema_change_rebuilds_the_index(project):
    add(project, type="note", summary="badger in the build")
    retrieval.search("badger", root=project)
    conn = sqlite3.connect(index_file(project))
    conn.execute("UPDATE meta SET value = '0/0/old' WHERE key = 'schema'")
    conn.commit()
    conn.close()

    assert retrieval.search("badger", root=project).hits
    meta = index_meta(project)
    assert meta["schema"] == search_index._schema(True)
    assert (meta["count"], meta["rebuilds"]) == ("1", "1")


def test_a_corrupt_index_is_replaced(project):
    event = add(project, type="note", summary="heron nests on the roof")
    index_file(project).write_bytes(b"this is not a database" * 100)

    assert ids(retrieval.search("heron", root=project)) == [event.id]
    assert index_meta(project)["count"] == "1"


def test_garbled_index_counters_rebuild_the_index(project):
    event = add(project, type="note", summary="ibis by the river")
    retrieval.search("ibis", root=project)
    conn = sqlite3.connect(index_file(project))
    conn.execute("UPDATE meta SET value = 'garbled' WHERE key IN ('offset', 'size')")
    conn.commit()
    conn.close()

    assert ids(retrieval.search("ibis", root=project)) == [event.id]
    meta = index_meta(project)
    assert (meta["count"], meta["rebuilds"]) == ("1", "1")


def test_damage_found_mid_query_throws_the_index_away(project, monkeypatch):
    from contextlib import contextmanager

    event = add(project, type="note", summary="crane in the mist")
    retrieval.search("crane", root=project)

    class Damaged:
        def execute(self, *args):
            raise sqlite3.DatabaseError("database disk image is malformed")

    @contextmanager
    def damaged(mem_dir, rebuild=False):
        yield Damaged()

    monkeypatch.setattr(search_index, "opened", damaged)
    assert ids(retrieval.search("crane", root=project)) == [event.id]  # scanned
    assert not index_file(project).exists()  # rebuilt on the next search


def test_deleting_the_index_loses_nothing(project):
    for text in ("alpha pine", "beta pine", "gamma pine needles"):
        add(project, type="note", summary=text)
    before = ids(retrieval.search("pine", root=project))

    index_file(project).unlink()

    assert ids(retrieval.search("pine", root=project)) == before
    assert index_file(project).exists()


def test_a_half_written_last_line_is_indexed_again_when_finished(project):
    add(project, type="note", summary="first finch")
    path = events_path(project)
    with path.open("a", encoding="utf-8") as log:
        log.write('{"id": "evt_tail", "summary": "second finch", "type": "note"}')
    retrieval.search("finch", root=project)
    assert (index_meta(project)["count"], index_meta(project)["tail"]) == ("1", "1")

    with path.open("a", encoding="utf-8") as log:
        log.write("\n")
    add(project, type="note", summary="third finch")
    retrieval.search("finch", root=project)

    assert indexed_ids(project) == [event.id for event in read_events(project)]
    assert index_meta(project)["tail"] == "0"


def test_a_log_saved_by_notepad_still_lines_up(project):
    """A BOM, CRLF line ends and blank lines: rows still follow read_events."""
    add(project, type="note", summary="first tern")
    add(project, type="note", summary="second tern")
    path = events_path(project)
    text = path.read_text(encoding="utf-8").replace("\n", "\r\n\r\n")
    path.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))

    assert ids(retrieval.search("tern", root=project)) == [e.id for e in reversed(read_events(project))]
    assert indexed_ids(project) == [e.id for e in read_events(project)]


def test_search_falls_back_to_a_scan_without_fts5(project, monkeypatch):
    monkeypatch.setattr(search_index, "fts5_available", lambda: False)
    match = add(project, type="note", summary="the kestrel cache")
    add(project, type="note", summary="unrelated note")

    result = runner.invoke(app, ["search", "kestrel"], catch_exceptions=False)

    assert result.exit_code == 0
    assert "the kestrel cache" in result.output and "unrelated" not in result.output
    assert "the kestrel cache" in mcp_server.search_events("kestrel")
    # Today's matching, exactly: the query as typed, words not reordered.
    assert ids(retrieval.search("cache kestrel", root=project)) == []
    # Semantic vectors need no FTS5.
    assert ids(retrieval.search("kestrel caching", root=project, mode="semantic"))[0] == match.id
    conn = sqlite3.connect(index_file(project))
    tables = {name for (name,) in conn.execute("SELECT name FROM sqlite_master")}
    conn.close()
    assert "events" not in tables


def test_search_works_without_sqlite_at_all(project, monkeypatch):
    monkeypatch.setattr(search_index, "sqlite3", None)
    event = add(project, type="note", summary="osprey over the lake")

    assert ids(retrieval.search("osprey", root=project)) == [event.id]
    assert ids(retrieval.search("osprey lakes", root=project, mode="semantic")) == [event.id]
    assert not index_file(project).exists()


def test_an_index_that_cannot_be_opened_is_skipped(project):
    index_file(project).mkdir()
    event = add(project, type="note", summary="plover on the shore")

    assert ids(retrieval.search("plover", root=project)) == [event.id]


def test_a_locked_index_is_skipped_and_left_alone(project, monkeypatch):
    add(project, type="note", summary="first grebe")
    retrieval.search("grebe", root=project)
    second = add(project, type="note", summary="second grebe")
    monkeypatch.setattr(search_index, "BUSY_TIMEOUT_SECONDS", 0.1)
    holder = sqlite3.connect(index_file(project), isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    try:
        assert second.id in ids(retrieval.search("grebe", root=project))
    finally:
        holder.execute("ROLLBACK")
        holder.close()

    assert index_meta(project)["count"] == "1"  # not deleted, not rebuilt
    retrieval.search("grebe", root=project)
    assert index_meta(project)["count"] == "2"


def test_a_projects_index_holds_only_its_own_events(tmp_path):
    alpha, beta = tmp_path / "alpha", tmp_path / "beta"
    for root in (alpha, beta):
        root.mkdir()
        initialize(root)
    a = add(alpha, type="note", summary="alpha client roadmap")
    b = add(beta, type="note", summary="beta client roadmap")

    assert ids(retrieval.search("client roadmap", root=alpha)) == [a.id]
    assert ids(retrieval.search("client roadmap", root=beta)) == [b.id]
    assert indexed_ids(alpha) == [a.id]
    assert indexed_ids(beta) == [b.id]

    # An index copied in from another project is not trusted: it is rebuilt
    # from this project's own log, and the other project's text is gone.
    shutil.copyfile(index_file(beta), index_file(alpha))
    assert ids(retrieval.search("client roadmap", root=alpha)) == [a.id]
    assert ids(retrieval.search("client roadmap", root=alpha, mode="semantic")) == [a.id]
    assert indexed_ids(alpha) == [a.id]
    assert b"beta client" not in index_file(alpha).read_bytes()


def _git_ignores(root, path) -> bool:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    result = subprocess.run(["git", "check-ignore", "-q", path], cwd=root, check=False)
    return result.returncode == 0


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_the_index_stays_out_of_git(tmp_path):
    local = tmp_path / "local"
    local.mkdir()
    initialize(local)
    add(local, type="note", summary="kept on this machine")
    retrieval.search("kept", root=local)
    assert index_file(local).exists()
    assert _git_ignores(local, ".hivemind/index.sqlite")

    shared = tmp_path / "shared"
    shared.mkdir()
    initialize(shared, share=True)
    gitignore = shared / ".gitignore"
    # A project shared by an older version has no line for the index yet.
    gitignore.write_text(
        gitignore.read_text(encoding="utf-8").replace(".hivemind/index.sqlite*\n", ""),
        encoding="utf-8",
    )
    add(shared, type="note", summary="shared summary, private cache")
    retrieval.search("cache", root=shared)

    assert ".hivemind/index.sqlite*" in gitignore.read_text(encoding="utf-8")
    assert _git_ignores(shared, ".hivemind/index.sqlite")


# ── semantic mode ────────────────────────────────────────────────────────


def test_semantic_search_finds_similar_wording(project):
    login = add(project, type="note", summary="users cannot log in after the password hashing change")
    add(project, type="note", summary="dark mode colours are wrong in the settings page")
    add(project, type="note", summary="CI pipeline times out on the integration tests")

    assert retrieval.search("login fails after hashing", root=project).hits == []
    found = retrieval.search("login fails after hashing", root=project, mode="semantic")

    assert ids(found) == [login.id]


def test_semantic_mode_from_the_cli_and_the_tool(project):
    add(project, type="note", summary="the dashboard page loads slowly with many projects")
    add(project, type="note", summary="tried contain layout on the carousel")

    cli = runner.invoke(app, ["search", "slow pages", "--semantic"], catch_exceptions=False)
    keyword = runner.invoke(app, ["search", "slow pages"], catch_exceptions=False)
    reply = mcp_server.search_events("slow pages", mode="semantic")

    assert "dashboard page loads slowly" in cli.output
    assert "carousel" not in cli.output
    assert "--semantic" in keyword.output  # the tip, when words do not match
    assert "(by meaning)" in reply and "dashboard page loads slowly" in reply
    assert "Unknown mode" in mcp_server.search_events("slow pages", mode="fuzzy")


def test_semantic_vectors_are_cached_in_the_index(project, monkeypatch):
    for text in ("argon2 migration", "bcrypt rounds", "session cookie expiry"):
        add(project, type="note", summary=text)
    retrieval.search("password hashing", root=project, mode="semantic")

    calls: list[str] = []
    real = semantic.vectorize
    monkeypatch.setattr(semantic, "vectorize", lambda text: calls.append(text) or real(text))
    retrieval.search("cookie lifetime", root=project, mode="semantic")

    assert calls == ["cookie lifetime"]


def test_stems_bring_word_forms_together():
    assert {semantic.stem(word) for word in ("caching", "cached", "cache", "caches")} == {"cach"}
    assert semantic.stem("logging") == semantic.stem("logged") == "log"
    assert semantic.cosine(semantic.vectorize("cache"), semantic.vectorize("caching")) > 0.5


# ── token budgets ────────────────────────────────────────────────────────


def test_estimate_is_four_characters_a_token():
    assert budget.estimate_tokens("") == 0
    assert budget.estimate_tokens("abcd") == 1
    assert budget.estimate_tokens("abcde") == 2


def test_fit_drops_the_lowest_ranked_first_and_keeps_the_order():
    items = [("a" * 40, 3), ("b" * 40, 1), ("c" * 40, 2), ("d" * 40, 0)]

    kept, dropped = budget.fit(items, 25, rank=lambda i: i[1], text=lambda i: i[0])

    assert [text[0] for text, _ in kept] == ["a", "c"]
    assert [text[0] for text, _ in dropped] == ["b", "d"]


def test_fit_never_drops_what_it_must_keep():
    items = [("x" * 400, 0), ("y" * 4, 1)]

    kept, _ = budget.fit(
        items, 10, rank=lambda i: i[1], text=lambda i: i[0], keep=lambda i: i[1] == 0,
    )

    assert kept == [items[0]]


def test_search_reply_drops_the_lowest_ranked_matches_to_fit(project):
    for i in range(20):
        add(project, type="note", summary=f"heron sighting number {i} " + "x" * 200)
    add(project, type="issue", issue_id="0001", summary="heron sighting broke the counter")

    reply = mcp_server.search_events("heron sighting", limit=30, tokens=300)
    lines = [line for line in reply.splitlines() if line.startswith("  [")]

    assert budget.estimate_tokens(reply) <= 300
    assert lines[0].startswith("  [issue #0001]")
    assert 0 < len(lines) < 21
    assert f"{21 - len(lines)} more did not fit in 300 tokens" in reply


def test_an_empty_search_asks_for_the_answer_to_be_recorded(project):
    add(project, type="note", summary="heron sighting")

    missed = mcp_server.search_events("claim status code")
    found = mcp_server.search_events("heron")
    cli = runner.invoke(app, ["search", "claim status code"]).output

    assert missed.startswith(f"{retrieval.NO_MATCH} 'claim status code'.")
    assert retrieval.NOTHING_IN_MEMORY in missed and retrieval.NOTHING_IN_MEMORY not in found
    assert retrieval.NOTHING_IN_MEMORY not in retrieval.search_reply(project, "claim status code")  # read_across
    assert cli.splitlines()[0].startswith("No matches.") and 'hm note "..."' in cli


def test_search_reply_keeps_the_best_match_even_when_it_alone_is_too_big(project):
    add(project, type="note", summary="huge " + "word " * 2000)

    reply = mcp_server.search_events("huge", full=True, tokens=100)

    assert "[note]" in reply
    assert budget.estimate_tokens(reply) <= 160


def test_get_context_stays_within_its_budget(project):
    from hivemind.commands.context import generate_context

    for i in range(12):
        add(project, type="attempt", issue_id="0001", outcome="failed",
            summary=f"tried approach {i} " + "detail " * 30, location=f"src/mod{i}.py:1")
        add(project, type="decision", summary=f"decision {i} " + "because " * 30)
        add(project, type="fix", issue_id="0001", summary=f"fix {i} " + "words " * 30,
            files=[f"src/mod{i}.py"])

    for tokens in (150, 300, 800):
        md = generate_context(read_events(project), token_budget=tokens, root=project)["markdown"]
        assert budget.estimate_tokens(md) <= tokens
        assert "### WARNINGS" in md  # warnings are the last to go


def test_start_session_trims_the_least_important_summary_lines_first(project):
    from hivemind.session_start import build_session_start

    ai_instructions_path(project).write_text("# rules\n\nLog before you fix.\n", encoding="utf-8")
    plan_path(project).write_text("# plan\n\n## Active plans\n- [ ] ship the exporter\n", encoding="utf-8")
    decisions = [f"- decision {i} " + "d" * 60 for i in range(15)]
    notes = [f"- note {i} " + "n" * 60 for i in range(10)]
    key_files = [f"- `src/key_file_{i}.py` " + "k" * 80 for i in range(20)]
    summary_path(project).write_text("\n".join([
        "# HiveMind - proj", "", "## Project purpose", "Tracks herons.", "",
        "## Recent issues", "- [OPEN] #0007 counter breaks on Mondays (open)",
        "- [DONE] #0001 old crash (fixed)", "",
        "## Decisions", *decisions, "", "## Notes", *notes, "",
        "## Key files", *key_files, "", "## Open questions", "- None logged yet.", "",
    ]), encoding="utf-8")
    whole = build_session_start(project, tokens=10**6)
    tokens = budget.estimate_tokens(whole) - 300

    text = build_session_start(project, tokens=tokens)

    assert budget.estimate_tokens(text) <= tokens
    assert "Log before you fix." in text and "ship the exporter" in text
    assert "#0007 counter breaks" in text and "Tracks herons." in text
    assert all(line in text for line in decisions + notes)
    assert key_files[0] in text and key_files[-1] not in text
    assert "## Open questions" not in text  # emptied, so its heading went too
    assert "get_summary()" in text


def test_start_session_keeps_the_rules_whole_whatever_the_budget(project):
    from hivemind.session_start import build_session_start

    rules = "# rules\n\n" + "Always log before you fix. " * 40
    ai_instructions_path(project).write_text(rules, encoding="utf-8")
    summary_path(project).write_text("# HiveMind - proj\n\n## Notes\n- a note\n", encoding="utf-8")

    text = build_session_start(project, tokens=50)

    assert rules.strip() in text
    assert "Ask the code map before searching the code." in text


def test_start_session_is_unchanged_within_budget(project):
    from hivemind.session_start import (
        MAP_POINTER,
        SESSION_START_DONE,
        build_session_start,
    )

    ai_instructions_path(project).write_text("# rules\n", encoding="utf-8")
    summary_path(project).write_text("# summary\n\n- [OPEN] #0001 boom\n", encoding="utf-8")
    plan_path(project).write_text("## Next\n- review\n", encoding="utf-8")
    purpose_path(project).write_text("# Purpose — proj\n\nServes the app.\n", encoding="utf-8")

    assert build_session_start(project) == "\n\n".join([
        SESSION_START_DONE, "# rules", "# summary\n\n- [OPEN] #0001 boom",
        "## Next\n- review", MAP_POINTER,
    ])
