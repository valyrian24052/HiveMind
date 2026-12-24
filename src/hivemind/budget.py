"""Token budgets: estimate how big a reply is, and trim it to fit.

One rule everywhere: a token is about four characters. A reply that would go
over its budget drops its lowest-ranked items first and keeps the rest in
their original order. Search results, get_context and start_session all trim
through here, each with its own default budget.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TypeVar

CHARS_PER_TOKEN = 4

SEARCH_TOKENS = 1500
CONTEXT_TOKENS = 2000
SESSION_START_TOKENS = 8000

T = TypeVar("T")


def estimate_tokens(text: str) -> int:
    """About one token per four characters, rounded up."""
    return -(-len(text) // CHARS_PER_TOKEN)


def budget_chars(tokens: int) -> int:
    return max(0, tokens) * CHARS_PER_TOKEN


def fit(
    items: Sequence[T],
    tokens: int,
    *,
    rank: Callable[[T], float],
    text: Callable[[T], str],
    keep: Callable[[T], bool] = lambda item: False,
    joiner: str = "\n",
) -> tuple[list[T], list[T]]:
    """Split `items` into (kept, dropped) so the kept ones fit in `tokens`.

    The kept items are measured joined by `joiner`. The lowest-ranked item
    goes first; on a tie, the later one. Items `keep` marks are never
    dropped, even when they alone pass the budget. Both lists keep the order
    of `items`.
    """
    sizes = [len(text(item)) for item in items]
    kept = [True] * len(items)
    count = len(items)
    total = sum(sizes) + len(joiner) * max(0, count - 1)
    limit = budget_chars(tokens)
    if total > limit:
        candidates = sorted(
            (i for i, item in enumerate(items) if not keep(item)),
            key=lambda i: (rank(items[i]), -i),
        )
        for i in candidates:
            if total <= limit:
                break
            kept[i] = False
            count -= 1
            total -= sizes[i] + (len(joiner) if count else 0)
    return (
        [item for item, flag in zip(items, kept) if flag],
        [item for item, flag in zip(items, kept) if not flag],
    )


# ── start_session: rules whole, summary and plan trimmed by rank ────────


@dataclass(frozen=True)
class Trimmable:
    """A part of a reply that may lose its least important lines to fit.

    `kind` says how its lines rank: "summary" (summary.md) or "plan" (the
    current plan).
    """

    text: str
    kind: str


Part = str | Trimmable

FULL_TEXT_CALLS = {
    "summary": "get_summary()",
    "plan": "get_plan()",
}
_NAMES = {"summary": "summary", "plan": "plan"}

# summary.md sections: (rank, newest last?). Open issues rank on their own.
_SUMMARY_SECTIONS = {
    "project purpose": (900.0, False),
    "decisions": (700.0, True),
    "notes": (500.0, True),
    "known gotchas": (500.0, True),
    "recent fixes": (300.0, False),
    "key files": (200.0, False),
    "open questions": (100.0, False),
}
_ISSUE_SECTIONS = ("recent issues", "current issues")
_OPEN_ISSUE_RANK = 800.0
_CLOSED_ISSUE_RANK = 300.0
_OTHER_SECTION_RANK = 400.0
_TITLE_RANK = 1000.0
_PLAN_RANK = 600.0
_PLAN_NEXT_RANK = 540.0
_PLAN_HINT_RANK = 150.0
_OTHER_KIND_RANK = 450.0
_STEP = 0.001  # order inside a section; bases are far enough apart

_BULLET = re.compile(r"(?:[-*+]|\d+[.)])\s")


@dataclass
class _Block:
    kind: str  # "heading" or "item"
    lines: list[str]
    lead: int  # blank lines before it
    section: str = ""
    level: int = 0
    rank: float = 0.0
    part: int = 0
    kept: bool = True

    @property
    def text(self) -> str:
        return "\n" * self.lead + "\n".join(self.lines)


def _blocks(text: str) -> list[_Block]:
    """Headings, list items (with their indented lines) and paragraphs."""
    blocks: list[_Block] = []
    blank = 0
    section = ""
    for line in text.split("\n"):
        if not line.strip():
            blank += 1
            continue
        if line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            if level == 2:
                section = line[2:].strip().casefold()
            elif level == 1:
                section = ""
            blocks.append(_Block("heading", [line], blank, section, level))
        elif blocks and not blank and blocks[-1].kind == "item" and (
            line[:1].isspace() or not _BULLET.match(line)
        ):
            blocks[-1].lines.append(line)
        else:
            blocks.append(_Block("item", [line], blank, section))
        blank = 0
    return blocks


def _rank_items(kind: str, blocks: list[_Block]) -> None:
    positions: dict[str, int] = {}
    for block in blocks:
        if block.kind != "item":
            continue
        position = positions.get(block.section, 0)
        positions[block.section] = position + 1
        block.rank = _item_rank(kind, block, position)


def _item_rank(kind: str, block: _Block, position: int) -> float:
    first = block.lines[0]
    if kind == "summary":
        if not block.section:
            return _TITLE_RANK - position * _STEP
        if block.section in _ISSUE_SECTIONS:
            base = _OPEN_ISSUE_RANK if "[OPEN]" in first else _CLOSED_ISSUE_RANK
            return base - position * _STEP
        base, newest_last = _SUMMARY_SECTIONS.get(block.section, (_OTHER_SECTION_RANK, False))
        return base + position * _STEP if newest_last else base - position * _STEP
    if kind == "plan":
        if first.startswith("_"):  # the template's hint under a heading
            return _PLAN_HINT_RANK - position * _STEP
        base = _PLAN_NEXT_RANK if block.section == "next" else _PLAN_RANK
        return base - position * _STEP
    return _OTHER_KIND_RANK - position * _STEP


def _drop_empty_headings(blocks: list[_Block]) -> None:
    """A heading goes when trimming emptied it; one that was empty stays."""
    for i, block in enumerate(blocks):
        if block.kind != "heading":
            continue
        scope = []
        for later in blocks[i + 1:]:
            if later.kind == "heading" and later.level <= block.level:
                break
            if later.kind == "item":
                scope.append(later)
        if scope and not any(item.kept for item in scope):
            block.kept = False


def _render(blocks: list[_Block]) -> str:
    texts = [block.text for block in blocks if block.kept]
    return "\n".join(texts).lstrip("\n")


def _listed(words: list[str], last: str) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} {last} {words[-1]}"


def _notice(dropped: dict[str, int], tokens: int) -> str:
    kinds = [kind for kind in FULL_TEXT_CALLS if dropped.get(kind)]
    what = _listed([f"{dropped[kind]} of the {_NAMES[kind]}" for kind in kinds], "and")
    calls = _listed([FULL_TEXT_CALLS[kind] for kind in kinds], "or")
    return (
        f"(Shortened to fit about {tokens} tokens. Lines left out, least "
        f"important first: {what}. Call {calls} for the full text.)"
    )


def join_parts(parts: Sequence[Part], tokens: int, sep: str = "\n\n") -> str:
    """Join reply parts, trimming the Trimmable ones when over `tokens`.

    Plain strings are kept whole (the rules, pointers). Trimmable parts lose
    their lowest-ranked lines first: for the summary, key files and fixed
    issues go before notes, decisions, open issues and the project purpose.
    A heading stays while any of its lines stays. A closing note says what
    was left out and which call returns it.
    """
    present = [part for part in parts if (part.text if isinstance(part, Trimmable) else part)]
    whole = sep.join(part.text if isinstance(part, Trimmable) else part for part in present)
    if estimate_tokens(whole) <= tokens:
        return whole

    pieces: list[str | list[_Block]] = []
    blocks: list[_Block] = []
    for index, part in enumerate(present):
        if isinstance(part, Trimmable):
            own = _blocks(part.text)
            _rank_items(part.kind, own)
            for block in own:
                block.part = index
            pieces.append(own)
            blocks.extend(own)
        else:
            pieces.append(part)

    fixed = sum(len(piece) for piece in pieces if isinstance(piece, str))
    fixed += len(sep) * len(pieces)  # the joins, and one for the closing note
    worst_notice = _notice({kind: 9999 for kind in FULL_TEXT_CALLS}, tokens)
    room = max(0, budget_chars(tokens) - fixed - len(worst_notice))
    items = [block for block in blocks if block.kind == "item"]
    headings = sum(len(block.text) + 1 for block in blocks if block.kind == "heading")
    _, dropped = fit(
        items,
        max(0, room - headings) // 4,
        rank=lambda block: block.rank,
        text=lambda block: block.text,
    )
    if not dropped:
        return whole
    for block in dropped:
        block.kept = False

    kinds = {index: part.kind for index, part in enumerate(present) if isinstance(part, Trimmable)}
    counts: dict[str, int] = {}
    for block in dropped:
        kind = kinds[block.part]
        counts[kind] = counts.get(kind, 0) + 1

    out: list[str] = []
    for piece in pieces:
        if isinstance(piece, str):
            out.append(piece)
            continue
        if not any(block.kept for block in piece if block.kind == "item"):
            continue  # every line went: no bare headings left behind
        _drop_empty_headings(piece)
        out.append(_render(piece))
    out.append(_notice(counts, tokens))
    return sep.join(out)
