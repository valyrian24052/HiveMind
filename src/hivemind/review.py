"""Memory review: what makes a project's memory noisy, and how to tidy it.

`hm review` and the `review_memory` MCP tool. Everything here is local and
read-only: no model, no network, no writes. The user's own assistant does the
judging. This module hands it a short list, and each item names the event ids
involved and the call that resolves it with the tools that already exist:

- add_decision(summary, supersedes=<id>) retires a decision,
- record_fix(summary, issue_id=<id>) closes an issue,
- `hm forget <id>` removes an entry.

What it looks for:

- Repeats: notes and decisions that say the same thing, and open issues that
  describe the same problem. Each text is normalised (case, punctuation and
  spacing removed), cut into overlapping 5-character shingles, and compared by
  Jaccard similarity: the shingles two texts share over all their shingles.
  Their keyword sets are compared the same way, which catches the same point
  made in other words.
- Possible conflicts: live decisions about the same file or place, or with a
  strong overlap of their rarer keywords. They may give two answers to one
  question, which is what `supersedes` exists to prevent.
- Out of date: open issues with no activity for STALE_DAYS days, and entries
  that point at a file that no longer exists.
- Summary too long: summary.md sections that no longer fit their budget, so
  entries are left out of what every session reads at start.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from hivemind.models import Event, location_to_file, superseded_ids
from hivemind.storage import read_events, require_mem_dir

# Repeats: Jaccard similarity of shingles at or above this. Shingles miss the
# same point made in other words ("bcrypt truncates passwords over 72 bytes"
# recorded twice), so keyword sets that are this alike, sharing at least
# KEYWORD_REPEAT_SHARED words, count too.
REPEAT_THRESHOLD = 0.6
SHINGLE_SIZE = 5
KEYWORD_REPEAT_THRESHOLD = 0.7
KEYWORD_REPEAT_SHARED = 3
# Possible conflicts: overlap of keywords, each weighted by how rare it is in
# the project's decisions, at or above this, with at least
# MIN_SHARED_KEYWORDS in common. Lower when one of the two says it changes
# something ("instead of", "no longer", "switch to").
CONFLICT_THRESHOLD = 0.4
CHANGE_THRESHOLD = 0.3
MIN_SHARED_KEYWORDS = 2
# Out of date: an open issue with no activity for this many days.
STALE_DAYS = 30

QUOTE_CHARS = 90
LISTED = 6  # entries quoted per item
KIND_ORDER = ("conflict", "repeat", "stale", "size")
KIND_TITLES = {
    "conflict": "Possible conflicts",
    "repeat": "Repeats",
    "stale": "Out of date",
    "size": "Summary too long",
}
KIND_COUNTS = {
    "conflict": ("possible conflict", "possible conflicts"),
    "repeat": ("repeat", "repeats"),
    "stale": ("out of date", "out of date"),
    "size": ("summary section too long", "summary sections too long"),
}
MAX_PER_KIND = {"conflict": 6, "repeat": 8, "stale": 8, "size": 3}

_TOKEN = re.compile(r"[^\W_]+")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_NEGATION = re.compile(r"\b(?:not|no|never|without|don t|dont|doesn t)\b")
_CHANGE = re.compile(
    r"\b(?:instead|no longer|not|never|don t|stop|stopped|switch|switched|"
    r"replace|replaced|replaces|rather than|drop|dropped|remove|removed|"
    r"deprecate|deprecated|avoid|revert|reverted|move|moved|migrate|migrated)\b"
)
_STOPWORDS = frozenset(
    """
    a about after all also am an and any are as at be been before being both
    but by can could did do does doing done each either every few for from get
    gets got had has have having he her here his how i if in into is it its
    just keep kept let like made make many may me might more most much must my
    need needs new no nor not now of off on once one only or other our out over
    own same shall she should so some such than that the their them then there
    these they this those through to too two under until up upon us use used
    uses using very via was way we were what when where which while who why
    will with would yet you your instead always never
    """.split()
)


@dataclass
class Finding:
    """One thing to tidy, with the call that does it."""

    kind: str  # conflict | repeat | stale | size
    headline: str
    entries: list[str] = field(default_factory=list)
    agent_action: str = ""
    person_action: str = ""
    ids: list[str] = field(default_factory=list)
    weight: float = 0.0  # strongest first, within a kind
    # For the dashboard, which ticks the suggestion for the person: the entry
    # to keep, and the ones the action names (to remove, or issues to close).
    keep: str = ""
    act: list[str] = field(default_factory=list)


# ── text ────────────────────────────────────────────────────────────────


def normalize(text: str) -> str:
    """Lower case, letters and digits only, single spaces."""
    return " ".join(_TOKEN.findall(text.casefold()))


def shingles(text: str, size: int = SHINGLE_SIZE) -> frozenset[str]:
    """The overlapping `size`-character pieces of the normalised text."""
    flat = normalize(text)
    if len(flat) <= size:
        return frozenset([flat]) if flat else frozenset()
    return frozenset(flat[i : i + size] for i in range(len(flat) - size + 1))


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    """Shared pieces over all pieces: 1.0 for the same text, 0.0 for nothing shared."""
    if not a or not b:
        return 0.0
    shared = len(a & b)
    return shared / (len(a) + len(b) - shared)


def similar_pairs(
    sets: list[frozenset[str]], threshold: float
) -> list[tuple[int, int, float]]:
    """Every pair (i, j, similarity), i < j, whose Jaccard is at least `threshold`.

    Prefix filtering (Bayardo, Ma and Srikant, "Scaling up all pairs
    similarity search", 2007): with every set's pieces in one global order,
    rarest first, two sets this similar share a piece among the first
    |x| - ceil(threshold * |x|) + 1 of each. Only those prefixes are indexed,
    so each entry is compared with a handful of candidates, not every entry.
    """
    frequency = Counter(piece for pieces in sets for piece in pieces)
    index: dict[str, list[int]] = defaultdict(list)
    found: list[tuple[int, int, float]] = []
    for j, pieces in enumerate(sets):
        if not pieces:
            continue
        ordered = sorted(pieces, key=lambda piece: (frequency[piece], piece))
        prefix = ordered[: len(ordered) - math.ceil(threshold * len(ordered) - 1e-9) + 1]
        candidates: set[int] = set()
        for piece in prefix:
            candidates.update(index[piece])
        for i in sorted(candidates):
            small, large = sorted((len(sets[i]), len(pieces)))
            if small < threshold * large - 1e-9:
                continue  # too different in length to reach the threshold
            similarity = jaccard(sets[i], pieces)
            if similarity >= threshold:
                found.append((i, j, similarity))
        for piece in prefix:
            index[piece].append(j)
    return found


def _singular(word: str) -> str:
    if len(word) > 4 and word.endswith(("sses", "shes", "xes", "zes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def keyword_forms(text: str) -> dict[str, str]:
    """{folded keyword: the word as written} for the words that carry meaning."""
    found: dict[str, str] = {}
    for word in normalize(text).split():
        if word in _STOPWORDS or (len(word) < 3 and not word.isdigit()):
            continue
        found.setdefault(_singular(word), word)
    return found


def keywords(text: str) -> frozenset[str]:
    """The words that carry meaning: no stop words, plurals folded."""
    return frozenset(keyword_forms(text))


def alike_pairs(texts: list[str], records: list[bool] | None = None) -> dict[tuple[int, int], float]:
    """{(i, j): how alike} for texts that say the same thing, i < j.

    Two commit records must match word for word: "add login page" and "add
    logout page" are two commits, not one point made twice.
    """
    records = records or [False] * len(texts)
    found: dict[tuple[int, int], float] = {}
    for i, j, similarity in similar_pairs([shingles(t) for t in texts], REPEAT_THRESHOLD):
        found[(i, j)] = similarity
    words = [keywords(t) for t in texts]
    for i, j, similarity in similar_pairs(words, KEYWORD_REPEAT_THRESHOLD):
        if len(words[i] & words[j]) >= KEYWORD_REPEAT_SHARED:
            found[(i, j)] = max(found.get((i, j), 0.0), similarity)
    return {
        pair: similarity
        for pair, similarity in found.items()
        if not (records[pair[0]] and records[pair[1]])
        or normalize(texts[pair[0]]) == normalize(texts[pair[1]])
    }


def _numbers_differ(a: str, b: str) -> str:
    """"12 / 14" when each text has a number the other lacks, else "".

    One text adding a number ("bcrypt v4 ...") is more detail, not a change.
    """
    numbers_a, numbers_b = set(_NUMBER.findall(a)), set(_NUMBER.findall(b))
    if numbers_a - numbers_b and numbers_b - numbers_a:
        return f"{', '.join(sorted(numbers_a - numbers_b))} / {', '.join(sorted(numbers_b - numbers_a))}"
    return ""


def _differs(a: str, b: str) -> str:
    """Why two texts that read alike may still disagree, or ""."""
    numbers = _numbers_differ(a, b)
    if numbers:
        return f"their numbers differ ({numbers})"
    if bool(_NEGATION.search(normalize(a))) != bool(_NEGATION.search(normalize(b))):
        return "only one of them says 'not'"
    return ""


def _quote(text: str) -> str:
    flat = " ".join(text.split()).replace('"', "'")
    if len(flat) <= QUOTE_CHARS:
        return flat
    head = flat[: QUOTE_CHARS - 3]
    cut = head.rfind(" ")
    return (head[:cut] if cut > QUOTE_CHARS // 2 else head).rstrip(" ,;:") + "..."


def _entry(event: Event) -> str:
    label = f"issue #{event.issue_id}" if event.type == "issue" else f"{event.type} {event.id}"
    return f'{label} ({event.timestamp[:10]}) "{_quote(event.summary)}"'


def _plural(count: int, one: str, many: str | None = None) -> str:
    return f"{count} {one if count == 1 else (many or one + 's')}"


def _listed(entries: list[str], limit: int = LISTED) -> list[str]:
    if len(entries) <= limit:
        return entries
    return [*entries[:limit], f"...and {len(entries) - limit} more"]


# ── the log ─────────────────────────────────────────────────────────────


def _when(event: Event) -> datetime | None:
    try:
        moment = datetime.fromisoformat(event.timestamp.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _is_record(event: Event) -> bool:
    """A commit record (git hook or backfill), not something a person wrote."""
    return event.auto_captured or (event.notes or "").startswith("Auto-backfilled")


@dataclass
class _Log:
    events: list[Event]
    root: Path
    now: datetime
    retired: set[str]
    position: dict[str, int]

    def live(self, *types: str) -> list[Event]:
        return [e for e in self.events if e.type in types and e.id not in self.retired]


def _open_issues(events: list[Event]) -> list[tuple[str, Event, list[Event]]]:
    """(issue id, issue event, all its events) for each open issue, oldest first."""
    from hivemind.summary import group_issue_events

    closed = {e.issue_id for e in events if e.type == "fix" and e.issue_id}
    found = []
    for issue_id, group in group_issue_events(events).items():
        issue = next((e for e in group if e.type == "issue"), None)
        if issue is not None and issue_id not in closed:
            found.append((issue_id, issue, group))
    return found


def _clusters(count: int, edges: list[tuple[int, int, float]]) -> list[tuple[list[int], float]]:
    """Groups joined by `edges`, with the lowest similarity inside each group."""
    parent = list(range(count))

    def top(node: int) -> int:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for i, j, _ in edges:
        parent[top(j)] = top(i)
    members: dict[int, list[int]] = defaultdict(list)
    for node in range(count):
        members[top(node)].append(node)
    lowest: dict[int, float] = {}
    for i, _, similarity in edges:
        group = top(i)
        lowest[group] = min(lowest.get(group, 1.0), similarity)
    return [(nodes, lowest[group]) for group, nodes in members.items() if len(nodes) > 1]


def _alike(similarity: float) -> str:
    return "identical" if similarity >= 0.995 else f"{round(similarity * 100)}% alike"


# ── repeats ─────────────────────────────────────────────────────────────


def _repeats(log: _Log) -> tuple[list[Finding], list[tuple[Event, Event, float, str]], set[str]]:
    """Repeated notes and decisions.

    Returns the findings, the decision pairs that read alike but differ in a
    number or a "not" (those may disagree, so they are conflicts), and the
    ids the findings suggest removing.
    """
    entries = log.live("decision", "note")
    edges = []
    near: list[tuple[Event, Event, float, str]] = []
    pairs = alike_pairs([e.summary for e in entries], [_is_record(e) for e in entries])
    for (i, j), similarity in sorted(pairs.items()):
        older, newer = entries[i], entries[j]
        why = _differs(older.summary, newer.summary)
        if why and older.type == newer.type == "decision":
            near.append((older, newer, similarity, why))
        elif not _numbers_differ(older.summary, newer.summary):
            # Notes that differ only in a number ("port 8080 for the api",
            # "port 8081 for admin") are usually two facts: chaining them
            # would suggest removing all but one.
            edges.append((i, j, similarity))

    findings, removed = [], set()
    for nodes, similarity in _clusters(len(entries), edges):
        members = [entries[node] for node in nodes]
        finding, gone = _repeat_finding(members, similarity, log)
        if finding is not None:
            findings.append(finding)
            removed.update(gone)
    findings.sort(key=lambda f: -f.weight)
    return findings, near, removed


def _repeat_finding(
    members: list[Event], similarity: float, log: _Log
) -> tuple[Finding | None, list[str]]:
    # Kept: a decision over a note; an entry that retires another (removing
    # it would bring the retired one back); a person's entry over a commit
    # record; then the newest.
    keeper = max(
        members,
        key=lambda e: (e.type == "decision", bool(e.supersedes), not _is_record(e), log.position[e.id]),
    )
    removable = [e for e in members if e is not keeper and not e.supersedes]
    if not removable:
        return None, []
    kinds = Counter(e.type for e in members)
    if kinds["note"] == 1 and kinds["decision"] == 1:
        headline = "A note repeats a decision"
    elif len(kinds) == 1:
        headline = f"{_plural(len(members), next(iter(kinds)))} say the same thing"
    else:
        headline = (
            f"{len(members)} entries say the same thing "
            f"({_plural(kinds['decision'], 'decision')}, {_plural(kinds['note'], 'note')})"
        )
    headline += f" ({_alike(similarity)})"
    why = next((w for e in removable if (w := _differs(e.summary, keeper.summary))), "")
    if why:
        headline += f", but {why}"
    others = "others" if len(removable) > 1 else "other"
    forget = "; ".join(f"hm forget {e.id}" for e in removable)
    action = f"Keep {keeper.id}; remove the {others}: {forget}"
    if why:
        action = f"Check which is right first. {action}"
    finding = Finding(
        "repeat", headline + ":",
        entries=_listed([_entry(e) for e in members]),
        agent_action=action, person_action=action,
        ids=[e.id for e in members],
        weight=len(members) + similarity,
        keep=keeper.id, act=[e.id for e in removable],
    )
    return finding, [e.id for e in removable]


def _issue_repeats(log: _Log, open_issues: list[tuple[str, Event, list[Event]]]) -> list[Finding]:
    """Open issues that describe the same problem."""
    edges = [
        (i, j, similarity)
        for (i, j), similarity in sorted(alike_pairs([issue.summary for _, issue, _ in open_issues]).items())
        # "crash on page 2" and "crash on page 3" are two problems.
        if not _numbers_differ(open_issues[i][1].summary, open_issues[j][1].summary)
    ]
    findings = []
    for nodes, similarity in _clusters(len(open_issues), edges):
        members = [open_issues[node] for node in nodes]
        # Kept: the one with the most attempts on record, then the oldest.
        keeper = max(
            members,
            key=lambda m: (sum(e.type == "attempt" for e in m[2]), -log.position[m[1].id]),
        )
        others = [m for m in members if m is not keeper]
        kept = keeper[0]
        agent = "; ".join(f'record_fix("Duplicate of #{kept}", issue_id="{m[0]}")' for m in others)
        person = "; ".join(f'hm fix "Duplicate of #{kept}" --issue {m[0]}' for m in others)
        word = "others" if len(others) > 1 else "other"
        findings.append(Finding(
            "repeat",
            f"{len(members)} open issues describe the same problem ({_alike(similarity)}):",
            entries=_listed([_entry(issue) for _, issue, _ in members]),
            agent_action=f"Keep #{kept}; close the {word}: {agent}",
            person_action=f"Keep #{kept}; close the {word}: {person}",
            ids=[m[0] for m in members],
            weight=len(members) + similarity,
            keep=kept, act=[m[0] for m in others],
        ))
    return findings


# ── possible conflicts ──────────────────────────────────────────────────


def _conflicts(
    log: _Log, near: list[tuple[Event, Event, float, str]], removed: set[str]
) -> list[Finding]:
    """Live decisions that may give two answers to one question.

    Commit records are left out: two refactor commits on one file do not
    disagree. So are decisions a repeat already suggests removing.
    """
    from hivemind.staleness import is_memory_path, project_relative, root_posix_of

    decisions = [e for e in log.live("decision") if not e.auto_captured and e.id not in removed]
    root_posix = root_posix_of(log.root)

    def place(event: Event) -> str | None:
        location = " ".join((event.location or "").split())
        if not location:
            return None
        file_part = location_to_file(location)
        if file_part is None:
            return normalize(location) or None
        if is_memory_path(file_part, log.root, root_posix=root_posix):
            return None
        return project_relative(file_part, log.root, root_posix=root_posix).rstrip("/").casefold()

    places = {e.id: place(e) for e in decisions}
    findings: list[Finding] = []
    reported: set[frozenset[str]] = set()

    by_place: dict[str, list[Event]] = defaultdict(list)
    for event in decisions:
        if places[event.id]:
            by_place[places[event.id]].append(event)
    for members in by_place.values():
        if len(members) < 2:
            continue
        where = _quote(" ".join((members[0].location or "").split()))
        findings.append(_conflict_finding(
            members, f"{len(members)} decisions about {where} may disagree:", weight=1.0,
        ))
        reported.update(frozenset((a.id, b.id)) for a in members for b in members if a is not b)

    live = {e.id for e in decisions}
    for older, newer, similarity, why in near:
        pair = frozenset((older.id, newer.id))
        if pair <= live and pair not in reported:
            reported.add(pair)
            findings.append(_conflict_finding(
                [older, newer], f"2 decisions read alike, but {why}:", weight=1.0 + similarity,
            ))

    findings.extend(_keyword_conflicts(decisions, reported))
    findings.sort(key=lambda f: -f.weight)
    return findings


def _keyword_conflicts(decisions: list[Event], reported: set[frozenset[str]]) -> list[Finding]:
    words = [keywords(e.summary) for e in decisions]
    frequency = Counter(word for found in words for word in found)
    rarity = {word: math.log(1 + len(decisions) / count) for word, count in frequency.items()}
    changes = [bool(_CHANGE.search(normalize(e.summary))) for e in decisions]
    index: dict[str, list[int]] = defaultdict(list)
    findings = []
    for j, found in enumerate(words):
        shared_counts: Counter[int] = Counter()
        for word in found:
            for i in index[word]:
                shared_counts[i] += 1
            index[word].append(j)
        for i, shared in shared_counts.items():
            pair = frozenset((decisions[i].id, decisions[j].id))
            if shared < MIN_SHARED_KEYWORDS or pair in reported:
                continue
            common = words[i] & found
            score = sum(rarity[w] for w in common) / sum(rarity[w] for w in words[i] | found)
            threshold = CHANGE_THRESHOLD if changes[i] or changes[j] else CONFLICT_THRESHOLD
            if score < threshold:
                continue
            reported.add(pair)
            forms = {**keyword_forms(decisions[j].summary), **keyword_forms(decisions[i].summary)}
            top = ", ".join(forms[w] for w in sorted(common, key=lambda w: (-rarity[w], w))[:4])
            findings.append(_conflict_finding(
                [decisions[i], decisions[j]],
                f"2 decisions may disagree (both about: {top}):", weight=score,
            ))
    return findings


def _conflict_finding(members: list[Event], headline: str, weight: float) -> Finding:
    if len(members) == 2:
        older = members[0].id
        agent = (
            f'If the newer one replaces the older, retire the older: '
            f'add_decision("<the rule that holds now>", supersedes="{older}"). '
            "If both hold, leave them."
        )
        person = (
            f'If the newer one replaces the older: hm decision "<the rule that holds now>" '
            f"--supersedes {older}. If both hold, leave them."
        )
    else:
        agent = (
            'If one replaces another, retire it: add_decision("<the rule that holds now>", '
            'supersedes="<its id>"). If they all hold, leave them.'
        )
        person = (
            'If one replaces another: hm decision "<the rule that holds now>" '
            "--supersedes <its id>. If they all hold, leave them."
        )
    return Finding(
        "conflict", headline,
        entries=_listed([_entry(e) for e in members]),
        agent_action=agent, person_action=person,
        ids=[e.id for e in members], weight=weight,
    )


# ── out of date ─────────────────────────────────────────────────────────


def _untouched_issues(log: _Log, open_issues: list[tuple[str, Event, list[Event]]]) -> list[Finding]:
    quiet = []
    for issue_id, issue, group in open_issues:
        times = [moment for moment in (_when(e) for e in group) if moment]
        if not times:
            continue
        days = (log.now - max(times)).days
        if days >= STALE_DAYS:
            quiet.append((days, issue_id, issue))
    if not quiet:
        return []
    quiet.sort(key=lambda item: (-item[0], item[1]))
    if len(quiet) == 1:
        days, issue_id, _ = quiet[0]
        headline = f"Open issue #{issue_id} has had no activity for {days} days:"
        target = issue_id
    else:
        headline = f"{len(quiet)} open issues have had no activity for {STALE_DAYS} days or more:"
        target = "<id>"
    entries = [f'#{issue_id}, quiet for {days} days: "{_quote(issue.summary)}"' for days, issue_id, issue in quiet]
    return [Finding(
        "stale", headline,
        entries=_listed(entries),
        agent_action=(
            "Close what is fixed or no longer matters: record_fix(\"<what fixed it, or why it "
            f'no longer applies>", issue_id="{target}"). Leave the rest open.'
        ),
        person_action=(
            f'Close what is fixed or no longer matters: hm fix "<what fixed it>" --issue {target}. '
            "Leave the rest open."
        ),
        ids=[issue_id for _, issue_id, _ in quiet],
        weight=2.0,
    )]


def _missing_files(log: _Log, open_issues: list[tuple[str, Event, list[Event]]]) -> list[Finding]:
    """Decisions, notes and open issues that point at a file that is gone.

    Commit records are left out: they say what a commit did, and git keeps
    that true. So are fixes and attempts, which are history, not claims.
    """
    from hivemind.staleness import location_file, root_posix_of

    candidates = [
        *(e for e in log.live("decision", "note") if not _is_record(e)),
        *(issue for _, issue, _ in open_issues),
    ]
    root_posix = root_posix_of(log.root)
    cache: dict[str, str | None] = {}
    gone: dict[str, list[Event]] = defaultdict(list)
    exists: dict[str, bool] = {}
    for event in candidates:
        if "://" in (event.location or ""):
            continue  # a web address, not a file in this project
        path = location_file(event, log.root, root_posix=root_posix, cache=cache)
        if not path:
            continue
        if path not in exists:
            exists[path] = (log.root / path).exists()
        if not exists[path]:
            gone[path].append(event)

    findings = []
    for path, members in gone.items():
        members.sort(key=lambda e: log.position[e.id])
        if len(members) == 1:
            headline = f"A {members[0].type} points at {path}, which no longer exists:"
        else:
            headline = f"{len(members)} entries point at {path}, which no longer exists:"
        agent = "; ".join(_retire(e, agent=True) for e in members)
        person = "; ".join(_retire(e, agent=False) for e in members)
        lead = "If the file moved, record what still holds against the new path. Otherwise: "
        findings.append(Finding(
            "stale", headline,
            entries=_listed([_entry(e) for e in members]),
            agent_action=lead + agent, person_action=lead + person,
            ids=[e.issue_id if e.type == "issue" else e.id for e in members],
            weight=1.0 + len(members) / 100,
        ))
    return findings


def _retire(event: Event, agent: bool) -> str:
    if event.type == "issue":
        if agent:
            return f'record_fix("<why it no longer applies>", issue_id="{event.issue_id}")'
        return f'hm fix "<why it no longer applies>" --issue {event.issue_id}'
    if event.type == "decision":
        if agent:
            return f'add_decision("<what holds now>", supersedes="{event.id}") or hm forget {event.id}'
        return f'hm decision "<what holds now>" --supersedes {event.id}, or hm forget {event.id}'
    return f"hm forget {event.id}"


# ── summary size ────────────────────────────────────────────────────────


def _oversized(events: list[Event], root: Path) -> list[Finding]:
    """summary.md sections that no longer fit their budget.

    Notes and recent fixes roll off by design and are not reported: older
    ones stay in search. The purpose, open issues and decisions are what a
    session must see, so a full section there is worth tidying.
    """
    from hivemind import summary

    layout = summary.summary_layout(events, root, summary.current_purpose(root))
    findings = []

    purpose = layout.sections["purpose"]
    if purpose.clipped:
        action = (
            "Shorten the purpose in .hivemind/purpose.md to two or three "
            "sentences. It is written by hand: edit the file."
        )
        findings.append(Finding(
            "size",
            f"The project purpose is {purpose.full_chars:,} characters; the summary shows "
            f"the first {summary.PURPOSE_BUDGET:,}.",
            agent_action=action, person_action=action, weight=3.0,
        ))

    issues = layout.sections["open"]
    if issues.left_out or issues.lessons_left_out:
        parts = []
        if issues.left_out:
            parts.append(f"{len(issues.left_out)} are listed by id only")
        if issues.lessons_left_out:
            parts.append(f"{_plural(issues.lessons_left_out, 'failed attempt')} left out")
        findings.append(Finding(
            "size",
            f"{_plural(issues.total, 'open issue')}: {' and '.join(parts)}."
            + (" The oldest:" if issues.left_out else ""),
            entries=[_entry(e) for e in issues.left_out[:LISTED]],
            agent_action=(
                'Close the ones that are done: record_fix("<what fixed it>", issue_id="<id>").'
            ),
            person_action='Close the ones that are done: hm fix "<what fixed it>" --issue <id>',
            ids=[e.issue_id for e in issues.left_out if e.issue_id],
            weight=2.0,
        ))

    decisions = layout.sections["decisions"]
    if decisions.left_out:
        findings.append(Finding(
            "size",
            f"{decisions.total} decisions are in use and the summary has room for "
            f"{decisions.shown}: the {len(decisions.left_out)} oldest are not seen at "
            "session start. The oldest:",
            entries=[_entry(e) for e in decisions.left_out[:LISTED]],
            agent_action=(
                'Retire the ones that no longer hold: add_decision("<what holds now>", '
                'supersedes="<id>"), or hm forget <id>. search_events(query) finds more ids.'
            ),
            person_action=(
                'Retire the ones that no longer hold: hm decision "<what holds now>" '
                "--supersedes <id>, or hm forget <id>. hm search finds more ids."
            ),
            ids=[e.id for e in decisions.left_out],
            weight=1.0,
        ))
    return findings


# ── review ──────────────────────────────────────────────────────────────


def review(events: list[Event], root: Path, now: datetime | None = None) -> list[Finding]:
    """Everything worth tidying in this log, most important kind first."""
    # A line copied twice in events.jsonl is one event, not a repeat of itself.
    unique: dict[str, Event] = {}
    for event in events:
        unique.setdefault(event.id, event)
    events = list(unique.values())
    log = _Log(
        events=events,
        root=root,
        now=now or datetime.now(timezone.utc),
        retired=superseded_ids(events),
        position={e.id: index for index, e in enumerate(events)},
    )
    open_issues = _open_issues(events)
    repeats, near, removed = _repeats(log)
    return [
        *_conflicts(log, near, removed),
        *repeats,
        *_issue_repeats(log, open_issues),
        *_untouched_issues(log, open_issues),
        *sorted(_missing_files(log, open_issues), key=lambda f: -f.weight),
        *_oversized(events, root),
    ]


def render(findings: list[Finding], name: str, audience: str = "agent") -> str:
    """The list as text: `agent` names MCP calls, `person` names hm commands."""
    if not findings:
        return (
            f"Memory review for {name}: nothing to tidy. No repeats, possible conflicts, "
            "out-of-date entries or overfull summary sections."
        )
    counts = Counter(f.kind for f in findings)
    tally = ", ".join(
        f"{counts[kind]} {KIND_COUNTS[kind][counts[kind] != 1]}" for kind in KIND_ORDER if counts[kind]
    )
    lines = [f"Memory review for {name}: {_plural(len(findings), 'item')} ({tally})."]
    if audience == "agent":
        lines.append(
            "Read-only: nothing has changed. Act on the items you agree with, then call "
            "review_memory again. Ask the user before removing anything with hm forget."
        )
    number = 0
    for kind in KIND_ORDER:
        items = [f for f in findings if f.kind == kind]
        if not items:
            continue
        lines.extend(["", KIND_TITLES[kind]])
        for finding in items[: MAX_PER_KIND[kind]]:
            number += 1
            lines.append(f"{number}. {finding.headline}")
            lines.extend(f"   - {entry}" for entry in finding.entries)
            action = finding.agent_action if audience == "agent" else finding.person_action
            lines.append(f"   Do: {action}")
        hidden = len(items) - MAX_PER_KIND[kind]
        if hidden > 0:
            lines.append(f"   ...and {hidden} more like these. Tidy the ones above, then review again.")
    if audience == "person":
        lines.extend([
            "",
            "Nothing has changed. To tidy up, run the commands above, or ask your AI "
            "assistant to review the project memory.",
        ])
    return "\n".join(lines)


def review_text(
    root: Path | None = None,
    audience: str = "agent",
    name: str | None = None,
    now: datetime | None = None,
) -> str:
    """Review the project at `root` (or the one around the working directory)."""
    project_root = require_mem_dir(root).parent
    findings = review(read_events(project_root), project_root, now=now)
    return render(findings, name or project_root.name, audience)
