from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import typer

from hivemind import legacy
from hivemind.cold_start import BRIDGE_END, BRIDGE_MARKERS, BRIDGE_START
from hivemind.glyphs import ARROW, RULE_DOUBLE, WARN
from hivemind.storage import (
    MEM_DIR,
    initialize,
    purpose_path,
    refresh_ai_instructions,
)


def run(
    no_hooks: bool = False,
    no_watch: bool = False,
    no_backfill: bool = False,
    no_claude_md: bool = False,
    no_stack_detect: bool = False,
    no_mcp_config: bool = False,
    mcp_config_single: bool = False,
    no_structure: bool = False,
    root: Path | None = None,
    agents: list[str] | None = None,
    dry_run: bool = False,
    yes: bool = False,
    share: bool = False,
    bridge: bool = False,
    watch: bool = False,
    skip: list[str] | None = None,
    undo: bool = False,
) -> None:
    """Set a project up for HiveMind, or take that back (see cold_start.py).

    In a terminal it shows the plan once, asks which AI assistants to use
    only when this computer has no answer yet, confirms once, then does
    everything: the project's memory and seeding, the machine setup
    (`hm setup`, commands/setup.py), then the checklist. `--yes` asks nothing.

    The upstream flags still work: --no-backfill, --no-stack-detect and
    --no-structure skip the git, map and structure seeders.

    An older project's PROJECT_MAP.md is replaced first: its purpose moves
    to purpose.md and the file is deleted (purpose.migrate_map).
    """
    from hivemind import assistants, checklist, claude_redirect, cold_start
    from hivemind.commands import agent_setup
    from hivemind.commands import setup as machine

    root_path = (root or Path.cwd()).resolve()
    if undo:
        _undo(root_path, yes=yes, dry_run=dry_run)
        return

    # Check the names first, so a typo stops before anything is written.
    chosen, other_clients = assistants.parse(agents or [])
    if other_clients:
        agent_setup.resolve(other_clients)
    seeders, seeder_problems = cold_start.all_seeders()
    names = [seeder.name for seeder in seeders]
    skipped = set(skip or [])
    # Not a seeder: keeps Claude Code's memory where Claude Code puts it.
    redirect_skipped = claude_redirect.SKIP_NAME in skipped
    skipped.discard(claude_redirect.SKIP_NAME)
    unknown = skipped - set(names)
    if unknown:
        typer.echo(
            f"Unknown seeder: {', '.join(sorted(unknown))}. "
            f"Use one of: {', '.join(names + [claude_redirect.SKIP_NAME])}.",
            err=True,
        )
        raise typer.Exit(1)
    if no_backfill:
        skipped.add("git")
    if no_stack_detect:
        skipped.add("map")
    if no_structure:
        skipped.add("structure")

    reason = cold_start.unsafe_reason(root_path)
    if reason:
        typer.echo(
            f"Error: not setting up HiveMind in {root_path}: it is {reason}. Memory here "
            "would reach every folder inside it, so every client folder too. Run hm init "
            "inside one project's folder.",
            err=True,
        )
        raise typer.Exit(1)

    blocking, info = cold_start.warnings(root_path)
    connect = not no_mcp_config
    write_bridge = bridge and not no_claude_md
    start_watch = watch and not no_watch
    upgrade = legacy.needs_upgrade(root_path)
    # An older version's blocks go when this run upgrades the folder, or when
    # an earlier upgrade left some. While its memory folder is still here
    # next to the current one, they are left alone.
    leftovers = (
        legacy.legacy_leftovers(root_path)
        if upgrade or not legacy.has_legacy_memory(root_path) else []
    )
    asking = cold_start.interactive() and not yes
    known = chosen or assistants.remembered()
    will_ask = asking and connect and known is None and not assistants.client_setup_disabled()
    if dry_run or asking:
        typer.echo(f"HiveMind setup for {root_path}")
        if connect:
            assistant_rows = machine.plan_rows(
                known or assistants.default_choice(), will_ask=will_ask and not dry_run
            )
        else:
            assistant_rows = [("AI assistants", "left as they are (--no-mcp-config)")]
        for line in _plan_lines(
            root_path, share=share, bridge=write_bridge, watch=start_watch,
            hooks=not no_hooks, skipped=skipped, seeders=seeders,
            assistant_rows=assistant_rows, upgrade=upgrade, leftovers=leftovers,
            redirect_skipped=redirect_skipped,
        ):
            typer.echo(f"  {line}")
        for warning in blocking + info + seeder_problems:
            typer.echo(f"  {WARN} {warning}")
    if dry_run:
        typer.echo("\nDry run: nothing was written.")
        return
    if asking:
        if will_ask:
            chosen = known = assistants.ask()
        if not typer.confirm("\nSet it up?", default=not blocking):
            typer.echo("Nothing was written.")
            raise typer.Exit(1)
    elif blocking and not yes:
        for warning in blocking:
            typer.echo(f"{WARN} {warning}", err=True)
        typer.echo("Run hm init in a terminal to confirm, or add --yes.", err=True)
        raise typer.Exit(1)
    else:
        for warning in blocking + info + seeder_problems:
            typer.echo(f"  {WARN} {warning}")
    keys = known or assistants.default_choice()

    upgraded_entries = None
    if upgrade or leftovers:
        upgraded_entries = _upgrade_older_version(root_path, upgrade=upgrade)

    fresh = not (root_path / MEM_DIR).is_dir()
    from hivemind import purpose

    purpose.migrate_map(root_path)
    purpose_was_placeholder = _purpose_is_placeholder(root_path)
    path = initialize(root, share=share)
    typer.echo(f"Initialized {path}")
    if share:
        typer.echo("  Shared memory: summary, purpose and issues can be committed; the raw log is ignored.")
    else:
        typer.echo(f"  Memory stays on this machine: git ignores {MEM_DIR}/.")

    # initialize() leaves an existing AI_INSTRUCTIONS.md alone, so a project
    # made by an older release would keep that release's guidance for good.
    # Refresh it here, as each session start and `hm setup` also do
    # (self_refresh.py); no other command rewrites it.
    if refresh_ai_instructions(root):
        typer.echo(
            f"  Refreshed {MEM_DIR}/AI_INSTRUCTIONS.md to the current guidance "
            "(previous copy saved as AI_INSTRUCTIONS.md.bak)."
        )

    # HiveMind: the session hook tells Claude the project at session start, so
    # the client's CLAUDE.md and AGENTS.md are left alone unless --bridge asks
    # for the block (for clients without the hook, such as Codex or Cursor).
    if write_bridge:
        try:
            from hivemind.project_registry import load_registry, slugify

            record = load_registry().find(str(root_path))
            project_name = record.name if record else slugify(root_path.name)
        except Exception:
            project_name = root_path.name
        _ensure_claude_md(root_path, project_name)

    seeded: dict[str, int] = {}
    for seeder in seeders:
        if seeder.name in skipped:
            continue
        try:
            if seeder.preview(root_path) is None:
                continue
            seeded[seeder.name] = seeder.run(root_path)
        except Exception as error:  # noqa: BLE001 - one seeder never stops init
            typer.echo(f"  Seeder {seeder.name} failed and was skipped: {error}")
    if "purpose" in seeded:
        source = purpose.seeded_source(purpose_path(root_path).read_text(encoding="utf-8"))
        if source:
            typer.echo(f"  Project purpose: taken from {source}; the first AI session checks it.")
    if seeded.get("git"):
        typer.echo(f"  History: {seeded['git']} events from recent commits.")
    if "adr" in seeded:
        typer.echo(f"  Decision records: {seeded['adr']} recorded as decisions.")
    if seeded.get("agent-docs"):
        typer.echo("  Agent rule files: noted, not copied.")
    if seeded.get("claude-memory"):
        typer.echo(f"  Claude Code memory of this folder: {seeded['claude-memory']} notes copied in.")

    # After the seeders: the first init reads Claude Code's earlier memory
    # from ~/.claude; from now on Claude keeps it in .hivemind/claude-memory.
    if redirect_skipped:
        from hivemind import hook_config

        try:
            hook_config.write_setting(hook_config.project_config(root_path), claude_redirect.TOGGLE, False)
        except hook_config.SettingsError as error:
            typer.echo(f"  Claude Code's memory: could not record --skip {claude_redirect.SKIP_NAME} ({error}).")
    # Its earlier memory is copied into the project's folder too, unless
    # --skip claude-memory said to leave it out.
    outcome = claude_redirect.ensure(root_path, copy_old="claude-memory" not in skipped)
    typer.echo(f"  Claude Code's memory: {outcome.message}.")
    for line in outcome.notes:
        typer.echo(f"    {line}")

    if not no_hooks:
        hooks_dir = root_path / ".git" / "hooks"
        if hooks_dir.exists():
            from hivemind.commands.hooks import install_hooks

            install_hooks(hooks_dir)
            typer.echo("  Auto-capture active — commits and merges are logged (this clone only).")
        else:
            typer.echo(
                "  Note: No .git directory found. Run `hm hooks install` after `git init`."
            )

    if start_watch:
        _try_auto_start_watch(root_path)

    steps = []
    if connect:
        typer.echo(f"\nConnecting {assistants.label(keys)}, once for all projects:")
        steps = machine.machine_setup(keys)
        machine.print_steps(steps)
    if chosen is not None:
        assistants.remember(keys)
    if upgrade:
        hint = legacy.older_claude_entry(root_path)
        if hint:
            typer.echo(f"  {hint}")
    others_ok = True
    if other_clients:
        typer.echo("")
        typer.echo("  Connecting your other AI clients (their user config, every project):")
        others_ok = agent_setup.run(other_clients)
    if mcp_config_single:
        _print_mcp_config(root_path, single_project=True)

    previous = cold_start.read_setup(root_path)
    if previous.get("status") == "done":
        status = "done"
    elif fresh or purpose_was_placeholder:
        status = "pending"
    else:
        status = previous.get("status", "done")
    now = _now()
    # Which seeders ran, with how many events each added. A re-run seeds
    # nothing new, so its zeros do not replace an earlier run's counts.
    counts = dict(previous.get("seeded") or {})
    for name, added in seeded.items():
        if added or name not in counts:
            counts[name] = added
    record = {
        "version": 1,
        "status": status,
        "created_at": previous.get("created_at", now),
        "updated_at": now,
        "share": share,
        "bridge": write_bridge,
        "seeded": counts,
        "assistants": keys,
    }
    if upgraded_entries is not None:
        record["upgraded"] = {"from": legacy.LEGACY_MEM_DIR, "entries": upgraded_entries, "at": now}
    elif isinstance(previous.get("upgraded"), dict):
        record["upgraded"] = previous["upgraded"]
    if previous.get("completed_at"):
        record["completed_at"] = previous["completed_at"]
    cold_start.write_setup(root_path, record)

    items = checklist.build(root_path, keys)
    typer.echo("")
    for line in checklist.render(items):
        typer.echo(line)
    for line in checklist.next_steps(items, keys):
        typer.echo(line)
    if machine.failed(steps) or not others_ok:
        typer.echo("\nSome steps above need your attention.", err=True)
        raise typer.Exit(1)


