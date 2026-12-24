"""Memory review: `hm review` and the review_memory MCP tool.

The review only reads. These tests pin what each detector finds, what it
leaves alone, and that every item names the ids involved and a call that
exists (add_decision with supersedes, record_fix, or `hm forget`).
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

from typer.testing import CliRunner

from hivemind.cli import app
from hivemind.models import Event
from hivemind.review import (
    alike_pairs,
    jaccard,
    keywords,
    normalize,
    render,
    review,
    review_text,
    shingles,
    similar_pairs,
)
from hivemind.storage import append_event, initialize, purpose_path

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def _ts(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _project(tmp_path, events=(), name="proj"):
    root = tmp_path / name
    root.mkdir()
    initialize(root)
    for event in events:
        append_event(event, root)
    return root


def _review(tmp_path, events):
    return review(list(events), _project(tmp_path, events), now=NOW)


def _of(findings, kind):
    return [f for f in findings if f.kind == kind]


def _decision(text, days=10, **kwargs):
    return Event(type="decision", summary=text, timestamp=_ts(days), **kwargs)


def _note(text, days=10, **kwargs):
    return Event(type="note", summary=text, timestamp=_ts(days), **kwargs)


def _issue(issue_id, text, days=1, **kwargs):
    return Event(type="issue", issue_id=issue_id, summary=text, timestamp=_ts(days), **kwargs)


# ── text measures ───────────────────────────────────────────────────────


def test_normalize_ignores_case_punctuation_and_spacing():
    assert normalize("Use  UV, not pip!") == "use uv not pip"
    assert normalize("Don't cache") == "don t cache"


def test_shingles_and_jaccard():
    assert jaccard(shingles("Use bcrypt"), shingles("use  BCRYPT!")) == 1.0
    assert jaccard(shingles("alpha"), shingles("omega")) == 0.0
    assert shingles("!!!") == frozenset()
    assert shingles("uv") == frozenset({"uv"})


def test_keywords_drop_stop_words_and_fold_plurals():
    assert keywords("Use the session cookies for auth") == {"session", "cookie", "auth"}
    assert "12" in keywords("bcrypt rounds 12")


def test_similar_pairs_finds_exactly_what_comparing_every_pair_finds():
    """The prefix filter is an optimisation: it must never lose a pair."""
    rng = random.Random(7)
    words = "auth cookie token session cache redis bcrypt hash parser export".split()
    texts = [" ".join(rng.choice(words) for _ in range(rng.randint(2, 7))) for _ in range(120)]
    sets = [shingles(text) for text in texts]
    for threshold in (0.3, 0.6, 0.9):
        expected = {
            (i, j)
            for i in range(len(sets))
            for j in range(i + 1, len(sets))
            if jaccard(sets[i], sets[j]) >= threshold
        }
        assert {(i, j) for i, j, _ in similar_pairs(sets, threshold)} == expected


def test_alike_pairs_catches_the_same_point_in_other_words():
    texts = [
        "bcrypt v4 silently truncates passwords longer than 72 bytes",
        "gotcha: bcrypt silently truncates passwords over 72 bytes",
        "Use Postgres for the main database",
        "Use Postgres for the analytics database",
    ]
    assert set(alike_pairs(texts)) == {(0, 1)}


# ── repeats ─────────────────────────────────────────────────────────────


def test_two_notes_saying_the_same_thing_are_one_repeat(tmp_path):
    old = _note("bcrypt truncates passwords longer than 72 bytes", days=40)
    new = _note("gotcha: bcrypt truncates passwords longer than 72 bytes", days=2)

    (finding,) = _of(_review(tmp_path, [old, new]), "repeat")

    assert set(finding.ids) == {old.id, new.id}
    assert f"Keep {new.id}" in finding.agent_action
    assert f"hm forget {old.id}" in finding.agent_action
    assert f"hm forget {new.id}" not in finding.agent_action


def test_different_notes_are_not_repeats(tmp_path):
    events = [
        _note("Use Postgres for the main database"),
        _note("Use Postgres for the analytics database"),
        _note("New feature: add login page"),
        _note("New feature: add logout page"),
    ]
    assert _of(_review(tmp_path, events), "repeat") == []


def test_notes_that_differ_only_in_a_number_are_two_facts(tmp_path):
    """Each side must have a number the other lacks: "v4" alone is detail."""
    enumerated = [_note(f"the api listens on port 808{i}", days=10 - i) for i in range(4)]
    same_point = [
        _note("bcrypt v4 silently truncates passwords longer than 72 bytes", days=30),
        _note("gotcha: bcrypt silently truncates passwords over 72 bytes", days=1),
    ]

    (finding,) = _of(_review(tmp_path, enumerated + same_point), "repeat")

    assert set(finding.ids) == {e.id for e in same_point}


def test_a_note_repeating_a_decision_keeps_the_decision(tmp_path):
    decision = _decision("keep one entry point in src/app.py", days=30)
    note = _note("keep one entry point in src/app.py", days=1)

    (finding,) = _of(_review(tmp_path, [decision, note]), "repeat")

    assert finding.headline.startswith("A note repeats a decision")
    assert f"Keep {decision.id}" in finding.agent_action
    assert f"hm forget {note.id}" in finding.agent_action


def test_three_copies_are_one_item(tmp_path):
    notes = [_note("tests need the fake HOME fixture", days=d) for d in (30, 20, 10)]

    (finding,) = _of(_review(tmp_path, notes), "repeat")

    assert finding.headline.startswith("3 notes say the same thing (identical)")
    assert finding.agent_action.count("hm forget") == 2
    assert f"Keep {notes[-1].id}" in finding.agent_action


def test_a_retired_decision_is_not_a_repeat(tmp_path):
    old = _decision("use bcrypt for password hashing", days=30)
    new = _decision("use bcrypt for password hashing", days=1, supersedes=old.id)

    assert _of(_review(tmp_path, [old, new]), "repeat") == []


def test_an_entry_that_retires_another_is_never_the_one_removed(tmp_path):
    """Removing it would bring the decision it retired back into the summary."""
    first = _decision("use argon2 for passwords", days=50)
    current = _decision("use bcrypt for password hashing", days=30, supersedes=first.id)
    copy = _decision("use bcrypt for password hashing", days=1)

    (finding,) = _of(_review(tmp_path, [first, current, copy]), "repeat")

    assert f"Keep {current.id}" in finding.agent_action
    assert f"hm forget {copy.id}" in finding.agent_action


def test_commit_records_repeat_only_word_for_word(tmp_path):
    def record(text, days):
        return _note(text, days=days, auto_captured=True, capture_source="git_post_commit")

    events = [
        record("New feature: add login page", 9),
        record("New feature: add login form", 8),
        record("Merge: Merge branch 'main' into dev", 7),
        record("Merge: Merge branch 'main' into dev", 6),
    ]
    (finding,) = _of(_review(tmp_path, events), "repeat")

    assert set(finding.ids) == {events[2].id, events[3].id}


def test_a_line_copied_twice_in_the_log_is_not_a_repeat_of_itself(tmp_path):
    note = _note("one note, written twice by a bad merge")

    assert _of(_review(tmp_path, [note, note]), "repeat") == []


def test_repeated_open_issues_close_the_newer_as_a_duplicate(tmp_path):
    events = [
        _issue("0001", "login double submit", days=20),
        _issue("0002", "double submit on the login form", days=2),
        _issue("0003", "crash on page 2", days=3),
        _issue("0004", "crash on page 3", days=3),
    ]
    (finding,) = _of(_review(tmp_path, events), "repeat")

    assert finding.ids == ["0001", "0002"]
    assert 'record_fix("Duplicate of #0001", issue_id="0002")' in finding.agent_action
    assert 'hm fix "Duplicate of #0001" --issue 0002' in finding.person_action


def test_a_fixed_issue_is_not_a_repeat_of_an_open_one(tmp_path):
    events = [
        _issue("0001", "login double submit", days=20),
        Event(type="fix", issue_id="0001", summary="guarded submit", timestamp=_ts(19)),
        _issue("0002", "login double submit", days=2),
    ]
    assert _of(_review(tmp_path, events), "repeat") == []


# ── possible conflicts ──────────────────────────────────────────────────


def test_decisions_about_the_same_file_may_conflict(tmp_path):
    old = _decision("use session cookies", days=40, location="src/auth.py")
    new = _decision("tokens live in local storage", days=2, location="./src/auth.py:42")

    (finding,) = _of(_review(tmp_path, [old, new]), "conflict")

    assert finding.ids == [old.id, new.id]
    assert "src/auth.py" in finding.headline
    assert f'supersedes="{old.id}"' in finding.agent_action
    assert f"--supersedes {old.id}" in finding.person_action


def test_strong_keyword_overlap_may_conflict(tmp_path):
    old = _decision("use session cookies for auth", days=40)
    new = _decision("use JWT tokens for auth instead of session cookies", days=2)

    (finding,) = _of(_review(tmp_path, [old, new]), "conflict")

    assert finding.ids == [old.id, new.id]
    assert "session" in finding.headline and "cookies" in finding.headline


def test_unrelated_decisions_do_not_conflict(tmp_path):
    events = [
        _decision("store sessions in redis"),
        _decision("API errors use RFC 7807 problem JSON"),
        _decision("Use Postgres for the main database"),
    ]
    assert _of(_review(tmp_path, events), "conflict") == []


def test_near_identical_decisions_with_different_numbers_conflict(tmp_path):
    old = _decision("use bcrypt rounds=12 for password hashing", days=40)
    new = _decision("use bcrypt rounds=14 for password hashing", days=2)

    findings = _review(tmp_path, [old, new])

    assert _of(findings, "repeat") == []
    (finding,) = _of(findings, "conflict")
    assert "12 / 14" in finding.headline


def test_commit_records_and_retired_decisions_do_not_conflict(tmp_path):
    def record(text):
        return _decision(text, auto_captured=True, capture_source="git_post_commit",
                         location="src/core.py")

    retired = _decision("parser lives in src/parse.py", days=30, location="src/parse.py")
    events = [
        record("Refactor: split the core loop"),
        record("Refactor: rename core helpers"),
        retired,
        _decision("parser moves into src/parse.py tests", days=1, location="src/parse.py",
                  supersedes=retired.id),
    ]
    assert _of(_review(tmp_path, events), "conflict") == []


# ── out of date ─────────────────────────────────────────────────────────


def test_an_open_issue_untouched_for_30_days_is_out_of_date(tmp_path):
    events = [
        _issue("0001", "export job times out", days=45),
        _issue("0002", "flaky login test", days=60),
        Event(type="attempt", issue_id="0002", summary="retried", outcome="failed",
              timestamp=_ts(5)),
        _issue("0003", "old crash", days=90),
        Event(type="fix", issue_id="0003", summary="fixed", timestamp=_ts(80)),
        _issue("0004", "new crash", days=29),
    ]
    (finding,) = _of(_review(tmp_path, events), "stale")

    assert finding.ids == ["0001"]
    assert "45 days" in finding.headline
    assert 'issue_id="0001"' in finding.agent_action


def test_entries_pointing_at_a_deleted_file_are_out_of_date(tmp_path):
    decision = _decision("parser stays in src/gone.py", location="src/gone.py")
    note = _note("src/gone.py needs utf-8", location="src/gone.py:3")
    events = [
        decision,
        note,
        _decision("auth lives here", location="src/here.py"),
        _note("bcrypt truncates at 72 bytes", location="bcrypt"),
        _note("regenerated", location=".hivemind/summary.md"),
        _note("the schema is published", location="https://example.com/schema.json"),
        _note("Fix: tidy gone.py", location="src/gone.py", auto_captured=True,
              capture_source="git_post_commit"),
    ]
    root = _project(tmp_path, events)
    (root / "src").mkdir()
    (root / "src" / "here.py").write_text("x = 1\n", encoding="utf-8")

    (finding,) = _of(review(events, root, now=NOW), "stale")

    assert finding.ids == [decision.id, note.id]
    assert "src/gone.py" in finding.headline
    assert f'supersedes="{decision.id}"' in finding.agent_action
    assert f"hm forget {note.id}" in finding.agent_action


def test_an_open_issue_on_a_deleted_file_is_closed_not_forgotten(tmp_path):
    events = [_issue("0001", "old parser crashes", location="src/old.py")]

    (finding,) = _of(_review(tmp_path, events), "stale")

    assert finding.ids == ["0001"]
    assert 'record_fix("<why it no longer applies>", issue_id="0001")' in finding.agent_action
    assert "hm forget" not in finding.agent_action


# ── summary size ────────────────────────────────────────────────────────


def test_too_many_decisions_is_reported_with_the_oldest(tmp_path):
    decisions = [_decision(f"decision {i:02d}", days=40 - i) for i in range(20)]

    (finding,) = _of(_review(tmp_path, decisions), "size")

    assert "20 decisions" in finding.headline and "room for 15" in finding.headline
    assert finding.ids == [d.id for d in decisions[:5]]
    assert decisions[0].id in "\n".join(finding.entries)


def test_a_long_open_backlog_is_reported(tmp_path):
    issues = [_issue(f"{i:04d}", f"problem number {i}", days=1) for i in range(1, 26)]

    (finding,) = _of(_review(tmp_path, issues), "size")

    assert finding.headline.startswith("25 open issues: 5 are listed by id only")
    assert finding.ids == ["0001", "0002", "0003", "0004", "0005"]
    assert "record_fix(" in finding.agent_action


def test_a_long_purpose_is_reported(tmp_path):
    root = _project(tmp_path)
    purpose_path(root).write_text(
        "# Purpose — proj\n\n" + "A service that checks logins. " * 60 + "\n",
        encoding="utf-8",
    )

    (finding,) = _of(review([], root, now=NOW), "size")

    assert ".hivemind/purpose.md" in finding.agent_action


def test_notes_rolling_off_the_summary_is_not_reported(tmp_path):
    notes = [_note(f"setup detail number {i}", days=40 - i) for i in range(30)]

    assert _of(_review(tmp_path, notes), "size") == []


# ── output ──────────────────────────────────────────────────────────────


def _messy_project(tmp_path):
    old = _decision("use session cookies", days=40, location="src/auth.py")
    new = _decision("use JWT tokens", days=2, location="src/auth.py")
    root = _project(tmp_path, [old, new, _issue("0001", "export job times out", days=45)])
    (root / "src").mkdir()
    (root / "src" / "auth.py").write_text("x = 1\n", encoding="utf-8")
    return root, old


def test_agents_get_tool_calls_and_people_get_commands(tmp_path):
    root, old = _messy_project(tmp_path)

    agent = review_text(root, audience="agent", now=NOW)
    person = review_text(root, audience="person", now=NOW)

    assert agent.startswith("Memory review for proj: 2 items (1 possible conflict, 1 out of date).")
    assert "review_memory again" in agent and "Ask the user before removing" in agent
    assert f'add_decision("<the rule that holds now>", supersedes="{old.id}")' in agent
    assert f"hm decision \"<the rule that holds now>\" --supersedes {old.id}" in person
    assert "add_decision(" not in person and "record_fix(" not in person
    assert "ask your AI assistant" in person


def test_clean_memory_has_nothing_to_tidy(tmp_path):
    root = _project(tmp_path, [_note("one note"), _decision("one decision")])

    assert "nothing to tidy" in review_text(root, now=NOW)


def test_each_kind_lists_a_few_items_and_counts_the_rest(tmp_path):
    events = [_note(f"see file{i}.py", location=f"src/file{i}.py") for i in range(12)]

    text = render(_review(tmp_path, events), "proj")

    assert text.count("no longer exists") == 8
    assert "...and 4 more like these" in text


def test_review_memory_tool_lists_ids_and_changes_nothing(tmp_path):
    import hivemind.mcp_server as server

    root, old = _messy_project(tmp_path)
    before = {p.name: p.read_bytes() for p in (root / ".hivemind").iterdir() if p.is_file()}

    text = server.review_memory(project=str(root))

    assert text.startswith("Memory review for proj:")
    assert old.id in text and 'issue_id="0001"' in text
    after = {p.name: p.read_bytes() for p in (root / ".hivemind").iterdir() if p.is_file()}
    assert after == before


def test_review_memory_respects_the_session_binding(tmp_path, monkeypatch):
    import hivemind.mcp_server as server

    alpha = _project(tmp_path, [_note("alpha secret")], name="alpha")
    beta = _project(tmp_path, [_note("beta secret"), _note("beta secret")], name="beta")
    monkeypatch.setattr(server, "_PROJECT_ROOT", alpha)

    refused = server.review_memory(project=str(beta))

    assert "bound to" in refused and "beta secret" not in refused


def test_hm_review_prints_the_list(tmp_path, monkeypatch):
    root, old = _messy_project(tmp_path)
    monkeypatch.chdir(root)

    result = CliRunner().invoke(app, ["review"], catch_exceptions=False)

    assert result.exit_code == 0
    assert "Memory review for proj" in result.stdout
    assert f"--supersedes {old.id}" in result.stdout


def test_hm_review_from_a_subfolder_checks_files_against_the_project_root(tmp_path, monkeypatch):
    root = _project(tmp_path, [_decision("auth lives here", location="src/auth.py")])
    (root / "src").mkdir()
    (root / "src" / "auth.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.chdir(root / "src")

    result = CliRunner().invoke(app, ["review"], catch_exceptions=False)

    assert "nothing to tidy" in result.stdout
