"""Which conversation an MCP server is serving, so a binding follows it.

Claude Code starts one MCP server per session process. `/clear` and `/resume`
start a different conversation, with a new session id, inside that same
process, and the server is not restarted. On its own the server cannot tell,
so a project bound in one conversation would carry over into the next.

The SessionStart hook (`hm-edit-hook`) closes that gap. On every SessionStart
it writes the current session id to a marker named after the Claude process
(`CLAUDE_PID`). Before each call the server reads the marker of its parent
process. Bindings are stored per session id: a new conversation starts with no
project, and a resumed one gets its own project back.

Standard library only, and cheap to import: the hook runs on every session
start.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

SAFE_SESSION = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
KEEP_SECONDS = 30 * 86400


def state_dir() -> Path:
    """`sessions/` next to the project registry, honouring $HIVEMIND_HOME."""
    home = os.environ.get("HIVEMIND_HOME")
    base = Path(home) if home else Path.home() / ".hivemind"
    return base / "sessions"


def is_machine_folder(folder: Path) -> bool:
    """True for HiveMind's own folder (`~/.hivemind/`, or $HIVEMIND_HOME).

    It keeps the project list, conversations and machine settings
    (settings.toml), and is never a project's memory folder, whatever lands
    in it (a config.toml an older version left, for one). Known by its place,
    or by the project list it keeps (`projects.json`), which no project's
    memory folder has.
    """
    own = [state_dir().parent]
    try:
        own.append(Path.home() / ".hivemind")
    except RuntimeError:  # no home folder to be found
        pass
    key = os.path.normcase(os.path.abspath(folder))
    if any(os.path.normcase(os.path.abspath(path)) == key for path in own):
        return True
    return (Path(folder) / "projects.json").is_file()


def _valid(session_id: object) -> bool:
    return isinstance(session_id, str) and bool(SAFE_SESSION.match(session_id))


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    pending.write_text(json.dumps(data), encoding="utf-8")
    os.replace(pending, path)


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# ── the marker: which conversation a Claude process is running now ─────────

def marker_path(claude_pid: int) -> Path:
    return state_dir() / f"claude-{int(claude_pid)}.json"


def write_marker(claude_pid: int, session_id: str, source: str = "") -> Path | None:
    """Record that `claude_pid` now runs conversation `session_id`."""
    if not _valid(session_id) or int(claude_pid) <= 0:
        return None
    path = marker_path(claude_pid)
    _write_json(path, {"session_id": session_id, "source": str(source)[:16], "at": time.time()})
    return path


def read_marker(claude_pid: int, not_before: float) -> str | None:
    """The session id in `claude_pid`'s marker, if it was written after `not_before`.

    Process ids are reused, so a marker older than the server itself belongs
    to an earlier Claude process and is ignored.
    """
    data = _read_json(marker_path(claude_pid))
    if data is None:
        return None
    try:
        written = float(data.get("at", 0))
    except (TypeError, ValueError):
        return None
    session_id = data.get("session_id")
    return session_id if written >= not_before and _valid(session_id) else None


def current_session(
    ancestors: list[int], not_before: float, fallback: str | None
) -> tuple[str | None, bool]:
    """The conversation this server serves now, and whether a marker said so.

    The nearest ancestor with a current marker wins. Without one, `fallback`
    (the `CLAUDE_CODE_SESSION_ID` the server was started with) is used. None
    means the client gives no session information, and the binding stays
    per process.
    """
    for pid in ancestors:
        session_id = read_marker(pid, not_before)
        if session_id:
            return session_id, True
    return (fallback if _valid(fallback) else None), False


# ── bindings: which project each conversation is bound to ─────────────────

def binding_path(session_id: str) -> Path | None:
    return state_dir() / f"session-{session_id}.json" if _valid(session_id) else None


def bound_project(session_id: str | None) -> Path | None:
    path = binding_path(session_id) if session_id else None
    data = _read_json(path) if path else None
    project = data.get("project") if data else None
    return Path(project) if isinstance(project, str) and project else None


def bind(session_id: str, root: Path) -> None:
    path = binding_path(session_id)
    if path is None:
        return
    try:
        _write_json(path, {"project": str(root), "at": time.time()})
        prune()
    except OSError:
        pass  # the in-process binding still holds; only /resume loses it


def prune(keep_seconds: float = KEEP_SECONDS) -> int:
    """Delete markers, bindings and activity files older than `keep_seconds`.

    Activity files (hook_events) normally go at SessionEnd; this catches the
    ones a crashed session left.
    """
    cutoff = time.time() - keep_seconds
    removed = 0
    try:
        entries = [*state_dir().glob("*.json"), *state_dir().glob("activity-*.log")]
    except OSError:
        return 0
    for path in entries:
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:
            continue
    return removed


# ── process ancestry: how the server finds its Claude process ──────────────

def ancestor_pids(limit: int = 4) -> list[int]:
    """This process's parent, grandparent and so on, nearest first.

    Claude Code usually starts an MCP server directly, but a wrapper (`cmd`,
    `uvx`, a shell) can sit in between, so a few levels are checked.
    """
    chain: list[int] = []
    try:
        if os.name == "nt":
            table = _windows_parents()
            pid = os.getpid()
            for _ in range(limit):
                pid = table.get(pid, 0)
                if pid <= 0 or pid in chain:
                    break
                chain.append(pid)
        else:
            pid = os.getpid()
            for _ in range(limit):
                pid = _posix_parent(pid)
                if pid <= 1 or pid in chain:
                    break
                chain.append(pid)
    except Exception:  # noqa: BLE001 - ancestry is best effort
        pass
    if not chain:
        parent = os.getppid()
        if parent > 0:
            chain.append(parent)
    return chain


def _posix_parent(pid: int) -> int:
    stat = Path(f"/proc/{pid}/stat")
    if stat.exists():
        # The name field can contain spaces and brackets; split after its last ')'.
        return int(stat.read_text().rsplit(")", 1)[1].split()[1])
    if pid == os.getpid():
        return os.getppid()
    return 0


def _windows_parents() -> dict[int, int]:
    import ctypes
    import ctypes.wintypes as wt

    class Entry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD),
            ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
            ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel = ctypes.windll.kernel32
    kernel.CreateToolhelp32Snapshot.restype = wt.HANDLE
    snapshot = kernel.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snapshot or snapshot == wt.HANDLE(-1).value:
        return {}
    table: dict[int, int] = {}
    entry = Entry()
    entry.dwSize = ctypes.sizeof(Entry)
    try:
        ok = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            table[entry.th32ProcessID] = entry.th32ParentProcessID
            ok = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    return table
