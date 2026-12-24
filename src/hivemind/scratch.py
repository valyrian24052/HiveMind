"""Scratch memory: what a Claude Code session outside any project keeps.

A session with no project (a chat in the Claude desktop app's Code tab with
no folder chosen, or Claude started in a folder that is not a HiveMind
project) still records notes, decisions and issues. They go to that session's
own scratch memory, in HiveMind's folder:

    ~/.hivemind/scratch/<session id>/
        scratch.json   the session's title, folder, start and update times
        .hivemind/     the files a project keeps: events.jsonl, summary.md, issues/

Inside is a project's layout, so the write commands, the summary and the
dashboard read it unchanged. It has no config.toml, so walking up from a
folder never mistakes it for a project. It reaches a project's memory only
when the user picks that project for the session (merge_into), once.

Sessions outside a project share scratch memory: search_events and
get_summary in one of them read every session's (readable, summary_text),
except what was moved into a project, which is that project's now.

Claude Code's own memory outside projects is scratch memory too: one folder,
~/.hivemind/claude-memory (claude_folder), that `autoMemoryDirectory` in
Claude Code's user settings points at (claude_redirect.ensure_user). A
project's own setting wins over it, so projects keep theirs. What a session
saves there becomes a note in that session's scratch memory
(claude_memory.absorb_files, from the PostToolUse hook).

The title is the one Claude Code shows for the session: the desktop app keeps
it as a `custom-title` entry in the session's transcript, the terminal and VS
Code as `ai-title`. Only those lines are read, never the conversation.
Standard library only.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from hivemind.storage import EVENTS_FILE, ISSUES_DIR, MEM_DIR

META_FILE = "scratch.json"
# A transcript can grow to tens of megabytes; the title is re-written near
# every turn, so its tail is enough.
TITLE_TAIL_BYTES = 4 * 1024 * 1024
TITLE_CHARS = 120


CLAUDE_DIR = "claude-memory"


def _home() -> Path:
    """HiveMind's own folder, honouring $HIVEMIND_HOME."""
    home = os.environ.get("HIVEMIND_HOME")
    return Path(home) if home else Path.home() / ".hivemind"


def scratch_dir() -> Path:
    """`scratch/` in HiveMind's own folder."""
    return _home() / "scratch"


def claude_folder() -> Path:
    """Claude Code's own memory for every session outside a project, in
    HiveMind's folder: `claude-memory/`, as a project keeps it."""
    return _home() / CLAUDE_DIR


def _valid(session_id: object) -> bool:
    from hivemind.session_marker import SAFE_SESSION

    return isinstance(session_id, str) and bool(SAFE_SESSION.match(session_id))


