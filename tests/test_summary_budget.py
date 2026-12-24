"""summary.md stays compact and puts first what a session must see.

Every session start reads the whole file, so it has a size budget however
old the project is, lists what is still broken first, and writes a repeated
line once. `hm review` reads the same layout to report full sections.
"""
from __future__ import annotations

from hivemind.models import Event
from hivemind.summary import (
    DECISIONS_BUDGET,
    OPEN_ISSUES_BUDGET,
    PURPOSE_BUDGET,
    SUMMARY_BUDGET,
    build_summary,
    summary_layout,
)

LONG = "the collector drops its websocket when the upstream proxy restarts " * 6


def _section(summary: str, name: str) -> str:
    return summary.split(f"\n## {name}\n")[1].split("\n## ")[0]


def test_sections_come_in_priority_order(tmp_path):
    events = [
        Event(type="issue", issue_id="0001", summary="fixed one"),
        Event(type="fix", issue_id="0001", summary="done"),
        Event(type="issue", issue_id="0002", summary="still broken"),
        Event(type="decision", summary="a decision", location="src/a.py"),
        Event(type="note", summary="a note"),
    ]
    summary = build_summary(events, tmp_path, project_purpose="Checks logins.")

    headings = [line for line in summary.splitlines() if line.startswith("## ")]
    assert headings == [
        "## Project purpose", "## Open issues", "## Decisions",
        "## Recent notes", "## Recently fixed", "## Key files",
    ]
    positions = [summary.index(text) for text in ("still broken", "a decision", "a note", "fixed one")]
    assert positions == sorted(positions)


def test_empty_sections_say_so_in_one_line(tmp_path):
    summary = build_summary([], tmp_path)

    assert "- No issues logged yet." in summary
    assert "- No decisions logged yet." in summary
    assert "- No notes logged yet." in summary
    assert "Open questions" not in summary  # a heading nothing ever filled in

    only_fixed = [
        Event(type="issue", issue_id="0001", summary="crash"),
        Event(type="fix", issue_id="0001", summary="fixed"),
    ]
    assert "- No open issues." in build_summary(only_fixed, tmp_path)


def test_a_repeated_line_is_written_once(tmp_path):
    events = [
        Event(type="note", summary="tests need the fake HOME fixture"),
        Event(type="decision", summary="keep one entry point"),
        Event(type="note", summary="tests need  the fake HOME fixture"),
        Event(type="note", summary="keep one entry point"),
    ]
    summary = build_summary(events, tmp_path)

    assert summary.count("- tests need the fake HOME fixture") == 1
    assert summary.count("- keep one entry point") == 1
    assert "keep one entry point" in _section(summary, "Decisions")
    assert "keep one entry point" not in _section(summary, "Recent notes")


def test_a_repeated_failed_attempt_is_written_once(tmp_path):
    events = [
        Event(type="issue", issue_id="0001", summary="slow export"),
        Event(type="attempt", issue_id="0001", summary="raised the timeout", outcome="failed"),
        Event(type="attempt", issue_id="0001", summary="raised the timeout", outcome="failed"),
    ]
    assert build_summary(events, tmp_path).count("raised the timeout") == 1


def test_the_summary_stays_within_its_budget_however_much_is_logged(tmp_path):
    deep = "src/collector/" + "deep/" * 30 + "socket.py"
    events = []
    for i in range(1, 61):
        issue_id = f"{i:04d}"
        events.append(Event(type="issue", issue_id=issue_id, summary=f"{i} {LONG}", location=deep))
        events.extend(
            Event(type="attempt", issue_id=issue_id, summary=f"attempt {k} {LONG}", outcome="failed")
            for k in range(4)
        )
    for i in range(61, 101):
        events.append(Event(type="issue", issue_id=f"{i:04d}", summary=f"{i} {LONG}"))
        events.append(Event(type="fix", issue_id=f"{i:04d}", summary="fixed"))
    events.extend(Event(type="decision", summary=f"decision {i} {LONG}") for i in range(60))
    events.extend(
        Event(type="note", summary=f"note {i} {LONG}", files=[f"src/module_{i}/file.py"])
        for i in range(60)
    )

    summary = build_summary(events, tmp_path, project_purpose="Checks logins. " * 400)

    assert len(summary) <= SUMMARY_BUDGET
    for i in range(1, 61):
        assert f"#{i:04d}" in summary, "an open issue was dropped, not just shortened"


def test_failed_attempts_go_before_open_issues_lose_their_line(tmp_path):
    events = []
    for i in range(1, 21):
        issue_id = f"{i:04d}"
        events.append(Event(type="issue", issue_id=issue_id, summary=f"problem {i}"))
        events.extend(
            Event(type="attempt", issue_id=issue_id, summary=f"try {k} on {i}: {LONG}", outcome="failed")
            for k in range(3)
        )
    layout = summary_layout(events, tmp_path)
    section = _section(layout.text, "Open issues")

    assert len(section) <= OPEN_ISSUES_BUDGET
    assert sum(line.startswith("- [OPEN] #") for line in section.splitlines()) == 20
    assert "try 2 on 20:" in section, "the newest issue keeps its latest attempt"
    assert "on 1:" not in section, "the oldest issue's attempts go first"
    fit = layout.sections["open"]
    assert fit.left_out == [] and fit.lessons_left_out > 0


def test_a_full_decisions_section_counts_what_it_leaves_out(tmp_path):
    events = [Event(type="decision", summary=f"decision {i:02d} {LONG}") for i in range(30)]
    layout = summary_layout(events, tmp_path)
    section = _section(layout.text, "Decisions")
    fit = layout.sections["decisions"]

    assert len(section) <= DECISIONS_BUDGET
    assert fit.total == 30 and 0 < fit.shown < 15
    assert f"- ...{30 - fit.shown} earlier decisions not shown" in section
    assert [e.summary[:11] for e in fit.left_out] == [
        f"decision {i:02d}" for i in range(30 - fit.shown)
    ]


def test_a_long_purpose_is_clipped_and_points_at_purpose_md(tmp_path):
    layout = summary_layout([], tmp_path, project_purpose="Checks logins for the web shop. " * 100)
    purpose = _section(layout.text, "Project purpose").strip()

    assert len(purpose) <= PURPOSE_BUDGET
    assert purpose.endswith("(full text in purpose.md)")
    assert layout.sections["purpose"].clipped


def test_a_superseded_note_leaves_the_summary(tmp_path):
    note = Event(type="note", summary="deploys go through the staging box")
    events = [note, Event(type="decision", summary="deploys go straight to prod", supersedes=note.id)]

    summary = build_summary(events, tmp_path)

    assert "staging box" not in summary
    assert "straight to prod" in summary
