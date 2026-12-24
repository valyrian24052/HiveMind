"""Which HiveMind hooks are on: a `[hooks]` table.

A project sets them in `.hivemind/config.toml`. Machine defaults live in
settings.toml in HiveMind's own folder (`~/.hivemind/`, or $HIVEMIND_HOME),
the one machine settings file, which also keeps the assistants `hm setup`
connects (assistants.py). Never a config.toml there: a `.hivemind/` holding
config.toml is how a project's memory is recognised, so one in the home folder
would make it look like a project. A project's setting wins over the
machine's, and a hook neither of them mentions is on:

    [hooks]
    stop_reminder = false

The hook reads these on every call, so this module uses the standard library
only and never raises while reading: a missing or broken file counts as "no
settings". `hm hooks status` and `hm hooks set` are the commands around it
(commands/hook_settings.py).
"""
from __future__ import annotations

import codecs
import os
import re
from pathlib import Path

TABLE = "hooks"
CONFIG_NAME = "config.toml"
MACHINE_SETTINGS_NAME = "settings.toml"  # same file as assistants.SETTINGS_FILE
# Name -> what it does, in the words `hm hooks status` shows.
TOGGLES: dict[str, str] = {
    "session_brief": "Starts each conversation with a short brief of the project.",
    "edit_lessons": "Shows a file's past problems before Claude edits it.",
    "prompt_select": "Lets you pick a project by starting a prompt with #name.",
    "activity": "Notes which files Claude changes in each conversation.",
    "stop_reminder": "Reminds Claude to save plans, decisions and what it learned when it goes on without recording.",
    "plan_prompt": "Asks Claude to put a plan you approve in plan mode into .hivemind/plan.md.",
    "claude_memory": "Keeps Claude Code's own memory in .hivemind/claude-memory and adds it to HiveMind.",
    "code_map": "Keeps the code map current as Claude edits, and points Claude's code searches at it.",
}

_HEADER = re.compile(r"^\s*\[\s*([^\]\s]+)\s*\]\s*(?:#.*)?$")
_ANY_HEADER = re.compile(r"^\s*\[")
_ENTRY = re.compile(r"^\s*([A-Za-z0-9_-]+)\s*=\s*(true|false)\s*(?:#.*)?$")


class SettingsError(Exception):
    """A setting could not be written. The message says what to do."""


def machine_dir() -> Path:
    """HiveMind's own folder, where the project list and sessions also live."""
    from hivemind.session_marker import state_dir

    return state_dir().parent


def machine_config() -> Path:
    """~/.hivemind/settings.toml, where the machine's `[hooks]` defaults live."""
    return machine_dir() / MACHINE_SETTINGS_NAME


def project_config(root: Path) -> Path:
    return Path(root) / ".hivemind" / CONFIG_NAME


def normalize(name: str) -> str:
    return name.strip().lower().replace("-", "_")


# ── reading ─────────────────────────────────────────────────────────────


def _scan(text: str) -> dict[str, bool]:
    """The `[hooks]` booleans, read line by line: Python 3.10 has no tomllib."""
    found: dict[str, bool] = {}
    inside = False
    for line in text.splitlines():
        header = _HEADER.match(line)
        if header or _ANY_HEADER.match(line):
            inside = bool(header) and header.group(1) == TABLE
            continue
        entry = _ENTRY.match(line) if inside else None
        if entry:
            found[entry.group(1)] = entry.group(2) == "true"
    return found


def _table(text: str) -> dict[str, object]:
    try:
        import tomllib
    except ImportError:  # Python 3.10
        return dict(_scan(text))
    table = tomllib.loads(text).get(TABLE)
    return table if isinstance(table, dict) else {}


def problem_text(text: str) -> str:
    """Why `text` is not valid TOML, or "" (always "" without tomllib)."""
    try:
        _table(text)
    except Exception as error:  # noqa: BLE001 - tomllib.TOMLDecodeError and kin
        return str(error)
    return ""


def problem(path: Path) -> str:
    """Why `path` cannot be read as TOML, or "" when it can (or is absent)."""
    try:
        return problem_text(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return ""
    except (OSError, ValueError) as error:
        return str(error)


def read_settings(path: Path) -> dict[str, bool]:
    """The toggles one file sets. Missing, unreadable or broken: none."""
    try:
        table = _table(path.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001 - never let a settings file break a hook
        return {}
    return {
        name: value
        for name, value in table.items()
        if name in TOGGLES and isinstance(value, bool)
    }


def settings(root: Path | None) -> dict[str, tuple[bool, str]]:
    """Every toggle with its value and where that value comes from."""
    machine = read_settings(machine_config())
    project = read_settings(project_config(root)) if root is not None else {}
    result: dict[str, tuple[bool, str]] = {}
    for name in TOGGLES:
        if name in project:
            result[name] = (project[name], "project")
        elif name in machine:
            result[name] = (machine[name], "machine")
        else:
            result[name] = (True, "default")
    return result


def enabled(name: str, root: Path | None) -> bool:
    """True unless the project, or failing that the machine, turns `name` off."""
    try:
        if root is not None:
            project = read_settings(project_config(root))
            if name in project:
                return project[name]
        return read_settings(machine_config()).get(name, True)
    except Exception:  # noqa: BLE001 - a hook stays on rather than fail
        return True


# ── writing ─────────────────────────────────────────────────────────────


def write_setting(path: Path, name: str, value: bool) -> None:
    """Set `name` in the `[hooks]` table of `path`, keeping everything else.

    The file keeps its line endings and any comments. A table is added at the
    end when there is none. Raises SettingsError instead of writing a file
    that would no longer parse.
    """
    if name not in TOGGLES:
        raise SettingsError(f"Unknown hook: {name}. Use one of: {', '.join(TOGGLES)}.")
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raw = b""
    except OSError as error:
        raise SettingsError(f"Could not read {path}: {error}") from error
    bom = raw.startswith(codecs.BOM_UTF8)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise SettingsError(f"{path} is not UTF-8 text; left it untouched.") from error
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()

    entry = f"{name} = {'true' if value else 'false'}"
    start = next(
        (i for i, line in enumerate(lines)
         if (m := _HEADER.match(line)) and m.group(1) == TABLE),
        None,
    )
    if start is None:
        while lines and not lines[-1].strip():
            lines.pop()
        lines.extend(["", f"[{TABLE}]", entry] if lines else [f"[{TABLE}]", entry])
    else:
        end = next(
            (i for i in range(start + 1, len(lines)) if _ANY_HEADER.match(lines[i])),
            len(lines),
        )
        key = re.compile(rf"^\s*{re.escape(name)}\s*=")
        found = next((i for i in range(start + 1, end) if key.match(lines[i])), None)
        if found is not None:
            lines[found] = entry
        else:
            at = end
            while at > start + 1 and not lines[at - 1].strip():
                at -= 1
            lines.insert(at, entry)
    updated = "\n".join(lines) + "\n"

    if problem_text(updated):
        if problem_text(text):
            raise SettingsError(f"{path} is not valid TOML; fix it first, then try again.")
        raise SettingsError(
            f"{path} sets hooks in a form this command cannot edit; left it untouched. "
            f"Edit it by hand: put `{entry}` under a [{TABLE}] line."
        )

    data = (codecs.BOM_UTF8 if bom else b"") + updated.replace("\n", newline).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        pending.write_bytes(data)
        os.replace(pending, path)
    except OSError as error:
        pending.unlink(missing_ok=True)
        raise SettingsError(f"Could not write {path}: {error}") from error
