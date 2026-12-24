"""Change one project's event log on purpose: `hm forget` and `hm edit`.

Every other write appends. These two are the deliberate exception, for text
that must not stay in memory: a secret recorded by mistake, or a record that
is wrong. The dashboard uses them too. (`retire`, for the dashboard, marks a
recorded decision as replaced by another one already recorded: it rewrites
the log the same way but removes no text, so it only rebuilds the summary.)
Both

- touch this project's `.hivemind/` and nothing of any other project;
- rewrite events.jsonl in one step, a temporary file beside it and then an
  atomic replace, so a crash leaves either the old log or the new one;
- keep no copy of the old text. There is no backup file on purpose: a backup
  of a removed secret is the secret;
- rebuild what is made from the log (summary.md and the issue files) and
  clear the other copies HiveMind made: the `hm export` and `hm wrap` blocks
  in CLAUDE.md or .cursorrules when they hold the old text, the generated
  pages in `.hivemind/`, and the edit hook's short-term cache.

Lines other than the changed ones are written back byte for byte, unknown
fields included, so a log written by another HiveMind version survives.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, TypeVar

from hivemind.models import Event, resolve_event_ref, utc_now_iso
from hivemind.storage import (
    MEM_DIR,
    HiveMindError,
    clear_current_issue,
    events_path,
    highest_issue_number,
    issues_dir,
    read_current_issue,
    read_events,
    record_issue_high_water,
)

T = TypeVar("T")

REWRITE_ATTEMPTS = 5
REPLACE_ATTEMPTS = 20
REPLACE_WAIT_SECONDS = 0.1
# Files in .hivemind/ that are built from the log and may hold old text, so
# they are deleted: viz.html is a page older versions' `hm visualize` left
# (the dashboard now builds its pages in memory), context_inject.md is
# rebuilt by `hm wrap`. The search index (index.sqlite) is thrown away too.
GENERATED_FILES = ("viz.html", "context_inject.md")
# Files outside .hivemind/ where `hm export` and `hm wrap` put a block.
BLOCK_FILES = ("CLAUDE.md", ".cursorrules")
NEEDLE_CHARS = 40
EDITABLE = ("summary", "notes", "location")
# Fields an edit to "" takes out of the record, as if never set.
CLEARABLE = ("notes", "location")


# ── reading the log as lines ─────────────────────────────────────────────


@dataclass
class LogLine:
    text: str     # the line as stored, without its line break
    data: dict
    event: Event


def parse_log(raw: bytes, path: Path) -> list[LogLine]:
    """Every event line, with its stored text. Blank lines are dropped.

    Uses the same rules as `read_events`, so a log this accepts is one every
    other command accepts, and a broken log stops the change before anything
    is written.
    """
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HiveMindError(f"{path} is not valid UTF-8 text: {exc}") from exc
    lines: list[LogLine] = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            data = json.loads(line)
            if not isinstance(data, dict):
                raise ValueError("not a JSON object")
            event = Event.from_dict(data)
        except (json.JSONDecodeError, KeyError, ValueError, TypeError) as exc:
            raise HiveMindError(f"Invalid event at {path}:{number}: {exc}") from exc
        lines.append(LogLine(line, data, event))
    return lines


def load_log(root: Path) -> list[LogLine]:
    path = events_path(root)
    return parse_log(path.read_bytes(), path)


def unique_events(lines: list[LogLine]) -> list[Event]:
    """One event per id, in log order. A copied line shares its id."""
    seen: dict[str, Event] = {}
    for line in lines:
        seen.setdefault(line.event.id, line.event)
    return list(seen.values())


def find(lines: list[LogLine], ref: str) -> Event:
    try:
        return resolve_event_ref(unique_events(lines), ref)
    except ValueError as exc:
        raise HiveMindError(str(exc)) from exc


def describe(event: Event, width: int = 70) -> str:
    """One line naming an event for a person: kind, issue, date, id, text."""
    issue = f" #{event.issue_id}" if event.issue_id else ""
    text = " ".join(event.summary.split())
    if len(text) > width:
        text = text[: width - 3].rstrip() + "..."
    return f"{event.type}{issue}  {event.timestamp[:10]}  {event.id}  {text}"


# ── writing the log in one step ──────────────────────────────────────────


def _newline(raw: bytes) -> str:
    """The log's own line break. `append_event` writes the platform's."""
    if b"\r\n" in raw:
        return "\r\n"
    if b"\n" in raw:
        return "\n"
    return os.linesep


def _replace(source: Path, target: Path) -> None:
    """os.replace, retried while another program briefly holds the file.

    Windows refuses to replace a file another process has open, and readers
    (an AI session, the edit hook, an antivirus scan) open the log for a
    moment at a time.
    """
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS - 1:
                raise HiveMindError(
                    f"{target.name} is open in another program, such as an editor or "
                    "a running AI session. Close it and run this again. Nothing was "
                    "changed."
                ) from None
            time.sleep(REPLACE_WAIT_SECONDS)


def rewrite_log(root: Path, change: Callable[[list[LogLine]], tuple[list[str] | None, T]]) -> T:
    """Rewrite events.jsonl through `change`, atomically.

    `change(lines)` returns the new line texts (None: nothing to write) and a
    result passed back to the caller. If another process appends to the log
    while this runs, the work is redone on the new content, so that event is
    not lost. The temporary file holds only the new content and is removed
    whatever happens.
    """
    path = events_path(root)
    for _ in range(REWRITE_ATTEMPTS):
        raw = path.read_bytes()
        lines = parse_log(raw, path)
        new_lines, result = change(lines)
        if new_lines is None:
            return result
        # Before a rewrite can remove the highest issue, keep its number, so
        # it is never given to a new issue (storage.next_issue_id).
        record_issue_high_water(highest_issue_number(line.event for line in lines), root)
        newline = _newline(raw)
        payload = (newline.join(new_lines) + newline).encode("utf-8") if new_lines else b""
        temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        try:
            with open(temp, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                shutil.copymode(path, temp)
            except OSError:
                pass
            if path.read_bytes() != raw:
                continue  # an event arrived meanwhile: start again from the new log
            _replace(temp, path)
            return result
        finally:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
    raise HiveMindError(
        "The memory log kept changing while HiveMind tried to rewrite it. "
        "Try again in a moment. Nothing was changed."
    )


# ── forget ───────────────────────────────────────────────────────────────


class ForgetRefused(HiveMindError):
    """Other records depend on the one asked for; nothing was changed."""


@dataclass
class ForgetPlan:
    target: Event
    with_issue: bool
    removed: list[Event]                                   # log order, one per id
    issue_ids: list[str] = field(default_factory=list)     # issues that disappear
    reopened: list[str] = field(default_factory=list)      # issues whose fix goes
    revived: list[Event] = field(default_factory=list)     # decisions shown again


def plan_forget(lines: list[LogLine], ref: str, with_issue: bool = False) -> ForgetPlan:
    """What `hm forget <ref>` removes, without changing anything.

    An issue is removed alone only when nothing else hangs off it; its
    attempts and fixes go with it only when `with_issue` says so. With
    `with_issue`, an attempt or a fix takes its whole issue thread with it.
    """
    events = unique_events(lines)
    target = find(lines, ref)
    thread = [e for e in events if target.issue_id and e.issue_id == target.issue_id]
    if with_issue and target.issue_id:
        removed = thread
    elif target.type == "issue" and target.issue_id:
        others = [e for e in thread if e.id != target.id]
        if others:
            count = len(others)
            raise ForgetRefused(
                f"Issue #{target.issue_id} has {count} more record{'s' if count != 1 else ''} "
                "(its attempts and fixes). To remove the whole issue with them, run: "
                f"hm forget {target.id} --with-issue"
            )
        removed = [target]
    else:
        removed = [target]

    gone = {e.id for e in removed}
    kept = [e for e in events if e.id not in gone]
    issue_ids = list(dict.fromkeys(e.issue_id for e in removed if e.type == "issue" and e.issue_id))
    reopened = [
        issue_id
        for issue_id in dict.fromkeys(e.issue_id for e in removed if e.type == "fix" and e.issue_id)
        if any(e.type == "issue" and e.issue_id == issue_id for e in kept)
        and not any(e.type == "fix" and e.issue_id == issue_id for e in kept)
    ]
    still_retired = {e.supersedes for e in kept if e.supersedes}
    retired_by_removed = {e.supersedes for e in removed if e.supersedes}
    revived = [e for e in kept if e.id in retired_by_removed and e.id not in still_retired]
    return ForgetPlan(target, with_issue, removed, issue_ids, reopened, revived)


@dataclass
class Change:
    """What a rewrite did, for the follow-up and the message."""
    events: list[Event]                               # as they were before
    old_texts: list[str] = field(default_factory=list)
    issue_ids: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)


def forget(root: Path, plan: ForgetPlan) -> Change:
    """Remove the planned events from the log, then clear every copy.

    The plan is checked again against the log as it is now: if records were
    added to the same issue since the user said yes, nothing is removed.
    """
    expected = [e.id for e in plan.removed]

    def change(lines: list[LogLine]) -> tuple[list[str], ForgetPlan]:
        fresh = plan_forget(lines, plan.target.id, with_issue=plan.with_issue)
        if [e.id for e in fresh.removed] != expected:
            raise HiveMindError(
                "This project's memory changed while you were deciding. Nothing was "
                "removed; run the command again."
            )
        gone = set(expected)
        return [line.text for line in lines if line.event.id not in gone], fresh

    fresh = rewrite_log(root, change)
    old_texts = [text for e in fresh.removed for text in (e.summary, e.notes) if text]
    issue_ids = list(dict.fromkeys(e.issue_id for e in fresh.removed if e.issue_id))
    result = Change(fresh.removed, old_texts, issue_ids)
    marker = read_current_issue(root)
    if marker and marker in fresh.issue_ids:
        clear_current_issue(root)
    result.messages = refresh(root, old_texts, issue_ids)
    # A note from Claude Code's memory: its file goes too, or it comes back.
    from hivemind.claude_memory import forget_sources

    result.messages += forget_sources(root, fresh.removed)
    return result


# ── edit ─────────────────────────────────────────────────────────────────


def _redacted(values: dict[str, str | None]) -> tuple[dict[str, str | None], list[str]]:
    """The same secret scrubbing `append_event` applies to new events."""
    from hivemind.redaction import is_redaction_enabled, redact

    if not is_redaction_enabled():
        return values, []
    fired: list[str] = []
    out: dict[str, str | None] = {}
    for key, value in values.items():
        if isinstance(value, str) and value:
            value, matched = redact(value)
            fired.extend(matched)
        out[key] = value
    return out, fired


def _edited_line(data: dict, event_id: str, changes: dict[str, str | None], when: str) -> tuple[str, Event]:
    new = dict(data)
    for key, value in changes.items():
        if value is None or (key in CLEARABLE and not value.strip()):
            new.pop(key, None)
        else:
            new[key] = value if key == "notes" else value.strip()
    # The id stays the one people and other records know, even for a line
    # stored without one (its id was derived from its old content).
    new["id"] = event_id
    new["edited_at"] = when
    try:
        event = Event.from_dict(new)
    except (KeyError, ValueError) as exc:
        raise HiveMindError(f"Not saved: {exc}.") from exc
    return json.dumps(new, sort_keys=True), event


def edit_events(
    root: Path, changes: dict[str, dict[str, str | None]], scrub: bool = True
) -> Change:
    """Set new text on events in place, keeping each id; one rewrite for all.

    `changes` maps an event id to its new fields: "summary", "notes" and
    "location" (None or "" removes the notes or the location; a file that
    moved leaves its records pointing at the old path). An event that would
    not change is left as it is. `scrub=False` only rebuilds the summary afterwards, for
    routine updates that remove nothing sensitive.
    """
    for fields in changes.values():
        unknown = set(fields) - set(EDITABLE)
        if unknown:
            raise HiveMindError(f"Only {', '.join(EDITABLE[:-1])} and {EDITABLE[-1]} can be edited, not {', '.join(sorted(unknown))}.")

    def change(lines: list[LogLine]) -> tuple[list[str] | None, Change]:
        events = {e.id: e for e in unique_events(lines)}
        missing = [event_id for event_id in changes if event_id not in events]
        if missing:
            raise HiveMindError(f"No event {missing[0]} in this project's memory any more. Nothing was changed.")
        when = utc_now_iso()
        result = Change([])
        replaced: dict[str, str] = {}
        for event_id, fields in changes.items():
            before = events[event_id]
            data = next(line.data for line in lines if line.event.id == event_id)
            text, after = _edited_line(data, event_id, fields, when)
            if all((getattr(after, key) or None) == (getattr(before, key) or None) for key in EDITABLE):
                continue
            replaced[event_id] = text
            result.events.append(before)
            result.old_texts += [t for t in (before.summary, before.notes) if t]
            if before.issue_id:
                result.issue_ids.append(before.issue_id)
        if not replaced:
            return None, result
        return [replaced.get(line.event.id, line.text) for line in lines], result

    result = rewrite_log(root, change)
    if result.events:
        if scrub:
            result.messages = refresh(root, result.old_texts, result.issue_ids)
        else:
            from hivemind.summary import regenerate_summary

            regenerate_summary(root)
    return result


def edit(
    root: Path, ref: str, summary: str | None = None, notes: str | None = None, location: str | None = None
) -> tuple[Event, Change, list[str]]:
    """Correct one event's summary, notes or location. Returns (event, change, secrets found)."""
    if summary is None and notes is None and location is None:
        raise HiveMindError('Say what to change: --summary "new text", --notes "new notes", --location "path", or more than one.')
    if summary is not None and not summary.strip():
        raise HiveMindError("The new text is empty. To remove the record, use hm forget.")
    target = find(load_log(root), ref)
    fields: dict[str, str | None] = {}
    if summary is not None:
        fields["summary"] = summary
    if notes is not None:
        fields["notes"] = notes
    if location is not None:
        fields["location"] = location
    fields, fired = _redacted(fields)
    return target, edit_events(root, {target.id: fields}), fired


