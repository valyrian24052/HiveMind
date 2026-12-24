from __future__ import annotations

from pathlib import Path

import typer

from hivemind.glyphs import configure_stdio
from hivemind.commands import attempt as attempt_command
from hivemind.commands import auto_capture as auto_capture_command
from hivemind.commands import backfill as backfill_command
from hivemind.commands import brief as brief_command
from hivemind.commands import context as context_command
from hivemind.commands import decision as decision_command
from hivemind.commands import doctor as doctor_command
from hivemind.commands import export as export_command
from hivemind.commands import fix as fix_command
from hivemind.commands import agent_hooks as agent_hooks_command
from hivemind.commands import hooks as hooks_command
from hivemind.commands import init as init_command
from hivemind.commands import instructions as instructions_command
from hivemind.commands import log as log_command
from hivemind.commands import map as map_command
from hivemind.commands import note as note_command
from hivemind.commands import precheck as precheck_command
from hivemind.commands.project import project_app
from hivemind.commands import regenerate as regenerate_command
from hivemind.commands import score as score_command
from hivemind.commands import search as search_command
from hivemind.commands import show as show_command
from hivemind.commands import stats as stats_command
from hivemind.commands import dashboard as dashboard_command
from hivemind.commands import plan as plan_command
from hivemind.commands import watch as watch_command
from hivemind.commands import wrap as wrap_command
from hivemind.storage import HiveMindError

app = typer.Typer(
    help="Project memory for humans and AI tools.",
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(project_app, name="project")


def _print_version(value: bool) -> None:
    if value:
        from hivemind import __version__

        typer.echo(f"HiveMind {__version__}")
        raise typer.Exit()


@app.callback()
def callback(
    version: bool = typer.Option(
        False, "--version", callback=_print_version, is_eager=True,
        help="Show the HiveMind version and exit.",
    ),
) -> None:
    """Capture issues, attempts, fixes, decisions, and notes for this repo."""


@app.command()
def init(
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what hm init would do, and write nothing."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Don't ask before writing (or, with --undo, before deleting)."),
    undo: bool = typer.Option(False, "--undo", help="Disconnect this folder from HiveMind and delete its memory."),
    share: bool = typer.Option(False, "--share", help="Commit the shared parts of memory (summary, purpose, issues) instead of keeping it all on this machine."),
    bridge: bool = typer.Option(False, "--bridge", help="Also add the HiveMind block to CLAUDE.md and AGENTS.md, for clients without the session hook."),
    watch: bool = typer.Option(False, "--watch", help="Start the background file watcher."),
    skip: list[str] = typer.Option([], "--skip", help="Skip a seeder: map, purpose, structure, git, adr, agent-docs, claude-memory, or an add-on's name. Repeat for several. claude-memory-redirect leaves Claude Code's memory in Claude Code's own folder."),
    no_hooks: bool = typer.Option(False, "--no-hooks", help="Skip git hook installation."),
    no_watch: bool = typer.Option(False, "--no-watch", hidden=True, help="The watcher is off by default; kept for old scripts."),
    no_backfill: bool = typer.Option(False, "--no-backfill", help="Skip ingesting recent git history (same as --skip git)."),
    no_claude_md: bool = typer.Option(False, "--no-claude-md", hidden=True, help="CLAUDE.md is left alone by default; kept for old scripts."),
    no_stack_detect: bool = typer.Option(False, "--no-stack-detect", hidden=True, help="Does nothing now (same as --skip map); kept for old scripts."),
    no_mcp_config: bool = typer.Option(False, "--no-mcp-config", help="Don't run the machine setup (hm setup) for your AI assistants."),
    mcp_config_single: bool = typer.Option(False, "--mcp-config-single", help="Also print an MCP config pinned to this project, for other clients."),
    no_structure: bool = typer.Option(False, "--no-structure", help="Skip the code-structure cache (same as --skip structure)."),
    agent: list[str] = typer.Option(
        [], "--agent",
        help="Which AI assistants to use: claude-code, codex or both. Remembered "
             "for this computer. cursor, antigravity and claude-desktop are also "
             "accepted, and connected once.",
    ),
) -> None:
    """Set this folder up for HiveMind: memory, seeding, and your AI assistants."""
    init_command.run(
        no_hooks=no_hooks, no_watch=no_watch,
        no_backfill=no_backfill, no_claude_md=no_claude_md,
        no_stack_detect=no_stack_detect, no_mcp_config=no_mcp_config,
        mcp_config_single=mcp_config_single,
        no_structure=no_structure,
        agents=agent,
        dry_run=dry_run, yes=yes, share=share, bridge=bridge,
        watch=watch, skip=skip, undo=undo,
    )


