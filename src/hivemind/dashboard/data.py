"""What the dashboard shows, read from each project's own `.hivemind/`.

Everything here only reads. Discovery is the opt-in registry
(`~/.hivemind/projects.json`), never a filesystem crawl, and each project's
data comes from its own folder only: nothing is shared between projects
except the list of their names, which the project page uses to switch.
Scratch memory, kept by sessions outside any project, is read from
HiveMind's own folder (`~/.hivemind/scratch/`, see scratch.py) and listed
below the projects.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from hivemind import __version__
from hivemind.claude_memory import MARKER_PREFIX as CLAUDE_MEMORY_MARKER
from hivemind.commands.score import calculate_score
from hivemind.dashboard.actions import ENTRY_TYPES, TEXT_LIMIT
from hivemind.models import Event, location_to_file, superseded_ids
from hivemind.project_registry import ProjectRecord, projects as registry_records
from hivemind.storage import MEM_DIR, PLAN_FILE, PURPOSE_FILE, read_events, registered_projects
from hivemind.summary import MEMORY_DIR_PREFIXES, read_purpose

_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_GRADE_POINTS = {"A+": 12, "A": 11, "A-": 10, "B+": 9, "B": 8, "B-": 7,
                 "C+": 6, "C": 5, "C-": 4, "D+": 3, "D": 2, "D-": 1, "F": 0}
_POINTS_GRADE = {v: k for k, v in _GRADE_POINTS.items()}

SESSION_GAP_SECONDS = 3 * 3600
BAND_WEEKS = 32
FEED_LIMIT = 60          # events in the project list's preview timeline

# Bounds on what one project page carries, so a project with years of
# memory still opens quickly.
EVENTS_LIMIT = 5000      # newest events sent to the project page
TEXT_CHARS = 1200        # one event's text, except what the page can edit:
# a decision, note or idea is sent whole up to TEXT_LIMIT (the most the page
# may save), so an edit never saves a shortened copy. Longer text is marked
# "cut": the page says only its start is shown, and the server refuses to
# edit it in place.
MORE_CHARS = 1500        # one event's extra notes
DOC_CHARS = 200_000      # purpose.md or plan.md
TREE_FILES = 4000        # files in the map tree
TREE_LINKS = 8000        # import links between them


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def _relative(dt: datetime | None) -> str:
    if dt is None:
        return "—"
    secs = (datetime.now(timezone.utc) - dt).total_seconds()
    if secs < 3600:
        return f"{max(1, int(secs // 60))}m ago"
    if secs < 86400:
        return f"{int(secs // 3600)}h ago"
    if secs < 86400 * 7:
        return f"{int(secs // 86400)}d ago"
    if secs < 86400 * 30:
        return f"{int(secs // 86400 // 7)}w ago"
    return f"{int(secs // 86400 // 30)}mo ago"


def _spark(times: list[datetime], n: int = 8) -> list[int]:
    if not times:
        return [0] * n
    lo, hi = times[0], times[-1]
    span = (hi - lo).total_seconds() or 1.0
    buckets = [0] * n
    for t in times:
        idx = min(n - 1, int((t - lo).total_seconds() / span * n))
        buckets[idx] += 1
    return buckets


def _sessions(events: list[Event]) -> list[list[Event]]:
    """Split events into working sessions.

    A session is a run of events less than SESSION_GAP_SECONDS apart. It is the
    unit a human actually remembers ("that evening I fixed the sync"), and it
    costs nothing to recover — the timestamps are already in the log."""
    dated = [(t, e) for e in events if (t := _parse_ts(getattr(e, "timestamp", None)))]
    dated.sort(key=lambda pair: pair[0])
    out: list[list[Event]] = []
    prev: datetime | None = None
    for when, event in dated:
        if prev is None or (when - prev).total_seconds() > SESSION_GAP_SECONDS:
            out.append([])
        out[-1].append(event)
        prev = when
    return out


def _last_session(events: list[Event]) -> dict | None:
    """The most recent session, however small.

    Tempting to skip a one-event session and show the last "real" one instead —
    but then the page describes a session that isn't where you actually left
    off, and the card's own "updated 3d ago" contradicts it. One stray note IS
    how you left it."""
    runs = _sessions(events)
    if not runs:
        return None
    run = runs[-1]
    types: dict[str, int] = {}
    files: list[str] = []
    for e in run:
        types[e.type] = types.get(e.type, 0) + 1
        loc = getattr(e, "location", None)
        if loc:
            head = str(loc).split(" ")[0].split(":")[0].strip().rstrip(",.;)]'")
            if head.startswith("http") or ("/" not in head and "." not in head):
                head = ""
            if head and head not in files:
                files.append(head)
    last = run[-1]
    return {
        "sessions": len(runs),
        "index": runs.index(run) + 1,
        "n": len(run),
        "from": getattr(run[0], "timestamp", None),
        "to": getattr(last, "timestamp", None),
        "types": types,
        "files": files[:3],
        "end_type": last.type,
        "end_text": (last.summary or "")[:200],
    }


def _read_text(path: Path, limit: int = DOC_CHARS) -> str:
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace")[:limit]
    except OSError:
        return ""


# An unchecked step, as the pages draw it (markdown.js): a bullet (- * +) or
# a number (1. or 1)), then "[ ]" and the step. The pages count with the
# same rule, so every view shows the same number.
_TODO = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\[ \]\s+(.+)$")


def _plan_todos(proj: Path) -> list[str]:
    """Unchecked items from plan.md — intent the project never got back to."""
    todos = []
    for line in _read_text(proj / MEM_DIR / PLAN_FILE).splitlines():
        m = _TODO.match(line)
        if m:
            text = m.group(1).replace("**", "").replace("`", "").strip()
            if text:  # words left without bold and code marks, as the pages count
                todos.append(text)
    return todos


def _purpose(proj: Path) -> str | None:
    """First paragraph of the project's purpose.md, as plain text."""
    try:
        body = read_purpose(proj)
    except (OSError, UnicodeDecodeError):
        return None
    if not body:
        return None
    first = body.split("\n\n")[0]
    text = " ".join(line.strip() for line in first.splitlines())
    text = re.sub(r"\*\*|`", "", text)
    return text[:600] or None


