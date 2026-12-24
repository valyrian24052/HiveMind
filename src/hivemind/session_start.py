from __future__ import annotations

from pathlib import Path

from hivemind.budget import SESSION_START_TOKENS, Trimmable, join_parts
from hivemind.storage import (
    ai_instructions_path,
    plan_path,
    summary_path,
)

SETTLED_PLAN_SECTIONS = ("Ideas", "Someday / maybe", "Shipped")
SESSION_START_DONE = (
    "The HiveMind rules, the memory summary and the current plan follow, so "
    "get_instructions, get_summary and get_plan are already done."
)
MAP_POINTER = "Ask the code map before searching the code."
# Keep in step with checklist.PROMPT, the first message `hm init` and
# `hm check` tell the user to paste: read the README and the main files, write
# the purpose, record the key decisions, finish the setup.
SETUP_CHECKLIST = """## HiveMind setup is not finished
`hm init` set this project up{seeded}. Do this first, unless the user asks for something else:
1. Read the README, the manifest (pyproject.toml, package.json or similar) and the main entry points, once.
2. Write the project's purpose in `.hivemind/purpose.md`, under its heading: one or two short paragraphs on what the project does, who it is for, and the main technologies. Keep what `hm init` filled in where it is right. A purpose that ends with a "_Seeded by hm init from ..._" line was taken from the repo's files: check it against what you read, correct it, and delete that line.
3. Record the few architectural choices that matter with add_decision, and setup details with add_note.
4. Finish the setup: call complete_setup with one line on what you filled in."""
SEEDED_LABELS = {
    "git": "{n} events from git history",
    "adr": "{n} decision records",
    "agent-docs": "a note on the repo's agent rule files",
    "claude-memory": "{n} notes from Claude Code's memory of this folder",
}


def _text_of(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


def _heading_of(section: str) -> str:
    lines = section.splitlines()
    return lines[0].strip() if lines else ""


def current_plan(plan: str) -> str:
    sections = f"\n{plan}".split("\n## ")[1:]
    kept = [
        f"## {section.strip()}"
        for section in sections
        if _heading_of(section) and _heading_of(section) not in SETTLED_PLAN_SECTIONS
    ]
    return "\n\n".join(kept)


def setup_checklist(root: Path) -> str:
    """The first-session checklist, while `hm init`'s setup is pending."""
    from hivemind.cold_start import read_setup

    state = read_setup(root)
    if state.get("status") != "pending":
        return ""
    seeded = state.get("seeded") or {}
    found = [
        label.format(n=seeded[name])
        for name, label in SEEDED_LABELS.items()
        if isinstance(seeded.get(name), int) and seeded[name] > 0
    ]
    return SETUP_CHECKLIST.format(seeded=f" and seeded {', '.join(found)}" if found else "")


def rules(root: Path) -> str:
    """The project's workflow rules, as start_session returns them.

    The SessionStart brief (session_brief.py) carries the same text, so the two
    never disagree. The rules are never cut by a token budget.
    """
    return _text_of(ai_instructions_path(root))


def build_session_start(root: Path, tokens: int = SESSION_START_TOKENS) -> str:
    # Over `tokens`, the Trimmable parts lose their least important lines
    # first (hivemind.budget); the rules and pointers are always whole.
    parts = [
        SESSION_START_DONE,
        setup_checklist(root),
        rules(root),
        Trimmable(_text_of(summary_path(root)), "summary"),
        Trimmable(current_plan(_text_of(plan_path(root))), "plan"),
        MAP_POINTER,
    ]
    return join_parts(parts, tokens)
