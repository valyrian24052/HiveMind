from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterable
from pathlib import Path

from hivemind import legacy
from hivemind.models import Event

MEM_DIR = ".hivemind"
SUMMARY_FILE = "summary.md"
EVENTS_FILE = "events.jsonl"
CONFIG_FILE = "config.toml"
ISSUES_DIR = "issues"
AI_INSTRUCTIONS_FILE = "AI_INSTRUCTIONS.md"
PURPOSE_FILE = "purpose.md"
PLAN_FILE = "plan.md"
# The two memory files a person or an agent writes by hand. Everything else in
# .hivemind/ is written by HiveMind (summary.md is rebuilt from the log).
HAND_WRITTEN_FILES = (PURPOSE_FILE, PLAN_FILE)
# The hand-written project map earlier versions kept. Only the move to
# purpose.md reads it (purpose.migrate_map, from self_refresh), then deletes it.
PROJECT_MAP_FILE = "PROJECT_MAP.md"
# The placeholder body of a new purpose.md (summary.looks_like_placeholder
# knows it).
PURPOSE_PLACEHOLDER = "Not described yet."

# Bump when the generated AI_INSTRUCTIONS.md changes in a way an existing
# project should pick up. `hm init` rewrites a file whose marker is missing or
# older than this (keeping a .bak); a file at this version is the user's and is
# left alone. The marker is written into the template by ai_instructions().
INSTRUCTIONS_VERSION = 9
INSTRUCTIONS_BACKUP_FILE = AI_INSTRUCTIONS_FILE + ".bak"
# A file an older version wrote carries its marker under the older name.
_INSTRUCTIONS_MARKER_RE = re.compile(
    r"<!--\s*(?:hivemind-instructions|"
    + re.escape(legacy.LEGACY_INSTRUCTIONS_MARKER)
    + r"):\s*(\d+)\s*-->"
)

TITLE_CHARS = 140
RECORD_CHARS = 300


class HiveMindError(RuntimeError):
    pass


