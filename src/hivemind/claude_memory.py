"""Claude Code's own memory of this folder, brought into HiveMind.

Claude Code keeps what it learns about a folder (its auto memory) in
~/.claude/projects/<folder>/memory/: one Markdown file per memory, and
MEMORY.md, an index of them. <folder> is the folder's full path with every
character that is not a letter or a digit turned into "-", so
C:\\Users\\me\\Documents\\Project Hivemind becomes
C--Users-me-Documents-Project-Hivemind, and a dot becomes "-" too.

HiveMind reads that one folder for this project and nothing else under
~/.claude/projects/. Two different folders can get the same name ("my
project" and "my-project" both become my-project), and Claude Code then
shares one memory between them; HiveMind cannot tell whose memory it is, so
it imports nothing. A path too long for that name (Claude Code then adds a
hash HiveMind cannot rebuild) is skipped for the same reason. Links are not
followed and other folders are never opened.

Each memory file becomes one note, with its source in the note's `notes`.
Importing again adds nothing: a memory already imported is skipped, and one
Claude Code has changed since is updated in place by `hm import
claude-memory --apply`. The cold-start seeder (`seed`) only adds.

In a HiveMind project Claude Code keeps this memory in the project itself,
in `.hivemind/claude-memory` (claude_redirect.py). Once it does, that folder
is the source: `absorb` brings it in at every session start and whenever
Claude writes a memory file there, adding new files and updating changed
ones, and `adopt` copies the earlier memory from ~/.claude/projects into it
once, so Claude keeps what it knew. A note changed in HiveMind (`hm edit`)
after its file was written keeps that change until Claude writes the file
again. `hm forget` on such a note deletes its file too (`forget_sources`),
so it does not come back. ~/.claude is only ever read.

Outside projects Claude Code keeps this memory in one folder for every
session, ~/.hivemind/claude-memory (scratch.py). A file a session writes there
becomes a note in that session's scratch memory only (`absorb_files`), and
the folder's MEMORY.md, which every such session loads, is kept short
(`cap_index`).
"""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from hivemind.models import Event
from hivemind.storage import MEM_DIR, HiveMindError, append_event, read_events, require_mem_dir

SOURCE = "Claude Code memory"
MARKER_PREFIX = f"Imported from {SOURCE}: "
MEMORY_DIR = "memory"
INDEX_FILE = "MEMORY.md"
# Claude Code shortens longer folder names and adds a hash of the path.
MAX_NAME_CHARS = 200
MAX_FILE_BYTES = 256 * 1024
MAX_NOTE_CHARS = 2000
# Directories looked at while checking that no other folder shares the name.
MAX_SCANNED_DIRS = 400
PREVIEW_ROWS = 8
# The project's own copy (claude_redirect.OWN_DIR), and how many files of the
# earlier memory `adopt` copies into it at most.
OWN_DIR = "claude-memory"
MAX_ADOPTED = 200
# One absorb at a time per project: Claude may write two memory files at once,
# and each write starts a hook.
LOCK_FILE = ".claude-memory.lock"
LOCK_WAIT_SECONDS = 3.0
LOCK_STALE_SECONDS = 60

_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_HEADING = re.compile(r"^\s*#{1,6}\s+")
_INDEX_LINK = re.compile(r"^\s*(?:[-*+]\s*)?\[[^\]]*\]\(([^)\s]+)\)")


# ── where Claude Code keeps it ───────────────────────────────────────────


def encode(path: str) -> str:
    """The folder name Claude Code gives a project path.

    Every character that is not an ASCII letter or digit becomes "-". Claude
    Code works on UTF-16, so a character outside the basic plane counts twice.
    """
    return "".join(
        char if char.isascii() and char.isalnum() else ("--" if ord(char) > 0xFFFF else "-")
        for char in path
    )


def _plain(path: Path) -> str:
    text = str(path)
    if text.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    if text.startswith("\\\\?\\"):
        return text[4:]
    return text


