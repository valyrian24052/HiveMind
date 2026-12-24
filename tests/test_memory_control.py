"""hm forget, hm edit and hm export --format: changing one project's memory on purpose.

The promise under test is that removed or corrected text is gone for real:
from the log, from every file HiveMind builds from it, and from the copies
HiveMind made elsewhere, with no backup left behind.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import pytest
from typer.testing import CliRunner

from hivemind import cold_start, edit_hook, memory_control
from hivemind.cli import app
from hivemind.models import Event
from hivemind.storage import HiveMindError, append_event, initialize, read_events
from hivemind.summary import regenerate_summary

runner = CliRunner()
SECRET = "hunter2-s3cret-pass"


@pytest.fixture(autouse=True)
def private_temp(tmp_path, monkeypatch):
    """forget clears the edit hook's cache in the temp folder: use a private one."""
    temp = tmp_path / "tmp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    return temp


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    initialize(root)
    monkeypatch.chdir(root)
    return root


def add(root: Path, **fields) -> Event:
    event = Event(**fields)
    append_event(event, root)
    return event


def hm(*args: str, input: str | None = None):
    return runner.invoke(app, list(args), input=input)


def log_bytes(root: Path) -> bytes:
    return (root / ".hivemind" / "events.jsonl").read_bytes()


def files_holding(base: Path, text: str) -> list[Path]:
    needle = text.encode("utf-8")
    return [p for p in base.rglob("*") if p.is_file() and needle in p.read_bytes()]


# ── forget ───────────────────────────────────────────────────────────────


def test_forget_removes_the_record_and_every_copy_hivemind_made(repo, tmp_path, private_temp):
    secret = add(repo, type="note", summary=f"db password is {SECRET}")
    kept = add(repo, type="decision", summary="use postgres for orders")
    regenerate_summary(repo)
    assert hm("export").exit_code == 0  # memory block in CLAUDE.md, gotchas included
    claude_md = repo / "CLAUDE.md"
    claude_md.write_text("# Team rules\n\nBe kind.\n\n" + claude_md.read_text(encoding="utf-8").split("\n\n", 1)[1], encoding="utf-8")
    (repo / ".hivemind" / "viz.html").write_text(f"<p>{SECRET[:20]}</p>", encoding="utf-8")
    cache_root = edit_hook.seen_root()
    assert cache_root is not None
    cache = cache_root / "session-1" / "main"
    cache.mkdir(parents=True)
    (cache / "1234abcd").write_text(f"HiveMind lessons: {SECRET}", encoding="utf-8")
    assert files_holding(tmp_path, SECRET)

    result = hm("forget", secret.id, "--yes")

    assert result.exit_code == 0, result.output
    assert files_holding(tmp_path, SECRET) == []
    assert [e.id for e in read_events(repo)] == [kept.id]
    text = claude_md.read_text(encoding="utf-8")
    assert text.startswith("# Team rules\n\nBe kind.") and "use postgres for orders" in text
    assert not (repo / ".hivemind" / "viz.html").exists()
    assert "No backup was kept" in result.output
    assert not list((repo / ".hivemind").glob("*.tmp"))


def test_forget_and_edit_drop_the_old_text_from_the_search_index(repo):
    from hivemind import search_index

    secret = add(repo, type="note", summary=f"db password is {SECRET}")
    typo = add(repo, type="note", summary="the cache key is tenant-zz9-typo")
    assert hm("search", "password").exit_code == 0  # builds .hivemind/index.sqlite
    index = search_index.index_path(repo / ".hivemind")
    if not index.exists():
        pytest.skip("this Python's sqlite3 has no full-text search, so there is no index")

    assert hm("forget", secret.id, "--yes").exit_code == 0
    assert hm("edit", typo.id, "--summary", "the cache key is the tenant id").exit_code == 0

    assert not index.exists() or SECRET.encode() not in index.read_bytes()
    assert not index.exists() or b"tenant-zz9-typo" not in index.read_bytes()
    assert files_holding(repo / ".hivemind", SECRET) == []
    found = hm("search", "cache key")
    assert found.exit_code == 0 and "tenant-zz9-typo" not in found.output


