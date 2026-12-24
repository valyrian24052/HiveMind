"""What code did while it ran: files, folders, programs, network, browsers.

Built on Python's audit hooks (sys.addaudithook), which report every file
open, rename, delete, directory listing, process start and socket connect
made by Python code in this process. A hook cannot be removed, so this module
adds exactly one, when it is first imported, and passes events on to the
`watch()` blocks that are running. Outside them it costs one list check per
event. Child processes are not seen; their start is (`processes`).
"""
from __future__ import annotations

import contextlib
import os
import sys
from dataclasses import dataclass, field

WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
_CHANGES_FIRST = {"os.remove", "os.rmdir", "os.mkdir", "os.truncate", "os.chmod", "os.utime", "os.chown", "shutil.rmtree"}
_CHANGES_SECOND = {"os.symlink", "os.link", "shutil.copyfile", "shutil.copymode", "shutil.copystat", "shutil.copytree"}
_CHANGES_BOTH = {"os.rename", "shutil.move"}


@dataclass
class Record:
    opened: list[str] = field(default_factory=list)      # every file opened, to read or write
    written: list[str] = field(default_factory=list)     # created, changed, renamed or deleted
    listed: list[str] = field(default_factory=list)      # folders listed
    processes: list[str] = field(default_factory=list)   # programs started
    connects: list[object] = field(default_factory=list)  # socket addresses connected to
    lookups: list[object] = field(default_factory=list)  # host names resolved, as given
    browsers: list[str] = field(default_factory=list)    # pages opened in a browser

    def written_outside(self, *allowed: str) -> list[str]:
        """Changed paths not under any of `allowed`, Python's own caches aside."""
        roots = [norm(a).rstrip("\\/") for a in allowed]
        return sorted({
            path for path in self.written
            if "__pycache__" not in path
            and not any(path == root or path.startswith(root + os.sep) for root in roots)
        })


def norm(value) -> str:
    return os.path.normcase(os.path.abspath(os.fsdecode(os.fspath(value))))


_ACTIVE: list[Record] = []
_DEVNULL = norm(os.devnull)  # opened to discard output; not a file on disk


def _path(value) -> str | None:
    if value is None or isinstance(value, int):
        return None
    try:
        return norm(value)
    except TypeError:
        return None


def _hook(event: str, args: tuple) -> None:
    if not _ACTIVE:
        return
    try:
        changed: list[str | None] = []
        if event == "open":
            path = _path(args[0])
            if path is None:
                return
            mode = args[1] if len(args) > 1 else None
            flags = args[2] if len(args) > 2 else 0
            for record in _ACTIVE:
                record.opened.append(path)
            if (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
                isinstance(flags, int) and flags & WRITE_FLAGS
            ):
                changed.append(path)
        elif event in _CHANGES_FIRST:
            changed.append(_path(args[0]))
        elif event in _CHANGES_SECOND:
            changed.append(_path(args[1]))
        elif event in _CHANGES_BOTH:
            changed += [_path(args[0]), _path(args[1])]
        elif event in ("os.scandir", "os.listdir"):
            path = _path(args[0] if args and args[0] is not None else ".")
            for record in _ACTIVE:
                record.listed.append(path)
        elif event in ("subprocess.Popen", "os.startfile", "os.system", "os.exec", "os.spawn", "os.posix_spawn"):
            for record in _ACTIVE:
                record.processes.append(repr(args[:2]))
        elif event == "socket.connect":
            for record in _ACTIVE:
                record.connects.append(args[1])
        elif event == "socket.getaddrinfo":
            for record in _ACTIVE:
                record.lookups.append(args[0])
        elif event == "webbrowser.open":
            for record in _ACTIVE:
                record.browsers.append(str(args[0]))
        for path in changed:
            if path is not None and path != _DEVNULL:
                for record in _ACTIVE:
                    record.written.append(path)
    except Exception:  # noqa: BLE001 - never break the code under test
        pass


sys.addaudithook(_hook)


@contextlib.contextmanager
def watch():
    record = Record()
    _ACTIVE.append(record)
    try:
        yield record
    finally:
        _ACTIVE.remove(record)
