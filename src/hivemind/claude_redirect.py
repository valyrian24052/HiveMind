"""Claude Code's own memory of a HiveMind project, kept inside the project.

Claude Code keeps what it learns about a folder (its auto memory) in
~/.claude/projects/<folder>/memory/ unless a setting says otherwise. In a
HiveMind project, `hm init` sets `autoMemoryDirectory` in the project's
`.claude/settings.local.json` to `<project>/.hivemind/claude-memory`, so the
memory lives with the rest of the project's memory and HiveMind adds each
memory file to its notes (claude_memory.absorb). Claude Code reads settings
when a session starts, so the setting applies from the next session.

The rules:

- Only the one key is HiveMind's. The file's other keys are kept, a file that
  is not valid JSON is left alone, and a value pointing somewhere unrelated
  is the user's own choice and stays. A value pointing into another folder's
  `.hivemind/claude-memory` is a project folder that moved or was copied: it
  is corrected, so a project's setting never points into another project.
- A settings file committed to git is never changed: HiveMind does not edit
  the client's tracked files.
- The file is kept out of git without touching the client's tracked files:
  when git does not already ignore it, a line goes in the repo's own
  `.git/info/exclude`, which is never committed. Outside git, nothing.
- `claude_memory` in the `[hooks]` table (hook_config, `hm hooks set
  claude_memory off`) turns all of this off for a project or the machine;
  `hm init --skip claude-memory-redirect` sets it off for the project.
- Folders without HiveMind are never touched.

Outside projects, Claude Code's memory goes into scratch memory
(scratch.claude_folder, ~/.hivemind/claude-memory): `hm setup` sets the same
key in Claude Code's user settings (ensure_user). A project's local setting
wins over the user's, so each project must hold its own: one with
`claude_memory` turned off is pinned to Claude Code's own folder for it
(PINNED) rather than left to fall into scratch memory. The same rules hold
for the user settings file: only the one key is HiveMind's, a broken file is
left alone, and a value of the user's own stays. While a project is pinned
there, the lock on Claude Code's usual memory folders leaves those folders to
the hook (memory_lock); pinning or unpinning one brings the lock up to date.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePath

from hivemind.storage import MEM_DIR

SETTINGS_DIR = ".claude"
SETTINGS_FILE = "settings.local.json"
SHARED_SETTINGS_FILE = "settings.json"
SETTINGS_SHOWN = f"{SETTINGS_DIR}/{SETTINGS_FILE}"
KEY = "autoMemoryDirectory"
ENABLED_KEY = "autoMemoryEnabled"
OWN_DIR = "claude-memory"
OWN_SHOWN = f"{MEM_DIR}/{OWN_DIR}"
TOGGLE = "claude_memory"
SKIP_NAME = "claude-memory-redirect"
EXCLUDE_COMMENT = "# HiveMind: keeps Claude Code's local settings out of git (hm init)"
GIT_TIMEOUT_SECONDS = 3
REPLACE_ATTEMPTS = 5
REPLACE_WAIT_SECONDS = 0.05

# State.kind
OURS, MISSING, MOVED, ELSEWHERE, INVALID = "ours", "missing", "moved", "elsewhere", "invalid"
# A project with `claude_memory` off, kept in Claude Code's own folder for it
# while the user settings send memory outside projects to scratch memory.
PINNED = "pinned"
# Outcome.status, as in commands/setup.py
OK, CHANGED, SKIPPED, FAILED = "ok", "changed", "skipped", "failed"


def settings_path(root: Path) -> Path:
    return Path(root) / SETTINGS_DIR / SETTINGS_FILE


def own_folder(root: Path) -> Path:
    return Path(root) / MEM_DIR / OWN_DIR


def target(root: Path) -> str:
    """The value HiveMind writes: absolute, with forward slashes."""
    return own_folder(Path(root).resolve()).as_posix()


def default_folder(root: Path) -> Path:
    """Where Claude Code keeps its memory of `root` when no setting says
    otherwise: ~/.claude/projects/<folder name>/memory."""
    from hivemind import claude_memory

    plain = claude_memory._plain(Path(root).resolve())
    return claude_memory.projects_dir() / claude_memory.encode(plain) / claude_memory.MEMORY_DIR


def enabled(root: Path | None) -> bool:
    from hivemind import hook_config

    return hook_config.enabled(TOGGLE, root)


# ── reading the setting ─────────────────────────────────────────────────


@dataclass
class State:
    kind: str
    value: object = None   # the key's current value
    detail: str = ""       # why the file could not be read


def _load(path: Path) -> tuple[dict | None, bytes, str]:
    """(data, raw bytes, problem). data is None when the file is missing or broken."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None, b"", ""
    except OSError as error:
        return None, b"", str(error)
    try:
        text = raw.decode("utf-8-sig")
        data = json.loads(text) if text.strip() else {}
    except (UnicodeDecodeError, ValueError) as error:
        return None, raw, f"not valid JSON ({error})"
    if not isinstance(data, dict):
        return None, raw, "not a JSON object"
    return data, raw, ""