def test_other_lines_are_written_back_byte_for_byte(repo):
    lines = [
        '{"id": "evt_keep1", "summary": "first", "timestamp": "2026-01-01T00:00:00Z", "type": "note", "future_field": {"x": 1}}',
        '{"summary": "a line with no id", "timestamp": "2026-01-02T00:00:00Z", "type": "note"}',
        '{"id": "evt_gone", "summary": "remove me", "timestamp": "2026-01-03T00:00:00Z", "type": "note"}',
        '{"type":"decision","summary":"compact spacing kept","id":"evt_keep2","timestamp":"2026-01-04T00:00:00Z"}',
    ]
    path = repo / ".hivemind" / "events.jsonl"
    path.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))

    assert hm("forget", "evt_gone", "--yes").exit_code == 0

    assert path.read_bytes() == ("\r\n".join(lines[:2] + lines[3:]) + "\r\n").encode("utf-8")


def test_forget_needs_yes_outside_a_terminal(repo):
    event = add(repo, type="note", summary="keep me for now")
    before = log_bytes(repo)

    result = hm("forget", event.id)

    assert result.exit_code == 1
    assert "--yes" in result.output and "keep me for now" in result.output
    assert log_bytes(repo) == before


def test_forget_asks_first_in_a_terminal(repo, monkeypatch):
    monkeypatch.setattr(cold_start, "interactive", lambda: True)
    event = add(repo, type="note", summary="maybe remove")
    before = log_bytes(repo)

    declined = hm("forget", event.id, input="n\n")
    assert declined.exit_code == 1 and "Nothing was removed" in declined.output
    assert log_bytes(repo) == before

    accepted = hm("forget", event.id[:10], input="y\n")
    assert accepted.exit_code == 0, accepted.output
    assert read_events(repo) == []


def test_an_issue_with_attempts_is_kept_unless_the_whole_thread_goes(repo):
    assert hm("log", "login fails on safari", "--at", "src/login.ts").exit_code == 0
    assert hm("attempt", "cleared cookies", "--failed").exit_code == 0
    assert hm("fix", "set SameSite=None").exit_code == 0
    issue = next(e for e in read_events(repo) if e.type == "issue")
    issue_file = next((repo / ".hivemind" / "issues").glob("0001-*.md"))
    before = log_bytes(repo)

    refused = hm("forget", issue.id, "--yes")

    assert refused.exit_code == 1
    assert "2 more records" in refused.output and f"hm forget {issue.id} --with-issue" in refused.output
    assert log_bytes(repo) == before

    removed = hm("forget", issue.id, "--with-issue", "--yes")

    assert removed.exit_code == 0, removed.output
    assert "Removed 3 records" in removed.output
    assert read_events(repo) == []
    assert not issue_file.exists()
    assert not (repo / ".hivemind" / ".current_issue").exists()


def test_with_issue_from_an_attempt_takes_its_whole_thread(repo):
    hm("log", "cache misses")
    hm("attempt", "bigger cache", "--failed")
    other = add(repo, type="note", summary="unrelated note")
    attempt = next(e for e in read_events(repo) if e.type == "attempt")

    assert hm("forget", attempt.id, "--with-issue", "--yes").exit_code == 0

    assert [e.id for e in read_events(repo)] == [other.id]


def test_forgetting_one_attempt_keeps_its_issue(repo):
    hm("log", "cache misses")
    hm("attempt", f"tried key {SECRET}", "--failed")
    attempt = next(e for e in read_events(repo) if e.type == "attempt")

    assert hm("forget", attempt.id, "--yes").exit_code == 0

    assert [e.type for e in read_events(repo)] == ["issue"]
    issue_file = next((repo / ".hivemind" / "issues").glob("0001-*.md"))
    assert SECRET not in issue_file.read_text(encoding="utf-8")


