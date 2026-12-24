"""MCP server for HiveMind.

Hardened in the v0.0.6 polish-pass to fix three release-blocking bugs found
during Antigravity soft-launch testing:

  L-005: when an MCP client launches the server from its own CWD (which is
    typical — they don't switch to the project root), tool calls used to
    fail with "No .hivemind directory found." The server now resolves the
    project root from --root / $HIVEMIND_ROOT, or by walking up from CWD
    until it finds a .hivemind/ directory (like git looks for .git/).

  L-009: write-tool CLI commands echo "Logged issue #N" to stdout via
    typer.echo(). MCP communicates JSON-RPC over the same stdio stream, so
    any byte from typer.echo corrupts the protocol and disconnects the
    client. Every tool body now runs inside _suppress_stdout(), which
    redirects sys.stdout to an in-memory buffer for the duration of the
    call. JSON-RPC bytes flow through untouched.

  L-010: an exception raised inside a tool was bubbling all the way up to
    the MCP runtime and killing the connection — one bad tool call ended
    the whole session until the user restarted their AI client. The
    @safe_tool decorator now catches every exception, returns it as a
    readable string the AI can recover from, and keeps the connection alive.

L-004 also strengthens tool descriptions + the FastMCP `instructions=`
field to nudge AI clients toward calling these tools instead of re-scanning
source files from conversation history.
"""
from __future__ import annotations

import contextlib
import functools
import io
import os
import re
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Annotated, Callable, Optional

# mcp 2.x renamed FastMCP to MCPServer and left `mcp.server.fastmcp` behind as
# a module that raises on import. We only use the constructor, @tool() and
# run(), which are identical on both, so a single alias covers the whole SDK
# range (#10).
try:
    from mcp.server.fastmcp import FastMCP
except ImportError:  # mcp >= 2.0
    from mcp.server.mcpserver import MCPServer as FastMCP
from pydantic import Field

from hivemind import session_marker
from hivemind.commands import attempt, decision, fix, log, note
from hivemind.models import Event
from hivemind.storage import (
    RECORD_CHARS,
    TITLE_CHARS,
    ai_instructions_path,
    discover_mem_dir,
    plan_path,
    read_events,
    sole_open_issue,
    summary_path,
)


_TITLE_LENGTH = f" Keep it under {TITLE_CHARS} characters."
_RECORD_LENGTH = (
    f" Keep it under {RECORD_CHARS} characters: summary.md clips longer text."
)
_FIX_LENGTH = f" Keep it under {RECORD_CHARS} characters."


# ── L-005: pin the project root before tools run ────────────────────────

def _resolve_project_root() -> Path | None:
    """Resolve the project root for this MCP session.

    Priority order:
      1. --root <path> CLI argument (highest — explicit beats inferred)
      2. $HIVEMIND_ROOT environment variable
      3. Parent-walk from CWD looking for `.hivemind/` (like git)
      4. None — tools will surface the helpful error from require_mem_dir.
    """
    if "--root" in sys.argv:
        idx = sys.argv.index("--root")
        if idx + 1 < len(sys.argv):
            return Path(sys.argv[idx + 1]).expanduser().resolve()
    env_root = os.environ.get("HIVEMIND_ROOT")
    if env_root:
        return Path(env_root).expanduser().resolve()
    found = discover_mem_dir()
    if found is not None:
        return found.parent
    return None


_PROJECT_ROOT = _resolve_project_root()
if _PROJECT_ROOT is not None:
    # Legacy single-project servers still pin the cwd, so anything that reaches
    # for Path.cwd() behind our backs lands in the right repo.
    try:
        os.chdir(_PROJECT_ROOT)
    except OSError:
        pass

# HiveMind: _PROJECT_ROOT is the project the current conversation is bound to.
# A server started for one project (--root, $HIVEMIND_ROOT, or .hivemind/
# above the cwd) is pinned: every conversation gets that project. A server
# started with no project (GLOBAL_MODE) binds on its first resolved call.
#
# Claude Code runs one server per session process, but /clear and /resume
# start another conversation in the same process. The SessionStart hook writes
# the current session id to a marker (see session_marker.py); before each call
# an unpinned server reads it, and a new conversation brings its own binding:
# none for a fresh one, the earlier one for a resumed one. Without the hook
# (or with a client that sends no session id) the binding is per process.
GLOBAL_MODE = _PROJECT_ROOT is None
_PINNED = _PROJECT_ROOT is not None
_BIND_LOCK = threading.Lock()
_STARTED = time.time()
_ENV_SESSION = os.environ.get("CLAUDE_CODE_SESSION_ID")
_ANCESTORS: list[int] | None = None
_BOUND_SESSION: str | None = None
_MARKER_SEEN = False

# Repeated in every tool's schema, so it stays short.
ProjectArg = Annotated[Optional[str], Field(
    description="Project name, alias or path. Only needed on the first call "
                "when no project is loaded; the conversation then stays on "
                "that project."
)]


def _root_for(project: str | None) -> Path:
    """Resolve one call to one project root, or raise a readable error."""
    return _target(project).root


def _conversation() -> str | None:
    """The session id of the conversation this call belongs to, if known."""
    global _ANCESTORS, _MARKER_SEEN
    if _ANCESTORS is None:
        _ANCESTORS = session_marker.ancestor_pids()
    session_id, from_marker = session_marker.current_session(_ANCESTORS, _STARTED, _ENV_SESSION)
    _MARKER_SEEN = _MARKER_SEEN or from_marker
    return session_id


def _sync_conversation() -> None:
    """Follow /clear and /resume: a new conversation brings its own binding.

    Call with _BIND_LOCK held.
    """
    global _PROJECT_ROOT, _BOUND_SESSION
    if _PINNED:
        return
    session_id = _conversation()
    # An unbound conversation reads its binding again: `#name` in a prompt
    # (the UserPromptSubmit hook) may have bound it since the last call.
    if session_id != _BOUND_SESSION or (_PROJECT_ROOT is None and session_id):
        _PROJECT_ROOT = session_marker.bound_project(session_id) if session_id else None
        _BOUND_SESSION = session_id


