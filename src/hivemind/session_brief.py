"""The brief the SessionStart hook puts in a conversation's context.

What start_session would return, compact: the project's workflow rules first,
then its purpose, where work left off, open issues, live decisions, what the
plan says is next, and the setup checklist while `hm init`'s setup is pending.
Notes that came from Claude Code's own memory are left out: Claude Code shows
it that memory itself (from_claude_memory).
It replaces the start_session call, so a conversation knows its project and
its rules before the first prompt.

The rules are the text start_session returns (session_start.rules), whole.
Rules too long for their share of the brief are cut between two rules, never
inside one, and the brief then asks for start_session, which returns them all.
The memory sections are trimmed to fit what is left.

The caller decides which project (edit_hook.permitted_root); this module reads
that project's `.hivemind/` and nothing else. It reuses session_start's
rules, checklist and plan filter and summary's purpose reader, and reads the
event log leniently: a broken line is skipped, never an error at session start.
"""
from __future__ import annotations

import re
from pathlib import Path

BRIEF_CHARS = 6000
# The rules' share of the brief. The packaged rules take about 1,400.
RULES_CHARS = 3000
ITEM_CHARS = 160
LOCATION_CHARS = 60
PURPOSE_CHARS = 500
OVERFLOW_IDS = 10
# How many items each section starts with; the cap trims them in this order.
LIMITS = {"left_off": 4, "plan": 10, "decisions": 8, "issues": 8}
TRIM_ORDER = ("left_off", "plan", "decisions", "issues")

HEADER = "HiveMind brief for {name}"
INTRO = (
    "This brief replaces start_session, so you do not need to call it. "
    'On HiveMind tool calls, pass project="{name}".'
)
INTRO_RULES_CUT = (
    "This project's rules are too long for this brief, so call start_session "
    'once before you start: it returns them all. On HiveMind tool calls, pass project="{name}".'
)
RULES_CUT = "The rest of the rules did not fit here. start_session returns them all."
EDIT_CHECK_OFF = (
    "The edit check is off for this project, so call precheck_file(file_path) "
    "before you change a file."
)
RECORD_HINT = (
    "Record as you work, with the HiveMind tools: log_issue for a bug, "
    "record_attempt and record_fix for fixes, add_decision for a choice, "
    "add_note for a gotcha."
)
FOOTER = "get_summary and get_plan hold the full memory and plan."
CODE_MAP = (
    "Ask the code map instead of searching the code: get_project_map(path) "
    "for folders, files and a file's outline; find_symbol(name) for where "
    "something is defined and used; who_uses(target, depth=2) before a change."
)
SAFE_ID = re.compile(r"[0-9A-Za-z_.-]{1,24}")
PLAN_ITEM = re.compile(r"^(?:[-*+]|\d+[.)])\s+\S")
PLAN_DONE = re.compile(r"^[-*+]\s+\[[xX]\]")
HEADING = re.compile(r"^#{1,6}(?:\s|$)")
LIST_ITEM = re.compile(r"^(?:[-*+]|\d+[.)])\s")
FENCE = re.compile(r"^\s*(?:```|~~~)")

Event = dict[str, object]


def _text(record: Event, key: str) -> str:
    value = record.get(key)
    return value if isinstance(value, str) else ""


def clip(text: str, limit: int = ITEM_CHARS) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 3].rstrip() + "..."


def _issue_id(event: Event) -> str:
    issue_id = _text(event, "issue_id")
    return issue_id if SAFE_ID.fullmatch(issue_id) else ""


def _where(event: Event) -> str:
    location = clip(_text(event, "location"), LOCATION_CHARS)
    return f" [{location}]" if location else ""


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        return ""


def read_events(root: Path) -> list[Event]:
    from hivemind.edit_hook import EVENTS_PATH, ProjectLessons

    try:
        return ProjectLessons.read_events(root / EVENTS_PATH)
    except OSError:
        return []


# ── sections ────────────────────────────────────────────────────────────


def rule_starts(lines: list[str]) -> list[int]:
    """The line numbers where the rules of a rules file start.

    A rule is a heading, a top-level list item or a paragraph, with every
    indented line and code block under it, so a cut at one of these lines
    never splits a rule.
    """
    starts: list[int] = []
    fenced = False
    previous = ""
    for index, line in enumerate(lines):
        if FENCE.match(line):
            fenced = not fenced
        elif not fenced and line.strip() and not line[0].isspace() and (
            HEADING.match(line) or LIST_ITEM.match(line)
            or not previous.strip() or HEADING.match(previous)
        ):
            starts.append(index)
        previous = line
    return starts