def test_forgetting_a_fix_reopens_its_issue(repo):
    hm("log", "slow page")
    hm("fix", "added an index")
    fix = next(e for e in read_events(repo) if e.type == "fix")

    result = hm("forget", fix.id, "--yes")

    assert result.exit_code == 0
    assert "Issue #0001 shows as open again" in result.output
    assert "[OPEN] #0001" in (repo / ".hivemind" / "summary.md").read_text(encoding="utf-8")


# ── issue numbers are never given out twice ──────────────────────────────


def high_water(root: Path) -> str | None:
    path = root / ".hivemind" / ".issue_high_water"
    return path.read_text(encoding="utf-8") if path.exists() else None


def test_a_forgotten_issue_keeps_its_number(repo):
    """An old "#0003" must never point at a different issue."""
    for text in ("first", "second", "third"):
        assert hm("log", text).exit_code == 0
    hm("attempt", "tried something", "--failed")
    third = next(e for e in read_events(repo) if e.issue_id == "0003")
    assert hm("forget", third.id, "--with-issue", "--yes").exit_code == 0
    assert {e.issue_id for e in read_events(repo)} == {"0001", "0002"}

    result = hm("log", "fourth")

    assert "Logged issue #0004" in result.output
    assert high_water(repo) == "4\n"
    issue = next(e for e in read_events(repo) if e.summary == "fourth")
    assert issue.issue_id == "0004"


def test_an_older_project_without_the_mark_is_covered_by_forget(repo):
    """Issues logged before the mark existed: forget records it first."""
    add(repo, type="issue", issue_id="0001", summary="old one")
    newest = add(repo, type="issue", issue_id="0002", summary="old two")
    before = log_bytes(repo)
    assert high_water(repo) is None

    assert hm("forget", newest.id, "--yes").exit_code == 0

    assert high_water(repo) == "2\n"
    assert log_bytes(repo) == before.split(b"\n")[0] + b"\n"  # the other line, as it was
    assert "Logged issue #0003" in hm("log", "new one").output


def test_forgetting_the_only_issue_leaves_no_number_free(repo):
    hm("log", "only one")
    hm("fix", "done")
    issue = read_events(repo)[0]
    assert hm("forget", issue.id, "--with-issue", "--yes").exit_code == 0
    assert read_events(repo) == []

    auto = hm("attempt", "opens its own issue", "--failed", "--auto-issue")
    assert "Recorded failed attempt on #0002" in auto.output, auto.output
    assert "Logged issue #0003" in hm("log", "next one").output
    assert high_water(repo) == "3\n"
    assert not list((repo / ".hivemind").glob("*.tmp"))


def test_forget_changes_nothing_when_the_number_cannot_be_kept(repo, monkeypatch):
    hm("log", "only one")
    (repo / ".hivemind" / ".issue_high_water").unlink()
    issue = read_events(repo)[0]
    before = log_bytes(repo)

    def refuse(*args, **kwargs):
        raise HiveMindError("Could not record the highest issue number: disk full")

    monkeypatch.setattr(memory_control, "record_issue_high_water", refuse)
    result = hm("forget", issue.id, "--yes")

    assert result.exit_code == 1 and "disk full" in result.output
    assert log_bytes(repo) == before


def test_forgetting_a_replacing_decision_brings_the_old_one_back(repo):
    old = add(repo, type="decision", summary="use weekly forecasts")
    new = add(repo, type="decision", summary="use daily forecasts", supersedes=old.id)
    regenerate_summary(repo)
    assert "use weekly forecasts" not in (repo / ".hivemind" / "summary.md").read_text(encoding="utf-8")

    result = hm("forget", new.id, "--yes")

    assert "An older decision shows again" in result.output and "use weekly forecasts" in result.output
    assert "use weekly forecasts" in (repo / ".hivemind" / "summary.md").read_text(encoding="utf-8")