def session_root(session_id: str) -> Path | None:
    """The folder of one session's scratch memory; None for an unsafe id."""
    return scratch_dir() / session_id if _valid(session_id) else None


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def read_meta(root: Path) -> dict:
    try:
        data = json.loads((root / META_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_meta(root: Path, meta: dict) -> None:
    """Whole or not at all: a temporary file, then a replace."""
    path = root / META_FILE
    temp = path.with_name(f"{META_FILE}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temp, path)


# ── the session's title, from Claude Code's transcript ──────────────────

def claude_dir() -> Path:
    """Claude Code's own folder: ~/.claude, or $CLAUDE_CONFIG_DIR."""
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(configured) if configured else Path.home() / ".claude"


def transcript_path(session_id: str) -> Path | None:
    """Claude Code's transcript of the session, wherever it was started."""
    if not _valid(session_id):
        return None
    projects = claude_dir() / "projects"
    try:
        return next(projects.glob(f"*/{session_id}.jsonl"), None)
    except OSError:
        return None


def find_title(session_id: str) -> str | None:
    """The title Claude Code shows for the session, or None.

    A title the user gave (`custom-title`) wins over one Claude made up
    (`ai-title`); the latest of each kind counts."""
    path = transcript_path(session_id)
    if path is None:
        return None
    try:
        with path.open("rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            handle.seek(max(0, size - TITLE_TAIL_BYTES))
            tail = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    custom = ai = None
    for line in tail.splitlines():
        if '"custom-title"' not in line and '"ai-title"' not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # the first line of the tail may be cut
        if not isinstance(entry, dict):
            continue
        if entry.get("type") == "custom-title" and isinstance(entry.get("customTitle"), str):
            custom = entry["customTitle"]
        elif entry.get("type") == "ai-title" and isinstance(entry.get("aiTitle"), str):
            ai = entry["aiTitle"]
    title = " ".join((custom or ai or "").split())
    return title[:TITLE_CHARS] or None


# ── creating and listing scratch memory ─────────────────────────────────

def ensure(session_id: str, folder: Path | None = None) -> Path:
    """The session's scratch root, created on first use; its title refreshed.

    Raises ValueError for an id that is not safe as a folder name."""
    root = session_root(session_id)
    if root is None:
        raise ValueError(f"not a session id: {session_id!r}")
    mem = root / MEM_DIR
    (mem / ISSUES_DIR).mkdir(parents=True, exist_ok=True)
    (mem / EVENTS_FILE).touch(exist_ok=True)
    meta = read_meta(root) or {
        "session_id": session_id,
        "started": _now(),
        "folder": str(folder) if folder else None,
        "title": None,
    }
    title = find_title(session_id)
    if title:
        meta["title"] = title  # the user may rename the session later
    meta["updated"] = _now()
    _write_meta(root, meta)
    return root


# ── merging into a project, once the user picks one ─────────────────────

MERGE_LOCK = "merging.lock"


def merge_into(session_id: str, project_root: Path, project_name: str) -> int:
    """Copy the session's scratch memory into the project it was bound to.

    Called when the user picks a project for a conversation that kept scratch
    memory (`#name`, or a call naming the project): what the conversation
    saved before belongs to that project too. Once per session: the scratch
    copy stays, marked with the project it went to, and the dashboard says
    so. Issues get the project's next numbers, and their attempts and fixes
    follow; every item notes where it came from. Returns how many items were
    copied (0 when there was nothing, or it was done before)."""
    root = session_root(session_id)
    if root is None or not (root / MEM_DIR / EVENTS_FILE).is_file():
        return 0
    lock = root / MERGE_LOCK
    try:
        handle = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except OSError:
        return 0  # being merged right now, by the hook or the server
    os.close(handle)
    try:
        meta = read_meta(root)
        if meta.get("merged_into"):
            return 0
        from dataclasses import replace

        from hivemind.storage import append_event, next_issue_id, note_issue_number, read_events
        from hivemind.summary import regenerate_summary

        items = read_events(root)
        title = meta.get("title") or default_title(meta.get("started"))
        renumbered: dict[str, str] = {}
        for event in items:
            if event.type == "issue" and event.issue_id and event.issue_id not in renumbered:
                new_id = next_issue_id(read_events(project_root), project_root)
                note_issue_number(new_id, project_root)
                renumbered[event.issue_id] = new_id
        origin = f"Moved from scratch memory ({title})."
        for event in items:
            append_event(replace(
                event,
                issue_id=renumbered.get(event.issue_id, event.issue_id) if event.issue_id else None,
                notes=f"{event.notes}\n\n{origin}" if event.notes else origin,
            ), project_root)
        if items:
            regenerate_summary(project_root)
        meta.update({"merged_into": project_name, "merged_at": _now(), "merged_items": len(items)})
        _write_meta(root, meta)
        return len(items)
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


@dataclass(frozen=True)
class ScratchSession:
    session_id: str
    root: Path
    title: str
    folder: str | None
    started: str | None
    updated: float  # when its log last changed, seconds since the epoch
    merged_into: str | None = None  # the project it went to, once chosen


def default_title(started: str | None) -> str:
    """What a session with no title yet is called: the day it started."""
    try:
        day = datetime.fromisoformat(str(started).replace("Z", "+00:00")).astimezone()
        return f"Scratch session, {day.strftime('%d %b %Y %H:%M')}"
    except ValueError:
        return "Scratch session"


def sessions() -> list[ScratchSession]:
    """Every session with scratch memory, the most recently changed first."""
    base = scratch_dir()
    try:
        children = list(base.iterdir())
    except OSError:
        return []
    out: list[ScratchSession] = []
    for root in children:
        log = root / MEM_DIR / EVENTS_FILE
        if not (_valid(root.name) and log.is_file()):
            continue
        meta = read_meta(root)
        try:
            updated = log.stat().st_mtime
        except OSError:
            updated = time.time()
        out.append(ScratchSession(
            session_id=root.name,
            root=root,
            title=str(meta.get("title") or default_title(meta.get("started"))),
            folder=meta.get("folder") if isinstance(meta.get("folder"), str) else None,
            started=meta.get("started") if isinstance(meta.get("started"), str) else None,
            updated=updated,
            merged_into=meta.get("merged_into") if isinstance(meta.get("merged_into"), str) else None,
        ))
    out.sort(key=lambda s: s.updated, reverse=True)
    return out


# ── reading scratch memory, from a session outside any project ──────────

READ_LIMIT = 200  # sessions read, the most recently changed first
SUMMARY_CHARS = 12_000
RECORDS_PER_SESSION = 8
_RECORD_TYPES = ("issue", "fix", "decision", "note")


def readable() -> list[ScratchSession]:
    """The scratch memory a session outside any project reads: every
    session's, newest first, but none that was moved into a project. That is
    the project's memory now, and reading it would cross the line."""
    return [s for s in sessions() if not s.merged_into][:READ_LIMIT]


def label(session: ScratchSession, current: str | None) -> str:
    """How a reply names a session's scratch memory."""
    return "this session" if session.session_id == current else " ".join(session.title.split())


def _record_lines(root: Path) -> list[str]:
    """A session's current records, newest first, one short line each:
    open issues, fixes, decisions and notes; nothing superseded."""
    from hivemind.models import superseded_ids
    from hivemind.storage import clip_record, read_events

    events = read_events(root)
    retired = superseded_ids(events)
    fixed = {e.issue_id for e in events if e.type == "fix" and e.issue_id}
    lines = []
    for event in reversed(events):
        if event.type not in _RECORD_TYPES or event.id in retired:
            continue
        if event.type == "issue" and event.issue_id in fixed:
            continue  # its fix says it
        kind = f"{event.type} #{event.issue_id}" if event.issue_id else event.type
        lines.append(f"- [{kind}] {event.timestamp[:10]}: {clip_record(event.summary)}")
    return lines


def summary_text(current: str | None) -> str:
    """What get_summary returns in a session outside any project: this
    session's records first, then the other sessions', newest first, cut to
    SUMMARY_CHARS."""
    found = readable()
    found.sort(key=lambda s: s.session_id != current)  # stable: the rest stay newest first
    out = [
        "# Scratch memory",
        "",
        "Generic work kept by Claude Code sessions outside any project, newest "
        "first. It moves into a project only when the user picks one for the "
        "session. search_events searches all of it.",
    ]
    size = sum(len(line) + 1 for line in out)
    shown = left = 0
    for session in found:
        lines = _record_lines(session.root)
        if not lines:
            continue
        mine = session.session_id == current
        heading = (
            f"## This session: {label(session, None)}" if mine
            else f"## {label(session, None)}"
        )
        block = ["", heading, *lines[:RECORDS_PER_SESSION]]
        if len(lines) > RECORDS_PER_SESSION:
            block.append(f"- ...and {len(lines) - RECORDS_PER_SESSION} more")
        cost = sum(len(line) + 1 for line in block)
        if size + cost > SUMMARY_CHARS and not (mine and shown == 0):
            left += 1
            continue
        out.extend(block)
        size += cost
        shown += 1
    if not shown:
        out += ["", "Nothing is kept yet."]
    if left:
        out += ["", f"{left} more session(s) left out to keep this short; search_events finds what they hold."]
    return "\n".join(out) + "\n"
