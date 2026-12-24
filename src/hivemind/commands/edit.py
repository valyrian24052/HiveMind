"""`hm edit <event-id> --summary "..."`: correct a record in place.

The record keeps its id and date and gets an `edited_at` time. The old text
is not kept anywhere, and summary.md is rebuilt. `--location` points a record
at a file's new path after it moved. See memory_control.py.
"""
from __future__ import annotations

import sys
from pathlib import Path

import typer

from hivemind import memory_control
from hivemind.storage import HiveMindError, require_mem_dir


def run(
    ref: str,
    summary: str | None = None,
    notes: str | None = None,
    root: Path | None = None,
    location: str | None = None,
) -> None:
    root_path = require_mem_dir(root).parent
    event, change, fired = memory_control.edit(root_path, ref, summary=summary, notes=notes, location=location)
    if not change.events:
        typer.echo("Nothing to change: the record already says that.")
        return
    if fired:
        kinds = ", ".join(sorted(set(fired)))
        print(f"HiveMind: redacted {len(fired)} secret(s) before write ({kinds})", file=sys.stderr)
    typer.echo(f"Updated {event.type} {event.id}. Its id and date stay the same.")
    for message in change.messages:
        typer.echo(f"  {message}")
    typer.echo("  The old text was not kept.")


def main(ref: str, summary: str | None, notes: str | None, location: str | None = None) -> None:
    """CLI entry: errors become a message and exit code 1."""
    try:
        run(ref, summary=summary, notes=notes, location=location)
    except HiveMindError as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1) from error
