"""What a project's dashboard page may change, and the review it shows.

The page sends one JSON request per action, and server.py first checks that
the request came from the page itself. Every action changes one project's
memory through the code the `hm` commands use, so the page can do nothing
the commands cannot, and each is one small step:

- add: a decision (which may replace one in force) or a note, as
  `hm decision` and `hm note` do;
- edit: a decision's or a note's text in place, as `hm edit` does, secret
  scrubbing included. For a decision, `keep_old` instead records the new text
  as a new decision that replaces the old one, which stays in the history;
- forget: decisions and notes, for good, as `hm forget` does, with every
  copy cleared;
- close: open issues, with one reason, as `hm fix --issue` does;
- retire: a decision in force marked as replaced by another one already
  recorded (memory_control.retire);
- review: the `hm review` list with each entry it names. It only reads;
- git: the newest commits of the project's git repository, for the Git
  tab's graph. It only reads, with `git log`.

The main page makes one change of its own (run_scratch): it moves a
scratch session's memory into a project the person picks, as `#name` does
in a conversation (scratch.merge_into), once.

Writes run one at a time. The commands print to the terminal, so their
output is held back while they run, and the server prints one line instead.
"""
from __future__ import annotations

import contextlib
import io
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from hivemind.models import Event
from hivemind.storage import HiveMindError, events_path, open_issue_ids, read_events

TEXT_LIMIT = 4000        # characters in one decision, note or reason
IDS_LIMIT = 200          # entries one request may name
ENTRY_TYPES = ("decision", "note", "hypothesis")  # what the page edits and removes
REVIEW_SECONDS = 60      # a review is reused while the log is unchanged, this long

_WRITE_LOCK = threading.Lock()
_REVIEW_LOCK = threading.Lock()
_REVIEWS: dict[str, tuple[tuple[int, int], float, dict]] = {}