def whole_rules(text: str, budget: int) -> str:
    """As many whole rules from the top of `text` as fit in `budget` characters.

    A heading is never kept without a rule under it, nor a paragraph without
    the list it leads into ("Step 1:" and no steps).
    """
    if len(text) <= budget:
        return text
    lines = text.splitlines()
    starts = rule_starts(lines)
    for index in range(len(starts) - 1, 0, -1):
        kept = "\n".join(lines[: starts[index]]).rstrip()
        before = lines[starts[index - 1]]
        lead_in = LIST_ITEM.match(lines[starts[index]]) and not (
            LIST_ITEM.match(before) or HEADING.match(before)
        )
        if len(kept) <= budget and not lead_in and not HEADING.match(kept.rsplit("\n", 1)[-1]):
            return kept
    return ""


def project_rules(root: Path) -> tuple[str, bool]:
    """The project's rules, as start_session returns them, and whether they
    were cut to fit the brief."""
    from hivemind.session_start import rules

    try:
        text = rules(root)
    except Exception:  # noqa: BLE001 - start_session cannot read them either
        return "", False
    if len(text) <= RULES_CHARS:
        return text, False
    kept = whole_rules(text, RULES_CHARS - len(RULES_CUT) - 2)
    return (f"{kept}\n\n{RULES_CUT}" if kept else RULES_CUT), True


def edit_check_off(root: Path) -> bool:
    """True when the edit hook will not show a file's history before an edit."""
    from hivemind.hook_config import enabled

    return not enabled("edit_lessons", root)


def purpose(root: Path) -> str:
    """The project's purpose from purpose.md, else from summary.md."""
    from hivemind.summary import extract_project_purpose, read_purpose

    memory = root / ".hivemind"
    try:
        found = read_purpose(root)
    except (OSError, ValueError):
        found = None
    found = found or extract_project_purpose(_read(memory / "summary.md"))
    return clip(found, PURPOSE_CHARS) if found else "Not written yet."


def _what_happened(event: Event) -> str:
    kind = _text(event, "type") or "event"
    issue = _issue_id(event)
    on = f" #{issue}" if issue else ""
    if kind == "issue":
        return f"opened{on or ' an issue'}"
    if kind == "attempt":
        outcome = _text(event, "outcome") or "an"
        return f"{outcome} attempt{' on' + on if on else ''}"
    if kind == "fix":
        return f"fixed{on}" if on else "fix"
    return kind


def from_claude_memory(event: Event) -> bool:
    """A note copied in from Claude Code's own memory (claude_memory.py).

    The brief leaves these out: Claude Code loads that memory's MEMORY.md
    into the same session itself, so the brief would say it twice.
    start_session keeps them (in summary.md), for the assistants that do not
    load Claude Code's memory.
    """
    from hivemind.claude_memory import MARKER_PREFIX

    return event.get("type") == "note" and _text(event, "notes").startswith(MARKER_PREFIX)


def left_off(events: list[Event], limit: int) -> list[str]:
    lines = []
    events = [event for event in events if not from_claude_memory(event)]
    for event in reversed(events[-limit:] if limit else []):
        date = _text(event, "timestamp")[:10]
        when = f"{date} " if date else ""
        lines.append(f"- {when}{_what_happened(event)}: {clip(_text(event, 'summary'))}")
    return lines or ["- Nothing recorded yet."]


def open_issues(events: list[Event], limit: int) -> list[str]:
    closed = {_text(e, "issue_id") for e in events if e.get("type") == "fix"}
    lessons: dict[str, int] = {}
    for event in events:
        if event.get("type") == "attempt" and _text(event, "outcome") in ("failed", "partial"):
            key = _text(event, "issue_id")
            lessons[key] = lessons.get(key, 0) + 1
    issues = [
        e for e in events
        if e.get("type") == "issue" and _text(e, "issue_id") not in closed
    ]
    issues.reverse()  # newest first
    lines = []
    for event in issues[:limit]:
        issue = _issue_id(event)
        tried = lessons.get(_text(event, "issue_id"), 0)
        note = f" ({tried} {'try' if tried == 1 else 'tries'} so far)" if tried else ""
        label = f"#{issue} " if issue else ""
        lines.append(f"- {label}{clip(_text(event, 'summary'))}{_where(event)}{note}")
    hidden = issues[limit:]
    if hidden:
        ids = [f"#{i}" for i in (_issue_id(e) for e in hidden) if i]
        shown = ", ".join(ids[:OVERFLOW_IDS]) + (", ..." if len(ids) > OVERFLOW_IDS else "")
        listed = f": {shown}" if shown else ""
        lines.append(f"- ...and {len(hidden)} more open{listed} (get_issue shows one)")
    return lines or ["- None open."]