# ── retire: one recorded decision replaces another ──────────────────────


def retire(root: Path, old_ref: str, by_ref: str) -> tuple[Event, Event]:
    """Mark decision `old_ref` as replaced by decision `by_ref`, both already
    in the log. Returns (old, by) as they were.

    `add_decision(..., supersedes=)` does this for a new decision. Here the
    replacement is already recorded, so its line gains the `supersedes`
    pointer in place (and `edited_at`); its id, time and text stay. No text
    goes, so only the summary is rebuilt. Refused when either is not a
    decision, when the replacement already replaces another, when the old
    one is already replaced, or when the pointer would make a loop.
    """

    def change(lines: list[LogLine]) -> tuple[list[str], tuple[Event, Event]]:
        old, by = find(lines, old_ref), find(lines, by_ref)
        if old.id == by.id:
            raise HiveMindError("A decision cannot replace itself. Nothing was changed.")
        for event in (old, by):
            if event.type != "decision":
                raise HiveMindError(f"{event.id} is a {event.type}, not a decision. Nothing was changed.")
        events = unique_events(lines)
        if any(e.supersedes == old.id for e in events):
            raise HiveMindError(f"{old.id} is already replaced by another decision. Nothing was changed.")
        if by.supersedes:
            raise HiveMindError(
                f"{by.id} already replaces {by.supersedes}. Record the rule that holds now as a new "
                "decision that replaces the old one. Nothing was changed."
            )
        pointer = {e.id: e.supersedes for e in events if e.supersedes}
        seen, step = set(), old.id
        while step and step not in seen:
            if step == by.id:
                raise HiveMindError(f"{by.id} is replaced by {old.id}, so it cannot replace it. Nothing was changed.")
            seen.add(step)
            step = pointer.get(step)
        data = next(line.data for line in lines if line.event.id == by.id)
        new = {**data, "id": by.id, "supersedes": old.id, "edited_at": utc_now_iso()}
        text = json.dumps(new, sort_keys=True)
        return [text if line.event.id == by.id else line.text for line in lines], (old, by)

    result = rewrite_log(root, change)
    from hivemind.summary import regenerate_summary

    regenerate_summary(root)
    return result