class ActionError(Exception):
    """A request the page should not have sent, or that memory refuses."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ── reading the request ──────────────────────────────────────────────────


def _text(body: dict, key: str = "text", required: bool = True) -> str | None:
    value = body.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ActionError("Write the text first.")
        return None
    if not isinstance(value, str):
        raise ActionError(f"'{key}' must be text.")
    value = value.strip()
    if len(value) > TEXT_LIMIT:
        raise ActionError(f"That is {len(value):,} characters; keep it under {TEXT_LIMIT:,}.")
    return value


def _id(body: dict, key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise ActionError(f"Say which entry: '{key}' is missing.")
    return value.strip()


def _ids(body: dict, key: str) -> list[str]:
    values = body.get(key)
    if not isinstance(values, list) or not values:
        raise ActionError("Select at least one entry.")
    if len(values) > IDS_LIMIT:
        raise ActionError(f"Select at most {IDS_LIMIT} at a time.")
    if not all(isinstance(v, str) and v.strip() and len(v) <= 200 for v in values):
        raise ActionError(f"'{key}' must be a list of ids.")
    return list(dict.fromkeys(v.strip() for v in values))


def _entry(events: list[Event], event_id: str) -> Event:
    """The event with exactly this id: the page sends whole ids, never prefixes."""
    found = next((e for e in events if e.id == event_id), None)
    if found is None:
        raise ActionError(
            f"{event_id} is not in this project's memory any more. Reload the page.", status=409
        )
    return found


def _plural(count: int, one: str, many: str | None = None) -> str:
    return f"{count} {one if count == 1 else (many or one + 's')}"


# ── the actions ──────────────────────────────────────────────────────────


def add(root: Path, body: dict) -> str:
    from hivemind.commands import decision, note

    kind = body.get("type")
    text = _text(body)
    location = _text(body, "location", required=False)
    if kind == "note":
        note.run(text, location=location, root=root)
        return "Note added."
    if kind != "decision":
        raise ActionError("Add a decision or a note.")
    replaces = body.get("supersedes") or None
    if replaces is not None:
        events = read_events(root)
        old = _entry(events, _id(body, "supersedes"))
        if old.type != "decision":
            raise ActionError(f"{old.id} is a {old.type}: only a decision can be replaced.")
        if any(e.supersedes == old.id for e in events):
            raise ActionError("That decision is already replaced. Reload the page.", status=409)
        replaces = old.id
    decision.run(text, location=location, supersedes=replaces, root=root)
    return "Decision added; the one it replaces is kept as history." if replaces else "Decision added."


def edit(root: Path, body: dict) -> str:
    from hivemind import memory_control
    from hivemind.commands import decision

    events = read_events(root)
    target = _entry(events, _id(body, "id"))
    text = _text(body)
    if target.type not in ENTRY_TYPES:
        raise ActionError(f"A {target.type} cannot be edited here; use hm edit {target.id}.")
    if not body.get("keep_old") and len(target.summary or "") > TEXT_LIMIT:
        # the page has only its first TEXT_LIMIT characters (data._event_row), so saving would cut it short
        raise ActionError(f"This one is {len(target.summary or ''):,} characters, longer than the page can show, "
                          f"so saving here would cut it short. Change it with hm edit {target.id}.")
    if body.get("keep_old"):
        if target.type != "decision":
            raise ActionError("Only a decision keeps its old version.")
        if any(e.supersedes == target.id for e in events):
            raise ActionError("That decision is already replaced. Reload the page.", status=409)
        decision.run(text, location=target.location, supersedes=target.id, root=root)
        return "Saved as a new decision; the old wording is kept as replaced."
    _, change, fired = memory_control.edit(root, target.id, summary=text)
    if not change.events:
        return "Nothing changed: the text is the same."
    if fired:
        return f"Saved, with {_plural(len(fired), 'secret')} taken out."
    return "Saved."


def forget(root: Path, body: dict) -> str:
    from hivemind import memory_control
    from hivemind.claude_memory import MARKER_PREFIX

    ids = _ids(body, "ids")
    events = read_events(root)
    targets = [_entry(events, event_id) for event_id in ids]
    for target in targets:
        if target.type not in ENTRY_TYPES:
            raise ActionError(f"Only decisions and notes are removed here; use hm forget {target.id}.")
    revived: set[str] = set()
    for event_id in ids:
        plan = memory_control.plan_forget(memory_control.load_log(root), event_id)
        memory_control.forget(root, plan)
        revived.update(e.id for e in plan.revived)
    revived -= set(ids)
    message = f"Removed {_plural(len(ids), 'entry', 'entries')}."
    if revived:
        message += f" {_plural(len(revived), 'decision')} they replaced {'is' if len(revived) == 1 else 'are'} in force again."
    if any((t.notes or "").startswith(MARKER_PREFIX) for t in targets):
        message += " Notes from Claude's memory lose their file there too."
    return message


def close(root: Path, body: dict) -> str:
    from hivemind.commands import fix
    from hivemind.storage import normalize_issue_id

    issues = [normalize_issue_id(i) or i for i in _ids(body, "issues")]
    reason = _text(body)
    still_open = set(open_issue_ids(read_events(root)))
    for issue_id in issues:
        if issue_id not in still_open:
            raise ActionError(f"Issue #{issue_id} is not open any more. Reload the page.", status=409)
    for issue_id in issues:
        fix.run(reason, issue=issue_id, root=root)
    return f"Closed {', '.join('#' + i for i in issues)}."


def retire(root: Path, body: dict) -> str:
    from hivemind import memory_control

    events = read_events(root)
    old = _entry(events, _id(body, "id"))
    by = _entry(events, _id(body, "by"))
    memory_control.retire(root, old.id, by.id)
    return "Marked the older decision as replaced by the newer one."


READS = ("review", "git")  # the rest change memory
WRITES: dict[str, Callable[[Path, dict], str]] = {
    "add": add, "edit": edit, "forget": forget, "close": close, "retire": retire,
}


# ── the review ───────────────────────────────────────────────────────────


def review(root: Path, fresh: bool = False) -> dict:
    """The `hm review` findings, with every entry they name, for the page.

    Reviewing a large log takes seconds, so the page asks for it after it
    has loaded, and the result is reused while the log is unchanged for up
    to REVIEW_SECONDS (a file that disappears shows within that time), unless
    `fresh` asks for a new one. It is held in memory only.
    """
    from hivemind import review as reviewer
    from hivemind.dashboard.data import _event_row
    from hivemind.summary import group_issue_events

    stat = events_path(root).stat()
    key = (stat.st_size, stat.st_mtime_ns)
    with _REVIEW_LOCK:
        held = _REVIEWS.get(str(root))
    if not fresh and held and held[0] == key and time.monotonic() - held[1] < REVIEW_SECONDS:
        return held[2]

    events = read_events(root)
    findings = reviewer.review(events, root)
    by_id = {e.id: e for e in events}
    retired_by = {e.supersedes: e.id for e in events if e.supersedes}
    threads = group_issue_events(events)
    closed = {e.issue_id for e in events if e.type == "fix" and e.issue_id}
    entries: dict[str, dict] = {}
    issues: dict[str, dict] = {}
    for finding in findings:
        for ref in finding.ids:
            if ref in by_id:
                row = _event_row(0, by_id[ref], retired_by, [])
                row.pop("i", None)
                entries[ref] = row
            elif ref in threads:
                thread = threads[ref]
                opener = next((e for e in thread if e.type == "issue"), thread[0])
                issues[ref] = {
                    "id": ref,
                    "title": opener.summary[:300],
                    "status": "fixed" if ref in closed else "open",
                    "last": max(e.timestamp for e in thread),
                    "loc": opener.location,
                }
    payload = {
        "findings": [
            {
                "kind": f.kind,
                "title": reviewer.KIND_TITLES.get(f.kind, f.kind),
                "headline": f.headline.rstrip(":"),
                "ids": f.ids,
                "keep": f.keep,
                "act": f.act,
                "entries": f.entries,
                "action": f.person_action,
            }
            for f in findings
        ],
        "entries": entries,
        "issues": issues,
    }
    with _REVIEW_LOCK:
        _REVIEWS[str(root)] = (key, time.monotonic(), payload)
    return payload


# ── the git tab ──────────────────────────────────────────────────────────

GIT_COMMITS = 400        # commits one request shows, newest first
GIT_COMMITS_MAX = 4000   # after "show more"
GIT_SECONDS = 20
GIT_BODY = 6000          # characters of a commit message's description sent to the page
_FIELD, _RECORD = "\x1f", "\x1e"
# Addresses in trailers such as Co-Authored-By are left out, like the authors'.
_EMAIL = re.compile(r"\s*<[^<>\s@]+@[^<>\s]+>")
# Read-only, and nothing the repository's own config can make it run: no
# signature checks (they start gpg), no file-system monitor, no pager, no
# prompts, no optional index locks.
_GIT = ["git", "-c", "core.fsmonitor=false", "-c", "log.showSignature=false", "-c", "color.ui=never",
        "-c", "i18n.logOutputEncoding=UTF-8", "--no-pager"]
_REFS = ["HEAD", "--branches", "--tags", "--remotes"]


def _git(folder: Path, *args: str) -> str:
    import os
    import subprocess

    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat"}
    try:
        done = subprocess.run(
            [*_GIT, *args], cwd=folder, capture_output=True, stdin=subprocess.DEVNULL, env=env,
            timeout=GIT_SECONDS, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as error:
        raise ActionError("git is not installed, so the history cannot be shown.", status=501) from error
    except subprocess.TimeoutExpired as error:
        raise ActionError(f"git took longer than {GIT_SECONDS} seconds.", status=504) from error
    if done.returncode != 0:
        message = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise ActionError(f"git: {message[0] if message else 'it failed'}", status=500)
    return done.stdout.decode("utf-8", "replace")


def git(root: Path, body: dict) -> dict:
    """The newest commits of one of the project's repositories, for the graph.

    Each commit: its hash, parents, author name, date, subject, the rest of
    its message, and the branches and tags that point at it. No email
    addresses. Only a repository data.git_repos
    lists is read; HEAD, branches, tags and remotes, without the stash."""
    from hivemind.dashboard.data import git_repos

    repos = {r["key"]: r for r in git_repos(root)}
    key = body.get("repo") or (next(iter(repos)) if repos else None)
    if key not in repos:
        raise ActionError("That is not a git repository of this project.", status=404)
    folder = root if key == "." else root / key
    limit = body.get("limit", GIT_COMMITS)
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        limit = GIT_COMMITS
    limit = min(limit, GIT_COMMITS_MAX)
    # One git run in the usual case (each can take most of a second): one
    # commit more than shown says whether there are more, and only then are
    # they counted.
    try:
        text = _git(folder, "log", *_REFS, "--date-order", "--decorate=full", f"--max-count={limit + 1}",
                    f"--format=%H{_FIELD}%P{_FIELD}%an{_FIELD}%aI{_FIELD}%s{_FIELD}%D{_FIELD}%b{_RECORD}")
    except ActionError:
        try:
            _git(folder, "rev-parse", "--verify", "--quiet", "HEAD")
        except ActionError:
            return {"repo": key, "commits": [], "total": 0, "head": None}  # no commit yet
        raise
    commits = []
    head = None
    for record in text.split(_RECORD):
        parts = record.lstrip("\r\n").split(_FIELD, 6)  # the message last: it may hold anything
        if len(parts) != 7:
            continue
        sha, parents, author, when, subject, decoration, message = parts
        refs = []
        for name in (r.strip() for r in decoration.split(",")):
            if name.startswith("HEAD -> refs/heads/"):
                head = name[len("HEAD -> refs/heads/"):]
                refs.append(["head", head])
            elif name == "HEAD":
                head = head or sha[:7]  # detached
                refs.append(["head", "HEAD"])
            elif name.startswith("tag: refs/tags/"):
                refs.append(["tag", name[len("tag: refs/tags/"):]])
            elif name.startswith("refs/heads/"):
                refs.append(["branch", name[len("refs/heads/"):]])
            elif name.startswith("refs/remotes/") and not name.endswith("/HEAD"):
                refs.append(["remote", name[len("refs/remotes/"):]])
        commits.append({"h": sha, "p": parents.split(), "a": author[:80], "t": when,
                        "s": subject[:300], "r": refs[:12], "b": _EMAIL.sub("", message.strip())[:GIT_BODY]})
    total = len(commits)
    if total > limit:
        commits = commits[:limit]
        total = int((_git(folder, "rev-list", "--count", *_REFS).strip() or "0").split()[0])
    return {"repo": key, "commits": commits, "total": total, "head": head}


# ── scratch memory: moving a session into a project ─────────────────────


def move_scratch(session_id: str, body: dict) -> dict:
    """Move what a session outside any project kept into the project the
    person picked on the main page: its items are copied in once, issues
    renumbered, and the scratch copy stays, marked with the project
    (scratch.merge_into). The session is bound to the project as well, so if
    its conversation is still open, what it saves next goes there too."""
    from hivemind import scratch, session_marker
    from hivemind.dashboard import data
    from hivemind.storage import EVENTS_FILE, MEM_DIR

    root = scratch.session_root(session_id)
    if root is None or not (root / MEM_DIR / EVENTS_FILE).is_file():
        raise ActionError("That scratch session is not there any more.", status=404)
    meta = scratch.read_meta(root)
    if meta.get("merged_into"):
        raise ActionError(f"It was already moved into {meta['merged_into']}.", status=409)
    project = _id(body, "project")
    record = next((r for r in data.shown_projects() if r.id == project), None)
    if record is None:
        raise ActionError("That project is not registered any more.", status=404)
    with _WRITE_LOCK, contextlib.redirect_stdout(io.StringIO()):
        moved = scratch.merge_into(session_id, Path(record.path), record.name)
        if not scratch.read_meta(root).get("merged_into"):
            raise ActionError("It is being moved right now. Reload the page in a moment.", status=409)
        session_marker.bind(session_id, Path(record.path))
    title = meta.get("title") or scratch.default_title(meta.get("started"))
    shown = Path(record.path).name  # the name both views show for a project (data.project_nav)
    return {"ok": True, "project": shown,
            "message": f"Moved {_plural(moved, 'item')} from “{title}” into {shown}."}


SCRATCH_ACTIONS = {"move": move_scratch}


def run_scratch(session_id: str, action: str, body: dict[str, Any]) -> dict:
    """A change to one scratch session, from the main page. Raises ActionError."""
    act = SCRATCH_ACTIONS.get(action)
    if act is None:
        raise ActionError("The dashboard cannot do that.", status=404)
    try:
        return act(session_id, body)
    except ActionError:
        raise
    except (HiveMindError, ValueError, OSError) as error:
        raise ActionError(str(error)) from error


# ── one request ──────────────────────────────────────────────────────────


def run(root: Path, action: str, body: dict[str, Any]) -> dict:
    """Do what the page asked; the JSON it gets back. Raises ActionError."""
    if action == "review":
        return {"ok": True, **review(root, fresh=bool(body.get("fresh")))}
    if action == "git":
        return {"ok": True, **git(root, body)}
    act = WRITES.get(action)
    if act is None:
        raise ActionError("The dashboard cannot do that.", status=404)
    with _WRITE_LOCK, contextlib.redirect_stdout(io.StringIO()):
        try:
            message = act(root, body)
        except ActionError:
            raise
        except (HiveMindError, ValueError) as error:
            raise ActionError(str(error)) from error
    return {"ok": True, "message": message}