def decisions(events: list[Event], limit: int) -> list[str]:
    retired = {_text(e, "supersedes") for e in events if e.get("supersedes")}
    live = [
        e for e in events
        if e.get("type") == "decision"
        and _text(e, "id") not in retired
        and not _text(e, "capture_source").startswith("git_")
    ]
    live.reverse()  # newest first
    lines = [f"- {clip(_text(e, 'summary'))}{_where(e)}" for e in live[:limit]]
    hidden = len(live) - limit
    if hidden > 0:
        lines.append(f"- ...and {hidden} earlier (search_events finds them)")
    return lines or ["- None recorded yet."]


def open_plan_items(root: Path) -> list[tuple[str, str]]:
    """(heading, item) for each open top-level item of the active plan sections."""
    from hivemind.session_start import current_plan

    items: list[tuple[str, str]] = []
    heading = ""
    for line in current_plan(_read(root / ".hivemind" / "plan.md")).splitlines():
        if line.startswith("## "):
            heading = line[3:].strip()
        elif PLAN_ITEM.match(line) and not PLAN_DONE.match(line):
            items.append((heading, clip(line, ITEM_CHARS)))
    return items


def plan_lines(items: list[tuple[str, str]], limit: int) -> list[str]:
    """The first `limit` plan items, under their headings."""
    lines: list[str] = []
    last = None
    for heading, item in items[:limit]:
        if heading and heading != last:
            lines.append(f"{heading}:")
            last = heading
        lines.append(item)
    hidden = len(items) - limit
    if hidden > 0:
        lines.append(f"- ...and {hidden} more in the plan (get_plan)")
    return lines or ["- Nothing planned yet."]


def setup_checklist(root: Path) -> str:
    from hivemind.session_start import setup_checklist as checklist

    try:
        return checklist(root)
    except Exception:  # noqa: BLE001 - a broken setup.json must not cost the brief
        return ""


def code_map_text(root: Path) -> str:
    """What the code map holds, from the map as last written (never built
    here: a session start must stay fast), and how to ask it."""
    try:
        from hivemind import code_map

        data = code_map.load(root)
    except Exception:  # noqa: BLE001 - the brief goes on without it
        data = None
    if not data:
        return f"{CODE_MAP} The map is built on the first question."
    return f"{code_map.summary_line(data)} {CODE_MAP}"


# ── the brief ───────────────────────────────────────────────────────────


def _render(name: str, fixed: dict[str, str], events: list[Event],
            plan: list[tuple[str, str]], limits: dict[str, int]) -> str:
    sections = [
        f"{HEADER.format(name=name)}\n{fixed['intro'].format(name=name)}",
        fixed["rules"],
        fixed["edit_check"],
        fixed["checklist"],
        f"## Purpose\n{fixed['purpose']}",
        f"## Code map\n{fixed['code_map']}",
        "## Where you left off\n" + "\n".join(left_off(events, limits["left_off"])),
        "## Open issues\n" + "\n".join(open_issues(events, limits["issues"])),
        "## Decisions\n" + "\n".join(decisions(events, limits["decisions"])),
        "## Next in the plan\n" + "\n".join(plan_lines(plan, limits["plan"])),
        fixed["footer"],
    ]
    return "\n\n".join(section for section in sections if section)


def build_brief(root: Path, name: str, limit: int = BRIEF_CHARS) -> str:
    """The brief for the project at `root`, at most `limit` characters.

    The rules come first and are never trimmed here (project_rules keeps them
    within RULES_CHARS); the memory sections give way, in TRIM_ORDER.
    """
    root = Path(root)
    events = read_events(root)
    plan = open_plan_items(root)
    rules, cut = project_rules(root)
    fixed = {
        "intro": INTRO_RULES_CUT if cut else INTRO,
        "rules": rules,
        "edit_check": EDIT_CHECK_OFF if edit_check_off(root) else "",
        "checklist": setup_checklist(root),
        "code_map": code_map_text(root),
        "purpose": purpose(root),
        # Whole rules say how to record; without them, the brief says it.
        "footer": FOOTER if rules and not cut else f"{RECORD_HINT} {FOOTER}",
    }
    limits = dict(LIMITS)
    text = _render(name, fixed, events, plan, limits)
    while len(text) > limit:
        section = next((s for s in TRIM_ORDER if limits[s] > 1), None)
        if section is None:
            break
        limits[section] -= 1
        text = _render(name, fixed, events, plan, limits)
    if len(text) > limit:
        text = text[: limit - 4].rsplit("\n", 1)[0] + "\n..."
    return text