def clip_record(text: str) -> str:
    text = " ".join(text.split())
    if len(text) <= RECORD_CHARS:
        return text
    head = text[: RECORD_CHARS - 3]
    boundary = head.rfind(" ", RECORD_CHARS // 2 + 1)
    if boundary != -1:
        head = head[:boundary]
    return head.rstrip(" ,;:") + "..."


def mem_path(root: Path | None = None) -> Path:
    return (root or Path.cwd()) / MEM_DIR


def _is_project_mem_dir(candidate: Path) -> bool:
    """True if `candidate` is a real, initialized project memory dir.

    `hm init` always writes config.toml; the machine-wide folder at
    `~/.hivemind/` never has one. Without this check, walk-up discovery
    from any directory under $HOME that lacks its own project would land on
    that folder and misread it as project memory (0.1.4 fix — writes were
    silently accreting into an events.jsonl in the home folder).

    HiveMind's own folder is ruled out as well, whatever lands in it: its
    machine settings go in settings.toml, but a stray config.toml there must
    still never make the home folder a project.
    """
    from hivemind.session_marker import is_machine_folder

    return (
        candidate.is_dir()
        and (candidate / CONFIG_FILE).exists()
        and not is_machine_folder(candidate)
    )


def discover_mem_dir(start: Path | None = None) -> Path | None:
    """Walk up from `start` looking for `.hivemind/`, like git does for `.git/`.

    Returns the discovered .hivemind path, or None if none found in any
    parent. Only initialized project dirs count — see _is_project_mem_dir.

    The walk stops at a folder whose memory an older version wrote: that
    folder is a project, so an outer project's memory must not apply in
    it, and its own memory is not adopted until `hm init` upgrades it.
    """
    cur = (start or Path.cwd()).resolve()
    for path in [cur, *cur.parents]:
        candidate = path / MEM_DIR
        if _is_project_mem_dir(candidate):
            return candidate
        if legacy.has_legacy_memory(path):
            return None
    return None


def require_mem_dir(root: Path | None = None) -> Path:
    # If an explicit root was given, honor only that root (back-compat).
    if root is not None:
        path = mem_path(root)
        if path.exists():
            return path
        if legacy.has_legacy_memory(root):
            raise HiveMindError(legacy.upgrade_message(root))
        raise HiveMindError(
            f"No .hivemind directory found in {root}. Run `hm init`."
        )

    # No explicit root: try CWD first, then walk up the directory tree.
    # The CWD candidate gets the same initialized-project validation as the
    # walk-up — running hm from $HOME must not mistake the machine-wide
    # folder (`~/.hivemind/`, no config.toml) for a project.
    cwd_path = mem_path(None)
    if _is_project_mem_dir(cwd_path):
        return cwd_path
    found = discover_mem_dir(None)
    if found is not None:
        return found
    older = legacy.nearest_legacy_project()
    if older is not None:
        raise HiveMindError(legacy.upgrade_message(older))
    raise HiveMindError(
        f"No .hivemind directory found in {Path.cwd()} or any parent. "
        f"If running over MCP, set the project root via the `cwd` field in your "
        f"MCP client config or via the HIVEMIND_ROOT environment variable. "
        f"Otherwise run `hm init` to create one."
    )


def events_path(root: Path | None = None) -> Path:
    return require_mem_dir(root) / EVENTS_FILE


def summary_path(root: Path | None = None) -> Path:
    return require_mem_dir(root) / SUMMARY_FILE


def ai_instructions_path(root: Path | None = None) -> Path:
    return require_mem_dir(root) / AI_INSTRUCTIONS_FILE


def purpose_path(root: Path | None = None) -> Path:
    return require_mem_dir(root) / PURPOSE_FILE


def plan_path(root: Path | None = None) -> Path:
    return require_mem_dir(root) / PLAN_FILE


def issues_dir(root: Path | None = None) -> Path:
    return require_mem_dir(root) / ISSUES_DIR


def initialize(root: Path | None = None, share: bool = False) -> Path:
    """Create or complete `.hivemind/`, never rewriting a file that exists.

    HiveMind keeps memory on this machine by default: a `.gitignore` inside
    `.hivemind/` makes git ignore the whole folder, so the client's own
    files are not touched. `share=True` is upstream's policy instead: commit
    the summary, purpose, instructions and issues, and ignore the raw log through
    entries in the repo's `.gitignore`.
    """
    root_path = root or Path.cwd()
    project_dir = mem_path(root_path)
    project_dir.mkdir(exist_ok=True)
    from hivemind.legacy import remove_stale_pages

    remove_stale_pages(project_dir)  # e.g. the viz.html `hm visualize` wrote
    (project_dir / ISSUES_DIR).mkdir(exist_ok=True)
    (project_dir / EVENTS_FILE).touch(exist_ok=True)

    config = project_dir / CONFIG_FILE
    if not config.exists():
        # No `summary_size_limit_kb`: nothing ever read it, so it promised a
        # cap that did not exist. summary.md is bounded in summary.py (#19).
        config.write_text(
            'recent_days = 30\nproject_description = ""\n',
            encoding="utf-8",
        )

    summary = project_dir / SUMMARY_FILE
    if not summary.exists():
        summary.write_text(initial_summary(root_path), encoding="utf-8")

    # Written only when missing: initialize() must never rewrite a file the
    # user may have edited. Refreshing a stale one is `hm init`'s job
    # (refresh_ai_instructions), so it never happens as a side effect of
    # some other caller.
    instructions = project_dir / AI_INSTRUCTIONS_FILE
    if not instructions.exists():
        instructions.write_text(ai_instructions(), encoding="utf-8")

    purpose = project_dir / PURPOSE_FILE
    if not purpose.exists():
        purpose.write_text(initial_purpose(root_path), encoding="utf-8")

    plan = project_dir / PLAN_FILE
    if not plan.exists():
        plan.write_text(initial_plan(root_path), encoding="utf-8")

    local_ignore = project_dir / LOCAL_GITIGNORE_FILE
    if share:
        if is_local_only(root_path):
            local_ignore.unlink()
        ensure_gitignore_entry(root_path, extra=[f"{MEM_DIR}/setup.json"])
    elif not local_ignore.exists():
        local_ignore.write_text(LOCAL_GITIGNORE, encoding="utf-8")
    register_project(root_path)
    return project_dir


LOCAL_GITIGNORE_FILE = ".gitignore"
LOCAL_GITIGNORE = (
    "# HiveMind keeps this project's memory on this machine: git ignores\n"
    "# everything in this folder, this file included. `hm init --share`\n"
    "# commits the shared parts instead.\n"
    "*\n"
)


def is_local_only(root: Path | None = None) -> bool:
    """True when this project's memory is kept out of git (HiveMind's default)."""
    path = mem_path(root or Path.cwd()) / LOCAL_GITIGNORE_FILE
    try:
        return path.read_text(encoding="utf-8") == LOCAL_GITIGNORE
    except OSError:
        return False


def registry_path() -> Path:
    """The opt-in cross-project registry used by `hm dashboard` and routing.

    Kept here as a re-export so existing callers (and tests) keep working; the
    file itself is owned by `hivemind.project_registry`, which also handles
    the v0.2.0 plain-list format.
    """
    from hivemind.project_registry import registry_path as _path

    return _path()


def register_project(root: Path) -> None:
    """Add a project to the global registry (idempotent).

    Populated only by `hm init` / `hm project register` — never a filesystem
    crawl — so the dashboard shows ONLY projects you explicitly initialised.
    No memory is copied here, just how to find each repo.
    """
    from hivemind.project_registry import RegistryError, register

    try:
        register(root)
    except (RegistryError, OSError):
        # Registration is a convenience; never let it fail `hm init`.
        return


def registered_projects() -> list[Path]:
    """Registered projects that still exist and still have a `.hivemind/`.

    Stale entries (deleted repos, removed memory) are skipped, not pruned —
    forgetting a project is an explicit act (`hm project remove`), not a
    side effect of it being briefly unavailable.
    """
    from hivemind.project_registry import projects as _projects

    out: list[Path] = []
    seen: set[str] = set()
    for record in _projects():
        key = str(record.path)
        if key in seen:
            continue
        seen.add(key)
        if (record.path / MEM_DIR).is_dir():
            out.append(record.path)
    return out


def initial_summary(root: Path) -> str:
    project_name = root.name
    return (
        f"# HiveMind - {project_name}\n\n"
        "_Last updated: never_\n\n"
        "## Project purpose\n"
        "Replace this placeholder with a concise description of what this project "
        "does, who it serves, and the main technologies or runtime assumptions.\n\n"
        # The headings summary.py writes, so the first regenerate only fills in.
        "## Open issues\n"
        "- No issues logged yet.\n\n"
        "## Decisions\n"
        "- No decisions logged yet.\n\n"
        "## Recent notes\n"
        "- No notes logged yet.\n\n"
        "## Recently fixed\n"
        "- No fixed issues yet.\n\n"
        "## Key files\n"
        "- No key files logged yet.\n"
    )


def instructions_version(text: str) -> int:
    """The marker version in an AI_INSTRUCTIONS.md, 0 if it has none."""
    match = _INSTRUCTIONS_MARKER_RE.search(text)
    return int(match.group(1)) if match else 0


def refresh_ai_instructions(root: Path | None = None) -> bool:
    """Bring an existing AI_INSTRUCTIONS.md up to the current template.

    initialize() writes the file only when it is missing, so a project created
    by an older release kept that release's guidance forever — including call
    shapes that have since been corrected. Called from `hm init`, and at
    session start and from `hm setup` (self_refresh.py):

    - marker at INSTRUCTIONS_VERSION: left untouched, user edits and all
    - marker absent or older: the file is copied to AI_INSTRUCTIONS.md.bak and
      rewritten from the template. A `## Global Memory` section inherited
      from other projects by an older release is dropped, not carried over.
    - file missing: nothing to refresh (initialize() writes it)

    Returns True when it rewrote the file.
    """
    root_path = root or Path.cwd()
    path = mem_path(root_path) / AI_INSTRUCTIONS_FILE
    if not path.exists():
        return False
    current = path.read_text(encoding="utf-8")
    if instructions_version(current) >= INSTRUCTIONS_VERSION:
        return False

    backup = path.with_name(INSTRUCTIONS_BACKUP_FILE)
    backup.write_text(current, encoding="utf-8")
    path.write_text(ai_instructions(), encoding="utf-8")
    ensure_gitignore_entry(root_path, extra=[f"{MEM_DIR}/{INSTRUCTIONS_BACKUP_FILE}"])
    return True


def ai_instructions() -> str:
    """The rules every session gets, through start_session or as a file.

    Short on purpose: start_session returns this text in every session, so
    each line costs tokens every time. Setup is the checklist start_session
    shows while setup is pending (session_start.py), and the length limits
    are in each write tool's description.
    """
    return (
        "# HiveMind rules\n\n"
        f"<!-- hivemind-instructions: {INSTRUCTIONS_VERSION} -->\n\n"
        "- Record as you go, without being asked: the user should never have "
        "to tell you to write to HiveMind. Each record is one short, specific "
        "line and HiveMind finds the right ones later, so a useful line is "
        "never clutter, even where your habit is to save little. Record:\n"
        "  - a plan, the moment it is made or changes (in plan mode, a to-do "
        "list or the conversation): put it in `.hivemind/plan.md` in the same "
        "reply, and tick its boxes as steps finish\n"
        "  - a decision, the moment it is made, by the user or by you: "
        "add_decision(summary). If it replaces an earlier one, pass "
        "supersedes=\"<old event id>\" (search_events(query) finds it): the "
        "log is append-only, and this takes the old one out of summary.md.\n"
        "  - a bug, as soon as you find it: log_issue(summary, location)\n"
        "  - each fix attempt, failed ones too: "
        "record_attempt(summary, outcome, issue_id)\n"
        "  - a confirmed fix: record_fix(summary, issue_id)\n"
        "  - a gotcha, a setup detail or a constraint the user states: "
        "add_note(summary)\n"
        "  - what you learned from the code or files that memory did not have "
        "(what something means, where it lives, why it works that way): "
        "add_note(summary), so the next session does not search again\n"
        "  - before you end a reply that changed files, settled something or "
        "found what memory lacked, check that it is recorded.\n"
        "- One project per conversation. Never put one project's details in "
        "another project's memory.\n"
        "- Ask the code map, not the code, to find your way: "
        "get_project_map(path) for folders and outlines, find_symbol(name), "
        "who_uses(target, depth=2) before a change.\n"
        "- Before changing a file, check its history with "
        "precheck_file(file_path). Skip this if the session opened with a "
        "HiveMind brief: the edit hook then shows the history for you.\n"
        "- Never record passwords, keys or personal data.\n"
        "- Edit `.hivemind/purpose.md` (what the project is for) and "
        "`.hivemind/plan.md` (ideas, plans) directly, and keep them up to "
        "date. Plans go in plan.md, not in records. Never edit the "
        "other files in `.hivemind/`: the tools write them. The exception is "
        "Claude Code's own memory, which it keeps in `.hivemind/claude-memory/`.\n"
        "- Without the HiveMind tools, use the `hm` command: `hm map`, "
        "`hm precheck`, `hm log`, `hm attempt`, `hm fix`, `hm decision`, "
        "`hm note` "
        "(`hm <command> --help` shows how).\n"
    )


def purpose_heading(root: Path) -> str:
    return f"# Purpose — {root.name}"


def initial_purpose(root: Path) -> str:
    """A new purpose.md: the heading, then the placeholder the first AI
    session replaces with one or two short paragraphs."""
    return f"{purpose_heading(root)}\n\n{PURPOSE_PLACEHOLDER}\n"


def initial_plan(root: Path) -> str:
    project_name = root.name
    return (
        f"# {project_name} — plan\n\n"
        "> Editable **intent** file: ideas + plans — what we *mean to do*.\n"
        "> This is NOT the event log. `events.jsonl` -> `summary.md` records what\n"
        "> *happened*; this file records what we *intend*. The AI reads it at\n"
        "> session start and edits it directly (like `purpose.md`): add ideas\n"
        "> and plans, check items off, move done work down to Shipped. Plans are\n"
        "> never logged as events.\n\n"
        "## Ideas\n"
        "_Loose thoughts, not yet committed to._\n\n"
        "## Active plans\n"
        "_What we're working toward now. Use `- [ ]` / `- [x]` checklists._\n\n"
        "## Next\n"
        "_Queued, but not started._\n\n"
        "## Someday / maybe\n\n"
        "## Shipped\n"
        "_Move completed plans here so the top stays about the future._\n"
    )


def ensure_gitignore_entry(root: Path, extra: list[str] | None = None) -> None:
    """Add HiveMind's runtime + scratch files to .gitignore.

    Default policy: commit distilled team knowledge (summary.md, purpose.md,
    AI_INSTRUCTIONS.md, issues/), ignore the raw log + runtime files.
    For total privacy, users can manually add `.hivemind/` to their .gitignore.

    HiveMind: a project whose memory is local (`.hivemind/.gitignore`
    ignores the whole folder) needs no entries, and the client's .gitignore
    is left alone.
    """
    if is_local_only(root):
        return
    gitignore = root / ".gitignore"
    entries = [
        f"{MEM_DIR}/{EVENTS_FILE}",
        f"{MEM_DIR}/watch.pid",
        f"{MEM_DIR}/watch.log",
        f"{MEM_DIR}/structure.json",
        f"{MEM_DIR}/code_map.json",  # derived from the code (code_map.py)
        f"{MEM_DIR}/index.sqlite*",  # the search cache (search_index.py)
        *(extra or []),
    ]
    existing = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
    existing_lines = existing.splitlines()
    new_entries = [e for e in entries if e not in existing_lines]
    if not new_entries:
        return
    prefix = "" if not existing_lines or existing_lines[-1] == "" else "\n"
    gitignore.write_text(existing + prefix + "\n".join(new_entries) + "\n", encoding="utf-8")


def read_events(root: Path | None = None) -> list[Event]:
    path = events_path(root)
    events: list[Event] = []
    # utf-8-sig, not utf-8: opening events.jsonl in Notepad and saving adds a
    # UTF-8 BOM, and the plain codec then fails on line 1 — the whole project's
    # memory unreadable because of three invisible bytes.
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8-sig").splitlines(), 1
    ):
        if not line.strip():
            continue
        try:
            events.append(Event.from_dict(json.loads(line)))
        except (json.JSONDecodeError, KeyError, ValueError) as exc:
            raise HiveMindError(f"Invalid event at {path}:{line_number}: {exc}") from exc
    return events


