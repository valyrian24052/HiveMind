"""HiveMind cold start: set up an existing project with one `hm init`.

On top of creating `.hivemind/`, `hm init` now:

- refuses folders that hold other projects (home, Documents, a drive root),
  because memory there would cover every client folder inside them;
- seeds memory from files already in the repo, with local seeders only, plus
  any seeders other packages add through the `hivemind.seeders` entry points;
- runs the machine setup (`hm setup`, commands/setup.py), which connects the
  chosen AI assistants once for every project (never `.mcp.json`, which
  GitHub Copilot also reads);
- writes `.hivemind/setup.json`, a record of what it did, so start_session
  can show the first-session checklist and `hm init --undo` can reverse it.

Seeded events carry their provenance in `notes`, not in a new
`capture_source` value: HiveMind validates that field, so older readers
would reject the whole log.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from hivemind.legacy import LEGACY_BRIDGE_END, LEGACY_BRIDGE_START
from hivemind.storage import MEM_DIR

SETUP_FILE = "setup.json"
SEED_NOTE = "Seeded by hm init"
SERVER_NAME = "hivemind"
SEEDER_GROUP = "hivemind.seeders"
CLI_TIMEOUT_SECONDS = 60
BACKFILL_LIMIT = 20
MAX_ADRS = 50
SUMMARY_CHARS = 240

ADR_DIRS = (
    "docs/adr", "docs/adrs", "docs/decisions", "docs/architecture/decisions",
    "doc/adr", "adr", "architecture/decisions",
)
ADR_SKIPPED_NAMES = {"readme.md", "index.md", "template.md", "0000-template.md"}
ADR_INACTIVE = re.compile(r"\b(superseded|deprecated|rejected|obsolete)\b", re.IGNORECASE)
ADR_STATUS_LINE = re.compile(
    r"^\s*[*_]*status[*_]*\s*[:\-]\s*[*_]*\s*([A-Za-z][A-Za-z -]*)", re.IGNORECASE | re.MULTILINE
)
ADR_STATUS_HEADING = re.compile(r"^#+\s*status\s*$", re.IGNORECASE | re.MULTILINE)

AGENT_RULE_FILES = (
    "CLAUDE.md", "AGENTS.md", "GEMINI.md", ".cursorrules", ".windsurfrules",
    ".github/copilot-instructions.md",
)
BRIDGE_START = "<!-- >>> hivemind bridge >>> -->"
BRIDGE_END = "<!-- <<< hivemind bridge <<< -->"
# An older version wrote the same block under its own markers. Code that
# refreshes or removes the block treats that one as ours too.
BRIDGE_MARKERS = ((BRIDGE_START, BRIDGE_END), (LEGACY_BRIDGE_START, LEGACY_BRIDGE_END))
BRIDGE_FILES = ("CLAUDE.md", "AGENTS.md")
# Only the current folder's lines. An older version's lines keep its raw log
# out of git while that folder exists, so only an upgrade removes them
# (legacy.remove_legacy_leftovers).
GITIGNORE_PREFIXES = (f"{MEM_DIR}/",)

# ── folders ─────────────────────────────────────────────────────────────


def _key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def same_path(a: Path, b: Path) -> bool:
    return _key(a) == _key(b)


def is_inside(child: Path, parent: Path) -> bool:
    """True when `child` is strictly below `parent`."""
    return _key(child).startswith(_key(parent).rstrip("\\/") + os.sep)


def _container_folders() -> list[tuple[Path, str]]:
    home = Path.home()
    folders = [(home, "your home folder")]
    folders += [(home / name, f"your {name} folder") for name in ("Documents", "Desktop", "Downloads", "OneDrive")]
    for variable in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
        value = os.environ.get(variable)
        if value:
            base = Path(value)
            folders.append((base, "a OneDrive root"))
            folders += [(base / name, f"your OneDrive {name} folder") for name in ("Documents", "Desktop")]
    return folders


def unsafe_reason(root: Path) -> str | None:
    """Why `root` must not hold project memory, or None when it may.

    Discovery walks up from the working folder, so memory in a folder that
    holds other folders reaches every one of them that has none of its own.
    """
    root = root.resolve()
    if root.parent == root:
        return "a drive root"
    for folder, label in _container_folders():
        if same_path(root, folder):
            return label
    from hivemind.session_marker import state_dir

    own = state_dir().parent
    if same_path(root, own) or is_inside(root, own):
        return "HiveMind's own folder"
    if same_path(root / MEM_DIR, own):
        # Its .hivemind/ would be HiveMind's own folder (the project list and
        # machine settings), e.g. the home folder, or $HIVEMIND_HOME's parent.
        return "the folder that holds HiveMind's own folder"
    return None


def warnings(root: Path) -> tuple[list[str], list[str]]:
    """(blocking, informational) warnings for setting up `root`.

    Blocking ones need a yes from the user: in a terminal, the confirmation
    covers them; elsewhere `--yes` must be given.
    """
    blocking: list[str] = []
    info: list[str] = []
    try:
        from hivemind.project_registry import projects

        inside = [r.name for r in projects() if is_inside(Path(r.path), root)]
    except Exception:  # noqa: BLE001 - the registry is a convenience
        inside = []
    if inside:
        blocking.append(
            f"This folder contains other HiveMind projects ({', '.join(sorted(inside))}). "
            "They keep their own memory, but every other folder inside this one would use this project's."
        )
    from hivemind.storage import discover_mem_dir

    parent = discover_mem_dir(root.parent) if root.parent != root else None
    if parent is not None:
        info.append(
            f"This folder is inside the project at {parent.parent}. It gets its own memory, "
            "and that project's memory stops applying here."
        )
    if committed_memory(root):
        info.append(
            f"Part of {MEM_DIR}/ is already committed to git. Keeping memory local stops new "
            f"files only; to stop sharing the rest, run: git rm -r --cached {MEM_DIR}"
        )
    return blocking, info


def committed_memory(root: Path) -> bool:
    if not (root / ".git").exists():
        return False
    try:
        result = subprocess.run(
            ["git", "ls-files", "--", MEM_DIR], cwd=root, capture_output=True,
            text=True, timeout=CLI_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and bool(result.stdout.strip())


def interactive() -> bool:
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


# ── seeders ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Seeder:
    """Fills part of a new project's memory from files already in the repo.

    `preview` says what it would do without writing anything (None: nothing
    to seed). `run` writes, and returns how many events it added.
    """

    name: str
    preview: Callable[[Path], str | None]
    run: Callable[[Path], int]


def _map_preview(root: Path) -> str | None:
    """Nothing to do: `map` filled PROJECT_MAP.md from the manifests, which
    purpose.md and the code map replaced. The name stays, so `--skip map`
    and `--no-stack-detect` still work."""
    return None


def _map_run(root: Path) -> int:
    return 0


def _structure_run(root: Path) -> int:
    from hivemind import code_map

    code_map.write(root)
    return 0


def _git_preview(root: Path) -> str | None:
    if not (root / ".git").exists():
        return None
    try:
        result = subprocess.run(
            ["git", "rev-list", "--count", "HEAD"], cwd=root, capture_output=True,
            text=True, timeout=CLI_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL,
        )
        count = int(result.stdout.strip()) if result.returncode == 0 else 0
    except (OSError, ValueError, subprocess.SubprocessError):
        count = 0
    if count == 0:
        return None
    return f"the last {min(count, BACKFILL_LIMIT)} commits as activity"


def _git_run(root: Path) -> int:
    import contextlib
    import io

    from hivemind.commands.backfill import run as backfill
    from hivemind.storage import read_events

    before = len(read_events(root))
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        backfill(limit=BACKFILL_LIMIT, root=root)
    return len(read_events(root)) - before


def adr_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for relative in ADR_DIRS:
        folder = root / relative
        if folder.is_dir():
            found += sorted(
                path for path in folder.glob("*.md")
                if path.is_file() and path.name.lower() not in ADR_SKIPPED_NAMES
            )
    return found[:MAX_ADRS]


def read_adr(path: Path) -> tuple[str, str | None]:
    """(title, status) of one decision record; status None when not stated."""
    text = path.read_text(encoding="utf-8", errors="replace")
    title = next(
        (line[2:].strip() for line in text.splitlines() if line.startswith("# ") and line[2:].strip()),
        path.stem.replace("-", " ").replace("_", " "),
    )
    status = None
    match = ADR_STATUS_LINE.search(text)
    if match:
        status = match.group(1).strip()
    else:
        heading = ADR_STATUS_HEADING.search(text)
        if heading:
            rest = [line.strip(" *_-") for line in text[heading.end():].splitlines() if line.strip()]
            if rest and not rest[0].startswith("#"):
                status = rest[0].split()[0]
    return title, status


def _adr_preview(root: Path) -> str | None:
    files = adr_files(root)
    if not files:
        return None
    folders = sorted({path.parent.relative_to(root).as_posix() for path in files})
    return f"{len(files)} decision records from {', '.join(folders)}"


def _seed_notes(root: Path) -> set[str]:
    from hivemind.storage import read_events

    return {e.notes for e in read_events(root) if e.notes and e.notes.startswith(SEED_NOTE)}


def _adr_run(root: Path) -> int:
    from hivemind.models import Event
    from hivemind.storage import append_event
    from hivemind.summary import regenerate_summary

    seen = _seed_notes(root)
    added = 0
    for path in adr_files(root):
        relative = path.relative_to(root).as_posix()
        marker = f"{SEED_NOTE} from {relative}"
        if marker in seen:
            continue
        title, status = read_adr(path)
        if status and ADR_INACTIVE.search(status):
            continue
        label = f" ({status.lower()})" if status and status.lower() != "accepted" else ""
        summary = f"{title}{label} — decision record {relative}"
        append_event(
            Event(type="decision", summary=summary[:SUMMARY_CHARS], location=relative, notes=marker),
            root,
        )
        added += 1
    if added:
        regenerate_summary(root)
    return added


def _own_content(path: Path) -> bool:
    """True when a rule file says something besides the HiveMind block."""
    text = strip_blocks(path.read_text(encoding="utf-8", errors="replace"), BRIDGE_MARKERS)
    return any(line.strip() and not line.lstrip().startswith("#") for line in text.splitlines())


def agent_rule_files(root: Path) -> list[str]:
    found = [name for name in AGENT_RULE_FILES if (root / name).is_file() and _own_content(root / name)]
    rules = root / ".cursor" / "rules"
    if rules.is_dir() and any(rules.glob("*.mdc")):
        found.append(".cursor/rules/")
    return found


def _agent_docs_preview(root: Path) -> str | None:
    files = agent_rule_files(root)
    return f"a note pointing to {', '.join(files)}" if files else None


def _agent_docs_run(root: Path) -> int:
    from hivemind.models import Event
    from hivemind.storage import append_event, read_events
    from hivemind.summary import regenerate_summary

    files = agent_rule_files(root)
    if not files:
        return 0
    summary = (
        f"Agent rules already in this repo: {', '.join(files)}. Each tool reads its own file; "
        "they are not copied into memory."
    )
    if any(e.summary == summary for e in read_events(root)):
        return 0
    append_event(
        Event(type="note", summary=summary, location=files[0], notes=f"{SEED_NOTE} (agent rule files)"),
        root,
    )
    regenerate_summary(root)
    return 1


def _purpose_preview(root: Path) -> str | None:
    from hivemind import purpose

    return purpose.preview(root)


def _purpose_run(root: Path) -> int:
    from hivemind import purpose

    return purpose.run(root)


def _claude_memory_preview(root: Path) -> str | None:
    from hivemind import claude_memory

    return claude_memory.preview(root)


def _claude_memory_run(root: Path) -> int:
    from hivemind import claude_memory

    return claude_memory.seed(root)


# `claude-memory` reads
# Claude Code's auto memory of this one folder only (claude_memory.py) and
# copies it in as notes; it never reads another folder's memory.
SEEDERS: tuple[Seeder, ...] = (
    Seeder("map", _map_preview, _map_run),
    Seeder("purpose", _purpose_preview, _purpose_run),
    Seeder("structure", lambda root: "code map (.hivemind/code_map.json)", _structure_run),
    Seeder("git", _git_preview, _git_run),
    Seeder("adr", _adr_preview, _adr_run),
    Seeder("agent-docs", _agent_docs_preview, _agent_docs_run),
    Seeder("claude-memory", _claude_memory_preview, _claude_memory_run),
)
SEEDER_NAMES = tuple(seeder.name for seeder in SEEDERS)
_PLUGIN_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


# ── seeders from other packages ─────────────────────────────────────────


def _entry_points(group: str):
    from importlib.metadata import entry_points

    return entry_points(group=group)


def _count(value: object) -> int:
    """What a seeder returned, as the number of events it added."""
    if isinstance(value, bool) or value is None:
        return int(bool(value))
    if isinstance(value, int):
        return max(value, 0)
    if isinstance(value, (list, tuple, set, dict)):
        return len(value)
    return 0


def _as_seeder(name: str, target: object, origin: str) -> Seeder:
    """Wrap what an entry point loaded: a Seeder, an object or module with
    `run` (or `seed`) and an optional `preview`, or a plain function."""
    if isinstance(target, Seeder):
        run, preview = target.run, target.preview
    else:
        run = getattr(target, "run", None) or getattr(target, "seed", None)
        if run is None and callable(target):
            run = target
        if not callable(run):
            raise TypeError("it has no seed() or run() to call")
        preview = getattr(target, "preview", None)
        if preview is not None and not callable(preview):
            preview = None
    default = f"from {origin}"
    return Seeder(
        name,
        (lambda root: preview(root)) if preview else (lambda root: default),
        lambda root: _count(run(root)),
    )


def plugin_seeders() -> tuple[list[Seeder], list[str]]:
    """Seeders other packages add, and what went wrong loading any of them.

    A package adds one under the `hivemind.seeders` entry point group, e.g.
    `[project.entry-points."hivemind.seeders"] jira = "example_seeders.jira:seed"`.
    The entry point's name is the seeder's name, which `--skip` accepts. A
    seeder that fails to load is left out and reported; it never stops init.
    A name a built-in seeder already has is refused.
    """
    try:
        found = sorted(_entry_points(SEEDER_GROUP), key=lambda point: point.name)
    except Exception as error:  # noqa: BLE001 - broken package metadata
        return [], [f"could not list add-on seeders ({error})"]
    seeders: list[Seeder] = []
    problems: list[str] = []
    taken = set(SEEDER_NAMES)
    for point in found:
        name = point.name.strip().lower()
        if not _PLUGIN_NAME.match(name):
            problems.append(f"add-on seeder '{point.name}' was skipped: not a usable name")
            continue
        if name in taken:
            problems.append(f"add-on seeder '{name}' was skipped: that name is taken")
            continue
        dist = getattr(getattr(point, "dist", None), "name", None)
        try:
            seeders.append(_as_seeder(name, point.load(), dist or point.value))
        except Exception as error:  # noqa: BLE001 - one add-on never stops init
            problems.append(f"add-on seeder '{name}' could not be loaded ({error})")
            continue
        taken.add(name)
    return seeders, problems


def all_seeders() -> tuple[list[Seeder], list[str]]:
    """The built-in seeders, then the add-ons, and the add-ons' load problems."""
    extra, problems = plugin_seeders()
    return [*SEEDERS, *extra], problems


