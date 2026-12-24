"""`hm hooks status` and `hm hooks set`: which HiveMind hooks are on.

The settings themselves live in a `[hooks]` table (see hook_config.py): a
project's `.hivemind/config.toml`, or with `--machine` settings.toml in
HiveMind's own folder, which every project follows unless it sets the hook
itself.
"""
from __future__ import annotations

import difflib
from pathlib import Path

import typer

from hivemind import hook_config

ON = {"on": True, "true": True, "yes": True, "1": True,
      "off": False, "false": False, "no": False, "0": False}
WHERE = {"default": "", "machine": "set for this computer", "project": "set for this project"}
INSTALL = "hm hooks install --agent claude-code"


def project_here() -> Path | None:
    from hivemind.storage import discover_mem_dir

    found = discover_mem_dir()
    return found.parent if found is not None else None


def _name_of(root: Path) -> str:
    from hivemind.edit_hook import project_name

    return project_name(root)


def _fail(message: str) -> None:
    typer.echo(message, err=True)
    raise typer.Exit(1)


def claude_code_line(root: Path | None) -> str:
    """Whether Claude Code runs these hooks, in one line."""
    from hivemind.commands import agent_hooks

    places = [None] + ([root] if root is not None else [])
    missing = [agent_hooks.missing_events("claude-code", place) for place in places]
    if any(not events for events in missing):
        return "Claude Code: the hooks are installed."
    events = agent_hooks.AGENTS["claude-code"]["events"]
    if all(len(found) == len(events) for found in missing):
        return f"Claude Code: the hooks are not installed. Run: {INSTALL}"
    return f"Claude Code: the hooks need an update. Run: {INSTALL}"


def status(root: Path | None = None) -> None:
    root = root if root is not None else project_here()
    if root is not None:
        typer.echo(f"HiveMind hooks for {_name_of(root)}")
    else:
        typer.echo("HiveMind hooks on this computer (this folder is not part of a project)")
    typer.echo("")
    current = hook_config.settings(root)
    width = max(len(name) for name in hook_config.TOGGLES)
    for name, (on, source) in current.items():
        where = f"  ({WHERE[source]})" if WHERE[source] else ""
        state = "on " if on else "off"
        typer.echo(f"  {name:<{width}}  {state}  {hook_config.TOGGLES[name]}{where}")
    if current["stop_reminder"][0] and not current["activity"][0]:
        typer.echo("\n  stop_reminder needs activity on: without it, no changed files are noted.")
    files = [hook_config.machine_config()] + ([hook_config.project_config(root)] if root else [])
    for path in files:
        problem = hook_config.problem(path)
        if problem:
            typer.echo(f"\n  Could not read {path} ({problem}); its settings are ignored.")
    typer.echo("")
    typer.echo(claude_code_line(root))
    typer.echo("Change one: hm hooks set <name> on|off   (add --machine for every project)")


def set_hook(name: str | None, value: str | None, machine: bool = False) -> None:
    names = ", ".join(hook_config.TOGGLES)
    if not name or value is None:
        _fail(f"Usage: hm hooks set <name> on|off [--machine]\nNames: {names}")
    key = hook_config.normalize(name)
    if key not in hook_config.TOGGLES:
        close = difflib.get_close_matches(key, list(hook_config.TOGGLES), n=1)
        hint = f" Did you mean {close[0]}?" if close else ""
        _fail(f"No hook named {name}.{hint} Names: {names}")
    word = value.strip().lower()
    if word not in ON:
        _fail(f"Use on or off, not {value}.")
    on = ON[word]
    root = project_here()
    if machine:
        path = hook_config.machine_config()
    elif root is not None:
        path = hook_config.project_config(root)
    else:
        _fail(
            "This folder is not part of a HiveMind project. Run this in a project "
            "folder, or add --machine to change it for every project."
        )
        return
    try:
        hook_config.write_setting(path, key, on)
    except hook_config.SettingsError as error:
        _fail(f"Error: {error}")
    state = "on" if on else "off"
    if machine:
        typer.echo(f"{key} is now {state} for every project on this computer that does not set it itself.")
        if root is not None:
            own = hook_config.read_settings(hook_config.project_config(root)).get(key)
            if own is not None and own != on:
                typer.echo(f"  {_name_of(root)} sets it {'on' if own else 'off'} itself, so it stays {'on' if own else 'off'} there.")
    else:
        typer.echo(f"{key} is now {state} for {_name_of(root)}.")


def run(action: str, name: str | None = None, value: str | None = None, machine: bool = False) -> None:
    if action == "status":
        status()
    else:
        set_hook(name, value, machine)