def _now() -> str:
    import time

    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _upgrade_older_version(root: Path, *, upgrade: bool) -> int | None:
    """Bring a folder an older version set up onto the current names.

    Moves its memory into the current folder, keeps the project's name from
    the older project list, and takes the older blocks out of CLAUDE.md,
    AGENTS.md, .gitignore and the git hooks. The rest of init then runs as
    it does for any folder that already has memory. Returns how many
    entries the moved memory holds, or None when nothing was moved.
    """
    entries = None
    if upgrade:
        try:
            legacy.migrate_project(root)
        except OSError as error:
            typer.echo(
                f"Error: could not move {legacy.LEGACY_MEM_DIR}/ to {MEM_DIR}/ ({error}). "
                "Close what may be using it, such as an editor, a running watcher or an "
                "AI session in this folder, then run hm init again. Nothing was changed.",
                err=True,
            )
            raise typer.Exit(1)
        typer.echo(f"Upgraded older memory: moved {legacy.LEGACY_MEM_DIR}/ to {MEM_DIR}/.")
        count = _event_count(root)
        entries = int(count) if count.isdigit() else None
        try:
            record = legacy.import_registry_entry(root)
        except OSError as error:
            typer.echo(f"  Could not copy its name from the older project list ({error}).")
        else:
            if record is not None:
                typer.echo(f"  Kept its project name '{record.name}'.")
    for name in legacy.remove_legacy_leftovers(root):
        typer.echo(f"  Removed what the older version added to {name}.")
    return entries


