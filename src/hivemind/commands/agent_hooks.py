"""Register HiveMind's hook (`hm-edit-hook`) with an agent client.

One entry point serves every event (see edit_hook.py). Claude Code gets six:
the edit lessons (PreToolUse), the changed-files record (PostToolUse), the
brief and conversation marker (SessionStart), `#name` project selection
(UserPromptSubmit), the save-what-you-learned reminder (Stop) and the
cleanup (SessionEnd), plus a second PreToolUse entry for shell commands that
name Claude Code's usual memory folders ("guards", the lock in memory_lock),
filtered with `if` so other commands never start it. Codex CLI runs
`PreToolUse` with the same contract,
so it keeps the edit lessons and the compaction reset.

Claude Code also gets hooks of type `mcp_tool` ("mcp_hooks"): before a code
search (Grep, Glob, and shell `rg`/`grep -r`/`git grep`/`Select-String`)
Claude Code calls HiveMind's `code_search_hint` tool on the MCP server that
is already running, which points the conversation at the code map until it
has asked it. No process starts, so a search costs nothing extra. They need
Claude Code 2.1.328 or later and are left out for an older one.

The entries are recognised by the command's file name, under any event, so a
reinstall replaces them (a moved venv, an event list that changed) instead of
adding a second copy, and uninstall removes all of them and nothing else.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
from pathlib import Path

import re
import subprocess

import typer

from hivemind.legacy import LEGACY_HOOK_NAMES

SERVER_NAME = "hivemind"  # as agent_setup registers it
SEARCH_HINT_TOOL = "code_search_hint"
MCP_HOOK_TOOLS = (SEARCH_HINT_TOOL,)
MCP_HOOK_TIMEOUT = 5
# `mcp_tool` hooks with onFailure: the first Claude Code that has both.
MCP_HOOKS_SINCE = (2, 1, 328)

HOOK_NAME = "hm-edit-hook"
# LEGACY_HOOK_NAMES: what earlier builds installed under. A reinstall or
# uninstall replaces those too, so renaming the command never leaves a
# second, stale hook.
TIMEOUT_SECONDS = 10

AGENTS: dict[str, dict] = {
    "claude-code": {
        "label": "Claude Code",
        "config": (".claude", "settings.json"),
        # Exec form: Claude Code starts the exe itself, with no shell. In shell
        # form, a Windows session that could not find Git Bash ran the quoted
        # path through PowerShell, which treats it as a string and runs
        # nothing; that failure blocked every Edit and Write. onFailure
        # "continue" (Claude Code 2.1.295+) keeps a broken or missing hook
        # from ever stopping an edit: the hook only adds context.
        "exec_form": True,
        "events": {
            "PreToolUse": "Edit|Write|MultiEdit",
            "PostToolUse": "Edit|Write|MultiEdit|NotebookEdit|ExitPlanMode",
            # Every source (startup, clear, resume, compact): the hook tells
            # the MCP server which conversation is current, so /clear and
            # /resume move the project binding with the conversation, and
            # gives the conversation its project's brief. On compaction it
            # also forgets which lessons this session was shown.
            "SessionStart": None,
            "UserPromptSubmit": None,
            "Stop": None,
            "SessionEnd": None,
        },
        # The lock (memory_lock): shell commands that name Claude Code's
        # usual memory folders. Each handler's `if` (permission-rule syntax,
        # one rule each) makes Claude Code start the hook only for a command
        # that mentions one, so other commands cost nothing.
        "guards": {
            "PreToolUse": ("Bash|PowerShell", (
                "Bash(*agent-memory*)",
                "Bash(*projects*memory*)",
                "PowerShell(*agent-memory*)",
                "PowerShell(*projects*memory*)",
            )),
        },
        # mcp_tool hooks: (event, matcher, `if` rules, input). Before a code
        # search, point at the code map (mcp_server.code_search_hint).
        "mcp_hooks": (
            ("PreToolUse", "Grep", (), {
                "kind": "grep", "pattern": "${tool_input.pattern}", "path": "${tool_input.path}",
            }),
            ("PreToolUse", "Glob", (), {
                "kind": "glob", "pattern": "${tool_input.pattern}", "path": "${tool_input.path}",
            }),
            ("PreToolUse", "Bash|PowerShell", (
                "Bash(rg *)", "Bash(grep -r*)", "Bash(grep -R*)", "Bash(git grep *)",
                "PowerShell(Select-String *)", "PowerShell(rg *)",
            ), {"kind": "shell", "command": "${tool_input.command}"}),
        ),
    },
    "codex": {
        "label": "Codex CLI",
        "config": (".codex", "hooks.json"),
        "events": {"PreToolUse": "apply_patch", "PostCompact": None},
    },
}


class AgentHookError(Exception):
    pass


def resolve_hook_binary() -> str:
    """The absolute path of `hm-edit-hook`, preferring the running install.

    The path is written into the client's config, so the hook keeps working
    under pipx, `uv tool` or a conda env that is not on the client's PATH.
    """
    if os.name == "nt":
        candidates = [Path(sys.prefix) / "Scripts" / f"{HOOK_NAME}.exe"]
    else:
        candidates = [Path(sys.prefix) / "bin" / HOOK_NAME]
    for guess in candidates:
        if guess.is_file():
            return str(guess)
    found = shutil.which(HOOK_NAME)
    if found:
        return str(Path(found).resolve())
    raise AgentHookError(
        f"{HOOK_NAME} not found next to this Python or on PATH. "
        "Reinstall HiveMind (see its README) and try again."
    )


def shell_command(path: str) -> str:
    if os.name == "nt":
        return f'"{path}"' if " " in path else path
    return shlex.quote(path)


def hook_handler(agent: str, binary: str) -> dict:
    """The handler entry for one agent's config file."""
    if AGENTS[agent].get("exec_form"):
        return {
            "type": "command",
            "command": binary,
            "args": [],
            "onFailure": "continue",
            "timeout": TIMEOUT_SECONDS,
        }
    return {"type": "command", "command": shell_command(binary), "timeout": TIMEOUT_SECONDS}