def _same(a: Path, b: Path) -> bool:
    def key(path: Path) -> str:
        return os.path.normcase(os.path.abspath(str(path)))

    if key(a) == key(b):
        return True
    try:
        return key(a.resolve()) == key(b.resolve())
    except OSError:
        return False


def _fold(text: str) -> str:
    return text.lower() if os.name == "nt" else text


def classify(root: Path, value: object) -> str:
    """OURS, MOVED (into another folder's .hivemind/claude-memory), PINNED
    (Claude Code's own folder for it) or ELSEWHERE."""
    if not isinstance(value, str) or not value.strip():
        return ELSEWHERE
    text = value.strip()
    path = Path(os.path.expanduser(text))
    if path.is_absolute() and _same(path, own_folder(Path(root).resolve())):
        return OURS
    if path.is_absolute() and _same(path, default_folder(root)):
        return PINNED
    parts = [_fold(part) for part in PurePath(text.replace("\\", "/")).parts if part not in ("/", "")]
    if parts[-2:] == [_fold(MEM_DIR), _fold(OWN_DIR)]:
        return MOVED
    return ELSEWHERE


def read_state(root: Path) -> State:
    """Where this project's settings send Claude Code's memory. Reads only."""
    data, _, problem = _load(settings_path(root))
    if problem:
        return State(INVALID, detail=problem)
    if data is None or data.get(KEY) is None:
        return State(MISSING)
    value = data[KEY]
    return State(classify(root, value), value)


def auto_memory_off(root: Path) -> bool:
    """True when Claude Code's settings turn its auto memory off for this project.

    The project's local settings win over its shared ones, which win over
    the user's (~/.claude/settings.json, read only).
    """
    for path in (
        settings_path(root),
        Path(root) / SETTINGS_DIR / SHARED_SETTINGS_FILE,
        Path.home() / SETTINGS_DIR / SHARED_SETTINGS_FILE,
    ):
        data, _, _ = _load(path)
        if data is not None and isinstance(data.get(ENABLED_KEY), bool):
            return not data[ENABLED_KEY]
    return False


# ── writing it ──────────────────────────────────────────────────────────


def _replace(source: Path, destination: Path) -> None:
    """os.replace, retried briefly while another program has the file open."""
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(REPLACE_WAIT_SECONDS)


def _save(path: Path, data: dict, raw: bytes) -> None:
    """Write `data` as the file, keeping its BOM and line breaks."""
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if b"\r\n" in raw:
        text = text.replace("\n", "\r\n")
    payload = (b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b"") + text.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(f"{path.name}.{os.getpid()}.hm-tmp")
    try:
        pending.write_bytes(payload)
        _replace(pending, path)
    finally:
        try:
            pending.unlink(missing_ok=True)
        except OSError:
            pass


@dataclass
class Outcome:
    status: str                       # OK, CHANGED, SKIPPED (left alone on purpose), FAILED
    message: str                      # one line, plain words
    notes: list[str] = field(default_factory=list)