def test_unknown_and_ambiguous_references_change_nothing(repo):
    path = repo / ".hivemind" / "events.jsonl"
    path.write_text(
        '{"id": "evt_aaaa1", "summary": "one", "timestamp": "2026-01-01T00:00:00Z", "type": "note"}\n'
        '{"id": "evt_aaaa2", "summary": "two", "timestamp": "2026-01-01T00:00:00Z", "type": "note"}\n',
        encoding="utf-8",
    )
    before = log_bytes(repo)

    unknown = hm("forget", "evt_zzzz", "--yes")
    ambiguous = hm("forget", "aaaa", "--yes")

    assert unknown.exit_code == 1 and "No event matches" in unknown.output
    assert ambiguous.exit_code == 1 and "ambiguous" in ambiguous.output
    assert log_bytes(repo) == before


def test_a_broken_log_stops_before_anything_is_written(repo):
    event = add(repo, type="note", summary="fine")
    path = repo / ".hivemind" / "events.jsonl"
    path.write_bytes(path.read_bytes() + b"{not json\n")
    before = path.read_bytes()

    result = hm("forget", event.id, "--yes")

    assert result.exit_code == 1 and "Invalid event" in result.output
    assert path.read_bytes() == before


def test_an_event_appended_meanwhile_is_not_lost(repo):
    first = add(repo, type="note", summary="to remove")
    calls = []

    def change(lines):
        calls.append(len(lines))
        if len(calls) == 1:  # another session appends while we work
            append_event(Event(type="note", summary="arrived meanwhile"), repo)
        return [line.text for line in lines if line.event.id != first.id], None

    memory_control.rewrite_log(repo, change)

    assert calls == [1, 2]
    assert [e.summary for e in read_events(repo)] == ["arrived meanwhile"]


def test_a_log_held_open_elsewhere_is_retried_then_reported(repo, monkeypatch):
    event = add(repo, type="note", summary="held")
    monkeypatch.setattr(memory_control, "REPLACE_WAIT_SECONDS", 0)
    real_replace = os.replace
    failures = {"left": 3}

    def flaky(source, target):
        if failures["left"]:
            failures["left"] -= 1
            raise PermissionError("in use")
        real_replace(source, target)

    monkeypatch.setattr(memory_control.os, "replace", flaky)
    assert hm("forget", event.id, "--yes").exit_code == 0
    assert read_events(repo) == []

    held = add(repo, type="note", summary="held for good")
    before = log_bytes(repo)
    monkeypatch.setattr(memory_control.os, "replace", lambda s, t: (_ for _ in ()).throw(PermissionError("in use")))

    result = hm("forget", held.id, "--yes")

    assert result.exit_code == 1 and "open in another program" in result.output
    assert log_bytes(repo) == before
    assert not list((repo / ".hivemind").glob("*.tmp"))


# ── edit ─────────────────────────────────────────────────────────────────


def test_edit_keeps_the_id_and_date_and_rebuilds_the_summary(repo, tmp_path):
    event = add(repo, type="decision", summary=f"api key is {SECRET}", location="src/api.py")
    regenerate_summary(repo)

    result = hm("edit", event.id[:12], "--summary", "api key lives in the vault")

    assert result.exit_code == 0, result.output
    (edited,) = read_events(repo)
    assert (edited.id, edited.timestamp, edited.location) == (event.id, event.timestamp, "src/api.py")
    assert edited.summary == "api key lives in the vault" and edited.edited_at
    assert "api key lives in the vault" in (repo / ".hivemind" / "summary.md").read_text(encoding="utf-8")
    assert files_holding(tmp_path, SECRET) == []
    assert "The old text was not kept" in result.output


def test_edit_sets_and_clears_notes(repo):
    event = add(repo, type="note", summary="flaky test", notes="seen twice")

    assert hm("edit", event.id, "--notes", "seen on every Monday run").exit_code == 0
    assert read_events(repo)[0].notes == "seen on every Monday run"

    assert hm("edit", event.id, "--notes", "").exit_code == 0
    assert read_events(repo)[0].notes is None
    assert '"notes"' not in log_bytes(repo).decode("utf-8")


