from __future__ import annotations

from pathlib import Path

import typer

from hivemind import retrieval
from hivemind.models import superseded_ids
from hivemind.storage import read_events

DEFAULT_LIMIT = 20


def run(
    query: str,
    regex: bool = False,
    failed_only: bool = False,
    semantic: bool = False,
    superseded: bool = False,
    limit: int = DEFAULT_LIMIT,
    root: Path | None = None,
) -> None:
    """Search this project's events, best matches first.

    By default an event matches when it holds every word of the query, in
    any order, or the query exactly as typed. ``--regex`` takes a Python
    regex instead, OR-patterns like ``"carousel|favicon"`` included
    (L-027c). ``--semantic`` finds similar wording. ``--failed-only``
    narrows the result to failed attempts, the project's catalogue of dead
    ends. Decisions a newer decision replaced stay hidden unless
    ``--superseded`` is given.
    """
    if regex and semantic:
        typer.echo("Use --regex or --semantic, not both.", err=True)
        raise typer.Exit(1)
    events = read_events(root)
    results = retrieval.search(
        query,
        root=root,
        mode="semantic" if semantic else "keyword",
        regex=regex,
        include_superseded=superseded,
        events=events,
        retired=superseded_ids(events),
    )
    hits = results.hits
    if failed_only:
        hits = [
            hit for hit in hits
            if hit.event.type == "attempt" and hit.event.outcome == "failed"
        ]
    if not hits:
        if not regex and any(ch in query for ch in r"|*?+()[]\\"):
            typer.echo(
                "No matches. (Tip: plain words are the default — "
                "rerun with `--regex` if you intended an OR/regex pattern.)"
            )
        elif not (regex or semantic or failed_only) and len(query.split()) > 1:
            typer.echo("No matches. (Tip: add --semantic to find similar wording.)")
        else:
            typer.echo("No matches.")
        typer.echo('Once you find the answer, record it with hm note "..." so the next search finds it.')
    for hit in hits[:limit]:
        event = hit.event
        issue = f" #{event.issue_id}" if event.issue_id else ""
        outcome = f" ({event.outcome})" if event.outcome else ""
        retired_tag = " (superseded)" if hit.superseded else ""
        typer.echo(
            f"{event.timestamp} [{event.id}] {event.type}{issue}{outcome}: "
            f"{event.summary}{retired_tag}"
        )
    if len(hits) > limit:
        typer.echo(
            f"Showing the best {limit} of {len(hits)}. "
            f"Add --limit {len(hits)} to see them all."
        )
    if results.hidden and not failed_only:
        count = results.hidden
        typer.echo(
            f"{count} replaced decision{'s' if count != 1 else ''} not shown. "
            f"Add --superseded to include {'them' if count != 1 else 'it'}."
        )
