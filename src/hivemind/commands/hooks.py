from __future__ import annotations

import os
import re
import shutil
import stat
import sys
from pathlib import Path

import typer

from hivemind.legacy import LEGACY_HOOK_MARKER_END, LEGACY_HOOK_MARKER_START
from hivemind.storage import MEM_DIR


# Marker used to identify HiveMind's section in git hooks
HOOK_MARKER_START = "# >>> hivemind auto-capture >>>"
HOOK_MARKER_END = "# <<< hivemind auto-capture <<<"
# An older version wrote the same block under its own markers. It is ours too:
# an install replaces it in place and an uninstall removes it, so an upgrade
# never leaves two blocks capturing the same commit.
HOOK_MARKERS = (
    (HOOK_MARKER_START, HOOK_MARKER_END),
    (LEGACY_HOOK_MARKER_START, LEGACY_HOOK_MARKER_END),
)

# /bin/sh, not bash. Git for Windows maps /bin/sh to its bundled shell, while
# `/usr/bin/env bash` depends on what is on PATH — and under GitHub Desktop it
# often is not there, which makes git abort the commit outright rather than
# skip the hook. The snippet body uses only [ ], command -v and $( ), so there
# is nothing here that needs bash.
HOOK_SHEBANG = "#!/bin/sh\n"


# ── L-047: bake the absolute path to `hm` into the hook ────────────────
#
# Git invokes hooks via a non-interactive bash (no `.zshrc`/`.bashrc` runs),
# so conda / pyenv / venv PATH modifications are absent. The old snippet
# relied on `command -v hm`, which silently returns false in that context
# and made the hook a no-op for every conda user. We now resolve the
# absolute path at install time and write it into the hook, with a runtime
# fallback to `command -v` for the rare case where the install-time binary
# was moved.

def _shell_path(path: str) -> str:
    """A path safe to embed in a POSIX shell script.

    Git hooks run under a shell even on Windows — Git for Windows carries its
    own POSIX runtime. A native Windows path goes in as
    ``C:\\Users\\example\\...`` and the shell reads every backslash as an
    escape, so ``HM_BIN`` becomes ``C:\\Usersxample\\...``: the ``-x`` test
    then fails and the hook silently falls through to its PATH lookup. Forward
    slashes are understood by Git's shell and by Windows itself.
    """
    return path.replace("\\", "/")


def _is_windows() -> bool:
    return os.name == "nt"


def _resolve_hm_binary() -> str:
    """Find an absolute path to a working hm-equivalent CLI.

    Preference order:
      1. The entry point next to the interpreter that imported this module —
         ``<prefix>/bin/hm`` on POSIX, ``<prefix>/Scripts/hm.exe`` on
         Windows. Looking only in ``bin/``
         meant this branch could never match on Windows. It goes first
         because it is the install that is actually running: with
         ``/some/venv/bin/hm init`` and that venv off PATH, asking PATH first
         baked a different install's hm (an anaconda one, say) into the hook.
      2. ``hm`` on PATH, and no other command: another memory tool on the
         same machine may answer to a different name.
      3. Bare ``"hm"`` as a last resort — preserves prior behaviour and
         the runtime fallback in the snippet can still find it.

    The result is always shell-safe: see ``_shell_path``.
    """
    if _is_windows():
        candidates = [Path(sys.prefix) / "Scripts" / "hm.exe"]
    else:
        candidates = [Path(sys.prefix) / "bin" / "hm"]
    for guess in candidates:
        if guess.is_file() and (_is_windows() or os.access(guess, os.X_OK)):
            return _shell_path(str(guess))
    found = shutil.which("hm")
    if found:
        return _shell_path(found)
    return "hm"


def _auto_capture_snippet(hm_path: str, capture_arg: str) -> str:
    """Auto-capture hook snippet with a baked absolute path + runtime fallback.

    Redirects BOTH stdout and stderr to /dev/null so the backgrounded
    capture process never prints over the user's shell prompt after
    `git commit` returns (L-050). Users can verify capture with `hm show`.
    """
    return (
        f"{HOOK_MARKER_START}\n"
        "# Automatically captures development events into HiveMind.\n"
        "# Installed by: hm hooks install (or hm init)\n"
        "# Remove with:  hm hooks uninstall\n"
        f'HM_BIN="{hm_path}"\n'
        'if [ ! -x "$HM_BIN" ]; then\n'
        '    HM_BIN="$(command -v hm 2>/dev/null)"\n'
        'fi\n'
        f'if [ -d "{MEM_DIR}" ] && [ -n "$HM_BIN" ]; then\n'
        f'    "$HM_BIN" _auto-capture "{capture_arg}" >/dev/null 2>&1 &\n'
        'fi\n'
        f"{HOOK_MARKER_END}\n"
    )


