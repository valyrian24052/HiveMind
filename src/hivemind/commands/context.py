"""Context Budget Optimizer — generate token-budgeted project memory.

Produces optimally compressed context tailored to a token budget,
file focus area, and time window. Output is markdown suitable for
injection into AI agent prompts.

Usage:
    hm context                          # 2000 tokens, all files, 30d
    hm context --tokens 500             # compressed
    hm context --focus src/auth/        # file-specific
    hm context --recent 3d             # time window
    hm context --format json            # structured output
"""
from __future__ import annotations

import json
import subprocess
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

import typer

from hivemind.budget import estimate_tokens, fit
from hivemind.models import Event, location_to_file, superseded_ids
from hivemind.storage import (
    read_events,
    require_mem_dir,
    summary_path,
)


# Over budget, whole sections give way in this order: the purpose first,
# warnings last. Inside a section the lowest-scored line goes first.
SECTION_PRIORITY = {"warnings": 5, "decisions": 4, "fixes": 3, "gotchas": 2, "purpose": 1}
SECTION_TITLES = {
    "warnings": "### WARNINGS — Do Not Repeat",
    "decisions": "### Recent Decisions",
    "fixes": "### Relevant Fixes",
    "gotchas": "### File Gotchas",
    "purpose": "### Project Purpose",
}

# ── Scoring weights ──
TYPE_BASE_SCORES = {
    "attempt": 8,    # failed attempts are highest value
    "fix": 6,
    "decision": 5,
    "issue": 4,
    "note": 2,
    "hypothesis": 3,
}

OUTCOME_MULTIPLIERS = {
    "failed": 2.0,   # failed approaches are most valuable
    "worked": 0.8,
    "partial": 1.2,
    None: 1.0,
}


