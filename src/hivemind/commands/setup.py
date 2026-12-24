"""`hm setup`: connect HiveMind to your AI assistants, once per computer.

`hm init` runs this by itself, so most people never type it. For each
assistant chosen (see hivemind.assistants) it:

- registers the MCP server once, for every project: `claude mcp add --scope
  user`, and `codex mcp add`, or the `[mcp_servers.hivemind]` table in
  ~/.codex/config.toml when `codex` is not installed. One server serves every
  project: started inside a project folder it pins itself to that project,
  and elsewhere the first project a conversation names binds it. An entry that
  already runs this install is left alone and a stale one (a moved install,
  the older module) is replaced. One pinned to a repo, one saved under another
  name, and another program's server called `hivemind` are left as they are.
- removes the per-folder Claude Code entries that older versions of `hm init`
  added. Local entries override user scope, so a stale one breaks its folder.
  Only entries named `hivemind`, or the older name, that run HiveMind's server
  or the older module are removed, and an older-module entry only once its
  Python no longer has that package. Anything else is another server.
- installs the hooks, through agent_hooks.install.
- for Claude Code, sends its memory in sessions outside any project to
  scratch memory, ~/.hivemind/claude-memory (claude_redirect.ensure_user), and
  makes sure each registered project keeps its own folder, since a project's
  local setting is what wins over that one. Then it locks Claude Code's usual
  memory folders with deny rules (memory_lock), so nothing is written where
  HiveMind does not see it, and adds the ask rule that makes Claude Code ask
  the user before every read across projects (cross_read).
- brings every registered project that still exists up to date
  (self_refresh.py): the setting that keeps Claude Code's memory in its
  `.hivemind/claude-memory`, and its rules file. One line per project.

`hm setup --remove` takes all of that back, the memory setting in each
project included. It never touches project memory; `hm init --undo` is the
per-project undo. `hm setup --print-config` prints a
config to paste into other MCP clients; nothing else prints one.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import typer

from hivemind import assistants, codex_config, legacy
from hivemind.assistants import CLAUDE, CODEX, LABELS
from hivemind.commands import agent_hooks, agent_setup

SERVER_NAME = agent_setup.SERVER_NAME
SERVER_ARGS = list(agent_setup.SERVER_ARGS)
CLI_TIMEOUT_SECONDS = 60
PROBE_TIMEOUT_SECONDS = 30

# Step.status values. Only FAILED makes `hm setup` and `hm init` exit 1.
OK, CHANGED, SKIPPED, FAILED = "ok", "changed", "skipped", "failed"


@dataclass
class Step:
    label: str
    status: str
    message: str


def _run(argv: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        argv, cwd=cwd, capture_output=True, text=True,
        timeout=CLI_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL,
    )


def _call(argv: list[str], cwd: Path | None = None) -> tuple[bool, str]:
    """(worked, last line of output) for one `claude` or `codex` call."""
    try:
        result = _run(argv, cwd)
    except (OSError, subprocess.SubprocessError) as error:
        return False, str(error)
    lines = (result.stderr or result.stdout or "").strip().splitlines()
    return result.returncode == 0, (lines[-1] if lines else f"exit code {result.returncode}")


# ── what is registered ──────────────────────────────────────────────────


def _same_path(a: str, b: str) -> bool:
    from hivemind.cold_start import same_path

    return same_path(Path(a), Path(b))


def runs_this_install(entry: object) -> bool:
    """True when `entry` starts this install's server, unpinned."""
    if not isinstance(entry, dict):
        return False
    command = str(entry.get("command") or "")
    return bool(command) and _same_path(command, sys.executable) and list(entry.get("args") or []) == SERVER_ARGS


def runs_older_module(entry: object) -> bool:
    """True when `entry` runs `<python> -m <the older module>`."""
    args = entry.get("args") if isinstance(entry, dict) else None
    return isinstance(args, list) and legacy.LEGACY_SERVER_MODULE in [str(arg) for arg in args]


