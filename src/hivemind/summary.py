from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from hivemind.legacy import LEGACY_MEM_DIR
from hivemind.models import Event, location_to_file, superseded_ids
from hivemind.storage import (
    MEM_DIR,
    PURPOSE_FILE,
    clip_record,
    issues_dir,
    mem_path,
    read_events,
    summary_path,
)


# Phrases that mean "this is still placeholder content, treat as not-yet-set"
# (L-037). Used by both `extract_project_purpose` and `read_purpose` so the
# regenerator doesn't keep echoing the init placeholder back into summary.md
# forever. "Status: not created yet" was the old PROJECT_MAP.md's placeholder.
_PLACEHOLDER_PHRASES = (
    "Not described yet.",
    "Short description of what the project does.",
    "Replace this placeholder",
    "Status: not created yet",
    "This file should be created by the first AI assistant",
)

PURPOSE_PLACEHOLDER = (
    "Replace this placeholder with a concise description of what this "
    "project does, who it serves, and the main technologies or runtime "
    "assumptions."
)


# summary.md is read in full at every session start, so it has a size budget
# however old the project is. Sections come in priority order: what is still
# broken, the decisions that hold, recent notes, then recent fixes and key
# files. Each has a budget in characters, and the count caps below apply
# inside it. What does not fit is counted or named, never silently dropped,
# and stays in `hm search`, get_issue and .hivemind/issues/. `hm review`
# (review_memory over MCP) reports the sections that are full.
PURPOSE_BUDGET = 1_000
OPEN_ISSUES_BUDGET = 4_000
DECISIONS_BUDGET = 3_000
NOTES_BUDGET = 2_000
FIXED_BUDGET = 1_000
KEY_FILES_BUDGET = 500
# The sections above, plus the title and the headings.
SUMMARY_BUDGET = 12_000

# Count caps (#19). Open issues are never dropped: past OPEN_IN_FULL, or past
# the budget, they are still listed, by id only, so a neglected backlog
# cannot regrow the summary.
OPEN_IN_FULL = 20
OPEN_IDS_LISTED = 150
LESSONS_PER_ISSUE = 3
RECENT_DECISIONS = 15
RECENT_NOTES = 10
RECENT_FIXED_ISSUES = 10
KEY_FILES = 20
LOCATION_CHARS = 160
_PURPOSE_MORE = "... (full text in purpose.md)"


@dataclass
class SectionFit:
    """How one section of summary.md fitted its budget. `hm review` reads it."""

    name: str
    total: int = 0  # entries that belong in the section
    shown: int = 0  # entries written out in full
    left_out: list[Event] = field(default_factory=list)  # the rest, oldest first
    lessons_left_out: int = 0  # open issues: failed attempts cut to fit
    clipped: bool = False  # purpose: cut to fit
    full_chars: int = 0  # purpose: length of the whole text

    @property
    def trimmed(self) -> bool:
        return bool(self.left_out or self.lessons_left_out or self.clipped)


@dataclass
class SummaryLayout:
    text: str
    sections: dict[str, SectionFit]


def _loc(location: str | None) -> str:
    location = " ".join((location or "").split())
    if len(location) > LOCATION_CHARS:
        location = location[: LOCATION_CHARS - 3].rstrip() + "..."
    return f" [{location}]" if location else ""


def _issue_sort_key(item: tuple[str, list[Event]]) -> tuple[int, str]:
    """Order issue ids numerically: as strings, "10000" sorts before "9999"."""
    issue_id = item[0]
    return (int(issue_id) if issue_id.isdecimal() else -1, issue_id)


def _open_line(issue_id: str, issue: Event) -> str:
    return f"- [OPEN] #{issue_id} {clip_record(issue.summary)}{_loc(issue.location)} (open)"


def _done_line(issue_id: str, issue: Event, fix: Event) -> str:
    fixed_loc = _loc(issue.location) or _loc(fix.location)
    return f"- [DONE] #{issue_id} {clip_record(issue.summary)}{fixed_loc} (fixed)"


def _lessons(issue_events: list[Event]) -> list[str]:
    """An open issue's failed and partial attempts, oldest first.

    Both outcomes encode lessons the next session needs: dropping `partial`
    (L-027b) would let an AI repeat work that already got 80% of the way
    there. A line recorded twice is shown once, where it was last recorded.
    """
    label = {"failed": "Failed attempt", "partial": "Partial attempt"}
    lines: list[str] = []
    for event in issue_events:
        if event.type == "attempt" and event.outcome in label:
            line = f"  - {label[event.outcome]}: {clip_record(event.summary)}{_loc(event.location)}"
            if line in lines:
                lines.remove(line)
            lines.append(line)
    return lines