def _smart_truncate(text: str, limit: int) -> str:
    """Trim `text` to <= `limit` chars without slicing mid-word (L-022b).

    Prefers the last sentence boundary that fits, then word boundary, then
    falls back to a hard slice with an ellipsis to make truncation visible.
    """
    if text is None or len(text) <= limit:
        return text
    # Try sentence boundary first.
    head = text[:limit]
    for sep in (". ", "! ", "? "):
        idx = head.rfind(sep)
        if idx >= max(40, limit // 2):
            return head[: idx + 1] + " …"
    # Fall back to word boundary.
    idx = head.rfind(" ")
    if idx >= max(20, limit // 3):
        return head[:idx].rstrip(",;:—-") + " …"
    return head.rstrip() + "…"


def _is_backfill_event(event: Event) -> bool:
    """True for synthetic events created by `hm init --backfill` (L-022a).

    These events tag every tracked file with the same commit message and
    pollute the File Gotchas section of `hm wrap` with one identical
    entry per file. Filter them out so File Gotchas reflect real, logged
    per-file signal (or stay empty, which is honest).
    """
    notes = (event.notes or "").lower()
    if notes.startswith("auto-backfilled") or "auto-backfilled" in notes:
        return True
    if event.files and len(event.files) > 5 and event.type == "note":
        return True
    return False


def generate_context(
    events: list[Event],
    token_budget: int = 2000,
    focus: str | None = None,
    recent_days: int = 30,
    root: Path | None = None,
) -> dict[str, Any]:
    """Generate compressed context within a token budget.

    Returns dict with 'markdown', 'tokens_used', 'compression_level', etc.
    The markdown stays within `token_budget` (about four characters a token).
    """
    root_path = root or Path.cwd()
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=recent_days)

    # ── Gather context signals ──
    git_files = _get_git_status_files(root_path)

    # ── Score and filter events ──
    # Retired decisions are dropped. summary.md has always filtered these, but
    # this block did not — so a model could correctly call add_decision(...,
    # supersedes=...), see summary.md show one decision, and still be handed
    # both here with equal timestamps and no way to tell which is current.
    # That is the exact failure superseding exists to prevent, on the surface
    # agents actually read. The log keeps both; only the live view filters.
    retired = superseded_ids(events)
    scored: list[tuple[float, Event]] = []
    for event in events:
        if event.id in retired:
            continue
        score = _score_event(event, now, cutoff, focus, git_files)
        if score > 0:
            scored.append((score, event))

    # Sort by score descending
    scored.sort(key=lambda x: x[0], reverse=True)

    # ── Determine compression level ──
    if token_budget >= 4000:
        level = "full"
    elif token_budget >= 1000:
        level = "compressed"
    elif token_budget >= 200:
        level = "ultra"
    else:
        level = "emergency"

    # ── Build sections ──
    # Every candidate line carries a rank; budget.fit drops the lowest-ranked
    # until the whole block fits token_budget (warnings included, which used
    # to be added whatever the budget).
    candidates: dict[str, list[tuple[float, str]]] = {
        "warnings": _build_warnings(scored, level),
        "decisions": _build_decisions(scored, level),
        "fixes": _build_fixes(scored, level),
        "gotchas": _build_file_gotchas(scored, focus, level),
        "purpose": (
            _build_purpose(root_path)
            if level in ("full", "compressed") else []
        ),
    }
    header = f"## HiveMind context (budget: {token_budget} tokens)\n"
    markdown = _fit_sections(header, candidates, token_budget)
    tokens_used = estimate_tokens(markdown)

    return {
        "markdown": markdown,
        "tokens_used": tokens_used,
        "token_budget": token_budget,
        "compression_level": level,
        "events_scored": len(scored),
        "events_total": len(events),
        "focus": focus,
        "recent_days": recent_days,
    }


def _score_event(
    event: Event,
    now: datetime,
    cutoff: datetime,
    focus: str | None,
    git_files: list[str],
) -> float:
    """Score an event for context relevance."""
    # Parse timestamp
    try:
        ts = datetime.fromisoformat(event.timestamp.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        ts = now - timedelta(days=15)  # middle-of-range fallback

    # Skip events before cutoff
    if ts < cutoff:
        # Still include unresolved failures even if old
        if not (event.type == "attempt" and event.outcome == "failed"):
            return 0.0

    # Base score by type
    base = TYPE_BASE_SCORES.get(event.type, 1)

    # Outcome multiplier
    outcome_mult = OUTCOME_MULTIPLIERS.get(event.outcome, 1.0)

    # Recency decay
    age_days = (now - ts).total_seconds() / 86400
    if age_days <= 1:
        recency = 1.0
    elif age_days <= 7:
        recency = 0.8
    elif age_days <= 30:
        recency = 0.5
    else:
        recency = 0.2

    # File relevance
    event_files = set(event.files or [])
    if event.location and ":" in event.location:
        event_files.add(location_to_file(event.location) or event.location)

    file_relevance = 0.3  # base relevance
    if focus:
        for f in event_files:
            if f.startswith(focus) or focus in f:
                file_relevance = 1.0
                break
            # Same directory
            if "/" in f and "/" in focus:
                if f.rsplit("/", 1)[0] == focus.rstrip("/"):
                    file_relevance = 0.7
                    break

    # Git status boost (files currently being worked on)
    if git_files:
        for f in event_files:
            if f in git_files:
                file_relevance = max(file_relevance, 0.9)
                break

    # Unresolved boost
    resolution_boost = 1.5 if (event.type == "attempt" and event.outcome == "failed") else 1.0

    return base * outcome_mult * recency * file_relevance * resolution_boost


def _fit_sections(
    header: str, candidates: dict[str, list[tuple[float, str]]], token_budget: int
) -> str:
    """Render the sections, dropping the lowest-ranked lines to fit the budget.

    A line's rank is its section's priority first, then its event score, so
    over budget the purpose goes first and the warnings last. A
    section whose lines all went loses its title too.
    """
    items: list[tuple[str, float, str]] = [("header", float("inf"), header)]
    for section, lines in candidates.items():
        if lines:
            items.append((section, float("inf"), SECTION_TITLES[section]))
            items.extend(
                (section, SECTION_PRIORITY[section] * 1000 + score, line)
                for score, line in lines
            )
    room = token_budget
    while True:
        kept, _ = fit(
            items,
            room,
            rank=lambda item: item[1],
            text=lambda item: item[2],
            keep=lambda item: item[1] == float("inf"),
        )
        blocks = [header]
        for section in candidates:
            lines = [text for name, rank, text in kept if name == section and rank != float("inf")]
            if lines:
                blocks.append(SECTION_TITLES[section] + "\n" + "\n".join(lines) + "\n")
        markdown = "\n".join(blocks)
        over = estimate_tokens(markdown) - token_budget
        if over <= 0 or room <= 0:  # the blank lines between sections add a little
            return markdown
        room -= over


def _build_warnings(
    scored: list[tuple[float, Event]], level: str
) -> list[tuple[float, str]]:
    """WARNINGS lines — failed approaches — as (score, line)."""
    warnings: list[tuple[float, str]] = []
    for score, event in scored:
        if event.type == "attempt" and event.outcome == "failed":
            summary = event.summary
            if level == "emergency":
                summary = _smart_truncate(summary, 60)
            elif level == "ultra":
                summary = _smart_truncate(summary, 100)
            loc = f" [{event.location}]" if event.location and level != "emergency" else ""
            age = _age_label(event.timestamp)
            warnings.append((score, f"- FAILED: {summary}{loc} ({age})"))
            if len(warnings) >= (3 if level in ("ultra", "emergency") else 8):
                break
    return warnings


def _build_decisions(
    scored: list[tuple[float, Event]], level: str
) -> list[tuple[float, str]]:
    """Recent decision lines as (score, line)."""
    decisions: list[tuple[float, str]] = []
    limit = 3 if level in ("ultra", "emergency") else 6
    for score, event in scored:
        if event.type == "decision":
            summary = event.summary
            if level == "ultra":
                summary = _smart_truncate(summary, 80)
            decisions.append((score, f"- {summary} ({_age_label(event.timestamp)})"))
            if len(decisions) >= limit:
                break
    return decisions


def _build_fixes(
    scored: list[tuple[float, Event]], level: str
) -> list[tuple[float, str]]:
    """Fix lines as (score, line)."""
    fixes: list[tuple[float, str]] = []
    limit = 3 if level in ("ultra", "emergency") else 6
    for score, event in scored:
        if event.type == "fix":
            summary = event.summary
            if level == "ultra":
                summary = _smart_truncate(summary, 80)
            files_str = ""
            if event.files and level in ("full", "compressed"):
                files_str = "\n  Files: " + ", ".join(event.files[:3])
            fixes.append(
                (score, f"- Fixed: {summary} ({_age_label(event.timestamp)}){files_str}")
            )
            if len(fixes) >= limit:
                break
    return fixes


def _build_file_gotchas(
    scored: list[tuple[float, Event]],
    focus: str | None,
    level: str,
) -> list[tuple[float, str]]:
    """File-specific gotcha lines as (score, line): busiest files first."""
    if level == "emergency":
        return []

    file_events: dict[str, list[tuple[float, str]]] = defaultdict(list)
    for score, event in scored:
        if _is_backfill_event(event):
            continue  # L-022a: don't pollute File Gotchas with backfill noise
        event_files = list(event.files or [])
        if event.location and ":" in event.location:
            event_files.append(location_to_file(event.location) or event.location)
        for f in event_files:
            if focus and not (f.startswith(focus) or focus in f):
                continue
            label = event.type.upper()
            if event.outcome:
                label += f" ({event.outcome})"
            file_events[f].append((score, f"{label}: {_smart_truncate(event.summary, 60)}"))

    busiest = sorted(file_events.items(), key=lambda x: -len(x[1]))[:5]
    return [(notes[0][0], f"- `{f}`: {notes[0][1]}") for f, notes in busiest]


def _build_purpose(root: Path) -> list[tuple[float, str]]:
    """The first paragraph of purpose.md, as one (score, line); ranks below
    any event."""
    from hivemind.summary import read_purpose

    found = read_purpose(root)
    if not found:
        return []
    first = " ".join(found.split("\n\n")[0].split())
    return [(1.0, _smart_truncate(first, 400))]


def _get_git_status_files(root: Path) -> list[str]:
    """Get files from git status (currently modified/staged)."""
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain", "--no-renames"],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
            stdin=subprocess.DEVNULL,
        )
        files = []
        for line in result.stdout.strip().split("\n"):
            if line.strip():
                # porcelain format: XY filename
                files.append(line[3:].strip())
        return files
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return []


def _age_label(timestamp: str) -> str:
    """Convert timestamp to human-readable age."""
    try:
        ts = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        delta = now - ts
        days = delta.days
        if days == 0:
            hours = delta.seconds // 3600
            if hours == 0:
                return "just now"
            return f"{hours}h ago"
        elif days == 1:
            return "yesterday"
        elif days < 7:
            return f"{days}d ago"
        elif days < 30:
            weeks = days // 7
            return f"{weeks}w ago"
        else:
            months = days // 30
            return f"{months}mo ago"
    except (ValueError, AttributeError):
        return "unknown"


def run(
    tokens: int = 2000,
    focus: str | None = None,
    recent: str | None = None,
    fmt: str = "md",
    root: Path | None = None,
) -> None:
    """Generate and print context within token budget."""
    require_mem_dir(root)
    events = read_events(root)

    # Parse --recent
    recent_days = 30
    if recent:
        recent = recent.strip().lower()
        if recent.endswith("d"):
            recent_days = int(recent[:-1])
        elif recent.endswith("w"):
            recent_days = int(recent[:-1]) * 7
        elif recent.endswith("m"):
            recent_days = int(recent[:-1]) * 30
        else:
            recent_days = int(recent)

    result = generate_context(
        events,
        token_budget=tokens,
        focus=focus,
        recent_days=recent_days,
        root=root,
    )

    if fmt == "json":
        # Include markdown as a field in JSON
        typer.echo(json.dumps(result, indent=2))
    else:
        typer.echo(result["markdown"])