def append_event(event: Event, root: Path | None = None) -> Event:
    # Scrub known secret patterns out of user-supplied text fields BEFORE
    # they touch disk. "100% local" implies "100% your responsibility" only
    # if we let secrets leak through; default-on redaction is the trust
    # contract. Opt out via ``HIVEMIND_NO_REDACT=1``.
    try:
        from hivemind.redaction import redact_event_fields

        fired = redact_event_fields(event)
        if fired:
            kinds = ", ".join(sorted(set(fired)))
            print(
                f"HiveMind: redacted {len(fired)} secret(s) before write ({kinds})",
                file=sys.stderr,
            )
    except Exception:
        # Redaction is a guardrail, not a gatekeeper — if anything goes
        # wrong inside the scrubber we still write the event. Better a
        # logged secret than a lost event in a tool whose job is logging.
        pass

    path = events_path(root)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event.to_dict(), sort_keys=True) + "\n")

    # HiveMind: an event is written to this project's log and nowhere else.
    # Upstream also copied library lessons into a machine-wide store for other
    # projects to inherit, which carried one client's notes into another's.
    return event


# The highest issue number this project has given out: one line, digits only.
# Only ever raised, never lowered, and written whole (temporary file, then
# replace), so a crash leaves the old number or the new one. events.jsonl is
# untouched by it.
ISSUE_HIGH_WATER_FILE = ".issue_high_water"
_ISSUE_NUMBER = re.compile(r"[0-9]+")