def _fold(text: str) -> str:
    """Case-insensitive file systems (Windows, macOS) compare names folded."""
    return text.lower() if os.name == "nt" or sys.platform == "darwin" else text


def projects_dir() -> Path:
    return Path.home() / ".claude" / "projects"


def shown(path: Path) -> str:
    try:
        return "~/" + path.relative_to(Path.home()).as_posix()
    except ValueError:
        return str(path)


@dataclass
class Lookup:
    folder: Path | None          # the memory folder to read; None when nothing is read
    name: str                    # the folder name Claude Code uses for this project
    problem: str | None = None   # why nothing is read, in plain words
    where: Path | None = None    # the folder looked for, when not under ~/.claude/projects

    @property
    def place(self) -> Path:
        return self.where if self.where is not None else projects_dir() / self.name / MEMORY_DIR


class _TooMany(Exception):
    pass


def _shares_name(own: Path, name: str) -> bool:
    """True when a folder other than `own` would get the same name.

    Walks down from the drive, following only directories whose names could
    still spell `name`, so it looks at a handful of folders, not the disk.
    """
    anchor = Path(own.anchor)
    start = _fold(encode(_plain(anchor)))
    wanted = _fold(name)
    if not wanted.startswith(start):
        return True  # cannot check, so do not trust it
    parts = own.parts[1:]
    matches: list[Path] = []
    scanned = 0

    def walk(folder: Path, rest: str, depth: int, on_path: bool) -> None:
        nonlocal scanned
        scanned += 1
        if scanned > MAX_SCANNED_DIRS:
            raise _TooMany
        try:
            names = [entry.name for entry in os.scandir(folder)]
        except OSError:
            names = []
        own_next = parts[depth] if on_path and depth < len(parts) else None
        if own_next is not None and _fold(own_next) not in {_fold(n) for n in names}:
            names.append(own_next)  # an unlistable folder: still follow our own path
        for entry in names:
            code = _fold(encode(entry))
            if rest != code and not rest.startswith(code + "-"):
                continue
            child = folder / entry
            try:
                if not child.is_dir():
                    continue
            except OSError:
                continue
            if rest == code:
                matches.append(child)
            else:
                follows = own_next is not None and _fold(entry) == _fold(own_next)
                walk(child, rest[len(code) + 1:], depth + 1, follows)

    try:
        walk(anchor, wanted[len(start):], 0, True)
    except _TooMany:
        return True

    def key(path: Path) -> str:
        return os.path.normcase(os.path.realpath(path))

    return len({key(own), *(key(path) for path in matches)}) > 1


def locate(root: Path) -> Lookup:
    """Claude Code's memory folder for exactly this project, if it is safe to read."""
    names: list[tuple[Path, str]] = []
    for path in (root.resolve(), root.absolute()):
        name = encode(_plain(path))
        if name not in (n for _, n in names):
            names.append((path, name))
    base = projects_dir()
    too_long = False
    for path, name in names:
        if len(name) > MAX_NAME_CHARS:
            too_long = True
            continue
        project = base / name
        folder = project / MEMORY_DIR
        if project.is_symlink() or folder.is_symlink() or not folder.is_dir():
            continue
        if _shares_name(path, name):
            return Lookup(None, name, (
                "another folder on this computer gets the same memory folder from "
                "Claude Code, so that memory may not be this project's"
            ))
        return Lookup(folder, name)
    if too_long:
        return Lookup(None, names[0][1], (
            "this folder's path is too long for HiveMind to find Claude Code's "
            "memory of it safely"
        ))
    return Lookup(None, names[0][1])


def _linked(path: Path) -> bool:
    """A symbolic link, or on Windows a junction."""
    try:
        return path.is_symlink() or bool(getattr(os.path, "isjunction", lambda _: False)(path))
    except OSError:
        return True


def own_folder(root: Path) -> Path:
    return Path(root) / MEM_DIR / OWN_DIR