def _purpose_is_placeholder(root: Path) -> bool:
    """True while nobody has written the project's purpose (nor hm init
    seeded one): purpose.md is missing, empty or the placeholder."""
    from hivemind import purpose

    try:
        text = (root / MEM_DIR / "purpose.md").read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        text = None
    return purpose.fillable(text)


def _event_count(root: Path) -> str:
    from hivemind.storage import read_events

    try:
        return str(len(read_events(root)))
    except Exception:  # noqa: BLE001 - a count for a message only
        return "?"


def _plan_lines(
    root: Path, *, share: bool, bridge: bool, watch: bool, hooks: bool,
    skipped: set[str], seeders, assistant_rows: list[tuple[str, str]],
    upgrade: bool = False, leftovers: list[str] | None = None,
    redirect_skipped: bool = False,
) -> list[str]:
    """What `hm init` is about to do, one line per step, without writing."""
    rows: list[tuple[str, str]] = []
    if upgrade:
        rows.append(("memory", f"upgrade older memory: move {legacy.LEGACY_MEM_DIR}/ to {MEM_DIR}/"))
    elif (root / MEM_DIR).is_dir():
        rows.append(("memory", f"keep the existing {MEM_DIR}/ ({_event_count(root)} events)"))
    else:
        rows.append(("memory", f"create {MEM_DIR}/"))
    if leftovers:
        rows.append(("older setup", f"remove what the older version added to {', '.join(leftovers)}"))
    if (root / MEM_DIR / "PROJECT_MAP.md").is_file():
        rows.append(("old map", "move its purpose to purpose.md, then delete PROJECT_MAP.md"))
    if share:
        rows.append(("git", "share it: commit summary, purpose and issues; ignore the raw log (.gitignore)"))
    else:
        rows.append(("git", f"keep memory on this machine ({MEM_DIR}/.gitignore ignores the folder)"))
    if bridge:
        rows.append(("your files", "add the HiveMind block to CLAUDE.md and AGENTS.md"))
    else:
        rows.append(("your files", "leave CLAUDE.md and AGENTS.md alone"))
    for seeder in seeders:
        if seeder.name in skipped:
            rows.append((f"seed {seeder.name}", "skipped"))
            continue
        try:
            what = seeder.preview(root)
        except Exception as error:  # noqa: BLE001 - an add-on's preview may fail
            what = f"could not check ({error})"
        if what:
            rows.append((f"seed {seeder.name}", what))
    from hivemind import claude_redirect

    rows.append(("Claude memory", claude_redirect.plan_row(root, redirect_skipped)))
    if hooks and (root / ".git").exists():
        rows.append(("git hooks", "capture commits and merges (.git/hooks, this clone only)"))
    if watch:
        rows.append(("watcher", "start it"))
    rows += assistant_rows
    width = max(len(label) for label, _ in rows) + 2
    return [f"{label:<{width}}{text}" for label, text in rows]