def highest_issue_number(events: Iterable[Event]) -> int:
    """The highest numbered issue in `events`, or 0."""
    return max(
        (
            int(event.issue_id)
            for event in events
            if event.type == "issue" and event.issue_id and _ISSUE_NUMBER.fullmatch(event.issue_id)
        ),
        default=0,
    )


def next_issue_id(events: list[Event], root: Path | None = None) -> str:
    """The number for a new issue: one above any this project ever gave out.

    Numbers only go up. `hm forget --with-issue` can take the highest issue
    out of the log, and counting from the log alone then hands its number
    out again, so an old reference such as "#0003" would point at a
    different issue. The highest number given out is kept beside the log
    as well (ISSUE_HIGH_WATER_FILE); a project without that file counts
    from its log, as before.
    """
    highest = max(highest_issue_number(events), read_issue_high_water(root))
    return f"{highest + 1:04d}"


def issue_high_water_path(root: Path | None = None) -> Path:
    return require_mem_dir(root) / ISSUE_HIGH_WATER_FILE


def read_issue_high_water(root: Path | None = None) -> int:
    """The recorded highest issue number, or 0 when none is recorded."""
    try:
        text = issue_high_water_path(root).read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeDecodeError, HiveMindError):
        return 0
    return int(text) if _ISSUE_NUMBER.fullmatch(text) else 0