# ── setup record ────────────────────────────────────────────────────────


def setup_path(root: Path) -> Path:
    return root / MEM_DIR / SETUP_FILE


def read_setup(root: Path) -> dict:
    try:
        data = json.loads(setup_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_setup(root: Path, data: dict) -> None:
    path = setup_path(root)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)


def setup_pending(root: Path) -> bool:
    return read_setup(root).get("status") == "pending"


def complete_setup(root: Path, summary: str):
    """Record what the first session filled in, and end the checklist."""
    from hivemind.commands import note

    event = note.run(f"Setup done: {summary}", root=root)
    data = read_setup(root)
    data["status"] = "done"
    data["completed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    write_setup(root, data)
    return event


# ── Claude Code ─────────────────────────────────────────────────────────
#
# The MCP server is registered once for every project by `hm setup`
# (commands/setup.py). What is left here is for the per-folder entry older
# versions added: `hm init --undo` takes it out of its own folder.


def find_claude() -> str | None:
    """The `claude` command, or None. HM_NO_CLIENT_SETUP=1 (CI, tests) turns
    client setup off, child processes included."""
    if os.environ.get("HM_NO_CLIENT_SETUP"):
        return None
    from hivemind.commands.agent_setup import find_claude as locate

    return locate()


def local_servers(root: Path, name: str = SERVER_NAME) -> list[tuple[str, dict]]:
    """This folder's local-scope entries called `name` in ~/.claude.json.

    One (key, entry) per spelling of the folder's path: Claude Code keys a
    folder by the path it was started in, so the file can hold "c:/x" and
    "C:/x" side by side, each with its own entries, and either may be the one
    in use. Read only: Claude Code rewrites that file while it runs, so
    changes go through the `claude mcp` command.
    """
    try:
        data = json.loads((Path.home() / ".claude.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    projects = data.get("projects") if isinstance(data, dict) else None
    found = []
    for key, value in (projects.items() if isinstance(projects, dict) else []):
        if isinstance(value, dict) and same_path(Path(key), root):
            servers = value.get("mcpServers")
            entry = servers.get(name) if isinstance(servers, dict) else None
            if isinstance(entry, dict):
                found.append((str(key), entry))
    return found


def local_server(root: Path, name: str = SERVER_NAME) -> dict | None:
    """This folder's local-scope entry called `name`, under any spelling."""
    found = local_servers(root, name)
    return found[0][1] if found else None


def _claude(claude: str, root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [claude, "mcp", *args], cwd=root, capture_output=True, text=True,
        timeout=CLI_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL,
    )


def disconnect_claude(root: Path) -> str | None:
    from hivemind.commands.agent_setup import is_hivemind_server

    def ours() -> list[str]:
        return [key for key, entry in local_servers(root) if is_hivemind_server(entry)]

    spellings = ours()
    if not spellings:
        return None
    claude = find_claude()
    if claude is None:
        return f"Claude Code: `claude` not found; in this folder run: claude mcp remove --scope local {SERVER_NAME}"
    for key in spellings:
        # From the folder spelled as the entry's key, so `claude` finds that key.
        try:
            _claude(claude, Path(key), "remove", "--scope", "local", SERVER_NAME)
        except (OSError, subprocess.SubprocessError):
            pass
    left = ours()  # read again: the file, not the exit codes, says what is gone
    if left:
        return (
            f"Claude Code: could not remove the entry saved for {', '.join(left)}; "
            f"in this folder run: claude mcp remove --scope local {SERVER_NAME}"
        )
    return "Claude Code: disconnected from this folder."


def session_hook_installed() -> bool:
    """True when ~/.claude/settings.json has every hook this version uses.

    An older install (fewer events, or shell form) counts as not installed,
    so `hm init` offers the install that brings it up to date.
    """
    from hivemind.commands import agent_hooks

    return agent_hooks.is_current("claude-code")


# ── undo ────────────────────────────────────────────────────────────────


def strip_blocks(text: str, markers) -> str:
    """`text` without every block that starts and ends with one of `markers`."""
    for start_marker, end_marker in markers:
        while True:
            start = text.find(start_marker)
            end = text.find(end_marker, start) if start >= 0 else -1
            if end < 0:
                break
            text = text[:start] + text[end + len(end_marker):]
    return text


def bridged_files(root: Path, markers=BRIDGE_MARKERS) -> list[str]:
    """Which of CLAUDE.md and AGENTS.md hold a bridge block."""
    found: list[str] = []
    for name in BRIDGE_FILES:
        path = root / name
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            if strip_blocks(text, markers) != text:
                found.append(name)
    return found


def remove_bridge_blocks(root: Path, markers=BRIDGE_MARKERS) -> list[str]:
    """Take the HiveMind block out of CLAUDE.md and AGENTS.md.

    A file that held nothing else (init created it with just a title) is
    deleted; anything the team wrote around the block is kept.
    """
    changed: list[str] = []
    for name in BRIDGE_FILES:
        path = root / name
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        rest = strip_blocks(text, markers)
        if rest == text:
            continue
        rest = rest.strip()
        if rest in ("", f"# {name}"):
            path.unlink()
        else:
            path.write_text(rest + "\n", encoding="utf-8")
        changed.append(name)
    return changed


def gitignore_has_entries(root: Path, prefixes=GITIGNORE_PREFIXES) -> bool:
    """True when the repo's .gitignore has a line starting with one of `prefixes`."""
    path = root / ".gitignore"
    return path.is_file() and any(
        line.strip().startswith(prefixes) for line in path.read_text(encoding="utf-8").splitlines()
    )


def remove_gitignore_entries(root: Path, prefixes=GITIGNORE_PREFIXES) -> bool:
    """Drop the memory-folder lines `hm init --share` adds to .gitignore."""
    path = root / ".gitignore"
    if not path.is_file():
        return False
    lines = path.read_text(encoding="utf-8").splitlines()
    kept = [line for line in lines if not line.strip().startswith(prefixes)]
    if kept == lines:
        return False
    path.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
    return True


def forget_conversations(root: Path) -> int:
    """Remove conversation bindings to `root`, so /resume cannot reopen it."""
    from hivemind.session_marker import state_dir

    removed = 0
    folder = state_dir()
    if not folder.is_dir():
        return 0
    for path in folder.glob("session-*.json"):
        try:
            project = json.loads(path.read_text(encoding="utf-8")).get("project", "")
        except (OSError, ValueError, AttributeError):
            continue
        if project and same_path(Path(project), root):
            try:
                path.unlink()
                removed += 1
            except OSError:
                continue
    return removed