def _switch_hint() -> str:
    """How the user moves to another project in this session."""
    return "Run /clear or start a new session" if _MARKER_SEEN else "Start a new session"


SCRATCH_NAME = "scratch memory"
_SCRATCH_HINT = (
    " (no project chosen: scratch memory is shared by all sessions outside a "
    "project. If this work belongs to a project, ask the user which one, then "
    "pass project=\"<name>\"; what this session kept moves into it)"
)


def _target(project: str | None, scratch: bool = False):
    """Resolve one call, binding an unbound conversation to the project it names.

    The lock keeps two first calls arriving together from binding the session
    to two different projects.

    With `scratch`, a write in a conversation that has no project goes to the
    conversation's own scratch memory (scratch.py) instead of failing. Only
    when nothing named a project and the folder is none, and only when the
    conversation is known: without a session id there is no scratch memory to
    keep it in. Scratch never binds: the user can still choose a project.
    """
    global _PROJECT_ROOT
    from hivemind.resolver import NoProjectError, Resolution, resolve

    with _BIND_LOCK:
        _sync_conversation()
        try:
            resolution = resolve(explicit=project, bound=_PROJECT_ROOT, switch=_switch_hint())
        except NoProjectError:
            if not (scratch and _BOUND_SESSION):
                raise
            from hivemind import scratch as scratch_memory

            root = scratch_memory.ensure(_BOUND_SESSION, Path.cwd())
            return Resolution(root=root, source="scratch", name=SCRATCH_NAME)
        if _PROJECT_ROOT is None:
            _PROJECT_ROOT = resolution.root
            if _BOUND_SESSION:
                session_marker.bind(_BOUND_SESSION, resolution.root)
                resolution = _merge_scratch(resolution)
        return resolution


def _read_root(project: str | None) -> Path | None:
    """The project a read goes to, or None when the conversation has no
    project and keeps scratch memory: then search_events and get_summary read
    scratch memory, which the sessions outside a project share. Without a
    session id there is none, and the call fails as before."""
    from hivemind.resolver import NoProjectError

    try:
        return _target(project).root
    except NoProjectError:
        if _BOUND_SESSION:
            return None
        raise


_SCRATCH_READ = (
    "No project chosen: this is scratch memory, what sessions outside any "
    "project kept. If the user means a project, ask which one and pass "
    "project=\"<name>\"."
)


def _merge_scratch(resolution):
    """The conversation just got its project: what it kept in scratch memory
    before goes into that project too (scratch.merge_into). A failure here
    never undoes the binding."""
    import dataclasses

    try:
        from hivemind import scratch as scratch_memory

        moved = scratch_memory.merge_into(_BOUND_SESSION, resolution.root, resolution.name)
    except Exception:  # noqa: BLE001 - the scratch copy stays; nothing is lost
        return resolution
    return dataclasses.replace(resolution, merged=moved) if moved else resolution


def _merged_line(target) -> str:
    """Said once, by the call that moved scratch memory into the project."""
    if not target.merged:
        return ""
    items = "item" if target.merged == 1 else "items"
    return (
        f"Moved the {target.merged} {items} this session kept in scratch memory "
        f"into {target.name}."
    )


def _after(target) -> str:
    """What a write's reply adds after the place it went: how to choose a
    project (scratch), or what moved into the project with this call."""
    if target.source == "scratch":
        return _SCRATCH_HINT
    merged = _merged_line(target)
    return f". {merged}" if merged else ""


def _where(target) -> str:
    """Where a write went, for its reply."""
    return target.name + _after(target)


# ── L-009: stdout suppression for any tool that calls into CLI code ─────

@contextlib.contextmanager
def _suppress_stdout():
    """Redirect stdout to an in-memory buffer for the duration of the call.

    The MCP protocol multiplexes JSON-RPC over the server's real stdout.
    CLI command modules call ``typer.echo`` which writes to that stream,
    so we replace it for the body of every tool. The captured text is
    discarded — return values carry the user-facing message.
    """
    saved = sys.stdout
    sys.stdout = io.StringIO()
    try:
        yield
    finally:
        sys.stdout = saved


# ── L-010: never let a tool exception crash the connection ──────────────

def safe_tool(fn: Callable) -> Callable:
    """Wrap a tool so exceptions become text the AI can read and recover from.

    Every tool body also runs inside ``_suppress_stdout``. Combined, these
    two layers guarantee:
      - JSON-RPC stdio is never polluted (L-009)
      - A single tool failure never tears down the session (L-010)
    """
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            with _suppress_stdout():
                return fn(*args, **kwargs)
        except Exception as exc:  # pragma: no cover - defensive
            return f"HiveMind tool error: {type(exc).__name__}: {exc}"
    return wrapper


# ── FastMCP server and its instructions ─────────────────────────────────

# Kept short: a client shows these in every session, including sessions in
# folders with no project. The rules themselves come with start_session
# (AI_INSTRUCTIONS.md), so they are not repeated here.
_GLOBAL_INSTRUCTIONS = (
    "\n\nNo project is loaded yet. Pass `project` (its name or path) on the "
    "first call: that binds this conversation to the project, and later calls "
    "can leave it out. If no project has been named, ask the user; do not "
    "guess. Until one is chosen the work is generic: record what is worth "
    "keeping as you go (add_note, add_decision, log_issue, record_fix), as in a "
    "project. It goes to scratch memory, which all sessions outside a project "
    "share; search_events and get_summary read it. Call list_projects only if "
    "a call fails to find the project named."
)

mcp = FastMCP(
    "hivemind",
    instructions=(
        "HiveMind holds each project's memory: issues, fixes, decisions, "
        "notes, the plan and a code map to ask before searching code. Work "
        "outside any project goes to its scratch memory.\n\n"
        "Call start_session() once, before answering questions about the "
        "project, unless a \"HiveMind brief for <name>\" is already in "
        "context. It returns the project's rules, memory summary and plan: "
        "follow the rules. Record plans, decisions and what you learn as they "
        "happen, without waiting to be asked. Independent HiveMind calls can "
        "run in parallel."
        + (_GLOBAL_INSTRUCTIONS if GLOBAL_MODE else "")
    ),
)