def record_issue_high_water(number: int, root: Path | None = None) -> None:
    """Raise the recorded highest issue number to `number`; never lower it.

    Raises HiveMindError when the file cannot be written.
    """
    if number <= read_issue_high_water(root):
        return
    path = issue_high_water_path(root)
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        temp.write_text(f"{number}\n", encoding="utf-8")
        for attempt in range(20):
            try:
                os.replace(temp, path)
                return
            except PermissionError:  # Windows: a reader has it open for a moment
                if attempt == 19:
                    raise
                time.sleep(0.05)
    except OSError as exc:
        raise HiveMindError(f"Could not record the highest issue number in {path}: {exc}") from exc
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def note_issue_number(issue_id: str, root: Path | None = None) -> None:
    """Record a new issue's number as the highest given out.

    Called once the issue is in the log, which then holds the number too, so
    a failure here is not an error: a rewrite of the log (memory_control)
    records the number again before it can remove that issue.
    """
    if _ISSUE_NUMBER.fullmatch(issue_id or ""):
        try:
            record_issue_high_water(int(issue_id), root)
        except HiveMindError:
            pass


def current_issue_id(events: list[Event]) -> str | None:
    closed = {event.issue_id for event in events if event.type == "fix" and event.issue_id}
    for event in reversed(events):
        if event.type == "issue" and event.issue_id not in closed:
            return event.issue_id
    return None