def _precheck_snippet(hm_path: str) -> str:
    """Pre-commit precheck snippet with a baked absolute path + runtime fallback."""
    return (
        f"{HOOK_MARKER_START}\n"
        "# Pre-commit warning check against project memory.\n"
        "# Installed by: hm hooks install (or hm init)\n"
        "# Remove with:  hm hooks uninstall\n"
        "# Bypass once:  git commit --no-verify\n"
        f'HM_BIN="{hm_path}"\n'
        'if [ ! -x "$HM_BIN" ]; then\n'
        '    HM_BIN="$(command -v hm 2>/dev/null)"\n'
        'fi\n'
        f'if [ -d "{MEM_DIR}" ] && [ -n "$HM_BIN" ]; then\n'
        '    "$HM_BIN" precheck --level warn || true\n'
        'fi\n'
        f"{HOOK_MARKER_END}\n"
    )


# Back-compat aliases for code/tests that imported the old constants. These
# resolve the binary at import time, which matches the old semantics for
# anyone who imported the snippet directly.
HOOK_SNIPPET = _auto_capture_snippet(_resolve_hm_binary(), '$1')
PRECHECK_SNIPPET = _precheck_snippet(_resolve_hm_binary())

# Hook types we install, with the argument passed to _auto-capture
HOOK_CONFIGS = {
    "post-commit": "commit",
    "post-merge": "merge",
}
# Every hook we may write a block into.
HOOK_NAMES = (*HOOK_CONFIGS, "pre-commit")


def run(action: str = "install", root: Path | None = None) -> None:
    root_path = root or Path.cwd()
    hooks_dir = root_path / ".git" / "hooks"

    if not hooks_dir.exists():
        typer.echo(
            "Error: .git/hooks directory not found. Is this a git repository?",
            err=True,
        )
        return

    if action == "install":
        install_hooks(hooks_dir)
    elif action == "uninstall":
        uninstall_hooks(hooks_dir)
    else:
        typer.echo(f"Unknown action: {action}")


# Shebangs earlier releases wrote when they created a hook file of their own
# (0.1.1 through 0.3.2). HOOK_SHEBANG replaced it in 0.3.3 (#16).
_OLD_HOOK_SHEBANGS = ("#!/usr/bin/env bash",)


def _sync_hook(hook_path: Path, snippet: str) -> str:
    """Put `snippet` into one git hook, touching nothing that is not ours.

    Returns what happened: ``installed`` (new block, or new file), ``refreshed``
    (our existing block replaced because it differed), ``current`` (already the
    same) or ``skipped`` (a block with no end marker — see below).

    An existing block used to be skipped on sight, so no fix to the hook body
    ever reached a project that had installed hooks: the baked hm path, the
    ``#!/bin/sh`` shebang and the forward-slash paths of 0.3.3 all stayed as the
    old release wrote them. The block between the markers is HiveMind's, so
    it is replaced in place; everything outside the markers is left as it was.
    A block an older version wrote under its own markers is replaced the same
    way, and when both are present the older one is dropped.
    """
    if not hook_path.exists():
        hook_path.write_text(HOOK_SHEBANG + snippet, encoding="utf-8")
        _make_executable(hook_path)
        return "installed"

    content = hook_path.read_text(encoding="utf-8")
    spans: list[tuple[int, int]] = []
    for marker_start, marker_end in HOOK_MARKERS:
        start = content.find(marker_start)
        if start < 0:
            continue
        end = content.find(marker_end, start)
        if end < 0:
            # A hand-edited hook that lost our end marker. Where the block
            # stops is a guess, and a wrong guess deletes the user's own lines.
            return "skipped"
        end += len(marker_end)
        if content[end:end + 1] == "\n":
            end += 1
        spans.append((start, end))
    if not spans:
        hook_path.write_text(
            content.rstrip("\n") + "\n\n" + snippet, encoding="utf-8"
        )
        _make_executable(hook_path)
        return "installed"

    # Back to front, so the earlier offsets stay valid: the first block in
    # the file becomes the snippet, any other one goes.
    first_block = min(spans)
    updated = content
    for start, end in sorted(spans, reverse=True):
        updated = updated[:start] + (snippet if (start, end) == first_block else "") + updated[end:]

    # The shebang is ours to change only when the file is nothing but ours: an
    # old HiveMind shebang plus marked blocks. Any other content means the
    # user owns the file, and so the interpreter line.
    first, _, rest = updated.partition("\n")
    if first in _OLD_HOOK_SHEBANGS:
        outside = rest
        for marker_start, marker_end in HOOK_MARKERS:
            outside = re.sub(
                re.escape(marker_start) + r".*?" + re.escape(marker_end),
                "", outside, flags=re.DOTALL,
            )
        if not outside.strip():
            updated = HOOK_SHEBANG + rest

    if updated == content:
        return "current"
    hook_path.write_text(updated, encoding="utf-8")
    _make_executable(hook_path)
    return "refreshed"