def _feed(events: list[Event], limit: int = FEED_LIMIT) -> list[dict]:
    """The most recent events as one timeline, newest first, all types mixed."""
    retired = superseded_ids(events)
    dated = [(t, e) for e in events if (t := _parse_ts(getattr(e, "timestamp", None)))]
    dated.sort(key=lambda pair: pair[0], reverse=True)
    return [
        {
            "ts": when.isoformat(),
            "type": e.type,
            "text": (e.summary or "")[:280],
            "loc": (e.location or "")[:120] or None,
            "issue": e.issue_id,
            "outcome": e.outcome,
            "retired": e.id in retired,
        }
        for when, e in dated[:limit]
    ]


def _weekly_band(times: list[datetime], weeks: int = BAND_WEEKS) -> list[int]:
    """Events per week over the trailing window — the activity band."""
    buckets = [0] * weeks
    now = datetime.now(timezone.utc)
    for t in times:
        days = (now - t).days
        if 0 <= days < weeks * 7:
            buckets[weeks - 1 - days // 7] += 1
    return buckets


def _open_issue_count(events: list[Event]) -> int:
    opened = {e.issue_id for e in events if e.type == "issue" and e.issue_id}
    closed = {e.issue_id for e in events if e.type == "fix" and e.issue_id}
    return len(opened - closed)


def _project_stats(proj: Path) -> dict | None:
    try:
        events: list[Event] = read_events(proj)
    except Exception:
        return None
    score = calculate_score([e.__dict__ for e in events])
    times = sorted(t for e in events if (t := _parse_ts(getattr(e, "timestamp", None))))
    open_issues = _open_issue_count(events)
    todos = _plan_todos(proj)
    return {
        "name": proj.name,
        "path": str(proj),
        "grade": score.get("grade", "F"),
        "events": len(events),
        "fixes": sum(1 for e in events if e.type == "fix"),
        "open": open_issues,
        "tokens": score.get("value", {}).get("tokens_saved", 0),
        "usd": score.get("value", {}).get("usd_saved", 0),
        "hours": score.get("value", {}).get("debugging_hours_saved", 0),
        "failed": max(0, score.get("components", {}).get("failed_approaches", 0)),
        "last": _relative(times[-1] if times else None),
        "spark": _spark(times),
        "hot": open_issues >= 2,
        "last_ts": times[-1].isoformat() if times else None,
        "session": _last_session(events),
        "todos": todos[:3],
        "todo_n": len(todos),
        "band": _weekly_band(times),
        "purpose": _purpose(proj),
        "feed": _feed(events),
        "_times": times,
    }


def _monthly_series(all_times: list[datetime], n: int = 8) -> dict:
    now = datetime.now(timezone.utc)
    months: list[tuple[int, int]] = []
    for i in range(n - 1, -1, -1):
        yy, mm = now.year, now.month - i
        while mm <= 0:
            mm += 12
            yy -= 1
        months.append((yy, mm))
    counts = {ym: 0 for ym in months}
    for t in all_times:
        key = (t.year, t.month)
        if key in counts:
            counts[key] += 1
    return {
        "labels": [_MONTHS[mm - 1] for (_, mm) in months],
        "values": [counts[ym] for ym in months],
    }


def _avg_grade(stats: list[dict]) -> str:
    pts = [_GRADE_POINTS.get(s["grade"], 0) for s in stats]
    if not pts:
        return "—"
    avg = round(sum(pts) / len(pts))
    return _POINTS_GRADE.get(avg, "C")


def _aggregate(stats: list[dict], all_times: list[datetime]) -> dict:
    """Build the global payload from per-project stats. `_times` is stripped so
    the JSON stays small; card hrefs are already set by the caller."""
    return {
        "live": True,
        "generated": datetime.now(timezone.utc).isoformat(),
        "agg": {
            "projects": len(stats),
            "events": sum(s["events"] for s in stats),
            "fixes": sum(s["fixes"] for s in stats),
            "open": sum(s["open"] for s in stats),
            "tokens": sum(s["tokens"] for s in stats),
            "usd": round(sum(s["usd"] for s in stats), 2),
            "prevented": sum(s["failed"] for s in stats),
            "avg_grade": _avg_grade(stats),
        },
        "series": _monthly_series(all_times),
        "projects": [{k: v for k, v in s.items() if k != "_times"} for s in stats],
    }


def shown_projects() -> list[ProjectRecord]:
    """The registered projects the dashboard shows, in registry order.

    The same ones `registered_projects()` lists (each folder once, and only
    while it has a `.hivemind/`), with the id each is known by."""
    shown = {str(path) for path in registered_projects()}
    out: list[ProjectRecord] = []
    for record in registry_records():
        key = str(record.path)
        if key in shown:
            shown.discard(key)
            out.append(record)
    return out


def project_href(project_id: str) -> str:
    """The address of a project's page: `/p/<id>`.

    By registry id, not by place in the list, so a link stays right when
    other projects are added or removed. Every character but letters, digits
    and `_.-~` is percent-encoded, so even a hand-edited id is one plain path
    segment."""
    return "/p/" + quote(project_id, safe="")


def global_payload() -> dict:
    """Every registered project, read now, and every session's scratch
    memory. Card hrefs point at /p/<id>; scratch sessions have no page."""
    stats: list[dict] = []
    all_times: list[datetime] = []
    for record in shown_projects():
        s = _project_stats(record.path)
        if s is None:
            continue
        all_times.extend(s.get("_times", []))
        s["id"] = record.id
        s["href"] = project_href(record.id)
        stats.append(s)
    payload = _aggregate(stats, all_times)
    payload["scratch"] = scratch_payload()
    return payload


# ── scratch memory: sessions outside any project ────────────────────────

SCRATCH_LIMIT = 200      # most recently changed sessions on the list


def scratch_payload(limit: int = SCRATCH_LIMIT) -> list[dict]:
    """Each session's scratch memory, most recently changed first.

    Grouped on the list below the projects, lighter than a project: no page
    of its own, no grade, no plan. Read from HiveMind's own folder
    (scratch.py), never from a project's."""
    from hivemind import scratch

    out: list[dict] = []
    for session in scratch.sessions()[:limit]:
        s = _project_stats(session.root)
        if s is None or not s["events"]:
            continue
        s.pop("_times", None)
        for key in ("grade", "todos", "todo_n", "purpose"):
            s.pop(key, None)
        s.update({
            "scratch": True,
            "id": "scratch-" + session.session_id,
            "session": session.session_id,
            "name": session.title,
            "path": session.folder or "",
            "started": session.started,
            "merged_into": session.merged_into,
            "href": None,
        })
        out.append(s)
    return out


# ── one project's own page ──────────────────────────────────────────────


def _inside(root: Path, path: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError, RuntimeError):
        return False


def _normalize_path(raw: str, root: Path) -> str | None:
    """A file named in memory as a project-relative POSIX path, or None.

    Backslashes become slashes, `./` goes, and an absolute path inside the
    project reads as a relative one. Paths into the memory folder itself
    are not project files."""
    text = raw.strip().strip("\"'").replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    if re.match(r"^[A-Za-z]:/", text) or text.startswith("/"):
        base = str(root).replace("\\", "/").rstrip("/") + "/"
        if os.path.normcase(text).startswith(os.path.normcase(base)):
            text = text[len(base):]
    if not text or text.startswith(MEMORY_DIR_PREFIXES):
        return None
    return text


class _FileResolver:
    """Turns event `files` and free-text locations into file paths.

    Locations are free text ("src/a.ts:12 (and b)", "src/a.ts, src/b.ts",
    "deploy pipeline"), so only what looks like a file, or names one that
    exists in the project, counts. Answers are cached: the same location
    repeats across many events, and each check may touch the disk."""

    def __init__(self, root: Path):
        self.root = root
        self._cache: dict[str, str | None] = {}

    def _existing(self, candidate: str) -> str | None:
        """The candidate as a project path, if it names a file or folder here."""
        try:
            path = self.root / candidate.replace("\\", "/")
            if path.is_file() and _inside(self.root, path):
                return _normalize_path(candidate, self.root)
            if path.is_dir() and _inside(self.root, path) and path.resolve() != self.root.resolve():
                found = _normalize_path(candidate, self.root)
                return found.rstrip("/") + "/" if found else None
        except (OSError, ValueError):  # a name no filesystem accepts
            return None
        return None

    def location(self, location: str | None) -> str | None:
        if not location:
            return None
        if location not in self._cache:
            self._cache[location] = self._resolve(location)
        return self._cache[location]

    def _resolve(self, location: str) -> str | None:
        raw = location.strip().strip("\"'")
        if not raw:
            return None
        whole = location_to_file(raw)
        if whole:
            found = self._existing(whole)
            if found:
                return found
        head = re.split(r"[\s,;]+", raw, maxsplit=1)[0].rstrip(".,;:)]}'\"")
        if not head:
            return None
        stem = location_to_file(head)
        found = self._existing(stem or head)
        if found:
            return found
        if not stem:
            return None
        name = stem.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        if "." not in name:
            return None  # "docs/current-state" reads as a description
        return _normalize_path(stem, self.root)

    def event_files(self, event: Event) -> list[str]:
        """Every file an event names, each once."""
        found: list[str] = []
        for raw in event.files or []:
            path = _normalize_path(str(raw), self.root)
            if path and path not in found:
                found.append(path)
        loc = self.location(event.location)
        if loc and loc not in found:
            found.append(loc)
        return found


def _event_row(index: int, event: Event, retired_by: dict[str, str], files: list[str]) -> dict:
    text = event.summary or ""
    limit = TEXT_LIMIT if event.type in ENTRY_TYPES else TEXT_CHARS
    row: dict = {
        "i": index,
        "id": event.id,
        "ts": event.timestamp,
        "type": event.type,
        "text": text[:limit],
    }
    if len(text) > limit:
        row["cut"] = True
    optional = {
        "loc": (event.location or "")[:240] or None,
        "issue": event.issue_id,
        "outcome": event.outcome,
        "by": retired_by.get(event.id),
        "supersedes": event.supersedes,
        "src": event.capture_source,
        "more": (event.notes or "")[:MORE_CHARS] or None,
        "commit": (event.git_commit or "")[:12] or None,
        "files": files[:8] or None,
    }
    row.update({k: v for k, v in optional.items() if v})
    if event.auto_captured:
        row["auto"] = True
    if (event.notes or "").startswith(CLAUDE_MEMORY_MARKER):
        row["claude"] = True  # a note from Claude Code's memory: forgetting it deletes its file
    return row


def _issues(rows: list[dict]) -> list[dict]:
    """Each issue with the attempts and the fix recorded against it.

    An issue is fixed once a fix names it, the same rule `open_issue_ids`
    uses. Newest activity first."""
    groups: dict[str, list[dict]] = {}
    for row in rows:
        if row.get("issue"):
            groups.setdefault(row["issue"], []).append(row)
    out = []
    for issue_id, group in groups.items():
        group.sort(key=lambda r: r["ts"])
        opener = next((r for r in group if r["type"] == "issue"), None)
        fixes = [r for r in group if r["type"] == "fix"]
        attempts = [r for r in group if r["type"] == "attempt"]
        located = next((r for r in group if r.get("loc")), None)
        out.append({
            "id": issue_id,
            "title": (opener or group[0])["text"][:300],
            "status": "fixed" if fixes else "open",
            "opened": group[0]["ts"],
            "last": group[-1]["ts"],
            "closed": fixes[-1]["ts"] if fixes else None,
            "tried": len(attempts),
            "failed": sum(1 for r in attempts if r.get("outcome") == "failed"),
            "worked": sum(1 for r in attempts if r.get("outcome") == "worked"),
            "loc": located["loc"] if located else None,
            "events": [r["i"] for r in group],
        })
    out.sort(key=lambda issue: issue["last"], reverse=True)
    return out


def _file_stats(rows: list[dict], file_lists: list[list[str]]) -> list[dict]:
    """Per file: how much happened there, and how much of it was trouble."""
    stats: dict[str, dict] = {}
    for row, files in zip(rows, file_lists):
        for path in files:
            s = stats.setdefault(path, {"path": path, "n": 0, "c": {}, "failed": 0, "last": "", "events": []})
            s["n"] += 1
            s["c"][row["type"]] = s["c"].get(row["type"], 0) + 1
            if row["type"] == "attempt" and row.get("outcome") == "failed":
                s["failed"] += 1
            s["last"] = max(s["last"], row["ts"])
            s["events"].append(row["i"])
    for s in stats.values():
        s["friction"] = s["c"].get("issue", 0) + s["c"].get("attempt", 0)
    return sorted(stats.values(), key=lambda s: (-s["n"], -s["friction"], s["path"]))


def _map_data(proj: Path) -> dict:
    """The files to draw and the imports between them, from the code map
    (code_map.py, brought up to date first), with its overview in words,
    and the project's purpose as written (`text`). A project with no map
    yet gets none here: the first question about its code builds it, or
    `hm map --build`. The code map is derived from the code and never
    mixed into memory: the two only meet here, on the page."""
    from hivemind import code_map

    text = _read_text(proj / MEM_DIR / PURPOSE_FILE)
    files: list[str] = []
    links: list[list[int]] = []
    source = None
    generated = None
    overview = ""
    try:
        cm = code_map.current(proj) if code_map.map_path(proj).is_file() else None
    except Exception:  # noqa: BLE001 - the page goes on without the map
        cm = None
    if cm is not None:
        files = sorted(cm.files)[:TREE_FILES]
        place = {f: i for i, f in enumerate(files)}
        for src, tgt, _line in cm.data.get("imports") or []:
            a, b = place.get(src), place.get(tgt)
            if a is not None and b is not None and a != b:
                links.append([a, b])
                if len(links) >= TREE_LINKS:
                    break
        source = "structure" if files else None
        generated = cm.data.get("generated") if isinstance(cm.data.get("generated"), str) else None
        overview = code_map.overview(cm)
    return {"text": text, "files": files, "links": links, "source": source,
            "generated": generated, "overview": overview}


GIT_REPOS_LISTED = 8
_GIT_SKIP = {"node_modules", "venv", "__pycache__", "site-packages"}


def git_repos(proj: Path) -> list[dict]:
    """The git repositories the project's Git tab can show: {key, name}.

    The repository the project folder is in (its own, or one it sits inside,
    never the home folder's or above). Otherwise git repositories one level
    down, such as a project folder that keeps its code in `dev/`. `key` is
    the folder relative to the project ("." for its own); the page sends it
    back, and only a key listed here is ever run. Reads the file system only.
    """
    home = Path.home()
    for folder in (proj, *proj.parents):
        if folder != proj and (folder == home or folder == folder.parent):
            break
        if (folder / ".git").exists():
            return [{"key": ".", "name": proj.name if folder == proj else f"{folder.name} (the repo it is in)"}]
    found = []
    try:
        children = sorted(proj.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []
    for child in children:
        if child.name.startswith(".") or child.name in _GIT_SKIP:
            continue
        try:
            if child.is_dir() and not child.is_symlink() and (child / ".git").exists():
                found.append({"key": child.name, "name": child.name})
        except OSError:
            continue
        if len(found) >= GIT_REPOS_LISTED:
            break
    return found


def _how_left(proj: Path) -> dict:
    """How a project was left, in the words UI.state needs: how much it holds,
    when it last changed and what its last session ended on. Counts, a time and
    a record type: never the memory's text, which stays on its own page."""
    try:
        events = read_events(proj)
    except Exception:
        return {}
    times = [t for e in events if (t := _parse_ts(getattr(e, "timestamp", None)))]
    last = _last_session(events)
    return {
        "events": len(events),
        "last_ts": max(times).isoformat() if times else None,
        "session": {"end_type": last["end_type"]} if last else None,
    }


def project_nav(records: list[ProjectRecord] | None = None) -> list[dict]:
    """Every registered project's name and page, for the project switcher,
    and how each was left, for the simple view's status marks."""
    return [
        {"name": record.path.name, "href": project_href(record.id), **_how_left(record.path)}
        for record in (shown_projects() if records is None else records)
    ]


def scratch_count(limit: int = SCRATCH_LIMIT) -> int:
    """How many chats outside projects the main page lists: the sessions whose
    scratch memory holds a record (scratch_payload's rule), counted without
    their text."""
    from hivemind import scratch

    n = 0
    for session in scratch.sessions()[:limit]:
        try:
            if read_events(session.root):
                n += 1
        except Exception:
            continue
    return n


def project_payload(project_id: str) -> dict | None:
    """Everything the page of the project with this registry id shows, read now.

    None when no registered project has that id. Raises when its memory
    cannot be read, so the page can say so."""
    records = shown_projects()
    record = next((r for r in records if r.id == project_id), None)
    if record is None:
        return None
    proj = record.path
    events = read_events(proj)
    score = calculate_score([e.__dict__ for e in events])
    times = sorted(t for e in events if (t := _parse_ts(e.timestamp)))

    retired_by: dict[str, str] = {}
    for e in events:
        if e.supersedes:
            retired_by[e.supersedes] = e.id

    order = sorted(range(len(events)), key=lambda i: events[i].timestamp)
    shown = order[-EVENTS_LIMIT:]
    resolver = _FileResolver(proj)
    rows: list[dict] = []
    file_lists: list[list[str]] = []
    for place, original in enumerate(shown):
        event = events[original]
        files = resolver.event_files(event)
        rows.append(_event_row(place, event, retired_by, files))
        file_lists.append(files)

    counts: dict[str, int] = {}
    for e in events:
        counts[e.type] = counts.get(e.type, 0) + 1
    todos = _plan_todos(proj)
    return {
        "name": proj.name,
        "path": str(proj),
        "id": record.id,
        "href": project_href(record.id),
        "generated": datetime.now(timezone.utc).isoformat(),
        "version": __version__,
        "purpose": _purpose(proj),
        "session": _last_session(events),
        "last_ts": times[-1].isoformat() if times else None,
        "band": _weekly_band(times),
        "counts": {
            "events": len(events),
            "shown": len(rows),
            "open": _open_issue_count(events),
            "failed": sum(1 for e in events if e.type == "attempt" and e.outcome == "failed"),
            "decisions": sum(1 for e in events if e.type == "decision" and e.id not in retired_by),
            "auto": sum(1 for e in events if e.auto_captured),
            **counts,  # one per event type; types are a fixed set, none of the names above
        },
        "score": {
            "grade": score.get("grade", "F"),
            "score": score.get("score", 0),
            "hours": score.get("value", {}).get("debugging_hours_saved", 0),
            "parts": score.get("score_breakdown", {}),
        },
        "events": rows,
        "issues": _issues(rows),
        "files": _file_stats(rows, file_lists),
        "todo_n": len(todos),
        "plan": _read_text(proj / MEM_DIR / PLAN_FILE),
        "map": _map_data(proj),
        "git": git_repos(proj),
        "nav": project_nav(records),
        "scratch_n": scratch_count(),
    }