def _remove_tree(path: Path) -> None:
    import shutil
    import stat

    def retry(func, target, _info):
        os.chmod(target, stat.S_IWRITE)
        func(target)

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=retry)
    else:
        shutil.rmtree(path, onerror=retry)


def _undo(root: Path, *, yes: bool, dry_run: bool) -> None:
    """Disconnect a folder from HiveMind and delete its memory.

    Takes back what `hm init` does: the local Claude Code entry, the setting
    that keeps Claude Code's memory in `.hivemind/claude-memory`, the git
    hook blocks, a bridge block, `.hivemind/` lines in .gitignore, the
    project list entry, conversations bound to it, and finally `.hivemind/`.
    Blocks an older version wrote count as HiveMind's. An older version's
    memory folder is never deleted.
    """
    from hivemind import claude_redirect, cold_start
    from hivemind.commands.hooks import hooks_with_blocks, uninstall_hooks
    from hivemind.project_registry import load_registry, unregister

    memory = root / MEM_DIR
    hooks_dir = root / ".git" / "hooks"
    has_hooks = hooks_dir.is_dir() and bool(hooks_with_blocks(hooks_dir))
    bridged = cold_start.bridged_files(root)
    has_entries = cold_start.gitignore_has_entries(root)
    try:
        record = load_registry().find(str(root))
    except Exception:  # noqa: BLE001
        record = None
    connected = cold_start.local_server(root) is not None
    redirected = claude_redirect.read_state(root).kind in (
        claude_redirect.OURS, claude_redirect.MOVED, claude_redirect.PINNED,
    )

    steps: list[str] = []
    if connected:
        steps.append("disconnect Claude Code from this folder")
    if redirected:
        steps.append(
            f"remove HiveMind's setting from {claude_redirect.SETTINGS_SHOWN}: "
            "Claude Code keeps its memory in its own folder again"
        )
    if has_hooks:
        steps.append("remove HiveMind's blocks from .git/hooks")
    if bridged:
        steps.append(f"remove the HiveMind block from {' and '.join(bridged)}")
    if has_entries:
        steps.append(f"remove the {MEM_DIR}/ lines from .gitignore")
    if record is not None:
        steps.append("remove it from your project list")
    if memory.is_dir():
        steps.append("forget conversations bound to it")
        kept = _claude_memory_files(root)
        also = f", and {kept} file{'s' if kept != 1 else ''} of Claude Code's memory" if kept else ""
        steps.append(f"delete {MEM_DIR}/ ({_event_count(root)} events{also}); this cannot be undone")
    if not steps:
        typer.echo(f"No HiveMind setup in {root}; nothing to undo.")
        return
    typer.echo(f"Undo HiveMind setup for {root}")
    for step in steps:
        typer.echo(f"  - {step}")
    if dry_run:
        typer.echo("\nDry run: nothing was changed.")
        return
    if memory.is_dir() and not yes:
        if not cold_start.interactive():
            typer.echo(
                "Error: hm init --undo deletes this project's memory. Run it in a terminal "
                "to confirm, or add --yes.",
                err=True,
            )
            raise typer.Exit(1)
        if not typer.confirm("\nDelete this project's memory?", default=False):
            typer.echo("Nothing was changed.")
            raise typer.Exit(1)

    if connected:
        message = cold_start.disconnect_claude(root)
        if message:
            typer.echo(f"  {message}")
    if redirected:
        typer.echo(f"  Claude Code's memory: {claude_redirect.remove(root).message}.")
    if has_hooks:
        uninstall_hooks(hooks_dir)
    for name in cold_start.remove_bridge_blocks(root):
        typer.echo(f"  {name}: HiveMind block removed.")
    if has_entries and cold_start.remove_gitignore_entries(root):
        typer.echo(f"  .gitignore: {MEM_DIR}/ lines removed.")
    if record is not None:
        unregister(record.id)
        typer.echo(f"  Removed '{record.name}' from your project list.")
    if memory.is_dir():
        forgotten = cold_start.forget_conversations(root)
        if forgotten:
            typer.echo(f"  Forgot {forgotten} conversation(s) bound to it.")
        _remove_tree(memory)
        typer.echo(f"  Deleted {MEM_DIR}/.")
    typer.echo("Done.")