# ── clearing the copies ──────────────────────────────────────────────────


def prune_issue_files(root: Path, issue_ids: Iterable[str]) -> list[Path]:
    """Delete issue files the log no longer explains.

    Regeneration writes one file per issue but never deletes one, so a removed
    issue, or an issue whose title changed (the file name carries it), would
    keep its old file, and get_issue could still return it.
    """
    from hivemind.summary import group_issue_events, slugify

    expected = set()
    for issue_id, group in group_issue_events(read_events(root)).items():
        issue = next((e for e in group if e.type == "issue"), None)
        if issue is not None:
            expected.add(f"{issue_id}-{slugify(issue.summary)}.md")
    folder = issues_dir(root)
    removed: list[Path] = []
    for issue_id in dict.fromkeys(issue_ids):
        if not re.fullmatch(r"[\w-]+", issue_id or ""):
            continue  # an id is never a glob pattern
        for path in folder.glob(f"{issue_id}-*.md"):
            if path.name not in expected and path.is_file():
                path.unlink()
                removed.append(path)
    return removed


def _needles(texts: Iterable[str]) -> set[str]:
    """What to look for: each text, and its start in case a copy was clipped."""
    needles: set[str] = set()
    for text in texts:
        flat = " ".join(text.split())
        if flat:
            needles.add(flat)
            if len(flat) > NEEDLE_CHARS:
                needles.add(flat[:NEEDLE_CHARS])
    return needles