def _is_ours(entry: object) -> bool:
    return agent_setup.is_hivemind_server(entry) or runs_older_module(entry)


def state_of(servers: dict) -> tuple[str, str]:
    """How `servers` hold HiveMind: (state, name).

    state is 'unchanged' (runs this install), 'update' (a stale HiveMind
    entry), 'pinned', 'other' (HiveMind under another name), 'foreign'
    (another program's server called hivemind) or 'add' (none).
    """
    ours = servers.get(SERVER_NAME)
    if isinstance(ours, dict):
        if runs_this_install(ours):
            return "unchanged", SERVER_NAME
        if agent_setup.is_pinned(ours):
            return "pinned", SERVER_NAME
        return ("update" if _is_ours(ours) else "foreign"), SERVER_NAME
    for name, entry in servers.items():
        if isinstance(entry, dict) and agent_setup.is_hivemind_server(entry):
            return "other", str(name)
    return "add", SERVER_NAME


def _claude_json() -> dict:
    """~/.claude.json, read only: Claude Code rewrites it while it runs."""
    try:
        data = json.loads((Path.home() / ".claude.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _codex_cli_servers(codex: str) -> dict:
    try:
        result = _run([codex, "mcp", "list", "--json"])
    except (OSError, subprocess.SubprocessError) as error:
        raise codex_config.CodexConfigError(f"`codex mcp list` did not run ({error})") from error
    if result.returncode != 0:
        lines = (result.stderr or result.stdout or "").strip().splitlines()
        raise codex_config.CodexConfigError(
            "`codex mcp list` failed" + (f" ({lines[-1]})" if lines else "")
        )
    try:
        rows = json.loads(result.stdout or "[]")
    except ValueError as error:
        raise codex_config.CodexConfigError("`codex mcp list --json` printed something unexpected") from error
    found = {}
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and isinstance(row.get("transport"), dict):
            found[str(row.get("name"))] = row["transport"]
    return found


def _codex_servers(codex: str | None, path: Path) -> dict:
    """Codex's servers, from `codex mcp list --json` or else its config file.

    Raises CodexConfigError when neither can be read.
    """
    if not codex:
        return codex_config.servers(path)
    try:
        return _codex_cli_servers(codex)
    except codex_config.CodexConfigError as error:
        try:
            return codex_config.servers(path)  # an older codex without `mcp list --json`
        except codex_config.CodexConfigError:
            raise error from None


def registration(key: str) -> tuple[str, str]:
    """state_of() for one assistant's user-level servers, read from its files.

    'unreadable' when the file cannot be read as its client writes it.
    """
    if key == CLAUDE:
        servers = _claude_json().get("mcpServers")
        return state_of(servers if isinstance(servers, dict) else {})
    try:
        return state_of(codex_config.servers())
    except codex_config.CodexConfigError:
        return "unreadable", SERVER_NAME


def old_local_entries(data: dict | None = None) -> list[tuple[Path, str, dict]]:
    """HiveMind's per-folder Claude Code entries: (folder, name, entry).

    Named `hivemind` or the older name, not pinned, and running HiveMind's
    server or the older module. Folders that are gone are included; the
    caller decides what to do with them. Every key is read: one folder can
    be listed under several spellings ("c:/x" and "C:/x"), each with its own
    entries, and `folder` keeps the spelling of its key.
    """
    data = _claude_json() if data is None else data
    found = []
    projects = data.get("projects")
    for key, value in (projects.items() if isinstance(projects, dict) else []):
        servers = value.get("mcpServers") if isinstance(value, dict) else None
        if not isinstance(servers, dict):
            continue
        for name in (SERVER_NAME, legacy.LEGACY_SERVER_NAME):
            entry = servers.get(name)
            if isinstance(entry, dict) and not agent_setup.is_pinned(entry) and _is_ours(entry):
                found.append((Path(key), name, entry))
    return found


def leftover_entries() -> list[tuple[Path, str, dict]]:
    """The old_local_entries() that `hm setup` removes.

    In folders that still exist, and HiveMind's own: its server, or the
    older module once that module is gone. A `hivemind` one hides the entry
    for all projects in its folder.
    """
    return [
        (folder, name, entry) for folder, name, entry in old_local_entries()
        if folder.is_dir() and (agent_setup.is_hivemind_server(entry) or older_module_gone(entry))
    ]


def leftover_folders(entries: list[tuple[Path, str, dict]] | None = None) -> list[Path]:
    """The folders of `entries` (default leftover_entries()), each once."""
    seen: set[str] = set()
    folders = []
    for folder, _, _ in leftover_entries() if entries is None else entries:
        key = os.path.normcase(os.path.abspath(str(folder)))
        if key not in seen:
            seen.add(key)
            folders.append(folder)
    return folders


def folder_list(folders: list[Path], most: int = 3) -> str:
    """'A', 'A and B', 'A, B and C', or 'A, B, C and 2 more'."""
    names = [str(folder) for folder in folders[:most]]
    more = len(folders) - len(names)
    if not names:
        return "no folder"
    if more:
        return f"{', '.join(names)} and {more} more"
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def older_module_gone(entry: dict) -> bool:
    """True when the entry's Python can no longer import the older package.

    Such an entry cannot start, so it is HiveMind's own leftover. When the
    package is still there, the entry runs a working older server, perhaps
    the upstream install, and is not ours to remove.
    """
    command = str(entry.get("command") or "")
    if not command:
        return False
    if os.path.isabs(command):
        if not Path(command).exists():
            return True
        python = command
    else:
        python = shutil.which(command)
        if python is None:
            return False  # cannot tell from here
    code = (
        "import importlib.util, sys; "
        f"sys.exit(0 if importlib.util.find_spec({legacy.LEGACY_PACKAGE!r}) else 3)"
    )
    try:
        result = subprocess.run(
            [python, "-I", "-c", code], capture_output=True,
            timeout=PROBE_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 3


def hooks_missing(keys) -> list[str]:
    """The assistants whose hooks are not all installed, or point at a gone file.

    Raises agent_hooks.AgentHookError when a hook config cannot be read.
    """
    # Where agent_hooks has is_current, it also counts an entry an older
    # version wrote (shell form, another matcher) as missing.
    current = getattr(agent_hooks, "is_current", None)
    missing = []
    for key in keys:
        data = agent_hooks.read_config(agent_hooks.config_path(key, None))
        if current is not None and not current(key):
            missing.append(key)
            continue
        hooks = data.get("hooks", {})
        for event in agent_hooks.AGENTS[key]["events"]:
            handlers = [
                handler
                for group in hooks.get(event, []) if isinstance(group, dict)
                for handler in group.get("hooks") or [] if agent_hooks.is_ours(handler)
            ]
            if not any(_hook_file_exists(handler) for handler in handlers):
                missing.append(key)
                break
    return missing


def hooks_present(key: str) -> bool:
    """True when the assistant's config holds any HiveMind hook, current or
    not. With hooks_missing, it tells an old install (out of date: run hm
    setup) from none at all."""
    try:
        hooks = agent_hooks.read_config(agent_hooks.config_path(key, None)).get("hooks", {})
    except (agent_hooks.AgentHookError, OSError):
        return False
    return any(
        agent_hooks.is_ours(handler)
        for groups in (hooks.values() if isinstance(hooks, dict) else [])
        for group in (groups if isinstance(groups, list) else []) if isinstance(group, dict)
        for handler in group.get("hooks") or []
    )


def _hook_file_exists(handler: dict) -> bool:
    command = str(handler.get("command", "")).strip().strip("'\"")
    return Path(command).exists() if os.path.isabs(command) else shutil.which(command) is not None


# ── connecting ──────────────────────────────────────────────────────────


def _left_alone(label: str, state: str, name: str) -> Step | None:
    if state == "unchanged":
        return Step(label, OK, "already connected for all projects")
    if state == "pinned":
        return Step(label, OK, f"left your '{name}' entry as it is: it is pinned to one project")
    if state == "other":
        return Step(label, OK, f"already connected, as '{name}'")
    if state == "foreign":
        return Step(label, FAILED, f"another program's server is already called '{name}'; left it alone")
    return None


def connect_claude() -> Step:
    label = LABELS[CLAUDE]
    state, name = registration(CLAUDE)
    done = _left_alone(label, state, name)
    if done:
        return done
    claude = assistants.find_claude()
    if claude is None:
        return Step(label, FAILED, "not found on this computer. Install Claude Code, then run hm setup.")
    if state == "update":
        worked, detail = _call([claude, "mcp", "remove", SERVER_NAME, "-s", "user"])
        if not worked:
            return Step(label, FAILED, f"could not replace the old entry ({detail})")
    entry = agent_setup.server_entry()
    worked, detail = _call([claude, "mcp", "add", "--scope", "user", SERVER_NAME, "--", entry["command"], *entry["args"]])
    if not worked:
        return Step(label, FAILED, f"could not connect ({detail})")
    return Step(label, CHANGED, "connected for all projects" if state == "add" else "updated to this install, for all projects")


def connect_codex() -> Step:
    label = LABELS[CODEX]
    entry = agent_setup.server_entry()
    codex = assistants.find_codex()
    path = codex_config.config_path()
    try:
        servers = _codex_servers(codex, path)
    except codex_config.CodexConfigError as error:
        return Step(label, FAILED, f"{error}")
    state, name = state_of(servers)
    done = _left_alone(label, state, name)
    if done:
        return done
    if codex:
        if state == "update":
            _call([codex, "mcp", "remove", SERVER_NAME])  # `add` then writes it afresh
        worked, detail = _call([codex, "mcp", "add", SERVER_NAME, "--", entry["command"], *entry["args"]])
        if not worked:
            return Step(label, FAILED, f"could not connect ({detail})")
    else:
        try:
            codex_config.upsert(SERVER_NAME, entry, path)
        except (codex_config.CodexConfigError, OSError) as error:
            return Step(label, FAILED, f"could not write {agent_setup.show(path)} ({error})")
    return Step(label, CHANGED, "connected for all projects" if state == "add" else "updated to this install, for all projects")


def remove_old_local_entries() -> Step | None:
    """Remove HiveMind's per-folder Claude Code entries; None when there are none.

    `claude mcp remove` works on the folder it runs in, so each entry is
    removed from its folder spelled as its key. The file is read again after:
    an entry still there, under any spelling, is reported by its folder and
    never counted as removed.
    """
    targets = leftover_entries()
    if not targets:
        return None
    claude = assistants.find_claude()
    if claude is None:
        return Step(LABELS[CLAUDE], FAILED, (
            f"could not remove the old per-folder entry in {folder_list(leftover_folders(targets))} "
            "(Claude Code not found)"
        ))
    details = {}
    for folder, name, _ in targets:
        worked, detail = _call([claude, "mcp", "remove", name, "-s", "local"], cwd=folder)
        if not worked:
            details[str(folder)] = detail
    still = {(str(folder), name) for folder, name, _ in old_local_entries()}
    left = [target for target in targets if (str(target[0]), target[1]) in still]
    if left:
        folders = leftover_folders(left)
        reasons = sorted({details[str(folder)] for folder, _, _ in left if str(folder) in details})
        why = f" ({'; '.join(reasons)})" if reasons else ""
        return Step(LABELS[CLAUDE], FAILED, f"could not remove the old per-folder entry in {folder_list(folders)}{why}")
    count = len(leftover_folders(targets))
    return Step(LABELS[CLAUDE], CHANGED, f"removed the old per-folder entry in {count} folder{'s' if count > 1 else ''}")


def install_hooks(keys) -> Step:
    installed, already, failed = [], [], []
    for key in keys:
        path = agent_hooks.config_path(key, None)
        try:
            before = path.read_bytes() if path.exists() else None
            agent_hooks.install(key)
            (already if path.read_bytes() == before else installed).append(key)
        except (agent_hooks.AgentHookError, OSError) as error:
            failed.append(f"{LABELS[key]}: {error}")
    if failed:
        return Step("Hooks", FAILED, "not installed. " + " ".join(failed))
    if installed:
        return Step("Hooks", CHANGED, f"installed for {assistants.label(installed)}")
    return Step("Hooks", OK, "already installed")


def machine_setup(keys) -> list[Step]:
    """Connect each chosen assistant, for every project. Idempotent."""
    if assistants.client_setup_disabled():
        return [Step("Setup", SKIPPED, f"turned off on this computer ({assistants.GUARD} is set)")]
    if agent_setup.ephemeral_install():
        return [Step("Setup", FAILED, (
            "this hm runs from a temporary copy that is deleted later. Install HiveMind "
            "with scripts/install.ps1, then run hm setup."
        ))]
    steps: list[Step] = []
    if CLAUDE in keys:
        steps.append(connect_claude())
        if steps[-1].status in (OK, CHANGED):
            cleanup = remove_old_local_entries()
            if cleanup:
                steps.append(cleanup)
    if CODEX in keys:
        steps.append(connect_codex())
    if keys:
        steps.append(install_hooks(keys))
    if CLAUDE in keys:
        steps.append(outside_projects())
        steps.append(memory_lock_step())
        steps.append(cross_read_step())
    return steps


def cross_read_step() -> Step:
    """Make Claude Code ask before every read across projects (cross_read)."""
    from hivemind import cross_read

    outcome = cross_read.ensure()
    return Step(cross_read.LABEL, outcome.status, outcome.message)


def memory_lock_step() -> Step:
    """Lock Claude Code's usual memory folders (memory_lock), after the
    projects' own settings are checked: a project pinned to Claude Code's own
    folder keeps the projects rule out."""
    from hivemind import memory_lock

    outcome = memory_lock.ensure()
    return Step(memory_lock.LABEL, outcome.status, outcome.message)


OUTSIDE_LABEL = "Claude Code's memory outside projects"


def outside_projects() -> Step:
    """Claude Code's memory in sessions outside any project goes into scratch
    memory. Every registered project is checked right after, so none falls
    into it: a project's own setting is what keeps it apart."""
    from hivemind import claude_redirect

    outcome = claude_redirect.ensure_user()
    if not claude_redirect.scratch_redirect_on():
        return Step(OUTSIDE_LABEL, outcome.status, outcome.message)
    mixed = []
    for name, folder in project_folders():
        try:
            claude_redirect.ensure(folder, copy_old=False, verify_git=False)
        except Exception:  # noqa: BLE001 - one project never stops the rest
            pass
        if claude_redirect.read_state(folder).kind not in (
            claude_redirect.OURS, claude_redirect.PINNED, claude_redirect.ELSEWHERE,
        ):
            mixed.append(name)
    if mixed:
        return Step(OUTSIDE_LABEL, FAILED, (
            f"{outcome.message}. Claude Code's memory of {', '.join(mixed)} would go there too, "
            "as their own setting could not be written; hm check shows why"
        ))
    return Step(OUTSIDE_LABEL, outcome.status, outcome.message)


# ── removing ────────────────────────────────────────────────────────────


def disconnect_claude() -> Step:
    label = LABELS[CLAUDE]
    servers = _claude_json().get("mcpServers")
    entry = servers.get(SERVER_NAME) if isinstance(servers, dict) else None
    if not _is_ours(entry):
        return Step(label, OK, "nothing to remove")
    claude = assistants.find_claude()
    if claude is None:
        return Step(label, FAILED, "not found on this computer, so its HiveMind entry stays")
    worked, detail = _call([claude, "mcp", "remove", SERVER_NAME, "-s", "user"])
    if not worked:
        return Step(label, FAILED, f"could not disconnect ({detail})")
    return Step(label, CHANGED, "disconnected")


def disconnect_codex() -> Step:
    label = LABELS[CODEX]
    codex = assistants.find_codex()
    path = codex_config.config_path()
    try:
        servers = _codex_servers(codex, path)
    except codex_config.CodexConfigError as error:
        return Step(label, FAILED, f"{error}")
    if not _is_ours(servers.get(SERVER_NAME)):
        return Step(label, OK, "nothing to remove")
    if codex:
        worked, detail = _call([codex, "mcp", "remove", SERVER_NAME])
        if not worked:
            return Step(label, FAILED, f"could not disconnect ({detail})")
    else:
        try:
            codex_config.remove(SERVER_NAME, path)
        except (codex_config.CodexConfigError, OSError) as error:
            return Step(label, FAILED, f"could not write {agent_setup.show(path)} ({error})")
    return Step(label, CHANGED, "disconnected")


def uninstall_hooks() -> Step:
    removed, failed = [], []
    for key in agent_hooks.AGENTS:
        try:
            _, changed = agent_hooks.uninstall(key)
        except (agent_hooks.AgentHookError, OSError) as error:
            failed.append(f"{agent_hooks.AGENTS[key]['label']}: {error}")
            continue
        if changed:
            removed.append(key)
    if failed:
        return Step("Hooks", FAILED, "not removed. " + " ".join(failed))
    if removed:
        return Step("Hooks", CHANGED, f"removed from {assistants.label(removed)}")
    return Step("Hooks", OK, "nothing to remove")


def remove_machine_setup() -> list[Step]:
    """Take back what machine_setup did, for every assistant."""
    if assistants.client_setup_disabled():
        return [Step("Setup", SKIPPED, f"turned off on this computer ({assistants.GUARD} is set)")]
    steps = [disconnect_claude()]
    cleanup = remove_old_local_entries()
    if cleanup:
        steps.append(cleanup)
    steps += [disconnect_codex(), uninstall_hooks()]
    from hivemind import claude_redirect

    outcome = claude_redirect.remove_user()
    steps.append(Step(OUTSIDE_LABEL, outcome.status, outcome.message))
    from hivemind import memory_lock

    outcome = memory_lock.remove()
    steps.append(Step(memory_lock.LABEL, outcome.status, outcome.message))
    from hivemind import cross_read

    outcome = cross_read.remove()
    steps.append(Step(cross_read.LABEL, outcome.status, outcome.message))
    if assistants.forget():
        steps.append(Step("Settings", CHANGED, "forgot which assistants you use"))
    return steps


# ── the projects ────────────────────────────────────────────────────────


def project_folders() -> list[tuple[str, Path]]:
    """(name, folder) of each registered project whose memory still exists."""
    from hivemind.project_registry import projects
    from hivemind.storage import CONFIG_FILE, MEM_DIR

    seen: set[str] = set()
    found = []
    try:
        records = projects()
    except Exception:  # noqa: BLE001 - the project list is a convenience
        return []
    for record in records:
        key = os.path.normcase(os.path.abspath(str(record.path)))
        if key in seen or not (Path(record.path) / MEM_DIR / CONFIG_FILE).is_file():
            continue
        seen.add(key)
        found.append((record.name, Path(record.path)))
    return found


def refresh_projects() -> bool:
    """Bring each project up to date, one line each. True when any changed."""
    from hivemind import self_refresh

    folders = project_folders()
    if not folders:
        return False
    typer.echo("Projects (Claude Code's memory in .hivemind/claude-memory, and the rules):")
    changed = False
    for name, folder in folders:
        try:
            result = self_refresh.refresh(folder)
        except Exception as error:  # noqa: BLE001 - one project never stops the rest
            typer.echo(f"  {name}: could not be checked ({error})")
            continue
        changed = changed or result.changed
        typer.echo(f"  {self_refresh.line(name, result)}")
        for note in result.memory.notes:
            typer.echo(f"    {note}")
    return changed


def remove_from_projects() -> None:
    """`hm setup --remove`: take the memory setting out of each project."""
    from hivemind import claude_redirect

    lines = []
    for name, folder in project_folders():
        outcome = claude_redirect.remove(folder)
        if outcome.status != claude_redirect.OK:
            lines.append(f"  {name}: Claude Code's memory: {outcome.message}")
    if lines:
        typer.echo("Projects:")
        for line in lines:
            typer.echo(line)


# ── output and the command ──────────────────────────────────────────────


def print_steps(steps: list[Step], indent: str = "  ") -> None:
    for step in steps:
        typer.echo(f"{indent}{step.label}: {step.message}")


def failed(steps: list[Step]) -> bool:
    return any(step.status == FAILED for step in steps)


def plan_rows(keys, *, will_ask: bool) -> list[tuple[str, str]]:
    """What `hm init` will do for the assistants, for its plan."""
    if assistants.client_setup_disabled():
        return [("AI assistants", f"skipped ({assistants.GUARD} is set)")]
    if will_ask:
        found = assistants.detect()
        note = f" ({assistants.label(found)} found on this computer)" if found else ""
        return [("AI assistants", f"you choose next{note}")]
    rows = []
    for key in keys:
        state, _ = registration(key)
        rows.append((LABELS[key], "already connected" if state in ("unchanged", "pinned", "other")
                     else "connect once, for all projects, with its hooks"))
    return rows


def _print_config() -> None:
    from hivemind.commands.init import _print_mcp_config
    from hivemind.storage import discover_mem_dir

    found = discover_mem_dir(Path.cwd())
    _print_mcp_config(found.parent if found else Path.cwd(), project_hint=found is not None)


def run(agent: list[str] | None = None, remove: bool = False, print_config: bool = False, yes: bool = False) -> None:
    from hivemind import cold_start

    if print_config:
        _print_config()
        return
    if remove:
        # No question: --remove is the answer, hm setup puts it all back, and
        # the uninstaller runs this line in the middle of its own work.
        steps = remove_machine_setup()
        print_steps(steps)
        remove_from_projects()
        if failed(steps):
            typer.echo("Some steps need your attention (see above).", err=True)
            raise typer.Exit(1)
        typer.echo("Done. Each project's memory is still in its .hivemind/ folder; hm init --undo removes one.")
        return

    chosen, others = assistants.parse(agent or [])
    if others:
        agent_setup.resolve(others)  # refuses a temporary install
    keys = chosen or assistants.remembered()
    asked = False
    if keys is None and cold_start.interactive() and not yes and not assistants.client_setup_disabled():
        keys = assistants.ask()
        asked = True
    keys = keys or assistants.default_choice()
    typer.echo(f"Connecting HiveMind to {assistants.label(keys)}, once for all projects:")
    steps = machine_setup(keys)
    print_steps(steps)
    if chosen is not None or asked:
        assistants.remember(keys)
    others_ok = agent_setup.run(others) if others else True
    projects_changed = refresh_projects()
    if failed(steps) or not others_ok:
        typer.echo("Some steps need your attention (see above).", err=True)
        raise typer.Exit(1)
    if any(step.status == CHANGED for step in steps) or projects_changed:
        typer.echo(f"Done. Open a new {assistants.label(keys)} session to use HiveMind.")
    elif not any(step.status == SKIPPED for step in steps):
        typer.echo("Everything was already set up.")