def _claude_memory_files(root: Path) -> int:
    from hivemind.claude_redirect import own_folder

    try:
        return sum(1 for path in own_folder(root).iterdir() if path.suffix.lower() == ".md")
    except OSError:
        return 0


# The markers are cold_start's, which also finds and removes the block.
_CLAUDE_MD_BRIDGE_START = BRIDGE_START
_CLAUDE_MD_BRIDGE_END = BRIDGE_END


def _claude_md_bridge(project_name: str | None = None) -> str:
    """The bridge block written into CLAUDE.md and AGENTS.md.

    It only points the agent at start_session, the same way the MCP server's
    `instructions=` field does (`mcp_server.py`): start_session returns the
    rules, so repeating them here would load them twice in every session.
    Keep the two in step — divergence between them was the L-031 finding:
    CLAUDE.md said "call get_summary first" while the MCP field said "call
    get_instructions first," confusing AI clients that read both.

    Markers (`>>> hivemind bridge >>>` / `<<< hivemind bridge <<<`) let
    us safely re-emit / replace the block on later `hm init` runs without
    clobbering the rest of the file.
    """
    # Naming the project is what stops the first tool call going out without
    # it. One server serves every repo, so a call that names no project gets
    # refused — correctly, since guessing would write into the wrong audit
    # trail — and the agent only learns the name from the error and retries.
    # That round trip happened on every session because nothing ever told it
    # (reported as #14 against 0.3.2).
    if project_name:
        named = f"This project is registered with HiveMind as **{project_name}**.\n"
        call = f'start_session(project="{project_name}")'
        brief = f"HiveMind brief for {project_name}"
    else:
        named, call, brief = "", "start_session()", "HiveMind brief"
    return (
        f"{_CLAUDE_MD_BRIDGE_START}\n"
        "## HiveMind\n\n"
        f"{named}"
        f"Call `{call}` once, before answering\n"
        f"questions about the project, unless a \"{brief}\" is\n"
        "already in context. It returns the project's rules, memory summary and\n"
        "plan: follow the rules. Without the HiveMind tools, read\n"
        "`.hivemind/AI_INSTRUCTIONS.md`.\n"
        f"{_CLAUDE_MD_BRIDGE_END}\n"
    )


def _ensure_bridge_file(
    path: Path, title: str, project_name: str | None = None
) -> None:
    """Create or safely-update one rule file with the HiveMind bridge block.

    The markers make this idempotent: a later `hm init` replaces the block in
    place and leaves everything the user wrote around it alone. A block an
    older version wrote under its own markers is replaced the same way.
    """
    bridge = _claude_md_bridge(project_name)
    label = path.name
    if path.exists():
        content = path.read_text(encoding="utf-8")
        for start_marker, end_marker in BRIDGE_MARKERS:
            start = content.find(start_marker)
            end = content.find(end_marker, start) if start >= 0 else -1
            if end >= 0:
                break
        if end >= 0:
            end += len(end_marker)
            new_content = content[:start] + bridge.rstrip() + content[end:]
            if new_content == content:
                return
            path.write_text(new_content, encoding="utf-8")
            typer.echo(f"  {label}: HiveMind bridge refreshed.")
            return
        path.write_text(content.rstrip("\n") + "\n\n" + bridge, encoding="utf-8")
        typer.echo(f"  {label}: HiveMind bridge appended.")
        return
    path.write_text(f"# {title}\n\n" + bridge, encoding="utf-8")
    typer.echo(f"  {label}: created with HiveMind bridge.")


