"""Hook events beyond the edit lessons: prompts, activity, stop and end.

edit_hook.run hands these events to `handle`:

- UserPromptSubmit: `#name` at the start of a prompt binds the conversation
  to that project; so does the start of one project's name (`#hive`). It
  writes the same session binding the MCP server reads (session_marker.bind)
  and tells Claude which project to pass. `#?` lists the projects. Every
  answer that names projects is a blocked prompt: its reason is shown to the
  user and never reaches Claude. A `#word` that is no project and looks like
  none goes to Claude untouched.
- PostToolUse: re-reads the edited files into the project's code map
  (code_map.update); notes which of the project's files the conversation changed,
  in `activity-<id>.log` next to the session bindings (never in the event
  log). A memory file Claude writes in the project's `.hivemind/claude-memory`
  is added to the project's notes at once (claude_memory.absorb). Outside a
  project, one Claude writes in scratch memory's folder becomes a note in the
  session's own scratch memory (claude_memory.absorb_files). An edit to the
  project's plan.md or purpose.md counts as recording. A plan approved
  in plan mode (ExitPlanMode) gets one line of context: put it in plan.md.
- Stop: asks Claude to record what is worth keeping when the conversation
  goes on without a record: right away the first time it changed files or
  looked through the project's files (read, searched, or a memory search
  that found nothing: what the code taught may be missing from memory),
  again after EDIT_GAP more such replies, and after TALK_GAP replies of talk
  alone (a plan or a decision made in talk). What Claude looked at comes
  from the conversation's own transcript, read from where the last check
  stopped. A record, or an edit to plan.md or purpose.md, starts the count
  again. The session's own model does the recording; no other service is
  involved.
- SessionEnd: deletes the conversation's activity files and writes nothing.

The rules stay HiveMind's: one project per conversation, one project per
project folder, and no path or memory of another project reaches Claude.
Every handler fails silent: edit_hook.main turns an error into no output.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import time
from pathlib import Path

from hivemind import edit_hook, hook_config, session_marker

# `#name` or `#?` at the start of a prompt. Registry names are lowercase
# slugs, so a dot or comma right after the name ends it.
SELECTION = re.compile(r"#(\?|[A-Za-z0-9][A-Za-z0-9_-]{0,63})(?=[\s,.:;!?)]|$)")
# Words a prompt may start with that are code, not a project: a pasted C or
# C# file starts with `#include` or `#region`. Unless a project has the name.
NOT_PROJECTS = frozenset({
    "include", "define", "undef", "if", "ifdef", "ifndef", "elif", "else",
    "endif", "pragma", "region", "endregion", "error", "warning", "line",
    "import", "using", "nullable",
})
# The shortest start of a name that picks a project (#hiv for hivemind): a
# shorter word is more likely the user's own than a project.
PREFIX_CHARS = 3
CONTEXT_CHARS = 9500
SHOWN_FILES = 3
# Stop: replies of unrecorded edits or lookups between two reminders (the
# first comes at once), and replies of talk alone before one.
EDIT_GAP = 3
TALK_GAP = 8
PENDING_FILES = 200
# Tools whose use means Claude looked through the project, and the input that
# names where. A Grep or Glob without a path searches the session's folder.
LOOK_TOOLS = {"Read": "file_path", "Grep": "path", "Glob": "path", "NotebookRead": "notebook_path"}
SHELL_TOOLS = frozenset({"Bash", "PowerShell"})
# A shell command that reads or searches files, rather than builds or runs.
SHELL_LOOK = re.compile(
    r"(?i)(?:^|[\s|;&(])(?:grep|rg|findstr|cat|head|tail|sed|awk|less|more|find|"
    r"select-string|get-content|gc)(?=\s)|read_excel|read_csv|openpyxl"
)
SHELL_LABEL = "shell searches"
# search_events' reply when nothing matched (retrieval.NO_MATCH).
MISSED = "No events match"
LOOKED_FILES = 50
MISSED_QUERIES = 5
QUERY_CHARS = 60
# The most of a transcript one check reads; older lines are passed over.
TRANSCRIPT_BYTES = 8 * 1024 * 1024
# The memory files Claude edits by hand: an edit to one is a record.
HAND_FILES = (Path(".hivemind") / "plan.md", Path(".hivemind") / "purpose.md")
PLAN_TOOL = "ExitPlanMode"
PLAN_APPROVED = (
    "HiveMind: this plan was approved. Before you start the work, put it in "
    ".hivemind/plan.md, under Now, one line and a checkbox per step, unless "
    "it is there already. Tick each box the moment its step is done, and "
    "record the decisions the plan makes with add_decision."
)


def handle(event: str, payload: dict[str, object]) -> str:
    if event == "UserPromptSubmit":
        return prompt_submit(payload)
    if event == "PostToolUse":
        if _text(payload, "tool_name") == PLAN_TOOL:
            return plan_approved(payload)
        absorb_memory(payload)
        record_activity(payload)
        update_code_map(payload)
    elif event == "Stop":
        return stop(payload)
    elif event == "SessionEnd":
        session_end(payload)
    return ""


def _text(payload: dict[str, object], key: str) -> str:
    value = payload.get(key)
    return value if isinstance(value, str) else ""


def _valid(session_id: str) -> bool:
    return bool(session_marker.SAFE_SESSION.match(session_id))


def _same(a: Path, b: Path) -> bool:
    def key(path: Path) -> str:
        return os.path.normcase(os.path.abspath(str(path)))

    return key(a) == key(b)


def _block(reason: str) -> str:
    return json.dumps({"decision": "block", "reason": reason})


def _context(event: str, text: str) -> str:
    return json.dumps({
        "hookSpecificOutput": {"hookEventName": event, "additionalContext": text[:CONTEXT_CHARS]}
    })


# ── UserPromptSubmit: #name and #? ──────────────────────────────────────


def _names(record) -> tuple[str, ...]:
    return (record.id, record.alias.lower()) if record.alias else (record.id,)


def _by_name(records, token: str):
    """The project called `token`: its id or alias, any case. Never a path."""
    wanted = token.lower()
    return next((r for r in records if wanted in _names(r)), None)


def _by_prefix(records, token: str) -> list:
    """The projects whose id or alias starts with `token` (#hive for
    hivemind), at least PREFIX_CHARS long. A word that starts code
    (#include) is never a prefix."""
    wanted = token.lower()
    if len(wanted) < PREFIX_CHARS or wanted.isdigit() or wanted in NOT_PROJECTS:
        return []
    found: dict[str, object] = {}
    for record in records:
        if any(name.startswith(wanted) for name in _names(record)):
            found.setdefault(os.path.normcase(str(record.path)), record)
    return list(found.values())


def _ambiguous(token: str, matches) -> str:
    names = sorted({record.name for record in matches}, key=str.lower)
    return f"#{token} could be {', '.join(names[:-1])} or {names[-1]}. Type more of the name."


def _close(token: str, records) -> str:
    """A project name `token` looks like a typo of, or ""."""
    names: dict[str, str] = {}
    for record in records:
        for name in _names(record):
            names[name] = record.name
    close = difflib.get_close_matches(token.lower(), list(names), n=1, cutoff=0.6)
    return names[close[0]] if close else ""


def _choose(records, token: str):
    """(the project `#token` names, why none could be chosen).

    An exact name first, then a unique prefix. Several projects starting
    with it: none, and the reason names them for the user. Neither: none,
    with no reason; the caller decides whether a typo is worth stopping for.
    """
    record = _by_name(records, token)
    if record is not None:
        return record, ""
    matches = _by_prefix(records, token)
    if len(matches) == 1:
        return matches[0], ""
    return None, (_ambiguous(token, matches) if matches else "")


def _listing(records, folder: Path | None, bound: Path | None) -> str:
    if not records:
        return "You have no HiveMind projects yet. Run hm init in a project's folder to add one."
    names = sorted({record.name for record in records}, key=str.lower)
    lines = [f"Your HiveMind projects: {', '.join(names)}."]
    if folder is not None:
        own = edit_hook.project_name(folder)
        lines.append(f"This folder belongs to {own}, so this conversation uses {own}.")
    elif bound is not None:
        lines.append(
            f"This conversation uses {edit_hook.project_name(bound)}. "
            "To choose another, type /clear first."
        )
    else:
        lines.append("Start a prompt with #name to use one in this conversation.")
    return "\n".join(lines)


def _using(name: str) -> str:
    return (
        f"HiveMind: this conversation uses project '{name}'. "
        f'Pass project="{name}" on HiveMind tool calls.'
    )


def _chosen(name: str, root: Path, moved: int = 0) -> str:
    text = (
        f"HiveMind: the user chose project '{name}' for this conversation by "
        f'starting the prompt with #{name}. Pass project="{name}" on HiveMind tool calls.'
    )
    if moved:
        items = "item" if moved == 1 else "items"
        text += f" The {moved} {items} this conversation kept in scratch memory moved into {name}."
    if not hook_config.enabled("session_brief", root):
        return text
    try:
        from hivemind.session_brief import build_brief

        return f"{text}\n\n{build_brief(root, name)}"
    except Exception:  # noqa: BLE001 - the binding stands without the brief
        return text


def prompt_submit(payload: dict[str, object]) -> str:
    match = SELECTION.match(_text(payload, "prompt").lstrip())
    if not match:
        return ""
    token = match.group(1)
    session_id = _text(payload, "session_id")
    cwd = _text(payload, "cwd") or os.getcwd()
    folder = edit_hook.folder_project(Path(cwd).resolve())
    bound = session_marker.bound_project(session_id) if _valid(session_id) else None
    if not hook_config.enabled("prompt_select", folder or bound):
        return ""

    from hivemind.project_registry import load_registry

    records = load_registry().projects
    if token == "?":
        return _block(_listing(records, folder, bound))
    record, ambiguous = _choose(records, token)
    if record is None and (token.isdigit() or token.lower() in NOT_PROJECTS):
        return ""  # "#0042 still fails" names an issue; "#include" starts code
    if ambiguous:
        return _block(ambiguous)
    if record is None:
        # A typo of a project's name stops, so the prompt is not sent without
        # the project the user meant. Any other #word is the user's own.
        close = _close(token, records)
        if not close:
            return ""
        own = f" This folder belongs to {edit_hook.project_name(folder)}." if folder and bound is None else ""
        return _block(f"No project named {token}. Did you mean #{close}?{own}")

    if folder is not None and bound is None:
        own = edit_hook.project_name(folder)
        if _same(record.path, folder):
            return _context("UserPromptSubmit", _using(own))
        return _block(
            f"This folder belongs to {own}, so this conversation can only use {own}: "
            f"one folder, one project. To work on {record.name}, start Claude in "
            "that project's folder."
        )
    if bound is not None:
        if _same(bound, record.path):
            return _context("UserPromptSubmit", _using(record.name))
        return _block(
            f"This conversation already uses {edit_hook.project_name(bound)}. "
            f"To switch to {record.name}, type /clear, then start again with #{record.name}."
        )
    if not (record.path / edit_hook.EVENTS_PATH).is_file():
        return _block(
            f"{record.name} has no HiveMind memory any more. "
            "Run hm init in its folder to set it up again."
        )

    root = record.path.resolve()
    moved = 0
    if _valid(session_id):
        session_marker.bind(session_id, root)
        begin(session_id, root, transcript_of(payload))
        moved = _merge_scratch(session_id, root, record.name)
    return _context("UserPromptSubmit", _chosen(record.name, root, moved))


def _merge_scratch(session_id: str, root: Path, name: str) -> int:
    """What the conversation kept in scratch memory before #name goes into
    the project it chose (scratch.merge_into). Never stops the binding."""
    try:
        from hivemind import scratch

        folder = scratch.session_root(session_id)
        if folder is None or not folder.is_dir():
            return 0  # the usual case: nothing kept, nothing to move
        return scratch.merge_into(session_id, root, name)
    except Exception:  # noqa: BLE001 - the scratch copy stays; nothing is lost
        return 0


# ── activity: which files the conversation changed ──────────────────────


def activity_path(session_id: str) -> Path:
    return session_marker.state_dir() / f"activity-{session_id}.json"


def files_path(session_id: str) -> Path:
    return session_marker.state_dir() / f"activity-{session_id}.log"


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    pending.write_text(json.dumps(data), encoding="utf-8")
    os.replace(pending, path)


def _number(value: object) -> int:
    return value if isinstance(value, int) and value >= 0 else 0


def _log_size(root: Path) -> int:
    try:
        return (root / edit_hook.EVENTS_PATH).stat().st_size
    except OSError:
        return 0


def _size(path: Path | None) -> int:
    try:
        return path.stat().st_size if path else 0
    except OSError:
        return 0


def ensure_activity(session_id: str, root: Path, transcript: Path | None = None) -> dict:
    """The conversation's activity record for `root`, started if missing.

    `baseline` is the size the event log had at the last check, so the Stop
    hook can tell whether anything was recorded since. `seen` is how much of
    the changed-files log the last check read, `transcript` how much of the
    conversation's transcript: what came before the project was chosen, or
    before a resumed conversation came back, is not looked at.
    """
    path = activity_path(session_id)
    state = _read_json(path)
    if state is not None and state.get("project") == str(root):
        return state
    state = {
        "project": str(root), "baseline": _log_size(root), "seen": 0,
        "reminded": False, "at": time.time(),
    }
    if transcript is not None:
        state["transcript"] = _size(transcript)
    files_path(session_id).unlink(missing_ok=True)
    _write_json(path, state)
    return state


def begin(session_id: str, root: Path, transcript: Path | None = None) -> None:
    """Start the conversation's activity record (SessionStart, or #name).

    Also prunes month-old session files: SessionEnd removes a conversation's
    own, but a session that crashed never sends it.
    """
    if not _valid(session_id) or not hook_config.enabled("activity", root):
        return
    try:
        session_marker.prune()
        ensure_activity(session_id, root, transcript)
    except OSError:
        return


def transcript_of(payload: dict[str, object]) -> Path | None:
    """The conversation's transcript, as Claude Code names it in every hook."""
    raw = _text(payload, "transcript_path")
    return Path(raw) if raw else None


def record_activity(payload: dict[str, object]) -> None:
    """PostToolUse: add the project's files this edit changed. Prints nothing."""
    session_id = _text(payload, "session_id")
    if not _valid(session_id):
        return
    paths = edit_hook.edited_paths(payload.get("tool_input"))
    if not paths:
        return
    root = edit_hook.permitted_root(payload)
    if root is None or not hook_config.enabled("activity", root):
        return
    cwd = _text(payload, "cwd") or os.getcwd()
    if _hand_written(paths, cwd, root):
        state = ensure_activity(session_id, root)
        if not state.get("hand"):
            state["hand"] = True
            _write_json(activity_path(session_id), state)
    changed = edit_hook.files_by_project(paths, cwd).get(root)
    if not changed:
        return
    ensure_activity(session_id, root)
    with files_path(session_id).open("a", encoding="utf-8") as out:
        out.write("".join(f"{relative}\n" for relative in changed))


def update_code_map(payload: dict[str, object]) -> None:
    """PostToolUse: re-read the files the edit changed into the project's
    code map (code_map.update), so the next question about the code sees
    the edit. A project with no map yet is left alone. Prints nothing."""
    paths = edit_hook.edited_paths(payload.get("tool_input"))
    if not paths:
        return
    root = edit_hook.permitted_root(payload)
    if root is None or not hook_config.enabled("code_map", root):
        return
    changed = edit_hook.files_by_project(paths, _text(payload, "cwd") or os.getcwd()).get(root)
    if not changed:
        return
    from hivemind import code_map

    try:
        code_map.update(root, changed)
    except Exception:  # noqa: BLE001 - the next read refreshes the map anyway
        return


def _hand_written(paths: list[str], cwd: str, root: Path) -> bool:
    """True when the edit touched the project's plan.md or purpose.md."""
    own = {os.path.normcase(str((root / name).resolve())) for name in HAND_FILES}
    for raw in paths:
        try:
            if os.path.normcase(str(Path(cwd, raw).resolve())) in own:
                return True
        except (OSError, ValueError):
            continue
    return False


def plan_approved(payload: dict[str, object]) -> str:
    """PostToolUse on ExitPlanMode: the user approved a plan in plan mode.

    One line of context asks Claude to put it in the project's plan.md. Only
    in a project (scratch memory has no plan file), and only when Claude Code
    reports the tool as done: a plan the user turned down is no plan.
    """
    root = edit_hook.permitted_root(payload)
    if root is None or not hook_config.enabled("plan_prompt", root):
        return ""
    response = payload.get("tool_response")
    if isinstance(response, dict) and (response.get("is_error") or response.get("error")):
        return ""
    return _context("PostToolUse", PLAN_APPROVED)


def absorb_memory(payload: dict[str, object]) -> None:
    """PostToolUse: Claude saved to its memory in this conversation's project,
    so bring that memory into the project's notes now. Only the project's own
    `.hivemind/claude-memory` counts, never another project's."""
    paths = [raw for raw in edit_hook.edited_paths(payload.get("tool_input")) if raw.lower().endswith(".md")]
    if not paths:
        return
    root = edit_hook.permitted_root(payload)
    if root is None:
        _absorb_scratch(payload, paths)
        return
    from hivemind import claude_memory

    folder = claude_memory.own_folder(root)
    cwd = _text(payload, "cwd") or os.getcwd()
    if not any(_same(Path(cwd, raw).resolve().parent, folder) for raw in paths):
        return
    if claude_memory.absorbing(root):
        try:
            claude_memory.absorb(root)
        except Exception:  # noqa: BLE001 - the next session start brings it in
            return


def _absorb_scratch(payload: dict[str, object], paths: list[str]) -> None:
    """A session with no project saved to Claude Code's memory in scratch
    memory's folder: that file becomes a note in this session's scratch
    memory (and moves into a project with it, if the user picks one). The
    folder's index, loaded by every session outside a project, is kept short."""
    from hivemind import claude_memory, claude_redirect, scratch

    session_id = _text(payload, "session_id")
    if not _valid(session_id) or not claude_redirect.enabled(None):
        return
    folder = scratch.claude_folder()
    cwd = _text(payload, "cwd") or os.getcwd()
    names = {Path(cwd, raw).name for raw in paths if _same(Path(cwd, raw).resolve().parent, folder.resolve())}
    if not names:
        return
    try:
        claude_memory.absorb_files(scratch.ensure(session_id, Path(cwd)), folder, names)
        claude_memory.cap_index(folder)
    except Exception:  # noqa: BLE001 - the file stays; nothing is lost
        return


# ── Stop: one reminder per conversation ─────────────────────────────────


def _changed_since(session_id: str, offset: int) -> tuple[list[str], int]:
    """Files logged after `offset`, and where the next check starts."""
    try:
        with files_path(session_id).open("rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            if offset > size:
                offset = 0  # the log was started again
            handle.seek(offset)
            data = handle.read(size - offset)
    except OSError:
        return [], 0
    complete = data[: data.rfind(b"\n") + 1]  # a line still being written waits
    lines = complete.decode("utf-8", errors="replace").splitlines()
    return list(dict.fromkeys(line.strip() for line in lines if line.strip())), offset + len(complete)


def _recorded_since(root: Path, offset: int) -> tuple[bool, int]:
    """Whether someone recorded to the project's memory after `offset`.

    Events git hooks or the watcher captured on their own do not count. When
    the log cannot be read, or shrank, the answer is yes: never nag on doubt.
    """
    try:
        with (root / edit_hook.EVENTS_PATH).open("rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            if size < offset:
                return True, size
            handle.seek(offset)
            data = handle.read(size - offset)
    except OSError:
        return True, offset
    for line in data.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and not event.get("auto_captured") and not event.get("capture_source"):
            return True, size
    return False, size


def _content(entry: dict) -> list:
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return [item for item in content if isinstance(item, dict)] if isinstance(content, list) else []


def _result_text(item: dict) -> str:
    content = item.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(part.get("text", "") for part in content if isinstance(part, dict) and isinstance(part.get("text"), str))
    return ""


def _project_paths(target: str, here: str, root: Path) -> list[str]:
    """`target` as a path in `root` (relative, "." for the project folder),
    or nothing when it is outside it or in HiveMind's own folder. A folder is
    found through a name inside it: projects are looked up from a path's
    parents, which leave the folder itself out."""
    path = Path(here, target)
    folder = path.is_dir()
    probe = path / "_" if folder else path
    found = edit_hook.files_by_project([str(probe)], here).get(root, [])
    return [Path(relative).parent.as_posix() for relative in found] if folder else found


def _looked_since(
    transcript: Path | None, offset: int, root: Path, cwd: str
) -> tuple[list[str], list[str], int]:
    """What Claude looked at in the project since `offset` of the transcript.

    Returns the project's files and folders it read or searched (as paths
    relative to the project, SHELL_LABEL for shell commands that read files),
    the memory searches that found nothing, and where the next check starts.
    Only `root`'s own files count, HiveMind's folder excluded. A transcript
    that cannot be read gives nothing: never nag on doubt.
    """
    try:
        with transcript.open("rb") as handle:  # type: ignore[union-attr]
            size = handle.seek(0, os.SEEK_END)
            if offset > size:
                offset = 0  # a new file under the same name
            start = max(offset, size - TRANSCRIPT_BYTES)
            handle.seek(start)
            data = handle.read(size - start)
    except (OSError, AttributeError):
        return [], [], offset
    complete = data[: data.rfind(b"\n") + 1]  # a line still being written waits
    looked: dict[str, None] = {}
    searches: dict[str, str] = {}
    missed: dict[str, None] = {}
    for line in complete.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # a cut first line, or not JSON
        if not isinstance(entry, dict):
            continue
        here = entry.get("cwd") if isinstance(entry.get("cwd"), str) else cwd
        for item in _content(entry):
            kind = item.get("type")
            if kind == "tool_use":
                name = item.get("name") if isinstance(item.get("name"), str) else ""
                given = item.get("input") if isinstance(item.get("input"), dict) else {}
                if name in LOOK_TOOLS:
                    raw = given.get(LOOK_TOOLS[name])
                    target = raw if isinstance(raw, str) and raw else here
                    for relative in _project_paths(target, here, root):
                        looked[relative] = None
                elif name in SHELL_TOOLS:
                    command = given.get("command")
                    if isinstance(command, str) and SHELL_LOOK.search(command) and _project_paths(here, here, root):
                        looked[SHELL_LABEL] = None
                elif name.endswith("search_events") and isinstance(item.get("id"), str):
                    query = given.get("query")
                    searches[item["id"]] = " ".join(query.split())[:QUERY_CHARS] if isinstance(query, str) else ""
            elif kind == "tool_result" and item.get("tool_use_id") in searches:
                query = searches.pop(item["tool_use_id"])
                if query and _result_text(item).lstrip().startswith(MISSED):
                    missed[query] = None
    return list(looked), list(missed), start + len(complete)


WHAT_TO_RECORD = (
    "a plan or its progress in .hivemind/plan.md, decisions with add_decision, "
    "bugs and fixes with log_issue and record_fix, gotchas with add_note."
)


def _listed(items: list[str]) -> str:
    shown = ", ".join("the project folder" if item == "." else item for item in items[:SHOWN_FILES])
    more = f" and {len(items) - SHOWN_FILES} more" if len(items) > SHOWN_FILES else ""
    return f"{shown}{more}"


def _missed_text(missed: list[str]) -> str:
    if not missed:
        return ""
    return " Memory had nothing for " + ", ".join(f'"{query}"' for query in missed) + "."


def reminder(files: list[str], missed: list[str] | None = None) -> str:
    count = len(files)
    return (
        f"HiveMind: you changed {count} file{'s' if count != 1 else ''} ({_listed(files)}) "
        f"and nothing is recorded yet.{_missed_text(missed or [])} Before you finish, "
        f"record what is worth keeping: {WHAT_TO_RECORD} If nothing is worth keeping, just finish."
    )


def research_reminder(looked: list[str], missed: list[str]) -> str:
    """For a reply that looked through the project without changing it."""
    what = f"looked through the project ({_listed(looked)})" if looked else "searched memory"
    return (
        f"HiveMind: you {what} and nothing is recorded yet.{_missed_text(missed)} "
        "If you learned something memory did not have (what something means, "
        "where it lives, why it works that way), record it now with add_note, "
        "or add_decision for a decision, so the next session finds it at once. "
        "If nothing new came up, just finish."
    )


def talk_reminder(replies: int) -> str:
    return (
        f"HiveMind: {replies} replies without a record. If a plan, a decision or "
        f"something worth keeping came up, record it now: {WHAT_TO_RECORD} "
        "If nothing did, just finish."
    )


def stop(payload: dict[str, object]) -> str:
    """Remind Claude to record when the conversation goes on without a record.

    `pending` holds the files changed, `looked` what Claude read or searched
    in the project, `missed` the memory searches that found nothing, and
    `quiet` counts the replies since the last record or reminder. Unrecorded
    edits or lookups get a reminder at once the first time, then after
    EDIT_GAP replies; talk alone gets one after TALK_GAP. Never while Claude
    is already answering a Stop hook.
    """
    session_id = _text(payload, "session_id")
    if not _valid(session_id):
        return ""
    path = activity_path(session_id)
    state = _read_json(path)
    project = state.get("project") if state else None
    if not isinstance(project, str) or not project:
        return ""
    root = Path(project)
    changed, seen = _changed_since(session_id, _number(state.get("seen")))
    recorded, size = _recorded_since(root, _number(state.get("baseline")))
    transcript = transcript_of(payload)
    if "transcript" in state:
        cwd = _text(payload, "cwd") or os.getcwd()
        looked_now, missed_now, read = _looked_since(transcript, _number(state.get("transcript")), root, cwd)
    else:  # a record begun before this version: start looking from here
        looked_now, missed_now, read = [], [], _size(transcript)

    def merged(key: str, new: list[str], cap: int) -> list[str]:
        old = state.get(key)
        return list(dict.fromkeys([*(old if isinstance(old, list) else []), *new]))[:cap]

    if recorded or state.pop("hand", False):
        pending, looked, missed, quiet = [], [], [], 0
    else:
        pending = merged("pending", changed, PENDING_FILES)
        looked = merged("looked", looked_now, LOOKED_FILES)
        missed = merged("missed", missed_now, MISSED_QUERIES)
        quiet = _number(state.get("quiet")) + 1
    if pending or looked or missed:
        due = quiet >= (EDIT_GAP if state.get("reminded") else 1)
    else:
        due = quiet >= TALK_GAP
    remind = due and not payload.get("stop_hook_active") and hook_config.enabled("stop_reminder", root)
    text = ""
    if remind:
        if pending:
            text = reminder(pending, missed)
        elif looked or missed:
            text = research_reminder(looked, missed)
        else:
            text = talk_reminder(quiet)
        pending, looked, missed, quiet = [], [], [], 0
        state["reminded"] = True
    state.update(
        seen=seen, baseline=size, transcript=read, pending=pending,
        looked=looked, missed=missed, quiet=quiet, at=time.time(),
    )
    try:
        _write_json(path, state)
    except OSError:
        return ""  # without a record of the reminder, it could come back every turn
    return _block(text) if text else ""


# ── SessionEnd ──────────────────────────────────────────────────────────


def session_end(payload: dict[str, object]) -> None:
    session_id = _text(payload, "session_id")
    if not _valid(session_id):
        return
    for path in (activity_path(session_id), files_path(session_id)):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            continue
    edit_hook.forget_session(session_id)