def _fix_for(issue_events: list[Event]) -> Event | None:
    return next((event for event in reversed(issue_events) if event.type == "fix"), None)


def _size(lines: list[str]) -> int:
    return sum(len(line) + 1 for line in lines)


def _fit_newest(lines: list[str], budget: int, cap: int) -> int:
    """How many of `lines` (newest first) fit in `budget` characters, at most `cap`.

    Stops at the first line that does not fit, so what is shown is always
    the newest run and the "not shown" count means "older than these".
    """
    used = count = 0
    for line in lines:
        if count == cap or used + len(line) + 1 > budget:
            break
        used += len(line) + 1
        count += 1
    return count


def looks_like_placeholder(text: str) -> bool:
    """True if `text` is empty or contains a known placeholder phrase."""
    if not text:
        return True
    stripped = text.strip()
    if not stripped:
        return True
    return any(phrase in stripped for phrase in _PLACEHOLDER_PHRASES)


def current_purpose(root: Path | None = None) -> str | None:
    """The purpose summary.md shows (L-037).

    Project purpose is structural, not event-derived. It comes from
    purpose.md (written by hand, by the user or an AI session), so any update
    there flows through to summary.md on the next regen. Falls back to
    whatever summary.md had before (legacy repos); None means the placeholder.
    """
    try:
        written = read_purpose(root)
    except Exception:
        written = None
    if written:
        return written
    path = summary_path(root)
    existing_summary = path.read_text(encoding="utf-8") if path.exists() else ""
    return extract_project_purpose(existing_summary)


def regenerate_summary(root: Path | None = None) -> Path:
    events = read_events(root)
    path = summary_path(root)
    content = build_summary(events, root or Path.cwd(), project_purpose=current_purpose(root))
    path.write_text(content, encoding="utf-8")
    write_issue_files(events, root)
    return path


_PURPOSE_SECTION = re.compile(
    r"^## Project purpose[ \t]*\n(?P<body>.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL
)
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


def purpose_body(text: str) -> str:
    """The purpose in purpose.md's text: everything after its `# ` heading.

    HTML comments are left out. A file that holds an old project map's
    `## Project purpose` section (pasted in by hand) gives that section only.
    """
    text = _COMMENT.sub("", text.lstrip("\ufeff").replace("\r\n", "\n"))
    section = _PURPOSE_SECTION.search(text)
    if section:
        return section.group("body").strip()
    lines = text.strip().split("\n")
    if lines and re.match(r"^#\s", lines[0]):
        lines = lines[1:]
    return "\n".join(lines).strip()


def read_purpose(root: Path | None = None) -> str | None:
    """The project's purpose, from `.hivemind/purpose.md`.

    None when the file is missing or unreadable, or its text is empty or
    still a placeholder.
    """
    try:
        text = (mem_path(root) / PURPOSE_FILE).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    body = purpose_body(text)
    if looks_like_placeholder(body):
        return None
    return body


def build_summary(
    events: list[Event], root: Path, project_purpose: str | None = None
) -> str:
    return summary_layout(events, root, project_purpose).text


def summary_layout(
    events: list[Event], root: Path, project_purpose: str | None = None
) -> SummaryLayout:
    """summary.md's text, and how each section fitted its budget."""
    now = datetime.now(timezone.utc).date().isoformat()
    # Superseded entries stay in the log (append-only audit trail) but drop
    # out of the live summary: only the current decision should steer an AI
    # session. Retired ones remain reachable via `hm search`.
    retired = superseded_ids(events)

    # An issue group can lack its `issue` event — an attempt recorded against
    # a mistyped id, or a hand-edited log. Skip it here rather than crash:
    # regeneration runs after every write, so one bad event used to make every
    # later command fail.
    open_groups: list[tuple[str, Event, list[Event]]] = []
    fixed: list[tuple[Event, str]] = []
    issues = group_issue_events(events)
    for issue_id, issue_events in sorted(issues.items(), key=_issue_sort_key, reverse=True):
        issue = next((event for event in issue_events if event.type == "issue"), None)
        if issue is None:
            continue
        fix = _fix_for(issue_events)
        if fix is None:
            open_groups.append((issue_id, issue, issue_events))
        else:
            fixed.append((issue, _done_line(issue_id, issue, fix)))

    purpose_text, purpose_fit = _purpose_section(project_purpose)
    open_body, open_fit = _open_section(open_groups, any_issues=bool(open_groups or fixed))
    # Decisions come before notes, so a note that only repeats a decision's
    # line is the copy that goes.
    written: set[str] = set()
    decision_body, decision_fit = _rolling_section(
        "Decisions",
        [e for e in events if e.type == "decision" and e.id not in retired],
        DECISIONS_BUDGET, RECENT_DECISIONS, "decision", written,
        empty="- No decisions logged yet.",
    )
    note_body, note_fit = _rolling_section(
        "Recent notes",
        [e for e in events if e.type == "note" and e.id not in retired],
        NOTES_BUDGET, RECENT_NOTES, "note", written,
        empty="- No notes logged yet.",
    )
    fixed_body, fixed_fit = _fixed_section(fixed)
    key_body = _key_files_section(events)

    lines = [
        f"# HiveMind - {root.name}",
        "",
        f"_Last updated: {now}_",
        "",
        "## Project purpose",
        purpose_text,
        "",
        "## Open issues",
        *open_body,
        "",
        "## Decisions",
        *decision_body,
        "",
        "## Recent notes",
        *note_body,
        "",
        "## Recently fixed",
        *fixed_body,
        "",
        "## Key files",
        *key_body,
        "",
    ]
    sections = {
        "purpose": purpose_fit,
        "open": open_fit,
        "decisions": decision_fit,
        "notes": note_fit,
        "fixed": fixed_fit,
    }
    return SummaryLayout("\n".join(lines), sections)