def locate_own(root: Path) -> Lookup:
    """The project's own `.hivemind/claude-memory`, if it is safe to read.

    A link there could lead into another project's memory, so a linked
    folder, or one that resolves outside this project's `.hivemind/`, is
    not read.
    """
    folder = own_folder(root)
    lookup = Lookup(None, OWN_DIR, where=folder)
    if not folder.is_dir():
        return lookup
    memory = folder.parent
    try:
        inside = Path(os.path.realpath(folder)).parent == Path(os.path.realpath(memory))
    except OSError:
        inside = False
    if _linked(folder) or _linked(memory) or not inside:
        lookup.problem = f"{MEM_DIR}/{OWN_DIR} is a link, and HiveMind reads only a real folder there"
        return lookup
    return Lookup(folder, OWN_DIR, where=folder)


def source(root: Path) -> Lookup:
    """Where Claude Code keeps its memory of this project now: the project's
    own folder once its settings point there, else ~/.claude/projects."""
    from hivemind import claude_redirect

    if claude_redirect.read_state(root).kind == claude_redirect.OURS:
        return locate_own(root)
    return locate(root)


# ── reading the memory files ─────────────────────────────────────────────


@dataclass
class Memory:
    file: str        # its name in the memory folder
    text: str        # the note's text
    modified: str    # when Claude Code last wrote it


def _frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Simple `key: value` front matter between --- lines, and the rest."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    for index, line in enumerate(lines[1:], 1):
        if line.strip() in ("---", "..."):
            meta: dict[str, str] = {}
            for entry in lines[1:index]:
                key, sep, value = entry.partition(":")
                if sep and key.strip() and not key.startswith((" ", "\t")):
                    meta[key.strip().lower()] = value.strip().strip("\"'")
            return meta, "\n".join(lines[index + 1:])
    return {}, text


def _first_heading(body: str) -> tuple[str | None, str]:
    """The first `#` heading, and the body without it."""
    lines = body.splitlines()
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        if _HEADING.match(line):
            return _HEADING.sub("", line).strip(), "\n".join(lines[index + 1:])
        break
    return None, body


def _flatten(markdown: str) -> str:
    """Markdown as one line: headings and bullet marks dropped, items kept apart."""
    pieces: list[str] = []
    for line in markdown.splitlines():
        line = line.strip()
        if not line or set(line) <= {"-", "*", "_", "="}:
            continue
        bullet = bool(_BULLET.match(line))
        line = _HEADING.sub("", _BULLET.sub("", line)).strip()
        if not line:
            continue
        if bullet and pieces and not pieces[-1].endswith((".", ";", ":", "!", "?")):
            pieces[-1] += ";"
        pieces.append(line)
    return " ".join(" ".join(pieces).split())