def test_edit_moves_and_clears_a_location(repo):
    event = add(repo, type="decision", summary="retry twice", location="src/old_name/client.py")
    regenerate_summary(repo)

    moved = hm("edit", event.id, "--location", " src/new_name/client.py ")

    assert moved.exit_code == 0, moved.output
    (edited,) = read_events(repo)
    assert (edited.id, edited.summary, edited.location) == (event.id, "retry twice", "src/new_name/client.py")
    summary = (repo / ".hivemind" / "summary.md").read_text(encoding="utf-8")
    assert "src/new_name/client.py" in summary and "old_name" not in summary
    assert "Nothing to change" in hm("edit", event.id, "--location", "src/new_name/client.py").output

    assert hm("edit", event.id, "--location", "").exit_code == 0
    assert read_events(repo)[0].location is None
    assert '"location"' not in log_bytes(repo).decode("utf-8")


def test_edit_redacts_a_secret_in_the_new_text(repo):
    event = add(repo, type="note", summary="token placeholder")
    key = "sk-" + "a1B2c3D4" * 6

    result = hm("edit", event.id, "--summary", f"the token is {key}")

    assert result.exit_code == 0
    assert key not in log_bytes(repo).decode("utf-8")
    assert "[REDACTED:openai_key]" in read_events(repo)[0].summary


def test_edit_refuses_empty_text_and_needs_something_to_change(repo):
    event = add(repo, type="note", summary="keep")
    before = log_bytes(repo)

    empty = hm("edit", event.id, "--summary", "   ")
    nothing = hm("edit", event.id)
    same = hm("edit", event.id, "--summary", "keep")

    assert empty.exit_code == 1 and "hm forget" in empty.output
    assert nothing.exit_code == 1 and "--summary" in nothing.output
    assert same.exit_code == 0 and "Nothing to change" in same.output
    assert log_bytes(repo) == before


def test_a_line_stored_without_an_id_keeps_the_id_people_saw(repo):
    path = repo / ".hivemind" / "events.jsonl"
    path.write_text('{"summary": "old style line", "timestamp": "2026-01-02T00:00:00Z", "type": "note"}\n', encoding="utf-8")
    (shown,) = read_events(repo)  # the id `hm search` showed for it

    assert hm("edit", shown.id, "--summary", "corrected line").exit_code == 0

    (edited,) = read_events(repo)
    assert edited.id == shown.id and edited.summary == "corrected line"
    assert json.loads(path.read_text(encoding="utf-8"))["id"] == shown.id


def test_editing_an_issue_title_renames_its_file(repo):
    hm("log", f"login fails, password {SECRET}")
    issue = read_events(repo)[0]
    old_file = next((repo / ".hivemind" / "issues").glob("0001-*.md"))

    assert hm("edit", issue.id, "--summary", "login fails on safari").exit_code == 0

    files = list((repo / ".hivemind" / "issues").glob("0001-*.md"))
    assert [f.name for f in files] == ["0001-login-fails-on-safari.md"]
    assert not old_file.exists()
    import hivemind.mcp_server as server

    assert "login fails on safari" in server.get_issue(issue_id="1", project=str(repo))


def test_an_edited_log_is_accepted_by_every_reader(repo):
    from hivemind import edit_hook
    from hivemind.commands import score
    from hivemind.dashboard import data as dashboard

    hm("log", "cache misses", "--at", "src/cache.py")
    hm("attempt", "bigger cache", "--failed", "--at", "src/cache.py")
    attempt = next(e for e in read_events(repo) if e.type == "attempt")
    assert hm("edit", attempt.id, "--summary", "bigger cache, still misses").exit_code == 0

    assert [e.edited_at is not None for e in read_events(repo)] == [False, True]
    for args in (["show"], ["search", "still misses"], ["regenerate"], ["export"], ["export", "--format", "json"], ["brief"]):
        result = hm(*args)
        assert result.exit_code == 0, (args, result.output)
    raw = [json.loads(line) for line in log_bytes(repo).decode("utf-8").splitlines()]
    assert score.calculate_score(raw)["components"]["failed_approaches"] == 1
    assert "still misses" in edit_hook.ProjectLessons(repo).report("src/cache.py")
    assert dashboard._project_stats(repo) is not None
    # Readers before edited_at existed build events from known keys only.
    assert Event.from_dict({k: v for k, v in raw[1].items() if k != "edited_at"}).summary == "bigger cache, still misses"