def _purpose_section(purpose: str | None) -> tuple[str, SectionFit]:
    text = purpose or PURPOSE_PLACEHOLDER
    fit = SectionFit("Project purpose", full_chars=len(text))
    if len(text) <= PURPOSE_BUDGET:
        return text, fit
    head = text[: PURPOSE_BUDGET - len(_PURPOSE_MORE)]
    cut = max(head.rfind(" "), head.rfind("\n"))
    if cut > PURPOSE_BUDGET // 2:
        head = head[:cut]
    fit.clipped = True
    return head.rstrip(" ,;:\n") + _PURPOSE_MORE, fit


def _older_open_line(rest: list[tuple[str, Event, list[Event]]]) -> str:
    ids = [f"#{issue_id}" for issue_id, _, _ in rest]
    listed = ", ".join(ids[:OPEN_IDS_LISTED])
    if len(ids) > OPEN_IDS_LISTED:
        listed += f" and {len(ids) - OPEN_IDS_LISTED} more"
    count = len(rest)
    return (
        f"- [OPEN] {count} older open issue{'s' if count != 1 else ''}, "
        f"by id: {listed} (`get_issue(issue_id)` for details)"
    )


def _open_section(
    open_groups: list[tuple[str, Event, list[Event]]], any_issues: bool
) -> tuple[list[str], SectionFit]:
    """Every open issue, newest first: the one thing a session must not miss.

    The newest OPEN_IN_FULL are written out with up to LESSONS_PER_ISSUE
    failed attempts; the rest are named by id on one line (real projects
    reach 30–40 open issues). When that is still over budget, attempts go
    first, oldest issue first, and then the oldest issues join the id line:
    precheck_file still shows a file's failed attempts when it is touched.
    """
    fit = SectionFit("Open issues", total=len(open_groups))
    if not open_groups:
        return ["- No open issues." if any_issues else "- No issues logged yet."], fit

    full = min(len(open_groups), OPEN_IN_FULL)
    lessons = [_lessons(issue_events) for _, _, issue_events in open_groups[:full]]
    keep = [min(len(found), LESSONS_PER_ISSUE) for found in lessons]
    wanted = sum(keep)

    def render() -> list[str]:
        body: list[str] = []
        for index in range(full):
            issue_id, issue, _ = open_groups[index]
            body.append(_open_line(issue_id, issue))
            if keep[index]:
                body.extend(lessons[index][-keep[index]:])
        if open_groups[full:]:
            body.append(_older_open_line(open_groups[full:]))
        return body

    body = render()
    while _size(body) > OPEN_ISSUES_BUDGET:
        with_lessons = [index for index in range(full) if keep[index]]
        if with_lessons:
            keep[with_lessons[-1]] -= 1
        elif full:
            full -= 1
        else:
            break
        body = render()

    fit.shown = full
    fit.left_out = [issue for _, issue, _ in reversed(open_groups[full:])]
    fit.lessons_left_out = wanted - sum(keep)
    return body, fit


def _rolling_section(
    name: str,
    entries: list[Event],
    budget: int,
    cap: int,
    noun: str,
    written: set[str],
    empty: str,
) -> tuple[list[str], SectionFit]:
    """The newest entries that fit, in the order they were made.

    A line already written, here or in an earlier section, is not written
    again; the newest copy is the one kept.
    """
    unique: list[tuple[Event, str]] = []  # newest first
    seen = set(written)
    for event in reversed(entries):
        line = f"- {clip_record(event.summary)}{_loc(event.location)}"
        if line not in seen:
            seen.add(line)
            unique.append((event, line))

    def more(count: int) -> str:
        return (
            f"- ...{count} earlier {noun}{'s' if count != 1 else ''} not shown "
            "(`hm search`, or `search_events(query)` via MCP)"
        )

    lines = [line for _, line in unique]
    shown = _fit_newest(lines, budget, cap)
    if shown < len(unique):
        shown = _fit_newest(lines, budget - len(more(len(unique))) - 1, cap)
    kept, hidden = unique[:shown], unique[shown:]
    written.update(line for _, line in kept)

    body = [more(len(hidden))] if hidden else []
    body.extend(line for _, line in reversed(kept))
    fit = SectionFit(
        name, total=len(unique), shown=shown,
        left_out=[event for event, _ in reversed(hidden)],
    )
    return body or [empty], fit