def _ensure_claude_md(root: Path, project_name: str | None = None) -> None:
    """Write the bridge to both rule files agents actually read.

    CLAUDE.md alone was an assumption that stopped being true. Antigravity
    never reads it — a user reported copying the block into AGENTS.md by hand
    to make it work (#14) — and Codex reads AGENTS.md too.

    Both files, always, rather than detecting the client: `hm init` runs once
    and the choice of tool comes later, so detection would leave the file
    missing exactly when someone adopts a new one. Both are generated from the
    same function, so they cannot say different things.
    """
    _ensure_bridge_file(root / "CLAUDE.md", "CLAUDE.md", project_name)
    _ensure_bridge_file(root / "AGENTS.md", "AGENTS.md", project_name)


def _try_auto_backfill(root: Path) -> None:
    """Backfill recent git history into events.jsonl.

    Safe in all cases:
      - Fresh project (no commits) → silent no-op
      - Existing project → ingests last 20 commits, dedup'd against existing events
      - Not a git repo → silent skip
    """
    # Only run if we're in a git repo
    if not (root / ".git").exists():
        return

    try:
        from hivemind.commands.backfill import run as backfill_run
        # Capture stdout + stderr; we'll print our own one-liner.
        import io, contextlib
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            backfill_run(limit=20, root=root)
        # Extract success line if present; ignore "no git history" style errors.
        out = out_buf.getvalue().strip().splitlines()
        ingested = next((ln for ln in out if "Backfilled" in ln or "Added" in ln), None)
        if ingested:
            typer.echo(f"  History: {ingested.strip()}")
        # else: fresh repo or already up-to-date — stay quiet
    except Exception:
        # Never let backfill break init
        pass


def _try_auto_start_watch(root: Path) -> None:
    """Start hm watch --daemon automatically if the environment supports it."""
    # Skip in CI / pipelines
    ci_markers = ("CI", "CONTINUOUS_INTEGRATION", "GITHUB_ACTIONS", "GITLAB_CI",
                  "JENKINS_HOME", "TRAVIS", "CIRCLECI", "BUILDKITE")
    if any(os.environ.get(m) for m in ci_markers):
        return  # silently skip — don't spawn daemons in pipelines

    # Skip if stdout isn't a TTY (scripted / piped)
    if not sys.stdout.isatty():
        return

    # watchdog is a required dependency — start the daemon (handles its own fork-and-detach)
    try:
        from hivemind.commands.watch import _running_pid, _run_as_daemon

        if _running_pid(root) is not None:
            return  # Already running
        _run_as_daemon(root)
    except Exception:
        # Silent fallback — never block init on watcher failure
        pass


_COMMON_FOLDERS = {
    "src": "package or application code",
    "lib": "library code",
    "app": "application code",
    "tests": "test suite",
    "test": "test suite",
    "docs": "documentation",
    "examples": "examples / demos",
    "scripts": "scripts and utilities",
    "public": "static public assets",
    "assets": "images / fonts / static assets",
    "components": "UI components",
    "pages": "route pages",
}


# Top-level folders that never belong in a project map (deps, caches, VCS,
# build output, virtualenvs). Everything else is real project structure.
_IGNORE_FOLDERS = {
    ".git", ".hg", ".svn", ".hivemind", ".idea", ".vscode",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", "__pycache__",
    "node_modules", "venv", "env", "virtualenv", ".tox", ".eggs",
    "build", "dist", "target", ".gradle", "htmlcov", "coverage",
    ".next", ".nuxt", ".cache", "site-packages",
}


def _detect_main_folders(root: Path) -> list[tuple[str, str]]:
    """List the project's REAL top-level folders (skipping deps/caches/build).

    Walks the actual directory instead of matching a fixed name list, so the
    map reflects THIS project's structure (e.g. `core/`, `features/`) rather
    than only ever finding `src/`/`tests/`. Known names keep a friendly
    description; the rest are listed as-is for an AI session to annotate.
    """
    found: list[tuple[str, str]] = []
    try:
        entries = sorted(p for p in root.iterdir() if p.is_dir())
    except OSError:
        return found
    for path in entries:
        name = path.name
        if name.startswith(".") or name in _IGNORE_FOLDERS:
            continue
        found.append((name, _COMMON_FOLDERS.get(name, "")))
        if len(found) >= 15:  # keep the map readable on sprawling repos
            break
    return found


# ── L-049: print MCP client config block at end of init ─────────────────
#
# The first thing every new user asks after `hm init` is "how do I wire
# this into my client?" Printing the exact JSON they need (with the
# absolute Python path baked in to dodge the Claude-Desktop/Cursor PATH
# gotcha documented in the README) removes a whole class of support questions.