@app.command("setup")
def setup(
    agent: list[str] = typer.Option([], "--agent", help="Which AI assistants to use: claude-code, codex or both. Remembered for this computer."),
    remove: bool = typer.Option(False, "--remove", help="Disconnect HiveMind from your AI assistants on this computer. Project memory is kept."),
    print_config: bool = typer.Option(False, "--print-config", help="Print an MCP config to paste into another AI client, and change nothing."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Don't ask anything."),
) -> None:
    """Connect HiveMind to your AI assistants, once for all projects (hm init runs this)."""
    from hivemind.commands import setup as setup_command

    setup_command.run(agent=agent, remove=remove, print_config=print_config, yes=yes)


@app.command("check")
def check() -> None:
    """Show what is set up for this project and this computer (exit 1 if something needs doing)."""
    from hivemind.commands import check as check_command

    check_command.run()


@app.command()
def instructions() -> None:
    """Print AI instructions for this project."""
    instructions_command.run()


@app.command("plan")
def plan(
    add: str | None = typer.Argument(
        None, help="Optional: append this as a bullet under Ideas. "
                   "Omit to print plan.md.",
    ),
) -> None:
    """Print the project plan (intent file) — or append an idea with `hm plan \"...\"`.

    plan.md holds ideas + plans (what you MEAN to do). It is NOT the event log —
    it's edited directly (by you or your AI), never logged as events.
    """
    plan_command.run(add=add)


@app.command("map")
def project_map(
    path: str | None = typer.Argument(None, help="A folder or file: its files, or the file's outline. Leave out for the overview."),
    find: str | None = typer.Option(None, "--find", help="Where a function, class, method or variable is defined and used."),
    uses: str | None = typer.Option(None, "--uses", help="What uses a definition or a file (the dependency graph)."),
    depth: int = typer.Option(1, "--depth", help="With --uses: 2 or 3 adds what uses those. At most 4."),
    build: bool = typer.Option(
        False, "--build",
        help="Read every file again into .hivemind/code_map.json. Not needed "
             "day to day: the map follows edits and refreshes before each question.",
    ),
) -> None:
    """The code map: folders, files, definitions and who uses what."""
    map_command.run(path=path, find=find, uses=uses, depth=depth, build=build)


@app.command()
def log(
    text: str,
    at: str | None = typer.Option(None, "--at", help="Location (e.g. file:line, class.method)"),
) -> None:
    """Start a new issue."""
    log_command.run(text, location=at)


@app.command()
def attempt(
    text: str,
    worked: bool = typer.Option(False, "--worked", help="Mark the attempt as worked."),
    failed: bool = typer.Option(False, "--failed", help="Mark the attempt as failed."),
    partial: bool = typer.Option(False, "--partial", help="Mark the attempt as partial."),
    at: str | None = typer.Option(None, "--at", help="Location (e.g. file:line, class.method)"),
    issue: str | None = typer.Option(None, "--issue", help="Attach to a specific issue ID (e.g. 0042)."),
    auto_issue: bool = typer.Option(
        False, "--auto-issue",
        help="If no active issue exists, auto-create one from this attempt's text.",
    ),
) -> None:
    """Record an attempt on the current issue."""
    attempt_command.run(
        text, worked=worked, failed=failed, partial=partial,
        location=at, issue=issue, auto_issue=auto_issue,
    )


@app.command()
def fix(
    text: str,
    at: str | None = typer.Option(
        None,
        "--at",
        help="Location (e.g. file:line, class.method)",
    ),
    issue: str | None = typer.Option(
        None,
        "--issue",
        help="Close a specific issue ID instead of the active issue (e.g. 0042).",
    ),
) -> None:
    """Record a fix and close the active issue, or a specific issue with --issue."""
    fix_command.run(text, location=at, issue=issue)


@app.command()
def decision(
    text: str,
    at: str | None = typer.Option(None, "--at", help="Location (e.g. file:line, class.method)"),
    supersedes: str | None = typer.Option(
        None, "--supersedes",
        help="Event id (or unique prefix) of a prior decision this one retires. "
             "The old event stays in the log, tagged (superseded); only the new "
             "one appears in summary.md.",
    ),
) -> None:
    """Record a decision (optionally retiring a prior one)."""
    try:
        decision_command.run(text, location=at, supersedes=supersedes)
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc


@app.command()
def note(
    text: str,
    at: str | None = typer.Option(None, "--at", help="Location (e.g. file:line, class.method)"),
) -> None:
    """Record a free-form note."""
    note_command.run(text, location=at)


@app.command()
def show() -> None:
    """Print the current summary.md."""
    show_command.run()


@app.command()
def search(
    query: str,
    regex: bool = typer.Option(
        False, "--regex", "-r",
        help="Treat query as a case-insensitive Python regex (enables OR-patterns).",
    ),
    failed_only: bool = typer.Option(
        False, "--failed-only",
        help="Only show failed attempts — the project's catalogue of dead ends.",
    ),
    semantic: bool = typer.Option(
        False, "--semantic",
        help="Find similar wording, not just the exact words. Runs on this computer.",
    ),
    superseded: bool = typer.Option(
        False, "--superseded",
        help="Also show decisions that a newer decision replaced.",
    ),
    limit: int = typer.Option(
        search_command.DEFAULT_LIMIT, "--limit", "-n", min=1,
        help="How many results to show, best first.",
    ),
) -> None:
    """Search this project's memory, best matches first.

    Finds events with every word of the query, in any order. Add --regex for
    patterns like 'carousel|favicon', or --semantic for similar wording.
    """
    search_command.run(
        query, regex=regex, failed_only=failed_only,
        semantic=semantic, superseded=superseded, limit=limit,
    )


@app.command()
def regenerate() -> None:
    """Rebuild summary.md from events.jsonl."""
    regenerate_command.run()


@app.command()
def review() -> None:
    """List memory worth tidying: repeats, clashes, out-of-date entries."""
    from hivemind.commands import review as review_command

    review_command.run()


@app.command()
def brief() -> None:
    """One-screen session-start briefing: warnings, stale memories, open
    issues, recent decisions, stack gotchas, and the prevention score."""
    brief_command.run()


@app.command()
def export(
    claude_md: bool = typer.Option(
        True, "--claude-md/--no-claude-md",
        help="Write the memory block into CLAUDE.md (default).",
    ),
    cursor: bool = typer.Option(
        False, "--cursor", help="Also write the block into .cursorrules.",
    ),
    stdout: bool = typer.Option(
        False, "--stdout", help="Print the block instead of writing files.",
    ),
    fmt: str | None = typer.Option(
        None, "--format", "-f",
        help="Export this project's whole memory instead, as md or json. "
             "Printed, or saved with --output.",
    ),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="With --format: save to this file.",
    ),
) -> None:
    """Compile live memory (decisions, gotchas, failed approaches) into
    CLAUDE.md so agents without MCP inherit the project's judgment.
    With --format, export this one project's whole memory instead."""
    if fmt is not None or output is not None:
        from hivemind.commands import export_memory

        guessed = "json" if output is not None and output.suffix.lower() == ".json" else "md"
        export_memory.run(fmt or guessed, output=output)
        return
    export_command.run(claude_md=claude_md, cursor=cursor, stdout=stdout)