def _fixed_section(fixed: list[tuple[Event, str]]) -> tuple[list[str], SectionFit]:
    """Recently fixed issues, newest first, by title alone."""
    fit = SectionFit("Recently fixed", total=len(fixed))
    if not fixed:
        return ["- No fixed issues yet."], fit

    def more(count: int) -> str:
        return (
            f"- ...and {count} older fixed issue{'s' if count != 1 else ''} "
            "not shown (`hm search`, or `get_issue(issue_id)` via MCP)"
        )

    lines = [line for _, line in fixed]
    shown = _fit_newest(lines, FIXED_BUDGET, RECENT_FIXED_ISSUES)
    if shown < len(fixed):
        shown = _fit_newest(lines, FIXED_BUDGET - len(more(len(fixed))) - 1, RECENT_FIXED_ISSUES)
    body = lines[:shown]
    if shown < len(fixed):
        body.append(more(len(fixed) - shown))
    fit.shown = shown
    fit.left_out = [issue for issue, _ in reversed(fixed[shown:])]
    return body, fit


def _key_files_section(events: list[Event]) -> list[str]:
    lines = [f"- `{file_path}`" for file_path in collect_files(events)]
    shown = _fit_newest(lines, KEY_FILES_BUDGET, KEY_FILES)
    return lines[:shown] or ["- No key files logged yet."]


def extract_project_purpose(summary: str) -> str | None:
    """Pull the Project purpose section out of an existing summary.md.

    Returns None when missing or still placeholder, so the regenerator
    knows to fall back to purpose.md or the default template. L-037
    broadened the placeholder detection beyond the historical
    "Not described yet." check — without that, the `hm init` placeholder
    ("Replace this placeholder...") was treated as real content and
    silently round-tripped forever, hiding the bug that motivated L-037.
    """
    match = re.search(
        r"^## (?:Project purpose|What this project is)\n(?P<body>.*?)(?=\n## |\Z)",
        summary,
        flags=re.DOTALL | re.MULTILINE,
    )
    if not match:
        return None
    body = match.group("body").strip()
    if looks_like_placeholder(body):
        return None
    return body


def group_issue_events(events: list[Event]) -> dict[str, list[Event]]:
    issues: dict[str, list[Event]] = defaultdict(list)
    for event in events:
        if event.issue_id:
            issues[event.issue_id].append(event)
    return dict(issues)


# Memory files are not key files. Events an older version logged name its
# memory folder, so that one is skipped too.
MEMORY_DIR_PREFIXES = (f"{MEM_DIR}/", f"{LEGACY_MEM_DIR}/")


def collect_files(events: list[Event]) -> list[str]:
    counts: dict[str, int] = defaultdict(int)
    for event in events:
        mentioned = [
            *event.files,
            *([event.location] if event.location else []),
            *infer_file_mentions(event.summary),
        ]
        paths = {location_to_file(" ".join(path.split())) for path in mentioned}
        for path in paths:
            if path and not path.startswith(MEMORY_DIR_PREFIXES):
                counts[path] += 1
    return sorted(counts, key=lambda path: -counts[path])


def infer_file_mentions(text: str) -> list[str]:
    pattern = r"(?<![\w/.-])[\w./-]+\.[A-Za-z0-9]+(?::\d+)?"
    return re.findall(pattern, text)


def write_issue_files(events: list[Event], root: Path | None = None) -> None:
    for issue_id, issue_events in group_issue_events(events).items():
        issue = next((event for event in issue_events if event.type == "issue"), None)
        if issue is None:
            continue
        slug = slugify(issue.summary)
        path = issues_dir(root) / f"{issue_id}-{slug}.md"
        lines = [f"# #{issue_id} {issue.summary}", ""]
        for event in issue_events:
            loc = f" [{event.location}]" if event.location else ""
            detail = f"- {event.timestamp} `{event.type}`: {event.summary}{loc}"
            if event.outcome:
                detail += f" ({event.outcome})"
            lines.append(detail)
        lines.append("")
        path.write_text("\n".join(lines), encoding="utf-8")


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (slug or "issue")[:48].strip("-") or "issue"