# Known client config locations. We READ these to tell the user what to change
# — HiveMind never edits an MCP client's settings. Printing the config is the
# whole contract; the user stays in control of their own tooling.
def _client_configs(project_root: Path | None = None) -> list[tuple[str, Path]]:
    """Where each client keeps its MCP settings.

    Built per call, not at import: a module-level Path.home() freezes the home
    directory for the life of the process, which is wrong for anything that
    changes HOME (tests, sandboxes) and hides the dependency.
    """
    home = Path.home()
    xdg = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
    # %APPDATA% is the client's own answer for where this lives. home/AppData/
    # Roaming is only the default it usually resolves to, and is wrong wherever
    # the profile is redirected — roaming profiles, OneDrive Known Folder Move,
    # most managed corporate setups.
    appdata = Path(os.environ.get("APPDATA") or (home / "AppData/Roaming"))
    local = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData/Local"))

    entries = [
        # macOS
        (
            "Claude Desktop",
            home / "Library/Application Support/Claude/claude_desktop_config.json",
        ),
        # Windows
        ("Claude Desktop", appdata / "Claude/claude_desktop_config.json"),
        # Linux — Claude Desktop has no official build, but the community ones
        # follow XDG, and $XDG_CONFIG_HOME is frequently moved off ~/.config.
        ("Claude Desktop", xdg / "Claude/claude_desktop_config.json"),
        # Same on every platform
        ("Cursor", home / ".cursor/mcp.json"),
        ("Antigravity", home / ".gemini/antigravity/mcp_config.json"),
        ("Codex", home / ".codex/config.toml"),
        ("Claude Code", home / ".claude.json"),
    ]

    # A Microsoft Store (MSIX) install runs in an AppContainer, where the app's
    # writes to %APPDATA% are redirected into the package's LocalCache. Inside
    # the container the config still appears at %APPDATA%\Claude — that is a
    # genuine view, not a fake one — but from any ordinary process it does not
    # exist there at all. Without this, doctor finds nothing on a Store install
    # and reports a clean bill of health while a pinned server is running, which
    # is worse than missing the problem: it ends the investigation.
    #
    # Glob the publisher hash rather than hardcoding it; sorted() keeps the
    # output stable when more than one package matches.
    try:
        for pkg in sorted((local / "Packages").glob("Claude_*")):
            entries.append((
                "Claude Desktop (Store)",
                pkg / "LocalCache/Roaming/Claude/claude_desktop_config.json",
            ))
    except OSError:
        pass

    if project_root is not None:
        # A per-repo config pins just as effectively as a global one. Doctor
        # cannot enumerate every repo on the machine, but the one you are
        # standing in is the one you are asking about.
        entries.append(("This project (.mcp.json)", project_root / ".mcp.json"))
        entries.append(
            ("This project (.cursor/mcp.json)", project_root / ".cursor/mcp.json")
        )

    return entries


def _hivemind_client_configs(
    project_root: Path | None = None,
) -> list[tuple[str, Path, str]]:
    """Every client config that mentions HiveMind, and whether it is pinned.

    Each entry is (client, path, state) where state is "pinned", "clean" or
    "unreadable".

    One scan, several callers. `hm doctor` needs the clean ones as well as the
    pinned ones so it can notice a config that was clean and has been pinned
    again — and a second scan somewhere else would drift from this one the
    first time a client changes how it stores things.
    """
    found = []
    for name, path in _client_configs(project_root):
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            continue          # not installed — nothing to say
        except OSError:
            # Present but unreadable: permissions, a lock, a broken link. This
            # used to be swallowed, which made "I could not look" identical to
            # "I looked and it is fine" — the same false-green that the Store
            # path bug produced, from a different direction.
            found.append((name, path, "unreadable"))
            continue
        if "hivemind" not in text:
            continue
        # Crude on purpose: JSON and TOML both, without parsing either. All
        # three pinning mechanisms count — args, cwd, and the environment
        # variable, which is how Claude Desktop configs usually do it.
        pinned = (
            "--root" in text
            or '"cwd"' in text
            or "cwd =" in text
            or "HIVEMIND_ROOT" in text
        )
        found.append((name, path, "pinned" if pinned else "clean"))
    return found


def _pinned_client_configs(
    project_root: Path | None = None,
) -> list[tuple[str, Path]]:
    """Client configs that still pin HiveMind to one repo.

    A 0.2.x user upgrading has `--root` (or a `cwd`) in their client config. It
    keeps working — but only for that one repository, so a project they init
    today is invisible to the server they already have. Detecting it is the
    difference between "it just works" and a silent dead end.
    """
    return [
        (name, path)
        for name, path, state in _hivemind_client_configs(project_root)
        if state == "pinned"
    ]