def config_path(agent: str, project: Path | None) -> Path:
    base = project if project is not None else Path.home()
    folder, name = AGENTS[agent]["config"]
    return base / folder / name


def is_ours(handler: object) -> bool:
    if not isinstance(handler, dict):
        return False
    if handler.get("type") == "mcp_tool":
        return handler.get("server") == SERVER_NAME and handler.get("tool") in MCP_HOOK_TOOLS
    command = str(handler.get("command", "")).strip().strip("'\"")
    stem = Path(command.replace("\\", "/")).name
    names = (HOOK_NAME, *LEGACY_HOOK_NAMES)
    return stem in names or stem in tuple(f"{n}.exe" for n in names)


def strip_ours(groups: list) -> list:
    """Drop our handlers; drop a group only when it held nothing else."""
    kept = []
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
            kept.append(group)
            continue
        handlers = [h for h in group["hooks"] if not is_ours(h)]
        if len(handlers) == len(group["hooks"]):
            kept.append(group)
        elif handlers:
            kept.append({**group, "hooks": handlers})
    return kept


def read_config(path: Path) -> dict:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise AgentHookError(
            f"{path} is not valid JSON ({error.msg}, line {error.lineno}); "
            "left it untouched. Fix it and run the command again."
        ) from error
    if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
        raise AgentHookError(f"{path} has an unexpected shape; left it untouched.")
    return data


def write_config(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".hm-tmp")
    temp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)


def strip_everywhere(hooks: dict, keep: tuple[str, ...] = ()) -> bool:
    """Take our handlers out of every event; True when any were there.

    An event left empty is dropped, except the ones in `keep`, which the
    caller is about to fill again (so they stay where they are in the file).
    """
    changed = False
    for event in list(hooks):
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        kept = strip_ours(groups)
        if kept == groups:
            continue
        changed = True
        if kept or event in keep:
            hooks[event] = kept
        else:
            del hooks[event]
    return changed


