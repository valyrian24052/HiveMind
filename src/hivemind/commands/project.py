"""`hm project` — manage the local address book of HiveMind repos.

The registry these commands edit is the same one `hm init` writes and
`hm dashboard` reads. Registering a project records where it is; it never
copies memory out of the repo, and removing one leaves `.hivemind/` alone.
"""
from __future__ import annotations

import os
from pathlib import Path

import typer

from hivemind import legacy
from hivemind.glyphs import FAIL, OK
from hivemind.project_registry import (
    ProjectRecord,
    RegistryError,
    add_tag,
    load_registry,
    register,
    remove_tag,
    set_alias,
    unregister,
)
from hivemind.storage import MEM_DIR

project_app = typer.Typer(
    help="Register projects so a session can be bound to one of them by name.",
    no_args_is_help=True,
)


def _fail(message: str) -> None:
    typer.secho(f"{FAIL} {message}", fg=typer.colors.RED)
    raise typer.Exit(code=1)


def _line(record: ProjectRecord) -> str:
    alias = f"  ({record.alias})" if record.alias else ""
    tags = f"  #{' #'.join(record.tags)}" if record.tags else ""
    missing = "" if (record.path / MEM_DIR).is_dir() else "   ⚠ no memory here"
    return f"   {record.id}{alias}{tags}\n     {record.path}{missing}"


@project_app.command("register")
def register_command(
    path: Path = typer.Argument(Path("."), help="Project folder (default: here)."),
    alias: str = typer.Option(None, "--alias", "-a", help="Short name to call it by."),
) -> None:
    """Add a project to the registry."""
    root = path.expanduser().resolve()
    if not (root / MEM_DIR).is_dir():
        if legacy.has_legacy_memory(root):
            _fail(legacy.upgrade_message(root))
        _fail(f"{root} has no {MEM_DIR}/ — run `hm init` there first.")
    try:
        record = register(root, alias=alias)
    except RegistryError as exc:
        _fail(str(exc))
    typer.secho(f"{OK} Registered {record.name}", fg=typer.colors.GREEN)
    typer.echo(f"  {record.path}")
    typer.echo(f"  A session outside its folder binds to it with project=\"{record.name}\".")


# Directories that never contain a project and would dominate a scan.
_SKIP = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "env",
    "site-packages", "Library", "AppData", ".cache", ".Trash",
    "dist", "build", ".next", "target", "vendor", "Pods",
}


def _find_projects(root: Path, max_depth: int) -> list[Path]:
    """Walk for `.hivemind/` folders.

    Explicit and user-invoked. The registry is still never populated by a
    background crawl — this runs because someone typed the command and named
    the directory, which is the difference that matters.
    """
    found: list[Path] = []
    root = root.expanduser().resolve()
    base_depth = len(root.parts)
    for current, dirnames, _ in os.walk(root):
        here = Path(current)
        if len(here.parts) - base_depth >= max_depth:
            dirnames[:] = []
            continue
        dirnames[:] = [
            d
            for d in dirnames
            # keep .hivemind itself; skip other dotfiles and heavy folders
            if d == MEM_DIR or (d not in _SKIP and not d.startswith("."))
        ]
        if MEM_DIR in dirnames:
            from hivemind.session_marker import is_machine_folder

            if is_machine_folder(here / MEM_DIR):
                # The home folder: its .hivemind/ is HiveMind's own folder.
                dirnames.remove(MEM_DIR)
                continue
            found.append(here)
            dirnames[:] = []  # a project inside a project is not a thing
    return found


@project_app.command("scan")
def scan_command(
    paths: list[Path] = typer.Argument(
        None, help="Where to look. Several are allowed (default: here)."
    ),
    depth: int = typer.Option(4, "--depth", "-d", help="How deep to walk."),
    dry_run: bool = typer.Option(
        False, "--dry-run", "-n", help="Show what would be registered, change nothing."
    ),
) -> None:
    """Find projects that already have memory and add them to the registry.

    Useful after upgrading: the registry only ever recorded projects you ran
    `hm init` on since it existed (0.2.0), so anything older is missing.

    Takes several locations at once, because projects rarely live in one place —
    on Windows especially, they are spread across drives:

        hm project scan D:\\ E:\\ %USERPROFILE% --depth 3
    """
    roots = [p.expanduser().resolve() for p in (paths or [Path(".")])]
    for root in roots:
        if not root.is_dir():
            _fail(f"{root} is not a directory.")
    from hivemind.commands.doctor import dedupe_paths

    found: list[Path] = []
    for root in roots:
        typer.echo(f"Scanning {root} (depth {depth})…")
        found.extend(_find_projects(root, depth))
    found = dedupe_paths(found)
    if not found:
        typer.echo("No projects with memory found here.")
        return

    known = {r.path for r in load_registry().projects}
    fresh = [p for p in found if p not in known]
    for project in found:
        mark = "  " if project in known else "+ "
        note = "  (already registered)" if project in known else ""
        typer.echo(f"  {mark}{project}{note}")
    if not fresh:
        typer.secho(f"\n{OK} All {len(found)} already registered.", fg=typer.colors.GREEN)
        return
    if dry_run:
        typer.echo(f"\n{len(fresh)} would be registered. Re-run without --dry-run.")
        return
    for project in fresh:
        try:
            register(project)
        except RegistryError as exc:
            typer.secho(f"  {FAIL} {project}: {exc}", fg=typer.colors.RED)
    typer.secho(f"\n{OK} Registered {len(fresh)} project(s).", fg=typer.colors.GREEN)
    typer.echo("  See them with `hm project list`.")


@project_app.command("list")
def list_command() -> None:
    """Show every registered project."""
    registry = load_registry()
    if not registry.projects:
        typer.echo("No projects registered yet.")
        typer.echo("")
        typer.echo("  Already have projects with memory? Find them:")
        typer.echo("    hm project scan ~/code --dry-run")
        typer.echo("")
        typer.echo("  Otherwise run `hm init` in a repo, or add one directly:")
        typer.echo("    hm project register <path>")
        return
    typer.echo(f"{len(registry.projects)} project(s)\n")
    for record in registry.projects:
        typer.echo(_line(record))


@project_app.command("remove")
def remove_command(identifier: str) -> None:
    """Forget a project. Its repo and memory are left untouched."""
    try:
        record = unregister(identifier)
    except RegistryError as exc:
        _fail(str(exc))
    typer.secho(f"{OK} Removed {record.name} from the registry", fg=typer.colors.GREEN)
    typer.echo(f"  {record.path} and its {MEM_DIR}/ are untouched.")


@project_app.command("alias")
def alias_command(identifier: str, alias: str) -> None:
    """Give a project a short name."""
    try:
        record = set_alias(identifier, alias)
    except RegistryError as exc:
        _fail(str(exc))
    typer.secho(f"{OK} {record.id} is now also '{record.alias}'", fg=typer.colors.GREEN)


@project_app.command("tag")
def tag_command(
    identifier: str,
    tag: str,
    remove: bool = typer.Option(False, "--remove", "-r", help="Remove the tag."),
) -> None:
    """Tag a project (or remove a tag with --remove)."""
    try:
        record = remove_tag(identifier, tag) if remove else add_tag(identifier, tag)
    except RegistryError as exc:
        _fail(str(exc))
    tags = " ".join(f"#{t}" for t in record.tags) or "(none)"
    typer.secho(f"{OK} {record.name}: {tags}", fg=typer.colors.GREEN)