# ════════════════════════════════════════════════════════════════════════
# Read tools
# ════════════════════════════════════════════════════════════════════════


@mcp.tool()
@safe_tool
def start_session(project: ProjectArg = None) -> str:
    """Start a session: rules, memory summary and current plan in one call.

    Call it once, before answering questions about the project, unless a
    "HiveMind brief for <name>" is already in context. It includes what
    get_instructions, get_summary and get_plan return (the plan without
    ideas, someday items and shipped work), so do not call those as well.

    Records nothing itself; it only brings in what Claude Code saved to its
    own memory of the project."""
    from hivemind import self_refresh
    from hivemind.session_start import build_session_start

    target = _target(project)
    self_refresh.at_session_start(target.root)
    merged = _merged_line(target)
    return (f"{merged}\n\n" if merged else "") + build_session_start(target.root)


@mcp.tool()
@safe_tool
def get_instructions(project: ProjectArg = None) -> str:
    """Read the project's HiveMind rules.

    Already part of start_session(); call this only to re-read the rules
    later in a session.

    Read-only; does not modify memory."""
    path = ai_instructions_path(_root_for(project))
    if path.exists():
        return path.read_text(encoding="utf-8")
    return "No instructions found. Run `hm init` first."


@mcp.tool()
@safe_tool
def get_summary(project: ProjectArg = None) -> str:
    """Read the project memory summary.

    Already part of start_session(); call this to re-read the summary
    later in a session, for example before ending it. With no project
    chosen, it summarizes scratch memory instead.

    Read-only; does not modify memory or trigger event logging."""
    root = _read_root(project)
    if root is None:
        from hivemind import scratch

        return f"{_SCRATCH_READ}\n\n{scratch.summary_text(_BOUND_SESSION)}"
    path = summary_path(root)
    if path.exists():
        return path.read_text(encoding="utf-8")
    return "No summary found. Run `hm init` first."


# ── the code map (code_map.py) ──────────────────────────────────────────

# Conversations that have asked the code map: the search hint goes quiet.
_MAP_ASKED: set[str] = set()
_HINTS_SHOWN: dict[str, int] = defaultdict(int)
# The last hint each conversation got, and when: one search that several hooks
# ask about at once gets it once.
_LAST_HINT: dict[str, tuple[tuple[str, ...], float]] = {}
_HINT_LOCK = threading.Lock()
_REPEAT_SECONDS = 5.0


def _map_root(project: str | None) -> Path:
    root = _root_for(project)
    _MAP_ASKED.add(_BOUND_SESSION or _ENV_SESSION or "")
    return root


@mcp.tool()
@safe_tool
def get_project_map(
    path: Annotated[Optional[str], Field(
        description="A folder or file, from the project root (e.g. 'src/app' "
                    "or 'src/app/models.py'; a unique file name is enough). "
                    "Leave out for the overview."
    )] = None,
    project: ProjectArg = None,
) -> str:
    """The project's code map: its folders, files and what each defines.

    Ask this instead of listing or searching the code to find your way.
    No path: the folders, the most-imported files, the languages. A folder:
    its files, each with its first docstring line, size and how many files
    import it. A file: its outline (every function, class and method with
    line numbers, signatures and how often each is used), what it imports
    and what imports it. Then read only the lines you need.

    The map follows every edit, so it is current. Read-only."""
    from hivemind import code_map

    return code_map.answer(_map_root(project), path)


@mcp.tool()
@safe_tool
def find_symbol(
    name: Annotated[str, Field(
        description="A function, class, method or variable: 'save', "
                    "'Order.save', or 'path/to/file.py::Order.save'."
    )],
    project: ProjectArg = None,
) -> str:
    """Where a function, class, method or variable is defined, and where it is used.

    Ask this instead of grepping for a definition. Gives the file and lines,
    the signature and first docstring line, how many times and in which
    files it is used, and what it uses itself. A name that matches nothing
    gets the closest names. Read-only."""
    from hivemind import code_map

    return code_map.symbol_report(code_map.current(_map_root(project)), name)


@mcp.tool()
@safe_tool
def who_uses(
    target: Annotated[str, Field(
        description="A function, class, method, variable ('Order.save') or "
                    "a file path."
    )],
    depth: Annotated[int, Field(
        description="1: direct uses. 2 or 3: also what uses those, which is "
                    "what may need to change when this changes. At most 4."
    )] = 1,
    project: ProjectArg = None,
) -> str:
    """Everything that uses a definition or a file: the dependency graph.

    Before changing a function, class or file, ask with depth=2 to see what
    else may need to change and which tests reach it. Each use names the
    file, the function it is in and the line. Python uses are resolved
    through imports and `self.`; JavaScript/TypeScript uses are matched by
    name. Read-only."""
    from hivemind import code_map

    return code_map.users_report(code_map.current(_map_root(project)), target, depth)


_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_DEF_WORD = re.compile(r"\b(?:def|class|function|const|let|var|interface|type)(?:\s|\\s[+*]?)+([A-Za-z_][A-Za-z0-9_]*)")
_SEARCH_WORDS = {"def", "class", "function", "const", "let", "var", "import", "from", "return", "self", "true", "false", "none", "null", "this"}


# Shell commands that search the code. For each: the options that take a value
# (so the value is not taken for the pattern) and those whose value is the
# pattern. PowerShell's parameters ignore case; grep's and rg's do not.
_GREP_VALUE_OPTIONS = {
    "-f", "-g", "-t", "-T", "-A", "-B", "-C", "-m", "-M", "-j", "-d", "-D",
    "--file", "--glob", "--iglob", "--type", "--type-not", "--max-count",
    "--context", "--after-context", "--before-context", "--max-depth",
    "--threads", "--encoding", "--include", "--exclude", "--exclude-dir",
}
_GREP_PATTERN_OPTIONS = {"-e", "--regexp"}
_PS_VALUE_OPTIONS = {
    "-path", "-literalpath", "-context", "-encoding", "-include", "-exclude",
    "-inputobject",
}
_PS_PATTERN_OPTIONS = {"-pattern"}
_SEPARATORS = set(";&|()")
_LEADING_WORDS = {"do", "then", "else", "{", "!", "time", "command", "exec", "nohup"}
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