@app.command()
def forget(
    event_id: str = typer.Argument(..., help="The record's id (evt_...) or its first characters. `hm search` shows ids."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Don't ask first. Needed outside a terminal."),
    with_issue: bool = typer.Option(False, "--with-issue", help="Also remove the whole issue it belongs to: the issue, its attempts and its fix."),
) -> None:
    """Remove a record from memory for good, e.g. a secret logged by mistake."""
    from hivemind.commands import forget as forget_command

    forget_command.main(event_id, yes=yes, with_issue=with_issue)


@app.command()
def edit(
    event_id: str = typer.Argument(..., help="The record's id (evt_...) or its first characters. `hm search` shows ids."),
    summary: str | None = typer.Option(None, "--summary", "-s", help="The corrected text."),
    notes: str | None = typer.Option(None, "--notes", help="New notes for it; \"\" removes them."),
    location: str | None = typer.Option(None, "--location", help="The file or folder it is about, e.g. after a file moved; \"\" removes it."),
) -> None:
    """Correct a record's text in place. Its id and date stay the same."""
    from hivemind.commands import edit as edit_command

    edit_command.main(event_id, summary=summary, notes=notes, location=location)


@app.command("doctor")
def doctor(
    fix: bool = typer.Option(False, "--fix", help="Apply the fixes, not just report them."),
    depth: int = typer.Option(4, "--depth", "-d", help="How deep to scan for projects."),
    path: list[Path] = typer.Option(None, "--path", "-p", help="Scan here instead of the usual places."),
) -> None:
    """Check your setup: unregistered projects, stale entries, pinned configs."""
    doctor_command.run(fix=fix, depth=depth, roots=list(path) if path else None)


@app.command("dashboard")
def dashboard(
    open_browser: bool = typer.Option(
        True, "--open/--no-open",
        help="Open the page in the default browser.",
    ),
    port: int = typer.Option(
        8787, "--port",
        help="Port on 127.0.0.1 (default 8787).",
    ),
    serve: bool = typer.Option(
        True, "--serve", hidden=True,
        help="Accepted for old habits; serving is the only mode.",
    ),
    simple: bool = typer.Option(
        False, "--simple",
        help="Open the simple view: the same memory in plain words, for people who read and tidy it.",
    ),
) -> None:
    """Every registered project in one local page, until Ctrl+C.

    Serves the dashboard on 127.0.0.1 and reads each project's own
    .hivemind/ on every load, so Refresh shows the latest. Open a project
    for its timeline, issues, decisions, files, map and plan. Nothing is
    written to disk except the changes made on a page. Each page can switch
    between the developer view and the simple view; --simple starts in the
    simple one.
    """
    dashboard_command.run(open_browser=open_browser, port=port, simple=simple)


@app.command()
def backfill(limit: int = typer.Option(20, help="Number of commits to scan.")) -> None:
    """Auto-populate memory from git history."""
    backfill_command.run(limit=limit)


@app.command()
def hooks(
    action: str = typer.Argument("install", help="Action: install, uninstall, status or set."),
    name: str | None = typer.Argument(None, help="With set: the hook to change, e.g. stop_reminder."),
    value: str | None = typer.Argument(None, help="With set: on or off."),
    machine: bool = typer.Option(
        False, "--machine",
        help="With set: change it for every project on this computer, not just this one.",
    ),
    agent: str = typer.Option(
        "", "--agent",
        help="Install the edit hook for an agent instead of the git hooks: "
             "claude-code or codex.",
    ),
    project: bool = typer.Option(
        False, "--project",
        help="With --agent: write the current project's config instead of your "
             "user config (~/.claude/settings.json, ~/.codex/hooks.json).",
    ),
) -> None:
    """Manage HiveMind git hooks, the Claude Code hooks (--agent), and which hooks are on (status, set)."""
    if action in ("status", "set"):
        from hivemind.commands import hook_settings

        hook_settings.run(action, name, value, machine=machine)
    elif agent:
        agent_hooks_command.run(action=action, agent=agent, project=project)
    else:
        hooks_command.run(action=action)


@app.command("import")
def import_(
    path: Path | None = typer.Argument(None, help="The export file to import, or claude-memory for what Claude Code remembers about this folder."),
    source: str | None = typer.Option(None, "--from", help="Where the file comes from: agentmemory or mem0."),
    apply: bool = typer.Option(False, "--apply", help="Write the events. Without it, only show what would be imported."),
    source_project: str | None = typer.Option(
        None, "--source-project",
        help="agentmemory only: take the records of this project path instead of "
             "this repo's own path (for a repo that moved).",
    ),
) -> None:
    """Import decisions, lessons and past failures from another memory tool,
    or Claude Code's own memory of this folder (hm import claude-memory)."""
    from hivemind import claude_memory
    from hivemind.commands import import_memory

    if claude_memory.wanted(path, source):
        if source_project is not None:
            typer.echo("--source-project applies to agentmemory only.", err=True)
            raise typer.Exit(1)
        claude_memory.run(apply=apply)
        return
    if path is None or source is None:
        typer.echo(
            "Give the export file and where it comes from, e.g. "
            "hm import export.json --from mem0. For Claude Code's memory of this "
            "folder: hm import claude-memory",
            err=True,
        )
        raise typer.Exit(1)
    import_memory.run(path, source, apply=apply, source_project=source_project)


@app.command("_auto-capture", hidden=True)
def auto_capture(
    trigger: str = typer.Argument("commit", help="Trigger type: commit, merge."),
) -> None:
    """Internal: called by git hooks to auto-capture events."""
    auto_capture_command.run(trigger=trigger)


@app.command()
def stats(
    fmt: str = typer.Option("text", "--format", "-f", help="Output format: text, json."),
) -> None:
    """Show AI token savings and ROI."""
    stats_command.run(fmt=fmt)


@app.command()
def score(
    fmt: str = typer.Option("text", "--format", "-f", help="Output format: text, json, badge."),
    since: str | None = typer.Option(None, "--since", help="Time window (e.g. 30d, 4w, 2m)."),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Show detailed breakdown."),
) -> None:
    """Show failure prevention score and ROI metrics."""
    score_command.run(fmt=fmt, since=since, verbose=verbose)


@app.command()
def context(
    tokens: int = typer.Option(2000, "--tokens", "-t", help="Token budget."),
    focus: str | None = typer.Option(None, "--focus", help="Focus on file or directory."),
    recent: str | None = typer.Option(None, "--recent", help="Time window (e.g. 3d, 2w)."),
    fmt: str = typer.Option("md", "--format", "-f", help="Output format: md, json."),
) -> None:
    """Generate token-budgeted project context for AI agents."""
    context_command.run(tokens=tokens, focus=focus, recent=recent, fmt=fmt)


@app.command()
def precheck(
    files: list[str] = typer.Argument(
        None,
        help="Specific files to check (e.g. `hm precheck payment.py auth.py`). "
             "Default: staged files.",
    ),
    level: str = typer.Option("warn", "--level", "-l", help="Strictness: info, warn, block."),
    working: bool = typer.Option(False, "--working", help="Check working tree instead of staged."),
    quiet: bool = typer.Option(False, "--quiet", "-q", help="Only output if warnings present."),
    snooze: str | None = typer.Option(
        None, "--snooze",
        help="Silence precheck warnings for a duration (30m, 2h, 1d). "
             "The snooze is logged to memory, so the silence is audited.",
    ),
    unsnooze: bool = typer.Option(
        False, "--unsnooze", help="Re-enable warnings before the snooze expires.",
    ),
) -> None:
    """Check staged changes (or named files) against project memory."""
    precheck_command.run(
        level=level, working=working, quiet=quiet,
        files=files or None, snooze=snooze, unsnooze=unsnooze,
    )


@app.command()
def watch(
    daemon: bool = typer.Option(False, "--daemon", help="Run in background as a daemon."),
    stop: bool = typer.Option(False, "--stop", help="Stop the running watcher."),
    status: bool = typer.Option(False, "--status", help="Show watcher status."),
    worker: bool = typer.Option(False, "--worker", hidden=True, help="Internal background worker."),
) -> None:
    """Watch file activity in real-time and log churn events (opt-in)."""
    watch_command.run(daemon=daemon, stop=stop, status=status, worker=worker)


@app.command()
def wrap(
    agent: str = typer.Argument("claude", help="Agent to wrap: claude, cursor, aider, generic."),
    tokens: int = typer.Option(2000, "--tokens", "-t", help="Context token budget."),
    focus: str | None = typer.Option(None, "--focus", help="Focus on file or directory."),
    recent: str | None = typer.Option(None, "--recent", help="Time window (e.g. 3d, 2w)."),
    preview: bool = typer.Option(False, "--preview", help="Show context without injecting."),
    no_warnings: bool = typer.Option(False, "--no-warnings", help="Skip failure warnings."),
) -> None:
    """Wrap an AI agent with auto-injected project memory."""
    wrap_command.run(
        agent=agent, tokens=tokens, focus=focus, recent=recent,
        preview=preview, no_warnings=no_warnings,
    )


def _upgrade_notice() -> None:
    """Say once, after an upgrade, that the setup may want a look.

    A wheel install runs none of our code, so the first CLI run afterwards is
    the only moment we can notice. It is a nudge and nothing more: nothing is
    scanned or written until the user runs `hm doctor` themselves.
    """
    try:
        from hivemind import __version__
        from hivemind.project_registry import record_version, seen_version

        previous = seen_version()
        if previous == __version__:
            return
        record_version(__version__)
        if previous is None:
            return  # first ever run — `hm init` explains itself already
        typer.secho(
            f"\nHiveMind upgraded to {__version__}.",
            fg=typer.colors.CYAN,
        )
        # Projects refresh their own instructions and Claude memory setting
        # at their next session start (self_refresh.py); `hm setup` does
        # every registered project now, and re-registers the hooks.
        typer.echo("  Projects update themselves the next time you open Claude in them.")
        typer.echo("  To update every project and the hooks now:  hm setup")
        typer.echo("  Check your setup with:  hm check\n")
    except Exception:
        # A notice must never be the reason a command fails.
        pass


def main() -> None:
    # Before anything prints. A legacy Windows console runs a code page that
    # cannot encode our box-drawing glyphs, and an unencodable character does
    # not degrade — it raises, mid-command, after the side effects have
    # already landed (#18).
    configure_stdio()
    _upgrade_notice()
    try:
        app()
    except HiveMindError as exc:
        typer.echo(f"Error: {exc}", err=True)
        # SystemExit, not typer.Exit: nothing catches typer.Exit here, so it
        # escaped main() and Python printed the whole chained traceback under
        # the message. An expected condition — "no open issue yet" — was being
        # reported as a crash.
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