def _print_mcp_config(root: Path, single_project: bool = False, project_hint: bool = True) -> None:
    """Print a copy-pasteable MCP client config block + client-config paths.

    Since 0.3.0 the default is one server for every registered project: the
    config carries no --root, and each tool call names its project (or uses the
    active one). Paste it once and every repo you `hm init` from then on is
    served by it. `--mcp-config-single` still prints the pinned form, which
    stays supported and remains the stricter choice — a pinned server refuses
    to touch any repo but its own.
    """
    # Absolute path — subprocesses don't inherit shell PATH. json.dumps() rather
    # than the bare string: on Windows sys.executable is C:\Users\...\python.exe,
    # and pasting that raw produces JSON with invalid \U and \n escapes that the
    # client silently fails to parse.
    py_raw = sys.executable
    py = json.dumps(py_raw)[1:-1]
    bar = RULE_DOUBLE * 62
    typer.echo("")
    typer.echo(bar)
    if single_project:
        typer.echo("  MCP client configuration — this project only:")
    else:
        typer.echo("  MCP client configuration — paste this ONCE for all projects:")
    typer.echo("")
    typer.echo("    {")
    typer.echo('      "mcpServers": {')
    typer.echo('        "hivemind": {')
    typer.echo(f'          "command": "{py}",')
    typer.echo('          "args": [')
    if single_project:
        typer.echo('            "-m", "hivemind.mcp_server",')
        typer.echo(f'            "--root", "{root}"')
    else:
        typer.echo('            "-m", "hivemind.mcp_server"')
    typer.echo('          ]')
    typer.echo("        }")
    typer.echo("      }")
    typer.echo("    }")
    typer.echo("")
    if not single_project:
        # Upgraders are the ones most likely to get this wrong: their client
        # still holds a --root entry from an older release, so a newly inited
        # repo is invisible to it until that entry is replaced.
        try:
            from hivemind.project_registry import projects as _registered

            others = [p for p in _registered() if p.path != root]
        except Exception:
            others = []
        if others:
            typer.echo(
                f"  You already have {len(others)} other project(s) registered. "
                "The config"
            )
            typer.echo("  above reaches all of them from one server.")
            typer.echo("")
        pinned = _pinned_client_configs()
        if pinned:
            typer.secho(
                f"  {WARN} An existing config still pins HiveMind to one repo:",
                fg=typer.colors.YELLOW,
            )
            for client, path in pinned:
                typer.echo(f"      {client}  {path}")
            typer.echo(
                "    Point that server at the config above — drop --root, cwd, "
                "and any"
            )
            typer.echo("    HIVEMIND_ROOT env entry —")
            typer.echo(
                "    to serve every project, then fully restart the client. "
                "Leaving it as"
            )
            typer.echo(
                "    it is keeps working, but only for the repo it points at."
            )
            typer.echo("")
        if project_hint:
            typer.echo(f"  This project is registered as '{root.name}'. A session started")
            typer.echo("  in this folder is bound to it. From anywhere else, the first call")
            typer.echo(f"  that passes project=\"{root.name}\" binds the session to it.")
            typer.echo("")
    win = sys.platform.startswith("win")
    tilde = "%USERPROFILE%\\" if win else "~/"
    sep = "\\" if win else "/"
    typer.echo(
        f"  Codex uses TOML, not JSON — for {tilde}.codex{sep}config.toml:"
    )
    typer.echo("")
    typer.echo("    [mcp_servers.hivemind]")
    typer.echo(f'    command = "{py}"')
    if single_project:
        typer.echo(f'    args = ["-m", "hivemind.mcp_server", "--root", "{root}"]')
    else:
        typer.echo('    args = ["-m", "hivemind.mcp_server"]')
    typer.echo("")
    typer.echo("  Client config file locations:")
    if sys.platform == "darwin":
        typer.echo(
            "    Claude Desktop  ~/Library/Application Support/Claude/"
            "claude_desktop_config.json"
        )
    elif sys.platform.startswith("win"):
        typer.echo(
            "    Claude Desktop  %APPDATA%\\Claude\\claude_desktop_config.json"
        )
    else:
        typer.echo(
            "    Claude Desktop  ~/.config/Claude/claude_desktop_config.json  "
            "($XDG_CONFIG_HOME)"
        )
    typer.echo(
        f"    Cursor          {tilde}.cursor{sep}mcp.json  (global; per-project "
        f"is <repo>{sep}.cursor{sep}mcp.json)"
    )
    typer.echo(
        f"    Antigravity     {tilde}.gemini{sep}antigravity{sep}mcp_config.json  "
        "(legacy IDE; v2 path may differ)"
    )
    typer.echo(f"    Codex (TOML!)   {tilde}.codex{sep}config.toml")
    typer.echo(f"    Claude Code     claude mcp add  (or {tilde}.claude.json)")
    typer.echo("")
    typer.echo("  After pasting: fully quit and restart your client (cold start).")
    if not single_project:
        typer.echo("  Pinned to one repo instead:  hm init --mcp-config-single")
    typer.echo(bar)
