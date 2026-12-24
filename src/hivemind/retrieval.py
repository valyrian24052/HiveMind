"""Ranked search over one project's memory, for hm search and search_events.

How events are matched:
  keyword   every word of the query, in any order (SQLite FTS5, BM25), and
            anything that contains the query as typed, as search always did.
            Without FTS5 only the second: a scan of the log.
  semantic  similar wording: hashed n-gram vectors, cosine similarity.
  regex     a regular expression (hm search --regex).

How they are ranked: how well an event matches, times what kind of record it
is (open issues and current decisions above notes), times how recent it is.
In semantic mode similarity leads and the other two only settle near-ties.
Decisions a later decision superseded are left out unless asked for.

Only the project's own .hivemind/ is read: its log, and its index.
search_reply_across ranks several memories together (the scratch memory of
the sessions outside any project), each read the same way.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from hivemind import budget, search_index, semantic
from hivemind.models import Event, superseded_ids
from hivemind.storage import HiveMindError, read_events, require_mem_dir

MODES = ("keyword", "semantic")
# The start of search_events' reply when nothing matches; the Stop hook looks
# for it in the transcript (hook_events.MISSED).
NO_MATCH = "No events match"
NOTHING_IN_MEMORY = (
    "Memory has nothing on this yet. When you find the answer in the code or "
    "the files, record it with add_note (a decision with add_decision), so "
    "the next search finds it."
)

# What kind of record it is.
OPEN_ISSUE_WEIGHT = 1.6
DECISION_WEIGHT = 1.5
ATTEMPT_WEIGHTS = {"failed": 1.3, "partial": 1.15}
ATTEMPT_WEIGHT = 1.0
FIX_WEIGHT = 1.1
CLOSED_ISSUE_WEIGHT = 0.9
HYPOTHESIS_WEIGHT = 0.9
NOTE_WEIGHT = 0.8
SUPERSEDED_WEIGHT = 0.4  # only seen when asked for

# How recent: today 1.0, a month ago 0.75, long ago 0.5.
HALF_LIFE_DAYS = 30.0
RECENCY_FLOOR = 0.5
UNKNOWN_AGE = 0.75

# How well it matches. BM25 is scaled to 0..1 within one query; the query
# found as typed adds a bonus, by where it was found.
PHRASE_IN_SUMMARY = 0.5
PHRASE_IN_LOCATION = 0.4
PHRASE_IN_NOTES = 0.25
SUBSTRING_ONLY = 0.25
SEMANTIC_MIN = 0.1
# Semantic mode: kind and age count for this power of themselves, so a much
# closer match is never outranked by a weaker one that is a decision.
SEMANTIC_PRIOR_POWER = 0.25


@dataclass
class Hit:
    event: Event
    score: float
    superseded: bool = False
    source: str | None = None  # which memory, when several are searched


@dataclass
class Results:
    hits: list[Hit]  # best first
    hidden: int = 0  # superseded records left out
    mode: str = "keyword"


def type_weight(event: Event, closed: set[str], superseded: bool = False) -> float:
    if superseded:
        return SUPERSEDED_WEIGHT
    if event.type == "issue":
        return CLOSED_ISSUE_WEIGHT if event.issue_id in closed else OPEN_ISSUE_WEIGHT
    if event.type == "decision":
        return DECISION_WEIGHT
    if event.type == "attempt":
        return ATTEMPT_WEIGHTS.get(event.outcome or "", ATTEMPT_WEIGHT)
    if event.type == "fix":
        return FIX_WEIGHT
    if event.type == "hypothesis":
        return HYPOTHESIS_WEIGHT
    return NOTE_WEIGHT


def recency(event: Event, now: datetime) -> float:
    try:
        stamp = datetime.fromisoformat(event.timestamp.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return UNKNOWN_AGE
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    age = max(0.0, (now - stamp).total_seconds() / 86400)
    return RECENCY_FLOOR + (1 - RECENCY_FLOOR) * 0.5 ** (age / HALF_LIFE_DAYS)


def _flat(text: str) -> str:
    return " ".join(text.casefold().split())


def _phrase_bonus(event: Event, phrase: str) -> float:
    """The bonus for containing the query as typed (old search's match)."""
    if phrase in _flat(event.summary):
        return PHRASE_IN_SUMMARY
    if (event.location and phrase in _flat(event.location)) or any(
        phrase in _flat(path) for path in event.files
    ):
        return PHRASE_IN_LOCATION
    if event.notes and phrase in _flat(event.notes):
        return PHRASE_IN_NOTES
    return 0.0


def _index_hits(mem_dir: Path, events: list[Event], query: str) -> dict[int, float] | None:
    """FTS hits, checked against the log just read. None: scan instead."""
    hits = search_index.keyword_hits(mem_dir, query)
    if hits is None:
        return None
    if any(seq < len(events) and events[seq].id != eid for seq, (eid, _) in hits.items()):
        return None  # the log was rewritten while we read it
    # A row past the end is an event written after the log was read.
    return {seq: rel for seq, (_, rel) in hits.items() if seq < len(events)}


def keyword_relevance(mem_dir: Path, events: list[Event], query: str) -> dict[int, float]:
    scores: dict[int, float] = {}
    hits = _index_hits(mem_dir, events, query)
    if hits:
        top = max(hits.values())
        for seq, rel in hits.items():
            scores[seq] = rel / top if top > 0 else 1.0
    phrase = _flat(query)
    for seq, event in enumerate(events):
        bonus = _phrase_bonus(event, phrase)
        if bonus:
            scores[seq] = scores.get(seq, SUBSTRING_ONLY) + bonus
    return scores


def semantic_relevance(mem_dir: Path, events: list[Event], query: str) -> dict[int, float]:
    wanted = semantic.vectorize(query)
    if not wanted:
        return {}
    vectors = search_index.vectors_for(mem_dir, [semantic.event_text(e) for e in events])
    scores: dict[int, float] = {}
    for seq, vector in enumerate(vectors):
        similarity = semantic.cosine(wanted, vector)
        if similarity >= SEMANTIC_MIN:
            scores[seq] = similarity
    return scores


def regex_relevance(events: list[Event], query: str) -> dict[int, float] | None:
    """Events matching a regex; None when the pattern does not compile."""
    try:
        pattern = re.compile(query, re.IGNORECASE)
    except re.error:
        return None
    scores: dict[int, float] = {}
    for seq, event in enumerate(events):
        if pattern.search(event.summary):
            scores[seq] = 1.0
        elif (event.location and pattern.search(event.location)) or any(
            pattern.search(path) for path in event.files
        ):
            scores[seq] = 0.8
        elif event.notes and pattern.search(event.notes):
            scores[seq] = 0.5
    return scores


def rank(
    events: list[Event],
    relevance: dict[int, float],
    *,
    retired: set[str],
    include_superseded: bool = False,
    now: datetime | None = None,
    prior_power: float = 1.0,
) -> tuple[list[Hit], int]:
    """Hits best first, and how many superseded ones were left out."""
    now = now or datetime.now(timezone.utc)
    closed = {e.issue_id for e in events if e.type == "fix" and e.issue_id}
    scored: list[tuple[float, int, Hit]] = []
    hidden = 0
    for seq, rel in relevance.items():
        event = events[seq]
        old = event.id in retired
        if old and not include_superseded:
            hidden += 1
            continue
        prior = type_weight(event, closed, old) * recency(event, now)
        score = rel * prior ** prior_power
        scored.append((score, seq, Hit(event, score, old)))
    scored.sort(key=lambda item: (-item[0], -item[1]))  # a tie goes to the newer
    return [hit for _, _, hit in scored], hidden


def search(
    query: str,
    *,
    root: Path | None = None,
    mode: str = "keyword",
    regex: bool = False,
    include_superseded: bool = False,
    events: list[Event] | None = None,
    retired: set[str] | None = None,
    now: datetime | None = None,
) -> Results:
    """Search one project's memory. `events` and `retired` save a re-read."""
    mem_dir = require_mem_dir(root)
    if events is None:
        events = read_events(root)
    if retired is None:
        retired = superseded_ids(events)
    relevance = regex_relevance(events, query) if regex else None
    if relevance is None:  # not regex, or a pattern that does not compile
        if mode == "semantic":
            relevance = semantic_relevance(mem_dir, events, query)
        else:
            mode = "keyword"
            relevance = keyword_relevance(mem_dir, events, query)
    else:
        mode = "regex"
    hits, hidden = rank(
        events, relevance, retired=retired,
        include_superseded=include_superseded, now=now,
        prior_power=SEMANTIC_PRIOR_POWER if mode == "semantic" else 1.0,
    )
    return Results(hits, hidden, mode)


# ── the search_events reply ──────────────────────────────────────────────


def _left_out(hidden: int) -> str:
    return (
        f"{hidden} superseded record(s) left out; pass include_superseded=True "
        "to see them."
    )


def search_reply(
    root: Path,
    query: str,
    *,
    limit: int = 10,
    full: bool = False,
    mode: str = "keyword",
    include_superseded: bool = False,
    tokens: int = budget.SEARCH_TOKENS,
    record_hint: bool = False,
) -> str:
    """The text search_events returns: the best matches that fit `tokens`.

    `record_hint`: when nothing matches, also ask for the answer to be
    recorded once found (the conversation's own project only).
    """
    mode = (mode or "keyword").strip().lower()
    if mode not in MODES:
        return f"Unknown mode '{mode}'. Use 'keyword' or 'semantic'."
    results = search(query, root=root, mode=mode, include_superseded=include_superseded)
    return _reply(results, query, limit=limit, full=full, tokens=tokens, record_hint=record_hint)


def search_reply_across(
    sources: list[tuple[Path, str]],
    query: str,
    *,
    limit: int = 10,
    full: bool = False,
    mode: str = "keyword",
    include_superseded: bool = False,
    tokens: int = budget.SEARCH_TOKENS,
) -> str:
    """search_reply over several memories at once, given as (root, label):
    one ranking, and each match says which memory it came from. A memory
    removed while it is read is skipped."""
    mode = (mode or "keyword").strip().lower()
    if mode not in MODES:
        return f"Unknown mode '{mode}'. Use 'keyword' or 'semantic'."
    hits: list[Hit] = []
    hidden = 0
    for root, label in sources:
        try:
            found = search(query, root=root, mode=mode, include_superseded=include_superseded)
        except (HiveMindError, OSError):
            continue
        hidden += found.hidden
        hits.extend(replace(hit, source=label) for hit in found.hits)
    hits.sort(key=lambda hit: -hit.score)  # stable: a tie keeps the order given
    return _reply(Results(hits, hidden, mode), query, limit=limit, full=full, tokens=tokens)


def _reply(
    results: Results, query: str, *, limit: int, full: bool, tokens: int, record_hint: bool = False
) -> str:
    """The best hits as search_events shows them, fitted to `tokens`."""
    from hivemind.search import match_line

    mode = results.mode
    hidden = _left_out(results.hidden) if results.hidden else ""
    if not results.hits:
        tip = "Try mode='semantic' for similar wording." if mode == "keyword" else ""
        hint = NOTHING_IN_MEMORY if record_hint else ""
        return "\n".join(
            part for part in (f"{NO_MATCH} '{query}'.", tip, hidden, hint) if part
        )

    total = len(results.hits)
    candidates = results.hits[: max(1, limit)]
    retired = {hit.event.id for hit in candidates if hit.superseded}
    lines = [
        match_line(hit.event, query, retired, full)
        + (f' (from "{hit.source}")' if hit.source else "")
        for hit in candidates
    ]
    how = " (by meaning)" if results.mode == "semantic" else ""

    def header(shown: int) -> str:
        if shown == total:
            return f"Found {total} match(es) for '{query}'{how}, best first:"
        return f"Found {total} match(es) for '{query}'{how}; the best {shown} follow:"

    def over(count: int) -> str:
        return (
            f"{count} more did not fit in {tokens} tokens; narrow the query "
            "or raise tokens."
        )

    more = f"Raise limit (now {limit}) to see more."
    # Room for the lines once the longest header and footers are set aside.
    longest_header = len(header(0)) + len(str(total))
    footer = max(len(over(len(lines))), len(more))
    reserve = longest_header + footer + len(hidden) + 3  # three line breaks
    room = budget.budget_chars(tokens) - reserve
    ranked = list(enumerate(lines))
    kept, dropped = budget.fit(
        ranked,
        max(0, room) // budget.CHARS_PER_TOKEN,
        rank=lambda item: -item[0],
        text=lambda item: item[1],
        keep=lambda item: item[0] == 0,  # always the best one, clipped if need be
    )
    shown = [line for _, line in kept]
    if len(shown[0]) > room:
        shown[0] = shown[0][: max(80, room - 3)].rstrip() + "..."

    out = [header(len(shown)), *shown]
    if dropped:
        out.append(over(len(dropped)))
    elif total > len(shown):
        out.append(more)
    if hidden:
        out.append(hidden)
    return "\n".join(out)