def _search_pattern(args: list[str], values: set[str], patterns: set[str], fold: bool) -> str:
    """The pattern among a search command's arguments, or "" for none."""
    i = 0
    while i < len(args):
        arg = args[i]
        key = arg.lower() if fold else arg
        if arg == "--":
            return args[i + 1] if i + 1 < len(args) else ""
        if key in patterns:
            return args[i + 1] if i + 1 < len(args) else ""
        if "=" in key and key.split("=", 1)[0] in patterns:
            return arg.split("=", 1)[1]
        if key in values:
            i += 2
            continue
        if arg.startswith("-") and len(arg) > 1:
            i += 1
            continue
        return arg
    return ""


def _shell_search_pattern(command: str) -> str | None:
    """What a shell command searches the code for: its pattern, "" for a
    search without one, or None when no part of the command is a search.

    Claude Code runs the search hooks for a command it cannot take apart (a
    loop, a variable) whatever their `if` rules say, so the command may search
    nothing at all; and a quoted folder in a `cd` before the search is not
    what it looks for (#0026)."""
    import shlex

    for line in command.splitlines():
        try:
            lexer = shlex.shlex(line, posix=True, punctuation_chars=";&|()")
            lexer.whitespace_split = True
            lexer.escape = ""  # backslashes are Windows paths and regexes, not escapes
            tokens = list(lexer)
        except ValueError:
            tokens = line.split()
        segments: list[list[str]] = [[]]
        for token in tokens:
            if token and set(token) <= _SEPARATORS:
                segments.append([])
            else:
                segments[-1].append(token)
        for words in segments:
            # What may stand before the command: `do`, `then`, `VAR=1`, `xargs -0`.
            while words and (words[0] in _LEADING_WORDS or _ASSIGNMENT.match(words[0])):
                words = words[1:]
            if words[:1] == ["xargs"]:
                words = words[1:]
                while words and words[0].startswith("-"):
                    words = words[1:]
            if not words:
                continue
            first = words[0].lower()
            if first == "git" and words[1:2] == ["grep"]:
                return _search_pattern(words[2:], _GREP_VALUE_OPTIONS, _GREP_PATTERN_OPTIONS, False)
            if first in ("rg", "grep", "egrep", "fgrep"):
                return _search_pattern(words[1:], _GREP_VALUE_OPTIONS, _GREP_PATTERN_OPTIONS, False)
            if first in ("select-string", "sls"):
                return _search_pattern(words[1:], _PS_VALUE_OPTIONS, _PS_PATTERN_OPTIONS, True)
    return None


def _hint_name(pattern: str) -> str:
    """A name worth looking up, from a search pattern."""
    found = _DEF_WORD.search(pattern)
    if found:
        return found.group(1)
    plain = re.sub(r"\\[A-Za-z]", " ", pattern)
    words = [w for w in _IDENT.findall(plain) if w.lower() not in _SEARCH_WORDS]
    return max(words, key=len) if words else ""


def _search_hint(kind: str, pattern: str, path: str, command: str) -> str:
    """The pointer to the code map that a search gets, or "" for none."""
    from hivemind.resolver import NoProjectError, resolve

    value = lambda v: "" if not v or v.startswith("${") else v  # noqa: E731
    pattern, path, command = value(pattern), value(path), value(command)
    if kind == "shell":
        searched = _shell_search_pattern(command)
        if searched is None:
            return ""
        pattern = searched
    with _BIND_LOCK:
        _sync_conversation()
        session = _BOUND_SESSION or _ENV_SESSION or ""
        bound = _PROJECT_ROOT
    if session in _MAP_ASKED:
        return ""
    try:
        root = resolve(explicit=None, bound=bound, switch=_switch_hint()).root
    except NoProjectError:
        return ""
    from hivemind import hook_config

    if not hook_config.enabled("code_map", root):
        return ""
    asked = (kind, pattern, path, command)
    now = time.monotonic()
    with _HINT_LOCK:
        last = _LAST_HINT.get(session)
        if last and last[0] == asked and now - last[1] < _REPEAT_SECONDS:
            return ""
        _LAST_HINT[session] = (asked, now)
        _HINTS_SHOWN[session] += 1
        shown = _HINTS_SHOWN[session]
    if kind == "glob":
        folder = ""
        if path:
            try:
                folder = Path(path).resolve().relative_to(root.resolve()).as_posix()
            except (ValueError, OSError):
                folder = ""
        if not folder:
            head = re.split(r"[*?{\[]", pattern, maxsplit=1)[0].rstrip("/")
            folder = head if "/" in head or not pattern.startswith("*") else ""
        ask = f'get_project_map("{folder}")' if folder and folder != "." else "get_project_map()"
        lead = f"{ask} lists the files with what each defines"
    else:
        name = _hint_name(pattern)
        if name:
            lead = (f'find_symbol("{name}") gives where it is defined and used; '
                    f'who_uses("{name}", depth=2) what depends on it')
        else:
            lead = "find_symbol(name), who_uses(name) and get_project_map(path) answer where things are"
    if shown == 1:
        return (
            f"HiveMind: this project has a code map, current with every edit. {lead}, "
            "without searching the code. Search the code only for text the map "
            "can't hold (strings, comments, config values)."
        )
    return f"HiveMind: {lead}."