def claude_version() -> tuple[int, ...] | None:
    """Claude Code's version, or None when it cannot be told.

    $HIVEMIND_CLAUDE_VERSION stands in for `claude --version` (tests, or a
    machine where only the desktop app runs Claude Code)."""
    text = os.environ.get("HIVEMIND_CLAUDE_VERSION")
    if text is None:
        exe = shutil.which("claude")
        if not exe:
            return None
        try:
            text = subprocess.run(
                [exe, "--version"], capture_output=True, text=True, timeout=15,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return None
    found = re.search(r"(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(x) for x in found.groups()) if found else None


def mcp_hooks_wanted(agent: str) -> bool:
    """True when `agent` gets the mcp_tool hooks: Claude Code, unless it is
    known to be older than MCP_HOOKS_SINCE (an unknown version gets them:
    the desktop app keeps itself current)."""
    if not AGENTS[agent].get("mcp_hooks"):
        return False
    version = claude_version()
    return version is None or version >= MCP_HOOKS_SINCE


def mcp_handler(tool: str, values: dict, rule: str | None = None) -> dict:
    handler = {
        "type": "mcp_tool",
        "server": SERVER_NAME,
        "tool": tool,
        "input": dict(values),
        "onFailure": "continue",
        "timeout": MCP_HOOK_TIMEOUT,
    }
    if rule:
        handler["if"] = rule
    return handler


def install(agent: str, project: Path | None = None, binary: str | None = None,
            mcp_hooks: bool | None = None) -> Path:
    path = config_path(agent, project)
    data = read_config(path)
    hooks = data.setdefault("hooks", {})
    handler = hook_handler(agent, binary or resolve_hook_binary())
    events = AGENTS[agent]["events"]
    strip_everywhere(hooks, keep=tuple(events))
    for event, matcher in events.items():
        groups = hooks.get(event)
        groups = groups if isinstance(groups, list) else []
        group: dict = {"hooks": [dict(handler)]}
        if matcher is not None:
            group = {"matcher": matcher, **group}
        groups.append(group)
        hooks[event] = groups
    for event, (matcher, rules) in AGENTS[agent].get("guards", {}).items():
        groups = hooks.get(event)
        groups = groups if isinstance(groups, list) else []
        groups.append({"matcher": matcher, "hooks": [{**handler, "if": rule} for rule in rules]})
        hooks[event] = groups
    if mcp_hooks is None:
        mcp_hooks = mcp_hooks_wanted(agent)
    if mcp_hooks:
        for event, matcher, rules, values in AGENTS[agent].get("mcp_hooks", ()):
            groups = hooks.get(event)
            groups = groups if isinstance(groups, list) else []
            handlers = [mcp_handler(SEARCH_HINT_TOOL, values, rule) for rule in rules] if rules \
                else [mcp_handler(SEARCH_HINT_TOOL, values)]
            groups.append({"matcher": matcher, "hooks": handlers})
            hooks[event] = groups
    write_config(path, data)
    return path


def uninstall(agent: str, project: Path | None = None) -> tuple[Path, bool]:
    path = config_path(agent, project)
    data = read_config(path)
    hooks = data.get("hooks", {})
    changed = strip_everywhere(hooks)
    if changed:
        if not hooks:
            data.pop("hooks", None)
        write_config(path, data)
    return path, changed


def _current(group: object, matcher: str | None, exec_form: bool) -> bool:
    if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
        return False
    found = group.get("matcher") or None  # "" means "every tool", like no matcher
    if found != matcher and not (matcher is None and found == "*"):
        return False
    # A handler with `if` is a guard ("guards"), not the event's own entry.
    return any(is_ours(h) and "if" not in h and (not exec_form or "args" in h) for h in group["hooks"])


def _guarded(groups: list, matcher: str, rules: tuple[str, ...]) -> bool:
    """True when one of our groups for `matcher` has a handler for every rule."""
    for group in groups:
        if isinstance(group, dict) and group.get("matcher") == matcher and isinstance(group.get("hooks"), list):
            found = {h.get("if") for h in group["hooks"] if is_ours(h)}
            if set(rules) <= found:
                return True
    return False


def _hinted(groups: list, matcher: str, rules: tuple[str, ...]) -> bool:
    """True when one of our groups for `matcher` has the mcp_tool hook (one
    per `if` rule)."""
    for group in groups:
        if isinstance(group, dict) and group.get("matcher") == matcher and isinstance(group.get("hooks"), list):
            found = [h for h in group["hooks"] if is_ours(h) and h.get("type") == "mcp_tool"]
            if found and (not rules or set(rules) <= {h.get("if") for h in found}):
                return True
    return False


def missing_events(agent: str, project: Path | None = None) -> list[str]:
    """The events this version registers that the client's config lacks.

    An entry an older version wrote (shell form, another matcher) counts as
    missing, so `hm hooks install` is what brings it up to date.
    """
    events = AGENTS[agent]["events"]
    try:
        hooks = read_config(config_path(agent, project)).get("hooks", {})
    except (AgentHookError, OSError):
        return list(events)
    exec_form = bool(AGENTS[agent].get("exec_form"))
    missing = []
    for event, matcher in events.items():
        groups = hooks.get(event)
        if not any(_current(g, matcher, exec_form) for g in (groups if isinstance(groups, list) else [])):
            missing.append(event)
    for event, (matcher, rules) in AGENTS[agent].get("guards", {}).items():
        groups = hooks.get(event)
        if not _guarded(groups if isinstance(groups, list) else [], matcher, rules) and event not in missing:
            missing.append(event)
    if AGENTS[agent].get("mcp_hooks") and mcp_hooks_wanted(agent):
        for event, matcher, rules, _values in AGENTS[agent]["mcp_hooks"]:
            groups = hooks.get(event)
            if not _hinted(groups if isinstance(groups, list) else [], matcher, rules) and event not in missing:
                missing.append(event)
    return missing


def is_current(agent: str, project: Path | None = None) -> bool:
    """True when every event of this version is registered for `agent`."""
    return not missing_events(agent, project)


def run(action: str, agent: str, project: bool = False) -> None:
    key = agent.strip().lower().replace("_", "-")
    if key == "claude":
        key = "claude-code"
    if key not in AGENTS:
        typer.echo(f"Unknown agent: {agent}. Use one of: {', '.join(AGENTS)}.", err=True)
        raise typer.Exit(1)
    label = AGENTS[key]["label"]
    root = Path.cwd() if project else None
    try:
        if action == "install":
            path = install(key, root)
            if key == "claude-code":
                typer.echo(f"HiveMind hooks installed for {label} in {path}")
                typer.echo("  - Each conversation starts with a short brief of its project.")
                typer.echo("  - Before an edit, Claude sees that file's past problems.")
                typer.echo("  - Start a prompt with #name to pick a project; #? lists them.")
                typer.echo(
                    "  - If Claude changed files and saved nothing, it is reminded "
                    "once to save what it learned."
                )
                typer.echo("  See or change them: hm hooks status")
            else:
                typer.echo(f"Edit hook installed for {label} in {path}")
                typer.echo(
                    "  Before each edit, the agent now sees that file's open issues, "
                    "failed attempts and decisions. Files with no lessons add nothing."
                )
            typer.echo(f"  It takes effect in a new {label} session.")
            if key == "codex":
                typer.echo("  Codex asks you to trust a new hook before it runs it.")
        elif action == "uninstall":
            path, changed = uninstall(key, root)
            if changed:
                typer.echo(f"HiveMind hooks removed from {path}")
            else:
                typer.echo(f"No HiveMind hooks in {path}; nothing to remove.")
        else:
            typer.echo(f"Unknown action: {action}", err=True)
            raise typer.Exit(1)
    except AgentHookError as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1) from error