def ensure(root: Path, *, copy_old: bool = True, verify_git: bool = True) -> Outcome:
    """Point Claude Code's memory of `root` at `root/.hivemind/claude-memory`.

    `copy_old`: when the setting is (now) in place and the folder does not
    exist yet, copy Claude Code's earlier memory of this folder into it, so
    Claude keeps what it knew. Only from outside a session (hm init, hm
    setup) or at the start of one that already uses the folder: a session
    that started before the setting keeps writing the old place.
    `verify_git`: also check that git ignores the file when the setting was
    already there (the CLI does; the session-start hook does not, to start
    no program when nothing changes).
    """
    root = Path(root).resolve()
    if not enabled(root):
        if scratch_redirect_on():
            return _pin(root)
        removed = remove(root)
        note = "; removed HiveMind's setting" if removed.status == CHANGED else ""
        return Outcome(SKIPPED, f"left in Claude Code's own folder (turned off: hm hooks set {TOGGLE} on){note}")
    path = settings_path(root)
    data, raw, problem = _load(path)
    if problem:
        return Outcome(FAILED, f"{SETTINGS_SHOWN} is {problem}, so HiveMind left it alone. Fix it, then run hm setup.")
    data = {} if data is None else data
    kind = MISSING if data.get(KEY) is None else classify(root, data[KEY])
    if kind == ELSEWHERE:
        return Outcome(SKIPPED, f"left where your settings keep it ({data[KEY]})")
    notes: list[str] = []
    if kind == OURS:
        if verify_git:
            notes += keep_out_of_git(root)
        if copy_old:
            notes += _copied(root)
        _private(root)
        return Outcome(CHANGED if notes else OK, f"in {OWN_SHOWN}", notes)

    repo = repo_folder(root)
    if repo is not None and tracked(root):
        return Outcome(SKIPPED, (
            f"not moved: {SETTINGS_SHOWN} is committed to git, and HiveMind does not change "
            "your tracked files"
        ))
    data[KEY] = target(root)
    try:
        _save(path, data, raw)
    except OSError as error:
        return Outcome(FAILED, f"could not write {SETTINGS_SHOWN} ({error})")
    if repo is not None:
        notes += keep_out_of_git(root)
    if copy_old:
        notes += _copied(root)
    _private(root)
    if kind == PINNED:
        _relock()  # no longer in ~/.claude/projects: the lock may cover it again
    if kind == MOVED:
        message = f"pointed into a folder that moved; now this project's {OWN_SHOWN}"
    else:
        message = f"kept in {OWN_SHOWN} from Claude Code's next session (set in {SETTINGS_SHOWN})"
    return Outcome(CHANGED, message, notes)


def _pin(root: Path) -> Outcome:
    """`claude_memory` is off here, but Claude Code's user settings send its
    memory outside projects to scratch memory: keep this project's in Claude
    Code's own folder for it, so it is never mixed with scratch memory."""
    off = f"left in Claude Code's own folder (turned off: hm hooks set {TOGGLE} on)"
    path = settings_path(root)
    data, raw, problem = _load(path)
    if problem:
        return Outcome(FAILED, (
            f"{SETTINGS_SHOWN} is {problem}, so Claude Code would keep its memory of this "
            "project with the scratch memory of sessions outside projects. Fix it, then run hm setup."
        ))
    data = {} if data is None else data
    kind = MISSING if data.get(KEY) is None else classify(root, data[KEY])
    if kind == ELSEWHERE:
        return Outcome(SKIPPED, f"left where your settings keep it ({data[KEY]})")
    if kind == PINNED:
        return Outcome(SKIPPED, off)
    repo = repo_folder(root)
    if repo is not None and tracked(root):
        return Outcome(FAILED, (
            f"{SETTINGS_SHOWN} is committed to git, so HiveMind cannot keep Claude Code's memory "
            "of this project apart from the scratch memory of sessions outside projects"
        ))
    data[KEY] = default_folder(root).as_posix()
    try:
        _save(path, data, raw)
    except OSError as error:
        return Outcome(FAILED, f"could not write {SETTINGS_SHOWN} ({error})")
    notes = keep_out_of_git(root) if repo is not None else []
    _relock()  # a deny rule on ~/.claude/projects would now stop this project's memory
    return Outcome(CHANGED, f"{off}; set in {SETTINGS_SHOWN}, as memory outside projects goes to scratch memory", notes)


def _relock() -> None:
    """A project's memory moved into or out of Claude Code's own folders:
    bring the lock's rules up to date (memory_lock). Never raises."""
    from hivemind import memory_lock

    memory_lock.refresh_quietly()


def _private(root: Path) -> None:
    """Git ignores the memory folder once it exists (after any copy: the copy
    runs only while the folder is missing). See claude_memory.keep_private."""
    from hivemind import claude_memory

    claude_memory.keep_private(own_folder(root))


def _copied(root: Path) -> list[str]:
    from hivemind import claude_memory

    try:
        count = claude_memory.adopt(root)
    except OSError:
        return []
    if not count:
        return []
    files = f"{count} file{'s' if count != 1 else ''}"
    return [f"Copied {files} of Claude Code's earlier memory of this folder there; the originals stay where they were."]