@mcp.tool()
def code_search_hint(
    kind: str = "",
    pattern: str = "",
    path: str = "",
    command: str = "",
) -> str:
    """Not for you to call: HiveMind's hook calls this before a code search
    to point at the code map. Returns hook output JSON."""
    import json

    try:
        with _suppress_stdout():
            text = _search_hint(kind, pattern, path, command)
    except Exception:  # noqa: BLE001 - a hint must never stop a search
        text = ""
    if not text:
        return "{}"
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": text}})


@mcp.tool()
@safe_tool
def get_plan(project: ProjectArg = None) -> str:
    """Read plan.md — the project's ideas and plans.

    start_session() already includes the active plans and next steps; call
    this for the whole file (ideas, someday, shipped). To change the plan,
    edit plan.md directly.

    Read-only. Returns 'No plan found.' if plan.md hasn't been initialized."""
    path = plan_path(_root_for(project))
    if path.exists():
        return path.read_text(encoding="utf-8")
    return "No plan found."


@mcp.tool()
@safe_tool
def precheck_file(
    file_path: Annotated[str, Field(
        description="Project-relative or absolute file path to check "
                    "(e.g., 'src/auth.py'). Matched against the `location` "
                    "field of logged events — no file content is read from "
                    "disk. Returns 'no warnings' if the file has no "
                    "failure history."
    )],
    project: ProjectArg = None,
) -> str:
    """Check a file's failure history before modifying it.

    Surfaces failed past approaches, unresolved issues, and high churn
    so you don't repeat known dead-ends.

    Read-only; does not modify memory."""
    return _precheck_report([file_path], _root_for(project))


def _precheck_block(file_path: str, warnings: list[dict], root: Path) -> str:
    from hivemind.staleness import is_memory_path, project_relative
    from hivemind.storage import HAND_WRITTEN_FILES, MEM_DIR
    # "No warnings. Safe to modify." would contradict the instructions above:
    # memory files are written by HiveMind, never edited by hand. The map
    # and the plan are the exception, and saying otherwise stopped the setup
    # checklist, which asks for the map to be filled in.
    if is_memory_path(file_path, root):
        relative = project_relative(file_path.strip(), root)
        if relative in tuple(f"{MEM_DIR}/{name}" for name in HAND_WRITTEN_FILES):
            return (
                f"{file_path}: written by hand, not built from the event log. "
                "Edit it directly; record decisions, issues and notes with the "
                "tools as usual."
            )
        return (
            f"{file_path}: this is a HiveMind memory file. It is regenerated "
            "from the event log, so do not edit it; record the change with "
            "add_note / add_decision / log_issue / record_fix instead."
        )
    if not warnings:
        return f"{file_path}: no warnings. Safe to modify."
    lines = [f"HiveMind precheck: {file_path}"]
    for w in warnings:
        lines.append(f"  [{w['severity'].upper()}] {w['title']}")
        for detail in w.get("details", []):
            lines.append(f"    - {detail}")
    return "\n".join(lines)


def _precheck_report(file_paths: list[str], root: Path) -> str:
    from hivemind.commands import precheck
    from hivemind.staleness import project_relative

    by_file: dict[str, list[dict]] = defaultdict(list)
    for warning in precheck._analyze_files(file_paths, read_events(root), root=root):
        by_file[warning["file"]].append(warning)
    return "\n\n".join(
        _precheck_block(path, by_file.get(project_relative(path.strip(), root), []), root)
        for path in file_paths
    )


@mcp.tool()
@safe_tool
def precheck_files(
    file_paths: Annotated[list[str], Field(
        description="Project-relative or absolute paths of every file you "
                    "are about to modify (e.g., ['src/auth.py', 'src/db.py'])."
    )],
    project: ProjectArg = None,
) -> str:
    """Check several files' failure history in one call, BEFORE modifying them.

    Same report as precheck_file, one block per file. Prefer this when a
    change touches more than one file.

    Read-only; does not modify memory."""
    return _precheck_report(file_paths, _root_for(project))


@mcp.tool()
@safe_tool
def get_issue(
    issue_id: Annotated[str, Field(
        description="Zero-padded 4-digit issue ID returned by log_issue "
                    "(e.g., '0042'). Numeric strings without padding "
                    "(e.g., '42') are also accepted."
    )],
    project: ProjectArg = None,
) -> str:
    """Read one specific issue's full history by ID (token-efficient).

    Use this when you only need one issue's context instead of the whole
    summary. Example: get_issue('0042').

    Read-only."""
    from hivemind.storage import issues_dir, normalize_issue_id
    idir = issues_dir(_root_for(project))
    # Same normalization as record_fix: "1", "001" and "#1" all mean 0001.
    # Only ID-shaped input reaches the glob ("0001", backfill's "legacy_f436"),
    # so "*" or "?" can't match some other issue.
    wanted = normalize_issue_id(issue_id) or ""
    if not re.fullmatch(r"[\w-]+", wanted):
        return f"No issue found with ID {issue_id}."
    matches = list(idir.glob(f"{wanted}-*.md"))
    if not matches:
        return f"No issue found with ID {issue_id}."
    return matches[0].read_text(encoding="utf-8")