def _holds(text: str, needles: set[str]) -> bool:
    flat = " ".join(text.split())
    return any(needle in flat for needle in needles)


def _blocks(text: str, markers) -> list[tuple[int, int]]:
    """(start, end) of every block between one of the marker pairs."""
    spans = []
    for start_marker, end_marker in markers:
        position = 0
        while True:
            start = text.find(start_marker, position)
            end = text.find(end_marker, start) if start >= 0 else -1
            if end < 0:
                break
            spans.append((start, end + len(end_marker)))
            position = end + len(end_marker)
    return sorted(spans)


def _refresh_blocks(root: Path, text: str, needles: set[str], newline: str) -> tuple[str, list[str]]:
    """`text` with HiveMind blocks that hold old text rebuilt or removed."""
    done: list[str] = []
    try:
        from hivemind.commands import export

        memory_markers = export.MEMORY_MARKERS
    except (ImportError, AttributeError):
        memory_markers = ()
    try:
        from hivemind.commands import wrap

        context_markers = wrap.CONTEXT_MARKERS
    except (ImportError, AttributeError):
        context_markers = ()

    spans = _blocks(text, memory_markers)
    if any(_holds(text[s:e], needles) for s, e in spans):
        block = export.build_memory_block(read_events(root), root).replace("\n", newline)
        for index, (start, end) in reversed(list(enumerate(spans))):
            text = text[:start] + (block if index == 0 else "") + text[end:]
        done.append("rebuilt its memory block")

    spans = [(s, e) for s, e in _blocks(text, context_markers) if _holds(text[s:e], needles)]
    if spans:
        for start, end in reversed(spans):
            text = text[:start] + text[end:]
        done.append("removed its old context block (hm wrap adds a fresh one)")
    return text, done


