"""`hm check`: is this project, and this computer, set up for HiveMind?

The friendly front: the same checklist `hm init` ends with, for the project
the current folder is in, and the first message to paste while the first AI
pass is pending. Exits 1 when something still needs doing, so a script can
wait on it. Read only.

`hm doctor` stays for the machine-wide detail: projects with memory that are
not registered, registered projects whose memory is gone, and client configs
pinned to one repo.
"""
from __future__ import annotations

from pathlib import Path

import typer


def run(root: Path | None = None) -> None:
    from hivemind import checklist

    project = checklist.project_root(root)
    typer.echo(f"HiveMind check for {project}")
    items = checklist.build(project)
    for line in checklist.render(items):
        typer.echo(line)
    for line in checklist.next_steps(items):
        typer.echo(line)
    if checklist.needs_attention(items):
        raise typer.Exit(1)