def remove(root: Path) -> Outcome:
    """Take HiveMind's key out of the settings file, and nothing else.

    A value that is the user's own stays. The file is deleted only when
    nothing else is left in it, and then the line HiveMind added to
    `.git/info/exclude` goes too.
    """
    root = Path(root).resolve()
    path = settings_path(root)
    data, raw, problem = _load(path)
    if problem or data is None or data.get(KEY) is None:
        return Outcome(OK, "nothing to remove")
    if classify(root, data[KEY]) not in (OURS, MOVED, PINNED):
        return Outcome(SKIPPED, f"left your own setting ({data[KEY]})")
    del data[KEY]
    try:
        if data:
            _save(path, data, raw)
        else:
            path.unlink()
            _drop_exclude_line(root)
            try:
                path.parent.rmdir()  # only when empty
            except OSError:
                pass
    except OSError as error:
        return Outcome(FAILED, f"could not change {SETTINGS_SHOWN} ({error})")
    return Outcome(CHANGED, f"removed HiveMind's setting from {SETTINGS_SHOWN}; Claude Code uses its own folder again")


# ── outside projects: Claude Code's user settings ───────────────────────


USER_SHOWN = "~/.claude/settings.json"
SCRATCH_SHOWN = "~/.hivemind/claude-memory"


def user_settings_path() -> Path:
    from hivemind.scratch import claude_dir

    return claude_dir() / SHARED_SETTINGS_FILE


def _is_scratch(value: object) -> bool:
    from hivemind.scratch import claude_folder

    if not isinstance(value, str) or not value.strip():
        return False
    path = Path(os.path.expanduser(value.strip()))
    return path.is_absolute() and _same(path, claude_folder())


def read_user_state() -> State:
    """Where Claude Code's user settings send its memory. Reads only."""
    data, _, problem = _load(user_settings_path())
    if problem:
        return State(INVALID, detail=problem)
    if data is None or data.get(KEY) is None:
        return State(MISSING)
    value = data[KEY]
    return State(OURS if _is_scratch(value) else ELSEWHERE, value)


def scratch_redirect_on() -> bool:
    """True when sessions outside projects keep Claude Code's memory in
    scratch memory, so a project without a setting of its own would too."""
    return read_user_state().kind == OURS


def ensure_user() -> Outcome:
    """Send Claude Code's memory outside projects to scratch memory.

    Sets `autoMemoryDirectory` in Claude Code's user settings to
    ~/.hivemind/claude-memory. Projects keep their own folder: their local
    setting wins (ensure; a project with `claude_memory` off is pinned to
    Claude Code's own folder for it). Turned off on the machine
    (`hm hooks set claude_memory off`), HiveMind's value is taken out.
    """
    from hivemind.scratch import claude_folder

    if not enabled(None):
        removed = remove_user()
        note = "; removed HiveMind's setting" if removed.status == CHANGED else ""
        return Outcome(SKIPPED, f"left in Claude Code's own folders (turned off: hm hooks set {TOGGLE} on){note}")
    path = user_settings_path()
    data, raw, problem = _load(path)
    if problem:
        return Outcome(FAILED, f"{USER_SHOWN} is {problem}, so HiveMind left it alone. Fix it, then run hm setup.")
    data = {} if data is None else data
    if data.get(ENABLED_KEY) is False:
        return Outcome(SKIPPED, f"off in your Claude Code settings ({ENABLED_KEY}), so left alone")
    if data.get(KEY) is not None and not _is_scratch(data[KEY]):
        return Outcome(SKIPPED, f"left where your settings keep it ({data[KEY]})")
    try:
        claude_folder().mkdir(parents=True, exist_ok=True)
    except OSError as error:
        return Outcome(FAILED, f"could not make {SCRATCH_SHOWN} ({error})")
    if data.get(KEY) is not None:
        return Outcome(OK, f"kept in scratch memory ({SCRATCH_SHOWN})")
    data[KEY] = claude_folder().resolve().as_posix()
    try:
        _save(path, data, raw)
    except OSError as error:
        return Outcome(FAILED, f"could not write {USER_SHOWN} ({error})")
    return Outcome(CHANGED, (
        f"kept in scratch memory ({SCRATCH_SHOWN}) from Claude Code's next session "
        f"(set in {USER_SHOWN}); each project keeps its own"
    ))


def remove_user() -> Outcome:
    """Take HiveMind's value out of Claude Code's user settings, and nothing
    else. The file stays, whatever is left in it."""
    path = user_settings_path()
    data, raw, problem = _load(path)
    if problem or data is None or data.get(KEY) is None:
        return Outcome(OK, "nothing to remove")
    if not _is_scratch(data[KEY]):
        return Outcome(SKIPPED, f"left your own setting ({data[KEY]})")
    del data[KEY]
    try:
        _save(path, data, raw)
    except OSError as error:
        return Outcome(FAILED, f"could not change {USER_SHOWN} ({error})")
    return Outcome(CHANGED, f"removed HiveMind's setting from {USER_SHOWN}; Claude Code uses its own folders again")


