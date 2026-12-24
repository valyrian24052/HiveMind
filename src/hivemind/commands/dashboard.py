"""hm dashboard — every registered project in one local page.

Serves the pages from a server bound to 127.0.0.1 for as long as the command
runs: the list of projects at `/`, and each project's own view (overview,
timeline, issues, decisions and notes, files, map, plan and review) at
`/p/<id>`, where a person can also edit, add and remove decisions and notes,
close issues and tidy what the review finds. Every page comes in two views:
the developer view, and the simple view (the same memory in plain words);
`--simple` starts in the simple one. The pages themselves live in
`hivemind.dashboard`.

Design invariants: GLOBAL VIEW, NOT GLOBAL STORE. Every request reads each
project's own `.hivemind/`; nothing is copied into a central database, and
HiveMind writes no dashboard to disk: a fixed folder holding every client's
memory would be readable by any agent session. The only writes are the
changes a person makes on a project's page, into that project's memory. Discovery is the opt-in
registry (`~/.hivemind/projects.json`), never a filesystem crawl.
"""
from __future__ import annotations

import webbrowser

import typer

from hivemind.dashboard.data import FEED_LIMIT  # noqa: F401 - tests read it here
from hivemind.dashboard.server import global_html, make_server
from hivemind.glyphs import ARROW, RUNNING
from hivemind.storage import registered_projects


def _global_html() -> tuple[str, int]:
    """The list page, read now, and how many projects it shows."""
    return global_html()


def run(open_browser: bool = True, port: int = 8787, simple: bool = False) -> None:
    """Serve the dashboard on 127.0.0.1 until Ctrl+C. It writes only the
    changes made on a project's page, to that project's memory. `simple`
    opens the simple view (a view someone switches to on a page still wins)."""
    import signal

    if not registered_projects():
        typer.echo(
            "No projects registered yet. Run `hm init` in a repo first — "
            "each init adds the project to ~/.hivemind/projects.json."
        )
        raise typer.Exit(0)

    try:
        server = make_server(port, view="simple" if simple else "developer")
    except OSError:
        typer.echo(f"Port {port} is busy. Pick another with `hm dashboard --port <N>`.")
        raise typer.Exit(1)

    # Explicitly convert Ctrl+C (SIGINT) and `kill` (SIGTERM) into a clean stop.
    # Setting SIGINT here also overrides the SIG_IGN a shell hands to background
    # jobs, so the server is always interruptible.
    def _stop(*_):
        raise KeyboardInterrupt

    try:
        signal.signal(signal.SIGINT, _stop)
        signal.signal(signal.SIGTERM, _stop)
    except (ValueError, OSError):
        pass  # not the main thread (e.g. under a test harness) — Ctrl+C still works

    url = f"http://127.0.0.1:{server.server_address[1]}" + ("/?view=simple" if simple else "")
    typer.echo("")
    typer.echo(f"  {RUNNING} HiveMind dashboard  {ARROW}  {url}")
    typer.echo("    Reads every project's files fresh on each load. It changes memory")
    typer.echo("    only when you edit it on a project's page; each change is listed")
    typer.echo("    here. Press Ctrl+C to stop.")
    typer.echo("")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        typer.echo("\n  Stopped. Nothing left running.")
    finally:
        server.shutdown()
        server.server_close()