def _clear_edit_hook_cache() -> None:
    """Empty the edit hook's per-session cache in the temp folder.

    It keeps the last lessons it showed, text included, so it does not repeat
    them. Cleared whole: the only cost is that lessons show once more. The
    folder is trusted on the same terms the hook trusts it (edit_hook.seen_root),
    without creating it when it is missing.
    """
    owner = str(os.getuid()) if hasattr(os, "getuid") else "user"
    base = Path(tempfile.gettempdir()) / f"hm-edit-hook-{owner}"
    try:
        info = base.lstat()
    except OSError:
        return
    if not stat.S_ISDIR(info.st_mode):
        return
    if hasattr(os, "getuid") and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        return
    try:
        entries = list(base.iterdir())
    except OSError:
        return
    for entry in entries:
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry, ignore_errors=True)


def refresh(root: Path, old_texts: list[str], issue_ids: Iterable[str]) -> list[str]:
    """Rebuild what the log feeds and clear copies of `old_texts`. Returns messages."""
    from hivemind import search_index
    from hivemind.summary import regenerate_summary

    messages = ["Rebuilt summary.md and the issue files."]
    regenerate_summary(root)
    prune_issue_files(root, issue_ids)
    # The search index holds the old text until its next sync; drop it now
    # (rebuilt in place when another process has it open on Windows).
    search_index.discard(root / MEM_DIR)

    for name in GENERATED_FILES:
        page = root / MEM_DIR / name
        if page.is_file():
            page.unlink()
            messages.append(f"Deleted {MEM_DIR}/{name}, a page made from the old memory.")

    needles = _needles(old_texts)
    whole = {" ".join(text.split()) for text in old_texts if text.strip()}
    for name in BLOCK_FILES:
        target = root / name
        if not target.is_file():
            continue
        raw = target.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if not _holds(text, needles):
            continue
        new_text, done = _refresh_blocks(root, text, needles, _newline(raw))
        if new_text != text:
            target.write_bytes(new_text.encode("utf-8"))
            messages.append(f"{name}: {' and '.join(done)}.")
        if _holds(new_text, whole):
            messages.append(
                f"{name} still has the old text outside HiveMind's part of it. "
                "HiveMind left that alone: check it yourself."
            )

    _clear_edit_hook_cache()
    return messages