def plan_row(root: Path, skipped: bool) -> str:
    """What `hm init` will do, for its plan. Reads only."""
    if skipped:
        return f"skipped: Claude Code keeps it in its own folder (hm hooks set {TOGGLE} on undoes this)"
    if not enabled(root):
        return f"left in Claude Code's own folder (turned off: hm hooks set {TOGGLE} on)"
    state = read_state(root)
    if state.kind == INVALID:
        return f"left alone: {SETTINGS_SHOWN} is {state.detail}"
    if state.kind == ELSEWHERE:
        return f"left where your settings keep it ({state.value})"
    if state.kind == OURS:
        return f"already in {OWN_SHOWN}"
    return f"keep it in {OWN_SHOWN} ({SETTINGS_SHOWN}, kept out of git)"


# ── git ─────────────────────────────────────────────────────────────────


def repo_folder(root: Path) -> Path | None:
    """The folder holding `.git` for `root`, or None outside git. Starts nothing."""
    for folder in (root, *root.parents):
        if (folder / ".git").exists():
            return folder
    return None


def _git(root: Path, *args: str) -> subprocess.CompletedProcess | None:
    env = {k: v for k, v in os.environ.items() if k not in (
        "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_PREFIX",
    )}
    try:
        return subprocess.run(
            ["git", *args], cwd=root, capture_output=True, env=env,
            encoding="utf-8", errors="replace",
            timeout=GIT_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def tracked(root: Path) -> bool:
    """True when git tracks the settings file (runs git)."""
    result = _git(root, "ls-files", "--error-unmatch", "--", SETTINGS_SHOWN)
    return result is not None and result.returncode == 0


def _exclude_target(root: Path) -> tuple[Path, str] | None:
    """(the repo's info/exclude file, the line that ignores the settings file).

    Asked of git, so a project in a subfolder gets a line relative to the
    repo's top, and a worktree the exclude file all its worktrees share.
    """
    if repo_folder(root) is None:
        return None
    result = _git(root, "rev-parse", "--show-toplevel", "--git-path", "info/exclude")
    lines = result.stdout.splitlines() if result is not None and result.returncode == 0 else []
    if len(lines) < 2:
        return None
    top = Path(lines[0].strip())
    exclude = Path(lines[1].strip())
    if not exclude.is_absolute():
        exclude = root / exclude
    try:
        relative = Path(os.path.relpath(settings_path(root), top)).as_posix()
    except ValueError:  # another drive
        return None
    if relative.startswith("../"):
        return None
    escaped = "".join("\\" + ch if ch in "\\*?[!#" else ch for ch in relative)
    return exclude, "/" + escaped


def keep_out_of_git(root: Path) -> list[str]:
    """Make git ignore the settings file, if it does not already. Returns notes."""
    root = Path(root).resolve()
    if repo_folder(root) is None:
        return []
    ignored = _git(root, "check-ignore", "-q", "--", SETTINGS_SHOWN)
    if ignored is None or ignored.returncode != 1:
        return []  # 0: already ignored; anything else: git could not say
    found = _exclude_target(root)
    if found is None:
        return []
    exclude, line = found
    try:
        raw = exclude.read_bytes() if exclude.is_file() else b""
        text = raw.decode("utf-8", errors="replace")
        if line in text.splitlines():
            return []
        newline = "\r\n" if "\r\n" in text else "\n"
        lead = "" if not text or text.endswith("\n") else newline
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("ab") as out:
            out.write((lead + EXCLUDE_COMMENT + newline + line + newline).encode("utf-8"))
    except OSError:
        return []
    return [f"git: {SETTINGS_SHOWN} is kept out of git (a line in .git/info/exclude, which is never committed)."]


def _drop_exclude_line(root: Path) -> None:
    found = _exclude_target(root)
    if found is None:
        return
    exclude, line = found
    try:
        raw = exclude.read_bytes()
    except OSError:
        return
    lines = raw.decode("utf-8", errors="replace").splitlines(keepends=True)
    kept: list[str] = []
    for current in lines:
        if current.rstrip("\r\n") == line:
            if kept and kept[-1].rstrip("\r\n") == EXCLUDE_COMMENT:
                kept.pop()
            continue
        kept.append(current)
    if len(kept) != len(lines):
        try:
            exclude.write_bytes("".join(kept).encode("utf-8"))
        except OSError:
            pass