def install_hooks(hooks_dir: Path) -> None:
    """Install HiveMind auto-capture into git hooks.

    Safe for existing hooks — adds a clearly-marked snippet rather than
    overwriting the file, and re-running refreshes that snippet in place. The
    hm binary path is resolved at install time and baked into the hook
    (L-047), so the hook works under conda / pyenv / venv where the
    interactive-shell PATH isn't inherited by git.
    """
    hm_path = _resolve_hm_binary()

    # Auto-capture hooks (post-commit, post-merge), then the pre-commit
    # precheck warning.
    snippets = {
        name: _auto_capture_snippet(hm_path, arg) for name, arg in HOOK_CONFIGS.items()
    }
    snippets["pre-commit"] = _precheck_snippet(hm_path)

    outcomes = {
        name: _sync_hook(hooks_dir / name, snippet) for name, snippet in snippets.items()
    }
    installed = [n for n, o in outcomes.items() if o == "installed"]
    refreshed = [n for n, o in outcomes.items() if o == "refreshed"]
    skipped = [n for n, o in outcomes.items() if o == "skipped"]

    for name in skipped:
        typer.echo(
            f"Warning: .git/hooks/{name} has a HiveMind start marker but no end "
            "marker, so it was left alone. Fix or delete that block, then re-run "
            "`hm hooks install`.",
            err=True,
        )
    if installed:
        typer.echo(
            f"HiveMind git hooks installed: {', '.join(installed)}\n"
            "  Auto-captures: commits, reverts, merges, fixes, features, breaking changes.\n"
            "  Pre-commit: warns about repeating failed approaches and high-churn files."
        )
    if refreshed:
        typer.echo(f"HiveMind git hooks refreshed: {', '.join(refreshed)}")
    if not (installed or refreshed or skipped):
        typer.echo("HiveMind git hooks already installed.")


def hooks_with_blocks(hooks_dir: Path, markers=HOOK_MARKERS) -> list[str]:
    """The hooks in `hooks_dir` that hold a block started by one of `markers`."""
    found: list[str] = []
    for hook_name in HOOK_NAMES:
        hook_path = hooks_dir / hook_name
        if not hook_path.is_file():
            continue
        content = hook_path.read_text(encoding="utf-8", errors="replace")
        if any(start in content for start, _ in markers):
            found.append(hook_name)
    return found


def remove_hook_blocks(hooks_dir: Path, markers=HOOK_MARKERS) -> list[str]:
    """Take marked blocks out of the git hooks; return the hooks changed.

    Everything outside the blocks is kept. A hook left with nothing but its
    shebang is deleted.
    """
    removed: list[str] = []
    for hook_name in hooks_with_blocks(hooks_dir, markers):
        hook_path = hooks_dir / hook_name
        lines = hook_path.read_text(encoding="utf-8").split("\n")
        new_lines: list[str] = []
        skip = False
        for line in lines:
            if any(start in line for start, _ in markers):
                skip = True
                continue
            if any(end in line for _, end in markers):
                skip = False
                continue
            if not skip:
                new_lines.append(line)

        remaining = "\n".join(new_lines).strip()
        if remaining in ("", "#!/usr/bin/env bash", "#!/bin/sh"):
            # Hook file is now empty — remove it
            hook_path.unlink()
        else:
            hook_path.write_text(remaining + "\n", encoding="utf-8")
        removed.append(hook_name)
    return removed


def uninstall_hooks(hooks_dir: Path) -> None:
    """Remove HiveMind's snippet from git hooks without touching other content."""
    removed = remove_hook_blocks(hooks_dir)
    if removed:
        typer.echo(f"HiveMind hooks removed from: {', '.join(removed)}")
    else:
        typer.echo("No HiveMind hooks found to remove.")


def _make_executable(path: Path) -> None:
    st = os.stat(path)
    os.chmod(path, st.st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