@mcp.tool()
@safe_tool
def search_events(
    query: Annotated[str, Field(
        description="Words to find in each event's summary, notes, location "
                    "and files, case-insensitive. An event matches when it "
                    "has every word, in any order, or the text as typed. "
                    "Plain text only — no regex or boolean operators."
    )],
    limit: Annotated[int, Field(
        description="How many of the best matches to return, best first. "
                    "Defaults to 10. Recommended range: 1-100.",
        ge=1, le=100,
    )] = 10,
    full: Annotated[bool, Field(
        description="Return each match's whole text. By default a match is "
                    f"clipped to {RECORD_CHARS} characters; ask for full text "
                    "once the query is narrow."
    )] = False,
    mode: Annotated[str, Field(
        description="'keyword' (default) matches the words. 'semantic' finds "
                    "events worded like the query, for when you do not know "
                    "the exact words; it runs locally.",
        pattern="^(keyword|semantic)$",
    )] = "keyword",
    include_superseded: Annotated[bool, Field(
        description="Also return decisions that a later decision replaced, "
                    "marked (superseded). Off by default: they are no "
                    "longer current."
    )] = False,
    tokens: Annotated[int, Field(
        description="Approximate token budget for the reply (default 1500). "
                    "The lowest-ranked matches are left out first to fit.",
        ge=100, le=20000,
    )] = 1500,
    project: ProjectArg = None,
) -> str:
    """Ranked search across all logged events.

    Token-efficient alternative to get_summary when you only need events
    about one topic. Best matches first: how well each matches, then open
    issues and current decisions above notes, newer above older. Each match
    shows its type, issue, event id (what add_decision's `supersedes`
    takes) and date, and its text clipped to RECORD_CHARS around the match;
    a match found mainly in notes shows the notes. Pass `full=True` for
    whole texts once the query is narrow. With no project chosen, it
    searches scratch memory instead.

    Does not change memory; keeps a local search cache in
    .hivemind/index.sqlite. Empty result returns a friendly message."""
    from hivemind.retrieval import search_reply, search_reply_across

    options = dict(
        limit=limit, full=full, mode=mode,
        include_superseded=include_superseded, tokens=tokens,
    )
    root = _read_root(project)
    if root is not None:
        return search_reply(root, query, record_hint=True, **options)
    from hivemind import scratch

    sources = [(s.root, scratch.label(s, _BOUND_SESSION)) for s in scratch.readable()]
    return f"{_SCRATCH_READ}\n\n" + search_reply_across(sources, query, **options)


@mcp.tool()
@safe_tool
def get_score(project: ProjectArg = None) -> str:
    """Get the project's failure-prevention score.

    Returns an A+→F grade with concrete ROI numbers: debugging hours
    saved, tokens prevented, dollars protected. Use when the user asks
    about progress or value.

    Read-only; computes the score from events.jsonl on each call."""
    import json
    from hivemind.commands.score import calculate_score
    from hivemind.storage import events_path
    raw = []
    path = events_path(_root_for(project))
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            raw.append(json.loads(line))
    result = calculate_score(raw)
    c = result["components"]
    v = result["value"]
    return (
        f"HiveMind Prevention Score: {result['grade']} ({result['score']}/100)\n"
        f"  Failed approaches on record: {c['failed_approaches']}\n"
        f"  Decisions documented: {c['decisions_documented']}\n"
        f"  Fixes with context: {c['fixes_with_context']}\n"
        f"  Debugging hours saved: ~{v['debugging_hours_saved']}h\n"
        f"  Tokens saved: {v['tokens_saved']:,}\n"
        f"  Estimated USD saved: ${v['usd_saved']:.2f}"
    )


@mcp.tool()
@safe_tool
def get_context(
    tokens: Annotated[int, Field(
        description="Approximate target token budget for the returned "
                    "markdown (default 2000). Output may be slightly over "
                    "or under as events are included as whole units. "
                    "Recommended range: 500-8000.",
        ge=100, le=20000,
    )] = 2000,
    focus: Annotated[Optional[str], Field(
        description="Optional path prefix or keyword to bias selection "
                    "toward (e.g., 'src/auth/'). When omitted, the "
                    "context is project-wide."
    )] = None,
    project: ProjectArg = None,
) -> str:
    """Generate a token-budgeted memory context block.

    Use when you don't want to read the full summary. ``focus`` (e.g.
    'src/auth/') biases the context toward a specific area.

    Read-only; assembles a freshly-budgeted context block from
    events.jsonl."""
    from hivemind.commands.context import generate_context
    root = _root_for(project)
    # root= matters: without it generate_context falls back to Path.cwd(), which
    # for an MCP server is wherever the client launched the process — the agent
    # harness directory, not the project. It reads git status and architecture
    # from there, so the context describes the wrong tree entirely. Both CLI
    # call sites already pass it; only this one did not.
    events = read_events(root)
    result = generate_context(
        events, token_budget=tokens, focus=focus, recent_days=30, root=root
    )
    return result["markdown"]


@mcp.tool()
@safe_tool
def review_memory(project: ProjectArg = None) -> str:
    """List memory worth tidying, each item with the call that fixes it.

    Use it now and then, or when the summary feels noisy. It finds notes,
    decisions and open issues that repeat each other; decisions that may
    disagree; open issues with no activity for 30 days and entries that
    point at deleted files; and summary sections too long to show
    everything. Each item names the event ids and what to do:
    add_decision(summary, supersedes="<id>") retires a decision,
    record_fix(summary, issue_id="<id>") closes an issue, and
    `hm forget <id>` in a terminal removes an entry. Ask the user before
    removing anything.

    Read-only; changes nothing."""
    from hivemind.review import review_text

    target = _target(project)
    return review_text(target.root, audience="agent", name=target.name)