def test_edit_and_forget_work_from_a_subfolder(repo, monkeypatch):
    event = add(repo, type="note", summary="from below")
    (repo / "src" / "deep").mkdir(parents=True)
    monkeypatch.chdir(repo / "src" / "deep")

    assert hm("edit", event.id, "--summary", "edited from below").exit_code == 0
    assert hm("forget", event.id, "--yes").exit_code == 0
    assert read_events(repo) == []


def test_forget_outside_a_project_says_how_to_start(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = hm("forget", "evt_x", "--yes")
    assert result.exit_code == 1 and "hm init" in result.output


# ── export --format ──────────────────────────────────────────────────────


def test_export_json_holds_every_record_and_the_hand_written_files(repo):
    note = add(repo, type="note", summary="naïve dates are UTC — always", notes="from review")
    hm("log", "slow page")
    (repo / ".hivemind" / "plan.md").write_text("# Plan\n\n- [ ] ship it\n", encoding="utf-8")

    result = hm("export", "--format", "json")

    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["project"] == "repo" and data["hivemind_export"] == 1
    assert [e["id"] for e in data["events"]] == [e.id for e in read_events(repo)]
    assert data["events"][0] == {**note.to_dict()}
    assert "ship it" in data["plan"] and data["purpose"].startswith("# Purpose — repo")
    assert "project_map" not in data
    assert str(repo) not in result.stdout and repo.as_posix() not in result.stdout


def test_export_md_lists_every_record_once(repo):
    old = add(repo, type="decision", summary="use weekly forecasts")
    add(repo, type="decision", summary="use daily forecasts", supersedes=old.id)
    hm("log", "slow page", "--at", "src/page.py")
    hm("attempt", "cache the query", "--failed")
    add(repo, type="note", summary="index rebuilds take 2h")
    add(repo, type="attempt", summary="an attempt with no issue", outcome="failed")
    (repo / ".hivemind" / "purpose.md").write_text(
        "# Purpose — repo\n\n## Parts\n```\n# not a heading\n```\n", encoding="utf-8"
    )

    result = hm("export", "--format", "md")

    assert result.exit_code == 0, result.output
    text = result.stdout
    for event in read_events(repo):
        assert text.count(event.id) == 1, event.summary
    assert "### #0001 slow page (open)" in text
    assert "(replaced by a later decision)" in text
    assert "## Other records" in text and "an attempt with no issue" in text
    assert "## Purpose\n" in text and "### Purpose — repo" in text
    assert "#### Parts" in text and "\n# not a heading\n" in text


def test_export_to_a_file_keeps_the_text_exact(repo, tmp_path):
    add(repo, type="note", summary="naïve dates are UTC — always")
    target = tmp_path / "memory.json"

    result = hm("export", "-o", str(target))

    assert result.exit_code == 0 and "Exported the memory of 'repo'" in result.output
    data = json.loads(target.read_bytes().decode("utf-8"))
    assert data["events"][0]["summary"] == "naïve dates are UTC — always"


def test_export_refuses_an_unknown_format(repo):
    result = hm("export", "--format", "xml")
    assert result.exit_code == 1 and "md or json" in result.output


def test_export_without_a_format_still_writes_the_claude_md_block(repo):
    add(repo, type="decision", summary="use postgres")
    assert hm("export").exit_code == 0
    assert "use postgres" in (repo / "CLAUDE.md").read_text(encoding="utf-8")


def test_rewrite_refuses_fields_that_are_not_text(repo):
    event = add(repo, type="note", summary="x")
    with pytest.raises(HiveMindError):
        memory_control.edit_events(repo, {event.id: {"type": "decision"}})
