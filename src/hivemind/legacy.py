"""What HiveMind still knows about the names it had before it stood alone.

HiveMind started as a modified copy of an MIT-licensed upstream release
(tagged `upstream-0.3.7`; see LICENSE). Until 0.4.0 it kept that release's
names: project memory in `.projectmem/`, machine-wide state in
`~/.projectmem/`, an MCP server called `projectmem`, and marker blocks under
that name in git hooks, CLAUDE.md, AGENTS.md and .gitignore.

This is the only module that still knows those names. Everything else uses the
current ones and asks here when it has to recognise what an older version left
behind, so that upgrading replaces an old block instead of adding a second one.

A folder that has only `.projectmem/` is not adopted silently. Commands and the
MCP server say it needs `hm init`, and `hm init` upgrades it: `migrate_project`
moves the memory, `import_registry_entry` keeps the project's name, and
`remove_legacy_leftovers` takes out the older blocks.

The upstream release may still be installed on the same machine, and it uses
`~/.projectmem/` too. Nothing here modifies or deletes anything under it.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

LEGACY_MEM_DIR = ".projectmem"
LEGACY_HOME_DIR = ".projectmem"  # in the user's home folder
LEGACY_SERVER_NAME = "projectmem"
# The package and server module before the rename. Per-folder Claude Code
# entries an older `hm init` added still run `<python> -m projectmem.mcp_server`;
# `hm setup` removes them once that Python no longer has the package.
LEGACY_PACKAGE = "projectmem"
LEGACY_SERVER_MODULE = "projectmem.mcp_server"
# The edit hook's command before it was renamed to hm-edit-hook. A reinstall
# or uninstall replaces it too, so the rename never leaves a second hook.
LEGACY_HOOK_NAMES = ("pjm-edit-hook",)

LEGACY_INSTRUCTIONS_MARKER = "projectmem-instructions"
LEGACY_BRIDGE_START = "<!-- >>> projectmem bridge >>> -->"
LEGACY_BRIDGE_END = "<!-- <<< projectmem bridge <<< -->"
LEGACY_HOOK_MARKER_START = "# >>> projectmem auto-capture >>>"
LEGACY_HOOK_MARKER_END = "# <<< projectmem auto-capture <<<"
LEGACY_EXPORT_START = "<!-- >>> projectmem memory (auto-generated, do not edit) >>> -->"
LEGACY_EXPORT_END = "<!-- <<< projectmem memory <<< -->"
LEGACY_CONTEXT_START = "<!-- projectmem:context:start -->"
LEGACY_CONTEXT_END = "<!-- projectmem:context:end -->"

LEGACY_BRIDGE_MARKERS = ((LEGACY_BRIDGE_START, LEGACY_BRIDGE_END),)
LEGACY_HOOK_MARKERS = ((LEGACY_HOOK_MARKER_START, LEGACY_HOOK_MARKER_END),)
LEGACY_GITIGNORE_PREFIXES = (f"{LEGACY_MEM_DIR}/",)

# Pages older versions generated inside the memory folder. `hm visualize`
# wrote viz.html: a copy of the memory that loaded fonts and scripts from the
# internet when opened. The dashboard replaced it and writes nothing to disk.
STALE_PAGES = ("viz.html",)

# Runtime files an older version may have left in its memory folder: a
# watcher's pid and log, and a generated page. Nothing reads them after an
# upgrade, and a stale pid would make `hm watch` think a watcher is running.
STALE_RUNTIME_FILES = ("watch.pid", "watch.log", *STALE_PAGES)

UPGRADE_MESSAGE = (
    "This folder has memory from an older version. Run `hm init` here to upgrade it."
)


def legacy_home() -> Path:
    """The older machine-wide folder. Read here, never written."""
    return Path.home() / LEGACY_HOME_DIR


def _key(path: Path | str) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


# ── finding older memory ────────────────────────────────────────────────


def has_legacy_memory(root: Path) -> bool:
    """True when `root` holds project memory an older version wrote.

    The test is the one older versions used themselves: an initialised memory
    folder has a config.toml. The older machine-wide folder in the home
    directory never has one, and is never project memory.
    """
    folder = Path(root) / LEGACY_MEM_DIR
    if _key(folder) == _key(legacy_home()):
        return False
    return (folder / "config.toml").is_file()


def needs_upgrade(root: Path) -> bool:
    """Older memory here and no current memory yet: `hm init` upgrades it."""
    from hivemind.storage import MEM_DIR

    return has_legacy_memory(root) and not (Path(root) / MEM_DIR).exists()


def nearest_legacy_project(start: Path | None = None) -> Path | None:
    """The nearest folder at or above `start` with older memory.

    None when there is none, or when a folder with current memory comes first:
    that one is the project, as discovery finds it.
    """
    from hivemind.storage import CONFIG_FILE, MEM_DIR

    current = (start or Path.cwd()).resolve()
    for folder in (current, *current.parents):
        if (folder / MEM_DIR / CONFIG_FILE).is_file():
            return None
        if has_legacy_memory(folder):
            return folder
    return None


def upgrade_message(folder: Path) -> str:
    """What to tell someone whose folder still has older memory."""
    try:
        here = Path(folder).resolve() == Path.cwd().resolve()
    except OSError:
        here = False
    if here:
        return UPGRADE_MESSAGE
    return f"{folder} has memory from an older version. Run `hm init` there to upgrade it."


# ── upgrading a project ─────────────────────────────────────────────────


def migrate_project(root: Path) -> bool:
    """Move older memory into `.hivemind/`. False when there is nothing to move.

    The folder moves as a whole, so every event, issue file and hand-written
    map comes along unchanged: the event format did not change. Nothing moves
    when `.hivemind/` already exists.
    """
    from hivemind.storage import MEM_DIR

    root = Path(root)
    if not needs_upgrade(root):
        return False
    target = root / MEM_DIR
    os.replace(root / LEGACY_MEM_DIR, target)
    for name in STALE_RUNTIME_FILES:
        try:
            (target / name).unlink()
        except OSError:
            continue  # missing, or still open somewhere: nothing reads it
    return True


def remove_stale_pages(mem_dir: Path) -> list[str]:
    """Delete pages an older version generated in a memory folder.

    Returns the names removed. A page that is missing, or open somewhere so
    it cannot be deleted yet, is skipped; the next `hm init` tries again.
    """
    removed = []
    for name in STALE_PAGES:
        try:
            (Path(mem_dir) / name).unlink()
        except OSError:
            continue
        removed.append(name)
    return removed


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def old_registry_entry(root: Path) -> dict | None:
    """This folder's record in the older registry, or None. Read only.

    The older registry is `projects.json`, a list of paths (development builds
    wrote {"projects": [records]} instead), and `projects.meta.json`, whose
    `by_path` holds each path's id, alias, tags and dates.
    """
    base = legacy_home()
    payload = _read_json(base / "projects.json")
    wanted = _key(Path(root).resolve())
    if isinstance(payload, dict):
        for item in payload.get("projects") or []:
            if isinstance(item, dict) and isinstance(item.get("path"), str) and _key(item["path"]) == wanted:
                return dict(item)
        return None
    if not isinstance(payload, list):
        return None
    meta = _read_json(base / "projects.meta.json")
    by_path = meta.get("by_path") if isinstance(meta, dict) else None
    by_path = by_path if isinstance(by_path, dict) else {}
    for raw in payload:
        if isinstance(raw, str) and _key(raw) == wanted:
            entry = by_path.get(raw)
            return {**(entry if isinstance(entry, dict) else {}), "path": raw}
    return None


def _text(entry: dict, key: str) -> str | None:
    value = entry.get(key)
    return value if isinstance(value, str) and value else None


def import_registry_entry(root: Path):
    """Give this project the id, alias and tags it had in the older registry.

    Returns the project's record in the current registry, or None when the
    older registry does not know the folder. A folder the current registry
    already knows keeps its record. An id or alias that another project uses
    here is not taken over: the id gets a suffix and the alias is dropped.
    """
    from hivemind import project_registry as registry

    old = old_registry_entry(root)
    if old is None:
        return None
    resolved = Path(root).expanduser().resolve()
    current = registry.load_registry()
    existing = next((r for r in current.projects if r.path == resolved), None)
    if existing is not None:
        return existing

    taken = {r.id for r in current.projects} | {r.alias for r in current.projects if r.alias}
    ident = _text(old, "id")
    if ident is None or not registry._SLUG_RE.fullmatch(ident) or ident in taken:
        ident = registry._unique_id(registry.slugify(ident or resolved.name), taken)
    alias = _text(old, "alias")
    if alias is not None and (not registry._SLUG_RE.fullmatch(alias) or alias in taken or alias == ident):
        alias = None
    tags = old.get("tags")
    stamp = registry._now()
    record = registry.ProjectRecord(
        id=ident,
        path=resolved,
        alias=alias,
        default_brain=_text(old, "default_brain") or registry.DEFAULT_BRAIN,
        tags=tuple(t for t in tags if isinstance(t, str)) if isinstance(tags, list) else (),
        created_at=_text(old, "created_at") or stamp,
        updated_at=stamp,
    )
    registry.save_registry(
        registry.Registry(
            schema_version=current.schema_version,
            active_project=current.active_project,
            projects=current.projects + (record,),
            extras=current.extras,
        )
    )
    return record


# ── older blocks in the project's own files ─────────────────────────────


def legacy_leftovers(root: Path) -> list[str]:
    """Files that still hold an older version's blocks, as paths from `root`.

    The bridge block in CLAUDE.md and AGENTS.md, the `.projectmem/...` lines
    in the repo's .gitignore, and the auto-capture blocks in .git/hooks.
    """
    from hivemind import cold_start
    from hivemind.commands import hooks

    root = Path(root)
    found = cold_start.bridged_files(root, LEGACY_BRIDGE_MARKERS)
    if cold_start.gitignore_has_entries(root, LEGACY_GITIGNORE_PREFIXES):
        found.append(".gitignore")
    hooks_dir = root / ".git" / "hooks"
    if hooks_dir.is_dir():
        found += [f".git/hooks/{name}" for name in hooks.hooks_with_blocks(hooks_dir, LEGACY_HOOK_MARKERS)]
    return found


def remove_legacy_leftovers(root: Path) -> list[str]:
    """Take an older version's blocks out; return the files changed.

    Everything outside the blocks stays as it was. A CLAUDE.md or AGENTS.md
    that held nothing else is deleted, like `cold_start.remove_bridge_blocks`
    does, and so is a git hook left with nothing but its shebang.
    """
    from hivemind import cold_start
    from hivemind.commands import hooks

    root = Path(root)
    changed = cold_start.remove_bridge_blocks(root, LEGACY_BRIDGE_MARKERS)
    if cold_start.remove_gitignore_entries(root, LEGACY_GITIGNORE_PREFIXES):
        changed.append(".gitignore")
    hooks_dir = root / ".git" / "hooks"
    if hooks_dir.is_dir():
        changed += [f".git/hooks/{name}" for name in hooks.remove_hook_blocks(hooks_dir, LEGACY_HOOK_MARKERS)]
    return changed


def older_claude_entry(root: Path) -> str | None:
    """A hint when Claude Code still has the older server for this folder.

    Read only. The entry may belong to the upstream install, so it is left
    for the user to remove.
    """
    from hivemind.cold_start import local_server

    if local_server(Path(root), LEGACY_SERVER_NAME) is None:
        return None
    return (
        f"Claude Code still has the older '{LEGACY_SERVER_NAME}' server for this folder. "
        f"To remove it, run this in the folder: claude mcp remove --scope local {LEGACY_SERVER_NAME}"
    )
