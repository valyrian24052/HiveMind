"""The setup checklist: what `hm init` ends with, and what `hm check` prints.

One line per item, in plain words:

      ✓ Memory          .hivemind/ (stays on this machine)
      ✓ Project context purpose from README.md, 20 commits
      ✓ Claude memory   in .hivemind/claude-memory, added to HiveMind
      ✓ Claude Code     connected (all projects)
      – Codex           not chosen
      ✓ Hooks           installed
      ○ First AI pass   not done yet

✓ is done, ○ still to do, ✗ needs fixing and – does not apply. While the
first AI pass is pending, the checklist is followed by a first message to
paste into each chosen assistant; session_start.SETUP_CHECKLIST is what that
session is then shown, and says the same in more detail.

Read only: building the checklist writes nothing.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from hivemind import assistants, legacy
from hivemind.assistants import CLAUDE, CODEX, LABELS
from hivemind.glyphs import ASCII, FAIL, OK, STOPPED
from hivemind.storage import CONFIG_FILE, MEM_DIR, PURPOSE_FILE

DONE, TODO, BROKEN, NOT_USED = "done", "todo", "broken", "not-used"
MARKS = {DONE: OK, TODO: STOPPED, BROKEN: FAIL, NOT_USED: "-" if ASCII else "–"}
LABEL_WIDTH = 16

PROMPT = (
    "Set up HiveMind for this project: read the README and the main files, write the "
    "project's purpose in .hivemind/purpose.md, record the key decisions, then finish "
    "the HiveMind setup."
)
# Codex gets no session-start hook, so its first message names the tool.
CODEX_PROMPT = "Start with the hivemind start_session tool. " + PROMPT


@dataclass
class Item:
    state: str
    label: str
    detail: str


def first_session_prompt(key: str) -> str:
    return CODEX_PROMPT if key == CODEX else PROMPT


def project_root(start: Path | None = None) -> Path:
    """The project `start` is in (its memory folder's parent), else `start`."""
    from hivemind.storage import discover_mem_dir

    start = (start or Path.cwd()).resolve()
    found = discover_mem_dir(start)
    return found.parent if found is not None else start


# ── the project ─────────────────────────────────────────────────────────


def _has_memory(root: Path) -> bool:
    return (root / MEM_DIR / CONFIG_FILE).is_file()


def _memory(root: Path) -> Item:
    from hivemind.storage import is_local_only

    if _has_memory(root):
        where = "stays on this machine" if is_local_only(root) else "shared through git"
        return Item(DONE, "Memory", f"{MEM_DIR}/ ({where})")
    if legacy.has_legacy_memory(root):
        return Item(TODO, "Memory", "older memory found; run hm init here to upgrade it")
    return Item(BROKEN, "Memory", "not set up here; run hm init in your project's folder")


def _older_memory(root: Path, setup: dict) -> Item | None:
    if not _has_memory(root) or legacy.has_legacy_memory(root):
        return None  # both folders: the older one is left alone on purpose
    try:
        leftovers = legacy.legacy_leftovers(root)
    except OSError:
        leftovers = []
    if leftovers:
        return Item(TODO, "Older memory", f"old blocks left in {', '.join(leftovers)}; run hm init")
    upgraded = setup.get("upgraded")
    if isinstance(upgraded, dict):
        entries = upgraded.get("entries")
        kept = f", {entries} entries kept" if isinstance(entries, int) else ""
        return Item(DONE, "Older memory", f"upgraded{kept}")
    return None


def _context(root: Path) -> Item:
    from hivemind import purpose
    from hivemind.storage import read_events
    from hivemind.summary import looks_like_placeholder

    try:
        text = (root / MEM_DIR / PURPOSE_FILE).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        text = ""
    source = purpose.seeded_source(text)
    body = purpose.body(text)
    if source:
        parts, state = [f"purpose from {source}"], DONE
    elif body and not looks_like_placeholder(body):
        parts, state = ["purpose written"], DONE
    else:
        parts, state = ["no purpose yet"], TODO
    try:
        commits = sum(1 for event in read_events(root) if event.git_commit)
    except Exception:  # noqa: BLE001 - a count for a message only
        commits = 0
    if commits:
        parts.append(f"{commits} commit{'s' if commits > 1 else ''}")
    return Item(state, "Project context", ", ".join(parts))


def _claude_memory(root: Path) -> Item:
    """Where Claude Code keeps its own memory of this project."""
    from hivemind import claude_redirect as redirect

    label = "Claude memory"
    if not redirect.enabled(root):
        kind = redirect.read_state(root).kind
        if redirect.scratch_redirect_on() and kind not in (redirect.PINNED, redirect.ELSEWHERE):
            return Item(TODO, label, "would go to scratch memory with sessions outside projects; run hm setup")
        return Item(NOT_USED, label, f"left in Claude Code's own folder (turned off: hm hooks set {redirect.TOGGLE} on)")
    if redirect.auto_memory_off(root):
        return Item(NOT_USED, label, f"Claude Code's memory is turned off ({redirect.ENABLED_KEY}: false)")
    state = redirect.read_state(root)
    if state.kind == redirect.OURS:
        return Item(DONE, label, f"in {redirect.OWN_SHOWN}, added to HiveMind")
    if state.kind == redirect.MOVED:
        return Item(TODO, label, "points into a folder that moved; run hm setup")
    if state.kind == redirect.ELSEWHERE:
        return Item(NOT_USED, label, f"kept where your settings say ({state.value})")
    if state.kind == redirect.INVALID:
        return Item(BROKEN, label, f"{redirect.SETTINGS_SHOWN} is {state.detail}; fix it, then run hm setup")
    if redirect.repo_folder(root) is not None and redirect.tracked(root):
        return Item(NOT_USED, label, f"left in Claude Code's own folder: {redirect.SETTINGS_SHOWN} is committed to git")
    return Item(TODO, label, "still in Claude Code's own folder; run hm setup, or start a new session here")


def _first_pass(root: Path, setup: dict) -> Item:
    from hivemind.commands.init import _purpose_is_placeholder

    status = setup.get("status")
    if status == "pending" or (status is None and _purpose_is_placeholder(root)):
        return Item(TODO, "First AI pass", "not done yet")
    return Item(DONE, "First AI pass", "done")


# ── this computer ───────────────────────────────────────────────────────


_CONNECTED = {
    "unchanged": "connected (all projects)",
    "pinned": "connected (pinned to one project)",
}


def _assistant(key: str) -> Item:
    from hivemind.commands import setup

    label = LABELS[key]
    state, name = setup.registration(key)
    if state in _CONNECTED or state == "other":
        detail = _CONNECTED.get(state, f"connected (all projects, as '{name}')")
        if key == CLAUDE:
            folders = setup.leftover_folders()  # every spelling of every folder
            if folders:
                where = setup.folder_list(folders)
                return Item(TODO, label, f"connected, but an old per-folder entry is still in {where}; run hm setup")
        return Item(DONE, label, detail)
    if state == "update":
        return Item(TODO, label, "set up for an older install; run hm setup")
    if state == "foreign":
        return Item(BROKEN, label, "another program's server is called 'hivemind'")
    if state == "unreadable":
        from hivemind import codex_config
        from hivemind.commands.agent_setup import show

        return Item(BROKEN, label, f"could not read {show(codex_config.config_path())}")
    found = assistants.find_claude() if key == CLAUDE else True  # Codex can be set up uninstalled
    if not found:
        return Item(BROKEN, label, "not found on this computer; install it, then run hm setup")
    return Item(TODO, label, "not connected yet; run hm setup")


def _hooks(keys) -> Item:
    from hivemind.commands import agent_hooks, setup

    try:
        missing = setup.hooks_missing(keys)
    except agent_hooks.AgentHookError as error:
        return Item(BROKEN, "Hooks", str(error))
    if missing:
        # Installed by an older version (fewer events, another form) or
        # pointing at a gone file: out of date, not missing.
        old = [key for key in missing if setup.hooks_present(key)]
        new = [key for key in missing if key not in old]
        parts = ([f"out of date for {assistants.label(old)}"] if old else []) + (
            [f"not installed for {assistants.label(new)}"] if new else []
        )
        return Item(TODO, "Hooks", f"{'; '.join(parts)}; run hm setup")
    return Item(DONE, "Hooks", "installed")


def _outside_projects() -> Item:
    """Where Claude Code keeps its memory in sessions outside any project."""
    from hivemind import claude_redirect as redirect

    label = "Scratch memory"
    if not redirect.enabled(None):
        return Item(NOT_USED, label, f"Claude's memory outside projects stays in its own folders (turned off: hm hooks set {redirect.TOGGLE} on)")
    state = redirect.read_user_state()
    if state.kind == redirect.OURS:
        return Item(DONE, label, f"Claude's memory outside projects goes to {redirect.SCRATCH_SHOWN}")
    if state.kind == redirect.ELSEWHERE:
        return Item(NOT_USED, label, f"Claude's memory outside projects is kept where your settings say ({state.value})")
    if state.kind == redirect.INVALID:
        return Item(BROKEN, label, f"{redirect.USER_SHOWN} is {state.detail}; fix it, then run hm setup")
    return Item(TODO, label, "Claude's memory outside projects is still in its own folders; run hm setup")


def _memory_lock() -> Item:
    """Whether Claude Code's usual memory folders are locked (memory_lock)."""
    from hivemind import claude_permissions, memory_lock

    label = "Memory lock"
    state = memory_lock.read_state()
    if state.problem:
        return Item(BROKEN, label, f"{memory_lock.USER_SHOWN} {claude_permissions.problem_text(state.problem)}; fix it, then run hm setup")
    if not memory_lock.on():
        if state.present:
            return Item(TODO, label, "HiveMind's deny rules are left over; run hm setup")
        return Item(NOT_USED, label, "not locked: Claude's memory outside projects is not HiveMind's")
    kept = memory_lock.kept_in_projects()
    wanted = memory_lock.wanted_rules(kept)
    if sorted(state.present) != sorted(wanted):
        return Item(TODO, label, "Claude Code's usual memory folders are not locked yet; run hm setup")
    if kept:
        return Item(DONE, label, f"agent memory locked; ~/.claude/projects guarded by the hook only ({', '.join(kept)} keep Claude's memory there)")
    return Item(DONE, label, "Claude Code's usual memory folders are locked")


def _cross_read() -> Item:
    """Whether Claude Code asks before reads across projects (cross_read)."""
    from hivemind import claude_permissions, cross_read

    label = cross_read.LABEL
    present, problem = cross_read.read_state()
    if problem:
        return Item(BROKEN, label, f"{claude_permissions.USER_SHOWN} {claude_permissions.problem_text(problem)}; fix it, then run hm setup")
    if present:
        return Item(DONE, label, "Claude Code asks you before each one")
    return Item(TODO, label, "refused until Claude Code is set to ask you first; run hm setup")


def machine_items(keys=None) -> list[Item]:
    chosen = list(keys or assistants.remembered() or assistants.default_choice())
    if assistants.client_setup_disabled():
        off = f"not checked ({assistants.GUARD} is set)"
        return [Item(NOT_USED, LABELS[key], off if key in chosen else "not chosen") for key in assistants.ORDER] + [
            Item(NOT_USED, "Hooks", off)
        ]
    items = [_assistant(key) if key in chosen else Item(NOT_USED, LABELS[key], "not chosen") for key in assistants.ORDER]
    items.append(_hooks([key for key in assistants.ORDER if key in chosen]))
    if CLAUDE in chosen:
        items.append(_outside_projects())
        items.append(_memory_lock())
        items.append(_cross_read())
    return items


# ── the whole list ──────────────────────────────────────────────────────


def build(root: Path, keys=None) -> list[Item]:
    from hivemind.cold_start import read_setup

    setup = read_setup(root) if _has_memory(root) else {}
    items = [_memory(root)]
    older = _older_memory(root, setup)
    if older:
        items.append(older)
    if _has_memory(root):
        items.append(_context(root))
        items.append(_claude_memory(root))
    items += machine_items(keys)
    if _has_memory(root):
        items.append(_first_pass(root, setup))
    return items


def render(items: list[Item]) -> list[str]:
    return [f"  {MARKS[item.state]} {item.label:<{LABEL_WIDTH}}{item.detail}" for item in items]


def needs_attention(items: list[Item]) -> bool:
    return any(item.state in (TODO, BROKEN) for item in items)


def broken(items: list[Item]) -> bool:
    return any(item.state == BROKEN for item in items)


def next_steps(items: list[Item], keys=None) -> list[str]:
    """What to do next, after the checklist."""
    chosen = [key for key in assistants.ORDER if key in (keys or assistants.remembered() or assistants.default_choice())]
    pending = any(item.label == "First AI pass" and item.state == TODO for item in items)
    if any(item.label == "Memory" and item.state != DONE for item in items):
        return []  # the Memory line says what to run
    if pending:
        names = " or ".join(LABELS[key] for key in chosen)
        lines = ["", f"Next: open {names} in this folder and paste this as your first message:"]
        if len(chosen) == 1:
            return lines + ["", f"  {first_session_prompt(chosen[0])}"]
        for key in chosen:
            lines += ["", f"  In {LABELS[key]}:", f"    {first_session_prompt(key)}"]
        return lines
    if not needs_attention(items):
        return ["", "Everything is set up."]
    return []