def _clip(text: str) -> str:
    if len(text) <= MAX_NOTE_CHARS:
        return text
    head = text[: MAX_NOTE_CHARS - 3]
    cut = head.rfind(" ", MAX_NOTE_CHARS // 2)
    return (head[:cut] if cut > 0 else head).rstrip(" ,;:") + "..."


def _drop_index_links(body: str, siblings: set[str]) -> str:
    """MEMORY.md without its lines that only point to another memory file."""
    kept = []
    for line in body.splitlines():
        match = _INDEX_LINK.match(line)
        if match and Path(match.group(1)).name.lower() in siblings:
            continue
        kept.append(line)
    return "\n".join(kept)


def read_memories(folder: Path, only: set[str] | None = None) -> tuple[list[Memory], Counter]:
    """One Memory per Markdown file directly in `folder`, or only the files
    named in `only` (lowercase). Links are skipped."""
    skipped: Counter = Counter()
    try:
        files = sorted(
            (p for p in folder.iterdir() if p.suffix.lower() == ".md"),
            key=lambda p: (p.name.lower() == INDEX_FILE.lower(), p.name.lower()),
        )
    except OSError:
        return [], skipped
    siblings = {p.name.lower() for p in files if p.name.lower() != INDEX_FILE.lower()}
    if only is not None:
        files = [p for p in files if p.name.lower() in only]
    memories: list[Memory] = []
    for path in files:
        if path.is_symlink() or not path.is_file():
            skipped["not a plain file"] += 1
            continue
        info = path.stat()
        if info.st_size > MAX_FILE_BYTES:
            skipped["too large"] += 1
            continue
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        meta, body = _frontmatter(raw)
        index = path.name.lower() == INDEX_FILE.lower()
        if index:
            body = _drop_index_links(body, siblings)
        heading, rest = _first_heading(body)
        title = meta.get("name") or heading or ("Claude Code notes" if index else path.stem.replace("-", " ").replace("_", " "))
        if heading and heading != title:
            rest = body  # the heading is part of the content, not the title
        description = " ".join(meta.get("description", "").split())
        content = _flatten(rest)
        parts = [part for part in (description, content if content != description else "") if part]
        if not parts:
            skipped["index only" if index else "empty"] += 1
            continue
        modified = datetime.fromtimestamp(info.st_mtime, timezone.utc).replace(microsecond=0)
        memories.append(Memory(
            path.name,
            _clip(" ".join(f"{title} — {' — '.join(parts)}".split())),
            modified.strftime("%Y-%m-%dT%H:%M:%SZ"),
        ))
    return memories, skipped


# ── what to import ───────────────────────────────────────────────────────


def marker(file: str) -> str:
    return MARKER_PREFIX + file


def _stored(text: str) -> str:
    """`text` as append_event would store it: redaction applied."""
    from hivemind.redaction import is_redaction_enabled, redact

    return redact(text)[0] if is_redaction_enabled() else text


@dataclass
class Plan:
    lookup: Lookup
    new: list[Memory] = field(default_factory=list)
    changed: list[tuple[Memory, Event]] = field(default_factory=list)
    skipped: Counter = field(default_factory=Counter)


def plan(root: Path, lookup: Lookup | None = None, only: set[str] | None = None) -> Plan:
    """What importing would add or update, without writing anything.

    From `lookup`, or else from where Claude Code keeps this project's
    memory now (`source`); with `only`, just those files. A note changed in
    HiveMind after its file was last written is not updated: the later
    change wins.
    """
    lookup = source(root) if lookup is None else lookup
    result = Plan(lookup)
    if lookup.folder is None:
        return result
    memories, result.skipped = read_memories(lookup.folder, only)
    events = read_events(root) if (root / MEM_DIR).is_dir() else []
    imported = {
        e.notes: e for e in events
        if e.type == "note" and e.notes and e.notes.startswith(MARKER_PREFIX)
    }
    known = {" ".join(e.summary.split()).lower() for e in events if e.type == "note"}
    for memory in memories:
        stored = _stored(memory.text)
        existing = imported.get(marker(memory.file))
        if existing is not None:
            if existing.summary == stored:
                result.skipped["already imported"] += 1
            elif memory.modified >= (existing.edited_at or existing.timestamp):
                result.changed.append((memory, existing))
            else:
                result.skipped["changed in HiveMind since"] += 1
        elif stored.lower() in known:
            result.skipped["already in this project's memory"] += 1
        else:
            known.add(stored.lower())
            result.new.append(memory)
    return result


def _add(root: Path, memories: list[Memory]) -> int:
    from hivemind.summary import regenerate_summary

    for memory in memories:
        event = Event(type="note", summary=memory.text, notes=marker(memory.file))
        event.timestamp = memory.modified
        append_event(event, root)
    if memories:
        regenerate_summary(root)
    return len(memories)


def seed(root: Path) -> int:
    """Cold start: add this folder's Claude Code memories as notes.

    Only adds; returns how many. Safe to run again: what is already there is
    skipped. Needs `.hivemind/` to exist.
    """
    return _add(root, plan(root).new)


def preview(root: Path) -> str | None:
    """For the init plan: what `seed` would add, or None for nothing."""
    found = plan(root).new
    if not found:
        return None
    return f"{len(found)} note{'s' if len(found) != 1 else ''} from Claude Code's memory of this folder"


def save(root: Path, result: Plan) -> int:
    """Write what `result` found: the new notes, and the changed ones in place."""
    added = _add(root, result.new)
    if result.changed:
        from hivemind import memory_control

        memory_control.edit_events(
            root,
            {event.id: {"summary": _stored(memory.text)} for memory, event in result.changed},
            scrub=False,
        )
    return added + len(result.changed)


# ── the project's own folder ─────────────────────────────────────────────


def absorbing(root: Path | None) -> bool:
    """Whether this project keeps and absorbs Claude Code's memory (the
    `claude_memory` hook setting, on unless turned off)."""
    from hivemind.claude_redirect import enabled

    return enabled(root)


@contextlib.contextmanager
def _lock(root: Path):
    """Hold this project's absorb lock; yields False when it could not be had."""
    path = Path(root) / MEM_DIR / LOCK_FILE
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    held = False
    while True:
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            held = True
            break
        except FileExistsError:
            try:
                if time.time() - path.stat().st_mtime > LOCK_STALE_SECONDS:
                    path.unlink(missing_ok=True)  # left by a process that died
                    continue
            except OSError:
                pass
            if time.monotonic() >= deadline:
                break
            time.sleep(0.05)
        except OSError:
            break
    try:
        yield held
    finally:
        if held:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


PRIVATE_IGNORE = ".gitignore"


def keep_private(folder: Path) -> None:
    """Make git ignore Claude Code's memory folder, whatever the project shares.

    A `.gitignore` holding `*` inside the folder ignores the folder, itself
    included: the trick `.hivemind/.gitignore` uses for local memory. It
    matters for `hm init --share`, where the rest of `.hivemind/` may be
    committed: Claude's notes (about the user too) must never be. Written
    once, only when the folder exists; never raises.
    """
    try:
        marker = Path(folder) / PRIVATE_IGNORE
        if Path(folder).is_dir() and not os.path.lexists(marker):
            marker.write_text("*\n", encoding="utf-8")
    except OSError:
        pass


def absorb(root: Path) -> int:
    """Bring the project's own Claude Code memory into HiveMind's notes.

    Reads `root/.hivemind/claude-memory` and nothing else. Returns how many
    notes were added or updated. Cheap when the folder is missing or empty.
    """
    root = Path(root)
    lookup = locate_own(root)
    if lookup.folder is None:
        return 0
    keep_private(lookup.folder)
    try:
        if not any(p.suffix.lower() == ".md" for p in lookup.folder.iterdir()):
            return 0
    except OSError:
        return 0
    result = plan(root, lookup)
    if not (result.new or result.changed):
        return 0  # the usual case: nothing written, no lock taken
    with _lock(root) as held:
        if not held:
            return 0  # another absorb is running; the next session start catches up
        return save(root, plan(root, lookup))  # again: the other one may have saved it


def absorb_files(root: Path, folder: Path, names: set[str]) -> int:
    """Bring the files `names` of a shared memory folder into `root`'s notes.

    For Claude Code's memory outside projects: every session writes to one
    folder (scratch.claude_folder), and each file becomes a note of the
    session that wrote it, in its scratch memory `root`, never of the
    others. Returns how many notes were added or updated.
    """
    wanted = {name.lower() for name in names}
    if not wanted or _linked(folder) or not folder.is_dir():
        return 0
    lookup = Lookup(folder, folder.name, where=folder)
    if not (result := plan(root, lookup, wanted)).new and not result.changed:
        return 0
    with _lock(root) as held:
        if not held:
            return 0
        return save(root, plan(root, lookup, wanted))


# Claude Code loads the first 200 lines or 25 KB of MEMORY.md. The index of
# the folder every session outside a project shares keeps under both; the
# oldest entries leave it first. Their files stay, and so do their notes.
INDEX_LINES = 150
INDEX_BYTES = 20_000


def cap_index(folder: Path) -> int:
    """Keep the shared MEMORY.md short: drop its oldest link lines until it
    fits INDEX_LINES and INDEX_BYTES. Returns how many lines were dropped."""
    path = Path(folder) / INDEX_FILE
    try:
        if _linked(path) or not path.is_file():
            return 0
        raw = path.read_bytes()
    except OSError:
        return 0
    text = raw.decode("utf-8-sig", errors="replace")
    lines = text.splitlines()

    def size(kept: list[str]) -> int:
        return len("\n".join(kept).encode("utf-8"))

    if len(lines) <= INDEX_LINES and size(lines) <= INDEX_BYTES:
        return 0
    links = [index for index, line in enumerate(lines) if _INDEX_LINK.match(line)]
    dropped: set[int] = set()
    kept = lines
    for index in links:
        if len(kept) <= INDEX_LINES and size(kept) <= INDEX_BYTES:
            break
        dropped.add(index)
        kept = [line for i, line in enumerate(lines) if i not in dropped]
    if not dropped:
        return 0
    newline = "\r\n" if b"\r\n" in raw else "\n"
    pending = path.with_name(f"{path.name}.{os.getpid()}.hm-tmp")
    try:
        pending.write_text(newline.join(kept) + newline, encoding="utf-8", newline="")
        os.replace(pending, path)
    except OSError:
        try:
            pending.unlink(missing_ok=True)
        except OSError:
            pass
        return 0
    return len(dropped)


def adopt(root: Path) -> int:
    """Copy Claude Code's earlier memory of this folder into its own folder.

    Once only: nothing is copied when `.hivemind/claude-memory` exists. The
    earlier memory is found the way `locate` finds it (never another folder's,
    links not followed) and is left where it is. Returns how many files.
    """
    folder = own_folder(root)
    if os.path.lexists(folder) or not (Path(root) / MEM_DIR).is_dir():
        return 0
    # Claude Code makes its memory folder at every session start, often empty:
    # look for a file before the slower check that no other folder shares it.
    if not any(_has_memory_files(projects_dir() / encode(_plain(path)) / MEMORY_DIR)
               for path in (Path(root).resolve(), Path(root).absolute())):
        return 0
    lookup = locate(root)
    if lookup.folder is None:
        return 0
    try:
        files = sorted(
            p for p in lookup.folder.iterdir()
            if p.suffix.lower() == ".md" and not _linked(p) and p.is_file()
            and p.stat().st_size <= MAX_FILE_BYTES
        )[:MAX_ADOPTED]
    except OSError:
        return 0
    if not files:
        return 0
    folder.mkdir()
    keep_private(folder)
    for path in files:
        shutil.copy2(path, folder / path.name)
    return len(files)


def _has_memory_files(folder: Path) -> bool:
    try:
        return any(p.suffix.lower() == ".md" for p in folder.iterdir())
    except OSError:
        return False


def _source_file(event: Event) -> str | None:
    """The memory file an imported note came from: a plain name, or None."""
    if event.type != "note" or not (event.notes or "").startswith(MARKER_PREFIX):
        return None
    name = event.notes[len(MARKER_PREFIX):].strip()
    if not name or name != Path(name).name or name in (".", "..") or not name.lower().endswith(".md"):
        return None
    return name


def _index_only(text: str, siblings: set[str]) -> str:
    """MEMORY.md with only its first heading, blank lines and links to other
    files: nothing left that reads as a note of its own."""
    kept = []
    heading = False
    for line in text.splitlines(keepends=True):
        match = _INDEX_LINK.match(line)
        first_heading = not heading and bool(_HEADING.match(line))
        heading = heading or first_heading
        if not line.strip() or first_heading or (match and Path(match.group(1)).name.lower() in siblings):
            kept.append(line)
    return "".join(kept)


def forget_sources(root: Path, events: list[Event]) -> list[str]:
    """After `hm forget`: delete the forgotten notes' files from this project's
    `.hivemind/claude-memory`, and their lines in its MEMORY.md, so Claude
    does not bring them back. Never anything outside that folder."""
    folder = locate_own(root).folder
    names = [name for name in (_source_file(e) for e in events) if name]
    if folder is None or not names:
        return []
    real = Path(os.path.realpath(folder))
    removed: list[str] = []
    index_text = False
    for name in dict.fromkeys(names):
        path = folder / name
        if _linked(path) or not path.is_file() or Path(os.path.realpath(path)).parent != real:
            continue
        if name.lower() == INDEX_FILE.lower():
            index_text = True  # the note was MEMORY.md's own text, not one file
            continue
        path.unlink()
        removed.append(name.lower())
    index = folder / INDEX_FILE
    if (removed or index_text) and index.is_file() and not _linked(index):
        raw = index.read_bytes()
        bom = raw.startswith(b"\xef\xbb\xbf")
        text = raw.decode("utf-8-sig", errors="replace")
        siblings = {p.name.lower() for p in folder.iterdir() if p.suffix.lower() == ".md"} - {INDEX_FILE.lower()}
        kept = "".join(
            line for line in text.splitlines(keepends=True)
            if not ((m := _INDEX_LINK.match(line)) and Path(m.group(1)).name.lower() in removed)
        )
        if index_text:
            kept = _index_only(kept, siblings)
        if kept != text:
            index.write_bytes((b"\xef\xbb\xbf" if bom else b"") + kept.encode("utf-8"))
    if not (removed or index_text):
        return []
    what = f"{len(removed)} file{'s' if len(removed) != 1 else ''}" if removed else f"its text in {INDEX_FILE}"
    return [f"Deleted {what} from {MEM_DIR}/{OWN_DIR}, Claude Code's memory, so it does not come back."]


# ── `hm import claude-memory` ────────────────────────────────────────────


def wanted(path: Path | None, source: str | None) -> bool:
    """True when an `hm import` call asks for Claude Code's memory."""
    named = str(path) if path is not None else None
    source = (source or "").strip().lower() or None
    if source == "claude-memory":
        return named in (None, "claude-memory")
    return source is None and named == "claude-memory"


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def run(apply: bool = False, root: Path | None = None) -> None:
    import typer

    try:
        root_path = require_mem_dir(root).parent
    except HiveMindError as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1) from error
    result = plan(root_path)
    lookup = result.lookup
    if lookup.problem:
        typer.echo(f"Nothing imported from Claude Code's memory: {lookup.problem}.")
        return
    if lookup.folder is None:
        typer.echo(f"Claude Code has no memory of this folder yet ({shown(lookup.place)}). Nothing to import.")
        return

    if apply:
        save(root_path, result)

    parts = []
    if result.new:
        parts.append(_plural(len(result.new), "note"))
    if result.changed:
        parts.append(f"{len(result.changed)} {'updated' if apply else 'to update'}")
    verb = "Imported" if apply else "Would import"
    typer.echo(f"{verb} from Claude Code's memory into '{root_path.name}': {', '.join(parts) or 'nothing new'}")
    typer.echo(f"  From {shown(lookup.folder)}")
    if result.skipped:
        typer.echo("  Skipped: " + ", ".join(f"{n} {why}" for why, n in result.skipped.most_common()))
    if apply or not (result.new or result.changed):
        return
    typer.echo("")
    rows = [("note", m.text) for m in result.new] + [("update", m.text) for m, _ in result.changed]
    for label, text in rows[:PREVIEW_ROWS]:
        typer.echo(f"  {label:<8} {text if len(text) <= 90 else text[:87] + '...'}")
    if len(rows) > PREVIEW_ROWS:
        typer.echo(f"  {'':<8} ... and {len(rows) - PREVIEW_ROWS} more")
    typer.echo("")
    typer.echo("Nothing written yet. Run again with --apply to save these.")