@mcp.tool()
@safe_tool
def read_across(
    source: Annotated[str, Field(
        description="Whose memory to read: a project's name, or 'scratch' for "
                    "the memory that sessions outside any project share."
    )],
    query: Annotated[Optional[str], Field(
        description="Words to search for, as in search_events. Leave it out "
                    "for that memory's summary."
    )] = None,
    limit: Annotated[int, Field(
        description="With a query: how many matches, best first.", ge=1, le=100,
    )] = 10,
    tokens: Annotated[int, Field(
        description="Approximate token budget for the reply (default 1500).",
        ge=100, le=20000,
    )] = 1500,
) -> str:
    """Read memory from outside this conversation, only when the user asks.

    From a project's conversation: scratch memory, or another project's
    memory. From a conversation outside any project: a project's memory,
    without choosing that project for the conversation. Claude Code asks
    the user to approve every call, showing the source and the query; if
    they decline, do not look for another way in.

    Read-only: never binds the conversation, moves nothing and writes no
    memory. Record nothing it returns in this conversation's memory unless
    the user asks."""
    from hivemind import cross_read
    from hivemind.resolver import NoProjectError, resolve
    from hivemind.retrieval import search_reply, search_reply_across

    with _BIND_LOCK:
        _sync_conversation()
        bound = _PROJECT_ROOT
        session_id = _conversation()
        claude_code = _MARKER_SEEN or bool(_ENV_SESSION)
    refused = cross_read.refusal(claude_code)
    if refused:
        return refused
    try:
        here = resolve(bound=bound).root  # the conversation's own; binds nothing
    except NoProjectError:
        here = None
    options = dict(limit=limit, tokens=tokens)
    if cross_read.is_scratch(source):
        if here is None:
            return (
                "This conversation has no project, so scratch memory is its own: "
                "use search_events or get_summary."
            )
        from hivemind import scratch

        if query:
            sources = [(s.root, scratch.label(s, session_id)) for s in scratch.readable()]
            body = search_reply_across(sources, query, **options)
        else:
            body = scratch.summary_text(session_id)
        return f"{cross_read.header('scratch memory')}\n\n{body}"
    target = resolve(explicit=source)  # a name, alias or path; binds nothing
    if here is not None and os.path.normcase(str(target.root.resolve())) == os.path.normcase(str(here.resolve())):
        return f"{target.name} is this conversation's own project: use the usual tools."
    if query:
        body = search_reply(target.root, query, **options)
    else:
        path = summary_path(target.root)
        body = path.read_text(encoding="utf-8") if path.exists() else "No summary yet."
    whose = f"{target.name}'s memory"
    return f"{cross_read.header(whose)}\n\n{body}"


# ════════════════════════════════════════════════════════════════════════
# Write tools — wrapped in _suppress_stdout via @safe_tool. The CLI
# commands underneath these still call typer.echo, which would otherwise
# corrupt the JSON-RPC stream (L-009).
# ════════════════════════════════════════════════════════════════════════


@mcp.tool()
@safe_tool
def log_issue(
    summary: Annotated[str, Field(
        description="One-line description of the bug or unexpected "
                    "behavior. Becomes the issue title and is matched by "
                    "search_events." + _TITLE_LENGTH
    )],
    location: Annotated[Optional[str], Field(
        description="Optional file path or component where the issue "
                    "manifests (e.g., 'src/auth.py' or "
                    "'login/double-submit'). Used by precheck_file to "
                    "surface this history later."
    )] = None,
    project: ProjectArg = None,
) -> str:
    """Open a new issue for a bug, regression or unexpected behavior.

    Returns the issue ID. Side effects: appends an `issue` event to
    .hivemind/events.jsonl, creates an issue file in .hivemind/issues/,
    updates summary.md, and marks this issue as the active one for
    subsequent record_attempt calls."""
    target = _target(project, scratch=True)
    event = log.run(summary, location=location, root=target.root)
    return f"Logged issue #{event.issue_id} → {_where(target)}"


@mcp.tool()
@safe_tool
def record_attempt(
    summary: Annotated[str, Field(
        description="One-line description of what you tried (e.g., "
                    "'tried contain: layout — preview still jumps'). Put "
                    "further evidence into another attempt, not this one."
                    + _RECORD_LENGTH
    )],
    outcome: Annotated[str, Field(
        description="Result of the attempt. Must be exactly one of "
                    "'worked', 'failed', or 'partial'. Defaults to "
                    "'failed' — the safer default when an outcome is "
                    "uncertain.",
        pattern="^(worked|failed|partial)$",
    )] = "failed",
    location: Annotated[Optional[str], Field(
        description="Optional file path or component touched by this "
                    "attempt."
    )] = None,
    issue_id: Annotated[Optional[str], Field(
        description="Optional zero-padded issue ID (e.g., '0042') to "
                    "attach this attempt to. When omitted, attaches to "
                    "the active issue; if no active issue exists, an "
                    "implicit parent issue is auto-created from this "
                    "attempt's text."
    )] = None,
    project: ProjectArg = None,
) -> str:
    """Record a fix attempt on the current issue, one call per attempt.

    `outcome` must be 'worked', 'failed', or 'partial'. Pass the `issue_id`
    that log_issue returned. It may be omitted only while exactly one issue
    is open; with several open the call is refused and lists them, because
    parallel sessions and subagents would otherwise write onto each other's
    issues. With no open issue, an implicit parent issue is auto-created
    from this attempt's text (L-008).

    Side effects: appends an `attempt` event and updates the issue file.
    Does NOT close the issue — call record_fix for that."""
    worked = outcome == "worked"
    failed = outcome == "failed"
    partial = outcome == "partial"
    target = _target(project, scratch=True)
    event = attempt.run(
        summary, worked=worked, failed=failed, partial=partial,
        location=location,
        issue=issue_id or sole_open_issue(read_events(target.root)),
        auto_issue=True, root=target.root,
    )
    return (
        f"Recorded {outcome} attempt on #{event.issue_id} → {_where(target)}"
    )


@mcp.tool()
@safe_tool
def record_fix(
    summary: Annotated[
        str,
        Field(
            description=(
                "One-line description of the confirmed fix "
                "(e.g., 'guarded submit handler with isSubmitting ref')."
                + _FIX_LENGTH
            )
        ),
    ],
    location: Annotated[
        Optional[str],
        Field(
            description="Optional file path or component where the fix was applied."
        ),
    ] = None,
    issue_id: Annotated[
        Optional[str],
        Field(
            description=(
                "Optional zero-padded issue ID (e.g., '0042') to close. "
                "When omitted, closes the active issue. Numeric strings without "
                "padding are accepted."
            )
        ),
    ] = None,
    project: ProjectArg = None,
) -> str:
    """Record a confirmed fix and close an issue.

    Only call AFTER you have evidence the fix works: test passes, error is gone,
    or the user confirmed.

    If `issue_id` is provided, the fix is attached to that specific issue.
    `issue_id` may be omitted only while exactly one issue is open; with
    several open the call is refused and lists them.

    Side effects: appends a `fix` event and updates summary.md. The active-issue
    marker is cleared only when the active issue is the issue being fixed."""
    target = _target(project, scratch=True)
    event = fix.run(
        summary, location=location,
        issue=issue_id or sole_open_issue(read_events(target.root)),
        root=target.root,
    )
    return f"Fixed issue #{event.issue_id} → {_where(target)}"


