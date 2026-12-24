from __future__ import annotations

from pathlib import Path

import typer

from hivemind.models import Event
from hivemind.storage import (
    HiveMindError,
    active_issue_marker,
    append_event,
    get_git_commit,
    issue_exists,
    latest_open_issue_within,
    next_issue_id,
    normalize_issue_id,
    note_issue_number,
    read_events,
    write_current_issue,
)
from hivemind.summary import regenerate_summary

# How recent the most-recent OPEN issue must be for a markerless attempt
# to silently auto-attach. Beyond this, we error rather than misattribute.
AUTO_ATTACH_WINDOW_MINUTES = 5


def run(
    text: str,
    *,
    worked: bool,
    failed: bool,
    partial: bool,
    location: str | None = None,
    issue: str | None = None,
    auto_issue: bool = False,
    root: Path | None = None,
) -> Event:
    """Record an attempt on the active issue.

    Resolution order for the target issue:
      1. ``issue`` argument (explicit attribution).
      2. ``.hivemind/.current_issue`` marker (written by `hm log` / `hm fix`).
      3. The most-recent OPEN issue *if* opened within the last
         ``AUTO_ATTACH_WINDOW_MINUTES`` minutes — protects against the
         L-027a misattribution where a closed-then-attempted flow would
         silently latch onto an unrelated open issue.
      4. If ``auto_issue`` is true (or no recent issue exists at all),
         auto-create an implicit parent issue using ``text`` as its summary
         (L-008: removes the "no open issue" UX friction).
    """
    selected = [
        name for name, flag in [("worked", worked), ("failed", failed), ("partial", partial)] if flag
    ]
    if len(selected) > 1:
        raise HiveMindError("Use only one of --worked, --failed, or --partial.")

    events = read_events(root)

    issue_id: str | None = None
    if issue:
        # Same rules as `hm fix --issue`: `1` means `0001`, and an id with no
        # issue behind it is refused. Appending an attempt to a typo used to
        # leave an orphan group that crashed every later summary rebuild.
        issue_id = normalize_issue_id(issue)
        if issue_id is None or not issue_exists(events, issue_id):
            raise HiveMindError(
                f"Issue #{issue_id or issue.strip().lstrip('#') or '?'} was not found. "
                "Run `hm search <query>` or `hm brief` to find the issue ID."
            )
    else:
        issue_id = active_issue_marker(events, root) or latest_open_issue_within(
            events, minutes=AUTO_ATTACH_WINDOW_MINUTES
        )

    if issue_id is None:
        if not auto_issue:
            raise HiveMindError(
                "No active issue. Run `hm log \"<summary>\"` first, "
                "pass `--issue <id>` to attach explicitly, or rerun with "
                "`--auto-issue` to auto-create a parent issue from this attempt's text."
            )
        # Auto-create an implicit parent issue (L-008).
        new_id = next_issue_id(events, root)
        append_event(
            Event(
                type="issue",
                issue_id=new_id,
                summary=text,
                git_commit=get_git_commit(root),
                location=location,
            ),
            root,
        )
        note_issue_number(new_id, root)
        write_current_issue(new_id, root)
        issue_id = new_id

    outcome = selected[0] if selected else "partial"
    event = Event(
        type="attempt",
        issue_id=issue_id,
        summary=text,
        outcome=outcome,
        git_commit=get_git_commit(root),
        location=location,
    )
    append_event(event, root)
    regenerate_summary(root)
    typer.echo(f"Recorded {outcome} attempt on #{issue_id}")
    return event
