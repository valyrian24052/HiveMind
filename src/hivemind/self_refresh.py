"""Keep each project's own setup current, so an update never needs `hm init`
in every folder again.

Three things in a project go stale when HiveMind is updated or the folder
moves: the setting that keeps Claude Code's memory in the project
(claude_redirect), the project's rules file, `.hivemind/AI_INSTRUCTIONS.md`
(refreshed the way `hm init` does it, keeping a .bak), and the files earlier
versions kept that this one replaced: the purpose moves out of
`PROJECT_MAP.md` into `purpose.md` and the old map is deleted
(purpose.migrate_map). `refresh` brings all of them up to date. It runs:

- at the start of every session in a project: the SessionStart hook and
  start_session call `at_session_start`, which also brings in what Claude
  saved to its memory (claude_memory.absorb). It never raises, writes only
  for this project, and starts no program unless the setting has to be
  written (git is then asked whether the file is tracked or ignored);
- for every registered project, from `hm setup` (commands/setup.py).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from hivemind import claude_redirect


@dataclass
class Refreshed:
    memory: claude_redirect.Outcome
    rules: bool   # AI_INSTRUCTIONS.md was rewritten
    purpose: bool = False  # the purpose moved out of PROJECT_MAP.md, which is gone

    @property
    def changed(self) -> bool:
        return self.rules or self.purpose or self.memory.status == claude_redirect.CHANGED


def refresh(root: Path, *, copy_old: bool = True, verify_git: bool = True) -> Refreshed:
    """Bring the Claude Code memory setting, the rules file and the purpose
    file up to date."""
    from hivemind import purpose
    from hivemind.storage import refresh_ai_instructions

    root = Path(root).resolve()
    memory = claude_redirect.ensure(root, copy_old=copy_old, verify_git=verify_git)
    try:
        rules = refresh_ai_instructions(root)
    except OSError:
        rules = False
    try:
        moved = purpose.migrate_map(root)
    except Exception:  # noqa: BLE001 - the old map is left for the next run
        moved = False
    return Refreshed(memory, rules, moved)


def at_session_start(root: Path, *, hook: bool = False) -> None:
    """Refresh the project and absorb Claude Code's memory. Never raises.

    From the hook, the earlier memory is copied into the project's folder
    when the setting was already in place as the session started (this
    session then uses that folder). start_session (`hook=False`) never
    copies: it may run in the session whose hook just wrote the setting,
    which still writes the old place.
    """
    try:
        root = Path(root).resolve()
        was_ours = hook and claude_redirect.read_state(root).kind == claude_redirect.OURS
        refresh(root, copy_old=False, verify_git=False)
        if not claude_redirect.enabled(root):
            return
        from hivemind import claude_memory

        if was_ours:
            claude_memory.adopt(root)
        claude_memory.absorb(root)
    except Exception:  # noqa: BLE001 - a session must start whatever happens here
        return


def line(name: str, result: Refreshed) -> str:
    """One line for `hm setup`'s list of projects."""
    parts = []
    memory = result.memory
    if memory.status != claude_redirect.OK:
        parts.append(f"Claude Code's memory {memory.message}")
    if result.rules:
        parts.append("rules updated (old copy in AI_INSTRUCTIONS.md.bak)")
    if result.purpose:
        parts.append("purpose moved to purpose.md (PROJECT_MAP.md removed)")
    return f"{name}: {'; '.join(parts) if parts else 'up to date'}"
