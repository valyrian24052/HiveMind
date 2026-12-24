"""`hm forget <event-id>`: remove a record from this project's memory for good.

For text that must not stay, such as a password or key recorded by mistake.
It asks first in a terminal and needs `--yes` anywhere else. No backup is
kept, because a backup would keep the secret too. See memory_control.py.
"""
from __future__ import annotations

from pathlib import Path

import typer

from hivemind import memory_control
from hivemind.storage import HiveMindError, is_local_only, require_mem_dir


def run(ref: str, yes: bool = False, with_issue: bool = False, root: Path | None = None) -> None:
    from hivemind import cold_start

    root_path = require_mem_dir(root).parent
    plan = memory_control.plan_forget(memory_control.load_log(root_path), ref, with_issue=with_issue)
    count = len(plan.removed)
    records = f"{count} record{'s' if count != 1 else ''}"

    typer.echo("This removes from memory, for good:")
    for event in plan.removed:
        typer.echo(f"  {memory_control.describe(event)}")
    if not yes:
        if not cold_start.interactive():
            typer.echo(
                "Error: hm forget cannot be undone. Run it in a terminal to confirm, "
                "or add --yes.",
                err=True,
            )
            raise typer.Exit(1)
        question = "Remove it?" if count == 1 else f"Remove these {records}?"
        if not typer.confirm(question, default=False):
            typer.echo("Nothing was removed.")
            raise typer.Exit(1)

    change = memory_control.forget(root_path, plan)
    typer.echo(f"Removed {records} from this project's memory.")
    for issue_id in plan.reopened:
        typer.echo(f"  Issue #{issue_id} shows as open again: its fix was removed.")
    for event in plan.revived:
        text = " ".join(event.summary.split())
        text = text if len(text) <= 70 else text[:67].rstrip() + "..."
        typer.echo(f"  An older decision shows again, as the one that replaced it is gone: {text}")
    for message in change.messages:
        typer.echo(f"  {message}")
    typer.echo("  No backup was kept, so this cannot be undone.")
    typer.echo("  If it was a password or key, change it anyway: an AI chat may already have seen it.")
    if not is_local_only(root_path):
        typer.echo("  This project's memory is shared through git, so older commits can still hold the text.")


def main(ref: str, yes: bool, with_issue: bool) -> None:
    """CLI entry: errors become a message and exit code 1."""
    try:
        run(ref, yes=yes, with_issue=with_issue)
    except HiveMindError as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1) from error