CURRENT_ISSUE_MARKER = ".current_issue"


def current_issue_marker_path(root: Path | None = None) -> Path:
    return require_mem_dir(root) / CURRENT_ISSUE_MARKER


def write_current_issue(issue_id: str, root: Path | None = None) -> None:
    """Persist the active issue ID. Cleared on `hm fix`."""
    try:
        current_issue_marker_path(root).write_text(issue_id, encoding="utf-8")
    except OSError:
        pass  # marker is advisory; don't fail the command


def read_current_issue(root: Path | None = None) -> str | None:
    """Read the active issue ID, if any. Returns None if no marker present."""
    try:
        path = current_issue_marker_path(root)
    except HiveMindError:
        return None
    if not path.exists():
        return None
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text or None


OPEN_ISSUES_LISTED = 10


def open_issue_ids(events: list[Event]) -> list[str]:
    closed = {e.issue_id for e in events if e.type == "fix" and e.issue_id}
    newest_first = [
        e.issue_id
        for e in reversed(events)
        if e.type == "issue" and e.issue_id and e.issue_id not in closed
    ]
    return list(dict.fromkeys(newest_first))


def sole_open_issue(events: list[Event]) -> str | None:
    open_ids = open_issue_ids(events)
    if len(open_ids) > 1:
        shown = ", ".join(f"#{i}" for i in open_ids[:OPEN_ISSUES_LISTED])
        hidden = len(open_ids) - OPEN_ISSUES_LISTED
        more = f" and {hidden} more" if hidden > 0 else ""
        raise HiveMindError(
            f"{len(open_ids)} issues are open, so pass issue_id (the id "
            f"log_issue returned). Open issues, newest first: {shown}{more}."
        )
    return open_ids[0] if open_ids else None


def normalize_issue_id(issue_id: str | None) -> str | None:
    """Normalize issue IDs so `1`, `001`, and `0001` all become `0001`."""
    if issue_id is None:
        return None
    cleaned = issue_id.strip().lstrip("#")
    if not cleaned:
        return None
    if cleaned.isdecimal():
        return cleaned.zfill(4)
    return cleaned


def issue_exists(events: list[Event], issue_id: str) -> bool:
    """Return True if an issue event exists for the requested issue ID."""
    return any(event.type == "issue" and event.issue_id == issue_id for event in events)


def active_issue_marker(events: list[Event], root: Path | None = None) -> str | None:
    """The `.current_issue` marker, if it names an issue that exists.

    A marker can outlive its issue (a hand-edited log, a copied .hivemind/).
    Trusting it wrote attempts and fixes against an id with no issue behind
    it, so a stale marker is cleared and treated as absent.
    """
    marker = read_current_issue(root)
    if marker and not issue_exists(events, marker):
        clear_current_issue(root)
        return None
    return marker


def clear_current_issue(root: Path | None = None) -> None:
    """Clear the active-issue marker. No-op if it does not exist."""
    try:
        path = current_issue_marker_path(root)
    except HiveMindError:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def latest_open_issue_within(
    events: list[Event], minutes: int = 5
) -> str | None:
    """Return the most recent OPEN issue ID iff it was opened within `minutes`.

    Used as a time-fenced fallback for `hm attempt` when no current-issue
    marker exists — avoids silently attaching an attempt to a stale issue.
    """
    from datetime import datetime, timezone, timedelta
    closed = {e.issue_id for e in events if e.type == "fix" and e.issue_id}
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    for event in reversed(events):
        if event.type != "issue" or event.issue_id in closed:
            continue
        try:
            ts = datetime.fromisoformat(event.timestamp.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            return None
        if ts >= cutoff:
            return event.issue_id
        return None  # most recent open is older than the window — no auto-attach
    return None


def get_git_commit(root: Path | None = None) -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=root or Path.cwd(),
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None
    commit = result.stdout.strip()
    return commit or None
