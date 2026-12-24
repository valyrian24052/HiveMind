"""The lock: Claude Code's usual memory folders stay unused.

With HiveMind, Claude Code keeps its memory in each project's
`.hivemind/claude-memory` and, outside projects, in scratch memory
(claude_redirect). Two of Claude Code's own places are left over:

- `~/.claude/projects/<folder>/memory`: its memory of a folder when no setting
  says otherwise. A session that started before the setting, or Claude
  writing a path it remembers, would put memory there, out of HiveMind's
  sight.
- `~/.claude/agent-memory`: what subagents with `memory: user` keep, one
  folder that every project shares.

`hm setup` locks both with deny rules in Claude Code's user settings, which
hold in every permission mode, auto and bypassPermissions included (tested on
Claude Code 2.1.353). An `Edit(...)` rule covers every tool that edits files.
Shell commands are not covered: the hook refuses a Bash or PowerShell command
that names one of the folders unless it only reads (edit_hook.memory_lock_guard,
`shell_write`). Claude Code starts the hook only for commands that mention
them (the `if` filter on its entries, the "guards" in agent_hooks.AGENTS), so other commands
cost nothing.

The rules:

- The lock is on only while Claude Code's memory outside projects goes to
  scratch memory (claude_redirect.scratch_redirect_on). HiveMind's memory
  handling turned off on the machine, an `autoMemoryDirectory` of the user's
  own, or Claude Code's memory turned off: the rules are taken out.
- A project with HiveMind's memory handling off is pinned to Claude Code's own
  folder for it, inside `~/.claude/projects` (claude_redirect.PINNED). A deny
  rule cannot leave one folder out, so while any registered project keeps its
  memory there, the projects rule is left out and the hook guards those
  folders instead, letting that project's own conversations write its folder.
- Only HiveMind's own rules are its: every other rule stays, and a settings
  file that is not valid JSON, or whose `permissions` has another shape, is
  left alone.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from hivemind import claude_permissions, claude_redirect
from hivemind.claude_redirect import CHANGED, FAILED, OK, SKIPPED, Outcome

AGENT_DIR = "agent-memory"
PROJECTS_DIR = "projects"
MEMORY_DIR = "memory"
LABEL = "Claude Code's usual memory folders"
USER_SHOWN = claude_redirect.USER_SHOWN

# Kinds of locked folder, as `mentions` and `locked_kind` name them.
AGENT, PROJECT = "agent", "project"


def claude_dir() -> Path:
    from hivemind.scratch import claude_dir as folder

    return folder()


def agent_folder() -> Path:
    return claude_dir() / AGENT_DIR


def projects_folder() -> Path:
    return claude_dir() / PROJECTS_DIR


def on() -> bool:
    """True while the lock belongs: Claude Code's memory outside projects
    goes to scratch memory, so its usual folders should stay unused."""
    return claude_redirect.enabled(None) and claude_redirect.scratch_redirect_on()


# ── the rules ───────────────────────────────────────────────────────────


def rule_path(folder: Path) -> str:
    """`folder` as a permission rule writes it: `~/...` under the home
    folder, else `//c/...` (absolute; `/...` alone would be relative to the
    settings file's folder)."""
    folder = Path(os.path.abspath(str(folder)))
    try:
        return "~/" + folder.relative_to(Path(os.path.abspath(str(Path.home())))).as_posix()
    except ValueError:
        pass
    text = folder.as_posix()
    drive = re.match(r"^([A-Za-z]):/", text)
    if drive:
        text = f"/{drive.group(1).lower()}/{text[3:]}"
    return "/" + text if not text.startswith("//") else text


def agent_rule() -> str:
    return f"Edit({rule_path(agent_folder())}/**)"


def projects_rule() -> str:
    return f"Edit({rule_path(projects_folder())}/**/{MEMORY_DIR}/**)"


def all_rules() -> list[str]:
    """Every rule HiveMind may write: what it recognises as its own."""
    return [projects_rule(), agent_rule()]


def kept_in_projects() -> list[str]:
    """Names of the registered projects whose Claude Code memory is kept in a
    folder of `~/.claude/projects`: pinned there, or the user's own setting
    pointing there. While there is one, the projects rule stays out."""
    from hivemind.commands.setup import project_folders

    names = []
    for name, folder in project_folders():
        try:
            state = claude_redirect.read_state(folder)
        except Exception:  # noqa: BLE001 - an unreadable project pins nothing
            continue
        if state.kind == claude_redirect.PINNED or (
            state.kind == claude_redirect.ELSEWHERE and locked_kind(_path(state.value)) == PROJECT
        ):
            names.append(name)
    return names


def wanted_rules(kept: list[str] | None = None) -> list[str]:
    """The rules the lock should hold now (none while it is off)."""
    if not on():
        return []
    kept = kept_in_projects() if kept is None else kept
    return ([] if kept else [projects_rule()]) + [agent_rule()]


# ── reading and writing them ────────────────────────────────────────────


@dataclass
class State:
    present: list[str] = field(default_factory=list)   # HiveMind's rules found
    problem: str = ""                                    # why the file could not be read


def _ours(rule: object) -> bool:
    return rule in all_rules()


def read_state() -> State:
    present, problem = claude_permissions.present("deny", _ours)
    return State(present=present, problem=problem)


def _write(wanted: list[str]) -> tuple[str, str]:
    """Make HiveMind's rules in the user settings exactly `wanted`.
    Returns (status, problem)."""
    return claude_permissions.sync("deny", _ours, wanted)


def ensure() -> Outcome:
    """Bring the lock up to date: on, off, or without the projects rule."""
    state = read_state()
    if state.problem:
        return Outcome(FAILED, (
            f"{USER_SHOWN} {claude_permissions.problem_text(state.problem)}, so HiveMind left it "
            "alone. Fix it, then run hm setup."
        ))
    if not on():
        removed = remove()
        if removed.status == FAILED:
            return removed
        note = "; removed HiveMind's rules" if removed.status == CHANGED else ""
        return Outcome(SKIPPED, f"not locked: Claude Code's memory outside projects is not HiveMind's{note}")
    kept = kept_in_projects()
    status, problem = _write(wanted_rules(kept))
    if status == FAILED:
        return Outcome(FAILED, problem)
    where = f"deny rules in {USER_SHOWN}; shell writes are refused by the hook"
    if kept:
        message = (
            f"agent memory locked ({where}); ~/.claude/projects is guarded by the hook only, "
            f"as {', '.join(kept)} keep{'s' if len(kept) == 1 else ''} Claude's memory there"
        )
    else:
        message = f"locked ({where})"
    return Outcome(status, message)


def remove() -> Outcome:
    """Take HiveMind's rules out of the user settings, and nothing else."""
    state = read_state()
    if state.problem or not state.present:
        return Outcome(OK, "nothing to remove")
    status, problem = _write([])
    if status == FAILED:
        return Outcome(FAILED, problem)
    return Outcome(status, f"removed HiveMind's deny rules from {USER_SHOWN}")


def refresh_quietly() -> None:
    """ensure(), for when a project's setting moved into or out of
    `~/.claude/projects` (claude_redirect). Never raises."""
    try:
        ensure()
    except Exception:  # noqa: BLE001 - the setting stands; hm setup retries
        return


# ── which folders are locked (the hook) ─────────────────────────────────


def _path(value: object) -> Path | None:
    if not isinstance(value, str) or not value.strip():
        return None
    path = Path(os.path.expanduser(value.strip()))
    return path if path.is_absolute() else None


def _key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def locked_kind(path: Path | None) -> str:
    """AGENT or PROJECT when `path` is inside a locked folder, else ""."""
    if path is None:
        return ""
    key = _key(path)
    agent = _key(agent_folder())
    if key == agent or key.startswith(agent + os.sep):
        return AGENT
    projects = _key(projects_folder())
    if not key.startswith(projects + os.sep):
        return ""
    parts = key[len(projects) + 1:].split(os.sep)
    if len(parts) >= 2 and parts[1] == os.path.normcase(MEMORY_DIR):
        return PROJECT
    return ""


def own_folder(root: Path | None) -> Path | None:
    """The locked folder a project's own conversations may write: where its
    settings keep Claude Code's memory, when that is in ~/.claude/projects."""
    if root is None:
        return None
    try:
        state = claude_redirect.read_state(root)
    except Exception:  # noqa: BLE001 - no setting, no exception
        return None
    if state.kind not in (claude_redirect.PINNED, claude_redirect.ELSEWHERE):
        return None
    path = _path(state.value)
    return path if locked_kind(path) == PROJECT else None


def _inside(path: Path, folder: Path | None) -> bool:
    if folder is None:
        return False
    key, base = _key(path), _key(folder)
    return key == base or key.startswith(base + os.sep)


def refused_path(path: Path, root: Path | None) -> str:
    """The kind of locked folder `path` is in, unless it is the conversation's
    own (`root`'s pinned folder). "" when it may be written."""
    kind = locked_kind(path)
    if kind == PROJECT and _inside(path, own_folder(root)):
        return ""
    return kind


# ── shell commands ──────────────────────────────────────────────────────


# Commands that only read. Anything else that names a locked folder is
# refused: a list of writers would always miss one.
READ_ONLY = frozenset({
    "cat", "head", "tail", "less", "more", "ls", "dir", "tree", "grep", "egrep",
    "fgrep", "rg", "wc", "stat", "file", "du", "find", "diff", "cmp", "jq",
    "md5sum", "sha1sum", "sha256sum", "realpath", "readlink", "basename",
    "dirname", "echo", "printf", "pwd", "cd", "pushd", "popd", "test", "[",
    "true", "false", "type",
    # PowerShell, compared in lower case; aliases too
    "get-content", "gc", "get-childitem", "gci", "get-item", "gi", "test-path",
    "resolve-path", "rvpa", "select-string", "sls", "measure-object", "measure",
    "select-object", "select", "where-object", "where", "?", "format-table",
    "ft", "format-list", "fl", "out-string", "sort-object", "sort",
    "get-filehash", "get-location", "gl", "set-location", "sl",
    "push-location", "pop-location", "write-output", "write", "write-host",
})
# A `find` that changes files.
FIND_WRITES = re.compile(r"\s-(?:delete|exec|execdir|ok|okdir|fprint0?|fprintf|fls)\b")
WRAPPERS = frozenset({"sudo", "command", "builtin", "time", "nice", "nohup", "env", "stdbuf"})
QUOTED = re.compile(r"'[^']*'|\"(?:[^\"\\`]|[\\`].)*\"")
# Redirections that write nowhere: to another stream or to the null device.
HARMLESS_REDIRECT = re.compile(r"\d*>>?\s*(?:&\s*\d|/dev/null\b|\$null\b|nul\b)|\*?>&\d", re.IGNORECASE)
SEPARATOR = re.compile(r"&&|\|\||[;|&\n]")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=\S*$")
WORD = re.compile(r"[^\s(){}]+")


def _mention_patterns() -> tuple[re.Pattern[str], re.Pattern[str]]:
    name = re.escape(claude_dir().name)
    # Commands can use Windows spelling even when the hook runs on POSIX.
    # Match conservatively across case variants, including on macOS.
    flags = re.IGNORECASE
    agent = re.compile(name + "/+" + AGENT_DIR + r"(?![\w-])", flags)
    project = re.compile(
        name + "/+" + PROJECTS_DIR + r"/+([^/\s'\"`;|&<>(){}]+)/+" + MEMORY_DIR + r"(?![\w-])", flags
    )
    return agent, project


def mentions(command: str) -> list[tuple[str, str]]:
    """The locked folders a command names: (AGENT, "") or (PROJECT, the
    folder's name in ~/.claude/projects, possibly a glob)."""
    text = command.replace("\\", "/")
    agent, project = _mention_patterns()
    found = [(AGENT, "") for _ in agent.finditer(text)]
    found += [(PROJECT, match.group(1)) for match in project.finditer(text)]
    return found


def _first_word(segment: str) -> str:
    words = WORD.findall(segment)
    while words and (ASSIGNMENT.match(words[0]) or words[0].lower() in WRAPPERS):
        words.pop(0)
    if not words:
        return ""
    word = words[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
    return word[:-4] if word.endswith(".exe") else word


def reads_only(command: str) -> bool:
    """True when every command in `command` is one that only reads, with no
    output redirected to a file and no command substitution."""
    text = QUOTED.sub(" Q ", command)
    if "$(" in text or "`" in text or "<(" in text or ">(" in text:
        return False
    text = HARMLESS_REDIRECT.sub(" ", text)
    if ">" in text:
        return False
    for segment in SEPARATOR.split(text):
        word = _first_word(segment)
        if not word:
            continue
        if word not in READ_ONLY:
            return False
        if word == "find" and FIND_WRITES.search(segment):
            return False
    return True


def shell_write(command: str, root: Path | None) -> str:
    """The kind of locked folder a shell command could write, or "".

    A command that names one is let through only when it just reads, or
    when every folder it names is the conversation's own pinned folder."""
    named = mentions(command)
    if not named:
        return ""
    own = own_folder(root)
    own_name = os.path.normcase(own.parent.name) if own is not None else None
    refused = [kind for kind, name in named if not (kind == PROJECT and own_name and os.path.normcase(name) == own_name)]
    if not refused or reads_only(command):
        return ""
    return AGENT if AGENT in refused else PROJECT


def reason(kind: str, where: str) -> str:
    """Why a write was refused, for Claude."""
    if kind == AGENT:
        folder = "~/.claude/agent-memory is subagents' memory shared by every project"
    else:
        folder = "~/.claude/projects/<folder>/memory is Claude Code's old memory folder"
    return (
        f"HiveMind keeps Claude Code's memory, so {where} is refused: {folder}, which HiveMind "
        "does not see. Write memory files in the folder named by this session's memory "
        "instructions (autoMemoryDirectory), or record it with add_note. Reading these "
        "folders is allowed (Read, Grep, or a shell command that only reads)."
    )