@mcp.tool()
@safe_tool
def add_decision(
    summary: Annotated[str, Field(
        description="One-line description of the architectural or "
                    "product decision (e.g., 'use bcrypt rounds=12 for "
                    "password hashing'). Becomes part of the project's "
                    "permanent record — write it for a future contributor."
                    + _RECORD_LENGTH
    )],
    location: Annotated[Optional[str], Field(
        description="Optional file path or scope where the decision "
                    "applies (e.g., 'src/auth/' for a module-level "
                    "choice). Helps precheck_file cite the decision "
                    "when the file is later touched."
    )] = None,
    supersedes: Annotated[Optional[str], Field(
        description="Optional event id (evt_...) of a prior decision this "
                    "one retires. The old event stays in the log tagged "
                    "(superseded); only the new decision appears in "
                    "summary.md. Use when precheck_file flags a decision "
                    "as possibly stale and you are revising it."
    )] = None,
    project: ProjectArg = None,
) -> str:
    """Record an architectural or product decision permanently.

    Call when you make a choice that future sessions or contributors
    should know about. Decisions show up in `summary.md` and in
    `hm wrap` context blocks.

    Replies with the new decision's event id, the id a later `supersedes`
    takes. Side effects: appends a `decision` event and updates summary.md.
    Decisions are append-only — to revise, pass `supersedes` with the old
    decision's event id instead of editing history."""
    target = _target(project, scratch=True)
    event = decision.run(
        summary, location=location, supersedes=supersedes, root=target.root
    )
    retired = f" (supersedes {event.supersedes})" if event.supersedes else ""
    return f"Recorded decision {event.id} → {target.name}{retired}{_after(target)}"


@mcp.tool()
@safe_tool
def add_note(
    summary: Annotated[str, Field(
        description="One-line description of the gotcha, setup detail, "
                    "or context worth preserving — e.g., 'gotcha: bcrypt "
                    "v4 silently truncates passwords longer than 72 "
                    "bytes'." + _RECORD_LENGTH
    )],
    location: Annotated[Optional[str], Field(
        description="Optional file path or library this note applies to "
                    "(e.g., 'bcrypt' for a library-specific gotcha)."
    )] = None,
    project: ProjectArg = None,
) -> str:
    """Record a gotcha, setup detail, or other durable context.

    Use when you discover something important that doesn't fit as an
    issue or decision. Notes survive across sessions and appear in
    wrap context blocks.

    Replies with the note's event id. Side effects: appends a `note`
    event to this project's log only."""
    target = _target(project, scratch=True)
    event = note.run(summary, location=location, root=target.root)
    return f"Recorded note {event.id} → {_where(target)}"


@mcp.tool()
@safe_tool
def complete_setup(
    summary: Annotated[str, Field(
        description="One line on what you filled in during setup: the "
                    "purpose and the key decisions." + _RECORD_LENGTH
    )],
    project: ProjectArg = None,
) -> str:
    """Mark this project's HiveMind setup as finished.

    Call once, after doing the setup checklist that start_session shows.
    Records the summary as a note and stops the checklist appearing.

    Side effects: appends a `note` event and updates .hivemind/setup.json."""
    from hivemind.cold_start import complete_setup as finish

    target = _target(project)
    event = finish(target.root, summary)
    return f"Setup complete; recorded note {event.id} → {target.name}"


# ════════════════════════════════════════════════════════════════════════
# Project routing (global mode)
# ════════════════════════════════════════════════════════════════════════


@mcp.tool()
@safe_tool
def list_projects() -> str:
    """Show the project this session is bound to, or the names to choose from.

    Call this when a tool answers "No project is loaded", or when the user
    names a project you cannot place. Read-only; touches no project memory."""
    from hivemind.project_registry import load_registry

    registry = load_registry()
    with _BIND_LOCK:
        _sync_conversation()
        bound = _PROJECT_ROOT
    if bound is not None:
        record = registry.find(str(bound))
        name = record.name if record else bound.name
        return (
            f"This session is bound to one project: {name} ({bound}).\n"
            "Other projects cannot be opened in this conversation. "
            f"{_switch_hint()} to work on another one."
        )
    if not registry.projects:
        return (
            "No projects registered. Run `hm init` in a repo (it registers "
            "automatically), or `hm project register <path>`."
        )
    # Names only: they are what the user chooses by. Paths would add every
    # client folder on the machine to this session's context for nothing.
    lines = [
        "No project is loaded in this session. Ask the user which one, then "
        "pass it as `project`; the first call binds the session to it.",
        f"{len(registry.projects)} project(s):",
    ]
    for record in registry.projects:
        alias = f" / {record.alias}" if record.alias else ""
        lines.append(f"  {record.id}{alias}")
    return "\n".join(lines)


@mcp.tool()
@safe_tool
def current_project(project: ProjectArg = None) -> str:
    """Show which project this session is bound to, or would be bound to.

    Without `project` in an unbound session, this answers that none is loaded.
    Naming a project in an unbound session binds the session to it, the same
    as any other call, and moves what the session kept in scratch memory into
    that project. Otherwise writes no memory."""
    target = _target(project)
    merged = _merged_line(target)
    return (
        f"{target.name} — {target.root}\n"
        f"chosen by: {target.source}"
        + (f"\n{merged}" if merged else "")
    )


def _prepare_code_map(root: Path | None) -> None:
    """Bring the folder project's code map up to date in the background, so
    the session's first question about the code is answered at once."""
    if root is None:
        return

    def work() -> None:
        try:
            from hivemind import code_map, hook_config

            if hook_config.enabled("code_map", root):
                code_map.current(root)
        except Exception:  # noqa: BLE001 - the first question builds it instead
            pass

    threading.Thread(target=work, name="hivemind-code-map", daemon=True).start()


def main():
    _prepare_code_map(_PROJECT_ROOT)
    mcp.run()


if __name__ == "__main__":
    main()
