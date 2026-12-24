"""Which AI assistants HiveMind works with on this computer.

HiveMind connects to two: Claude Code and Codex. `hm init` and `hm setup`
ask once which ones to use, defaulting to those found on this computer, and
remember the answer for the whole machine. `--agent claude-code|codex|both`
answers for them and updates what is remembered. Runs that cannot ask (no
terminal, or `--yes`) use the remembered answer, or else the detected one,
which is not remembered: a later install of the other assistant is then
picked up by itself.

The answer lives in `~/.hivemind/settings.toml`, not `config.toml`: a
`.hivemind/` folder holding a `config.toml` is how HiveMind recognises a
project's memory (storage._is_project_mem_dir), so that name in the home
folder would make every folder under home share one memory. The machine's
hook defaults (`[hooks]`, hook_config.py) share settings.toml.

HM_NO_CLIENT_SETUP=1 (tests, CI) turns off everything that touches an
assistant: no `claude` or `codex` command is found or run, and no client
config is read or written. Child processes inherit it.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

import typer

CLAUDE = "claude-code"
CODEX = "codex"
LABELS = {CLAUDE: "Claude Code", CODEX: "Codex"}
ORDER = (CLAUDE, CODEX)
GUARD = "HM_NO_CLIENT_SETUP"
SETTINGS_FILE = "settings.toml"
_SETTINGS_KEY = re.compile(r"^\s*assistants\s*=.*$", re.MULTILINE)
_FIRST_TABLE = re.compile(r"^\s*\[", re.MULTILINE)
_OPTIONS = (((CLAUDE,), "Claude Code"), ((CODEX,), "Codex"), ((CLAUDE, CODEX), "Both"))
_NAMES = {
    "claude": (CLAUDE,), "claude-code": (CLAUDE,), "claudecode": (CLAUDE,),
    "codex": (CODEX,), "codex-cli": (CODEX,),
    "both": (CLAUDE, CODEX), "all": (CLAUDE, CODEX),
}


def client_setup_disabled() -> bool:
    return bool(os.environ.get(GUARD))


def label(keys) -> str:
    """'Claude Code', 'Codex' or 'Claude Code and Codex'."""
    return " and ".join(LABELS[key] for key in ORDER if key in keys)


# ── finding the assistants ──────────────────────────────────────────────


def find_claude() -> str | None:
    """The `claude` command, or None (always None under HM_NO_CLIENT_SETUP)."""
    if client_setup_disabled():
        return None
    from hivemind.commands.agent_setup import find_claude as locate

    return locate()


def find_codex() -> str | None:
    """The `codex` command, or None (always None under HM_NO_CLIENT_SETUP)."""
    if client_setup_disabled():
        return None
    return shutil.which("codex")


def detect() -> list[str]:
    """The assistants installed on this computer, in display order."""
    found = []
    if find_claude():
        found.append(CLAUDE)
    if find_codex():
        found.append(CODEX)
    return found


def default_choice() -> list[str]:
    """What to use without an answer: the installed ones, else Claude Code."""
    return detect() or [CLAUDE]


# ── the remembered answer ───────────────────────────────────────────────


def settings_path() -> Path:
    """~/.hivemind/settings.toml, honouring $HIVEMIND_HOME like the registry."""
    from hivemind.project_registry import registry_path

    return registry_path().parent / SETTINGS_FILE


def remembered() -> list[str] | None:
    """The assistants chosen on this computer before, or None."""
    try:
        text = settings_path().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    match = _SETTINGS_KEY.search(text)
    if not match:
        return None
    names = re.findall(r'"([^"]*)"|\'([^\']*)\'', match.group(0).split("=", 1)[1])
    values = {double or single for double, single in names}
    keys = [key for key in ORDER if key in values]
    return keys or None


def remember(keys) -> Path:
    """Store the answer, keeping any other line of the file.

    A file that cannot be written costs only the memory of the answer: the
    next run asks again.
    """
    path = settings_path()
    line = f"assistants = [{', '.join(json.dumps(key) for key in ORDER if key in keys)}]"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        text = (
            "# HiveMind settings for this computer.\n"
            "# hm setup --agent claude-code|codex|both changes them.\n"
        )
    if _SETTINGS_KEY.search(text):
        text = _SETTINGS_KEY.sub(line, text, count=1)
    elif table := _FIRST_TABLE.search(text):
        # A top-level key goes above the first table (`[hooks]`, which
        # hook_config.py writes here); below it, it would belong to that table.
        text = f"{text[:table.start()]}{line}\n\n{text[table.start():]}"
    else:
        text = text.rstrip("\n") + "\n" + line + "\n"
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp.write_text(text, encoding="utf-8")
        os.replace(temp, path)
    except OSError as error:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass  # Cleanup must not hide the original settings error.
        typer.echo(f"Could not save which assistants you use in {path} ({error}).", err=True)
    return path


def forget() -> bool:
    """Drop the remembered answer; True when there was one."""
    path = settings_path()
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    if not _SETTINGS_KEY.search(text):
        return False
    rest = _SETTINGS_KEY.sub("", text)
    try:
        if any(line.strip() and not line.lstrip().startswith("#") for line in rest.splitlines()):
            temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
            temp.write_text(rest, encoding="utf-8")
            os.replace(temp, path)
        else:
            path.unlink()
    except OSError:
        return False
    return True


# ── the answer from a flag or a question ────────────────────────────────


def parse(values) -> tuple[list[str] | None, list[str]]:
    """(assistants named, other clients named) from `--agent` values.

    `both` means Claude Code and Codex. Cursor, Antigravity and Claude
    Desktop are other clients, connected once and not remembered. An
    unknown name stops the command before anything is written.
    """
    from hivemind.commands import agent_setup

    chosen: list[str] = []
    others: list[str] = []
    for value in values or []:
        for part in re.split(r"[,\s]+", str(value).strip()):
            if not part:
                continue
            key = part.lower().replace("_", "-")
            if key in _NAMES:
                chosen.extend(_NAMES[key])
                continue
            other = agent_setup.normalize(key)
            if other is not None and other not in LABELS:
                if other not in others:
                    others.append(other)
                continue
            typer.echo(
                f"Unknown assistant: {part}. Use claude-code, codex or both.",
                err=True,
            )
            raise typer.Exit(1)
    keys = [key for key in ORDER if key in chosen]
    return (keys or None), others


def ask(found=None) -> list[str]:
    """Ask which assistants to use. The default is what is installed."""
    found = list(found if found is not None else detect())
    default = next(
        (number for number, (keys, _) in enumerate(_OPTIONS, 1) if list(keys) == (found or [CLAUDE])),
        1,
    )
    typer.echo("")
    typer.echo("Which AI assistant do you use?")
    for number, (keys, name) in enumerate(_OPTIONS, 1):
        note = "  (found on this computer)" if found and list(keys) == found else ""
        typer.echo(f"  {number}  {name}{note}")
    while True:
        answer = str(typer.prompt("Choose 1, 2 or 3", default=str(default))).strip().lower()
        if answer in ("1", "2", "3"):
            return list(_OPTIONS[int(answer) - 1][0])
        if answer.replace("_", "-") in _NAMES:
            return list(_NAMES[answer.replace("_", "-")])
        typer.echo("Type 1, 2 or 3.")
